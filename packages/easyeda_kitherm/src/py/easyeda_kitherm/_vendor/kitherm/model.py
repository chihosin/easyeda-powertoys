# Modified by EasyEDA PowerToys on 2026-12-22 under GPL-3.0-or-later. Use the installed Gmsh module only.
"""Build the 3D thermal model of a KiCad board with Gmsh and mesh it.

Geometry (all from the .kicad_pcb, plus the heat-source bodies from the
project):
  - each dielectric layer of the stack-up as a slab of the board outline
    (cut-outs included). Inner copper layers are embedded in the dielectric
    below them (the resin fills the gaps between inner copper); the gaps in
    the outer copper layers are left empty (air, not meshed).
  - copper of every layer: filled zones, copper graphics, pads, tracks and
    via lands, extruded to the layer thickness; taken from KiCad's own STEP
    export (kicad-cli, `_kicad_copper`) or read from the board file
  - vias and plated through-holes as solid cylinders whose conductivity
    carries the same heat as the plated barrel (+ optional fill)
  - one block per heat source on the footprint's side of the board, sitting
    on an optional attach layer (full footprint, or the pads only)
  - or, for heat sources set up in the Part models step, the solids of the
    footprint's STEP model (parts3d.py), lifted by the solder under the pads

Output in <out>/: model.msh (Gmsh 2.2 ASCII) and model.json (group names,
volumes, surface areas, z levels, frame). Model units are mm, frame centred
on the board (or region), y up.

    python -m kitherm build project.thermal.json
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path

from . import kicad, project as P, sysmem


# Settings › Memory and meshing (settings.json): the volume mesher tried
# first and Gmsh's thread count. KT_ALGO3D / KT_THREADS override them for a run.
ALGO3D = {"delaunay": (1, "Delaunay"), "hxt": (10, "HXT")}
DEFAULT_ALGO3D = "delaunay"


def _setting(key, default=None):
    try:
        from .elmer import load_settings
        return load_settings().get(key, default)
    except Exception:      # noqa: BLE001
        return default


def gmsh_threads() -> int:
    """Gmsh's threads: KT_THREADS, else the "gmsh_threads" setting (0 or unset:
    every core). Only some stages use them (the surface mesh, HXT)."""
    env = os.environ.get("KT_THREADS")
    if env and env.strip().isdigit() and int(env) > 0:
        return int(env)
    try:
        n = int(_setting("gmsh_threads") or 0)
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 else max(1, os.cpu_count() or 1)


def algo3d() -> str:
    """The volume mesher tried first ("delaunay" or "hxt"): KT_ALGO3D, else the
    "mesh_algo3d" setting, else Delaunay. The other one is the fallback."""
    env = (os.environ.get("KT_ALGO3D") or "").strip().lower()
    if env in ALGO3D:
        return env
    s = str(_setting("mesh_algo3d") or "").lower()
    return s if s in ALGO3D else DEFAULT_ALGO3D


def via_k_eff(drill, plating, k_cu, k_fill=0.0):
    """Conductivity of a solid drill-sized cylinder that carries the same
    axial heat as the plated barrel (and the fill, if any)."""
    r = drill / 2
    if r <= 0:
        return k_cu
    t = min(plating, r)
    a_barrel = r * r - (r - t) ** 2
    a_core = (r - t) ** 2
    return (k_cu * a_barrel + k_fill * a_core) / (r * r)


def _convex_hull(pts):
    """Convex hull (monotone chain), counter-clockwise, no repeated point."""
    p = sorted(set((round(x, 6), round(y, 6)) for x, y in pts))
    if len(p) <= 2:
        return p

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo, hi = [], []
    for q in p:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], q) <= 0:
            lo.pop()
        lo.append(q)
    for q in reversed(p):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], q) <= 0:
            hi.pop()
        hi.append(q)
    return lo[:-1] + hi[:-1]


def _via_blocks(holes, min_count=4, link=1.5):
    """Dense via arrays for via_mode "blocks": holes (x, y, drill, la, lb) of
    the same drill and span, linked when closer than `link` x that group's
    median nearest-neighbour spacing. -> {(drill, la, lb, pitch, i): [holes]}
    for clusters of at least `min_count` holes."""
    import numpy as np
    out = {}
    by = {}
    for h in holes:
        by.setdefault((round(h[2], 4), h[3], h[4]), []).append(h)
    for key, hs in by.items():
        if len(hs) < min_count:
            continue
        xy = np.array([(h[0], h[1]) for h in hs])
        dist = np.sqrt(((xy[:, None, :] - xy[None, :, :]) ** 2).sum(-1))
        np.fill_diagonal(dist, np.inf)
        nn = dist.min(axis=1)
        pitch = float(np.median(nn))
        par = list(range(len(hs)))

        def find(i):
            while par[i] != i:
                par[i] = par[par[i]]
                i = par[i]
            return i
        for i, j in zip(*np.nonzero(dist < link * pitch)):
            par[find(i)] = find(j)
        cl = {}
        for i in range(len(hs)):
            cl.setdefault(find(i), []).append(hs[i])
        for n, members in enumerate(m for m in cl.values() if len(m) >= min_count):
            out[key + (pitch, n)] = members
    return out


def via_block_k(drill, plating, k_cu, k_d, phi, k_fill=0.0, k_via=None, kz=None):
    """(k_xy, k_xy, k_z) of a block standing for a via array (via_mode "blocks").
    k_z: parallel (Voigt) mix of the via's k (k_via, default the area formula)
    and the resin, or `kz` given (e.g. calibrated on a 2D via cell). k_xy: the
    barrel ring around its core as a coated-cylinder inclusion (exact in 2D),
    mixed into the resin with the 2D Maxwell-Garnett formula."""
    kv = via_k_eff(drill, plating, k_cu, k_fill) if k_via is None else k_via
    z = kz if kz is not None else phi * kv + (1 - phi) * k_d
    r = drill / 2
    lam = (max(r - plating, 0.0) / r) ** 2 if r > 0 else 0.0
    kc = k_fill if k_fill > 0 else 0.026
    k_inc = k_cu * ((kc + k_cu) + (kc - k_cu) * lam) / ((kc + k_cu) - (kc - k_cu) * lam)
    xy = k_d * ((k_inc + k_d) + phi * (k_inc - k_d)) / ((k_inc + k_d) - phi * (k_inc - k_d))
    return xy, xy, z


# Bump when the geometry code changes, so existing meshes are rebuilt.
MODEL_VERSION = 20          # 12: box-source attach reaches the laminate where no copper lies under it; 13: finer mesh along pad edges; 14: box attach on pads merged in 2D (_pad_attach); 15: region edges moved off copper that would leave a sliver (_clear_region_edges); 16: hole loops of merged pad outlines snapped onto the copper; 17: KiCad copper faces rebuilt without booleans (_kicad_copper); 18: no copper or solder on non-plated holes, KiCad's bottom copper read on its laminate side (plated holes joined to it); 19: isolated via lands kept on the outer layers; 20: components' plated holes in their own groups (via_pth_*, solder fill), solder fillets on the far side of through-hole STEP parts, near-side solder 50 um inside through-hole pads


def geometry_hash(proj: dict, board_file: Path) -> str:
    """Fingerprint of everything the mesh depends on (mesh sizes included)."""
    return _fingerprint(proj, board_file, with_mesh=True)


def geometry_key(proj: dict, board_file: Path) -> str:
    """Fingerprint of the merged geometry only (no mesh sizes): a build whose
    key matches the cached geometry.brep re-meshes it without rebuilding and
    re-merging the board."""
    return _fingerprint(proj, board_file, with_mesh=False)


def _fingerprint(proj: dict, board_file: Path, with_mesh: bool) -> str:
    keys = {k: proj.get(k) for k in ("materials", "geometry", "sources", "mesh")}
    # powers and conductivities do not change the mesh
    keys = json.loads(json.dumps(keys))
    geo_ = keys.get("geometry") or {}
    if (geo_.get("nets") or {}).get("mode", "all") == "all":
        geo_.pop("nets", None)            # "all nets" = no setting: older meshes stay valid
    elif geo_["nets"].get("mode") != "custom":
        geo_["nets"].pop("list", None)    # sources / power follow the heat sources (hashed already)
    if not geo_.get("layer_thickness"):
        geo_.pop("layer_thickness", None)  # no overrides (the Board step writes {}): older meshes stay valid
    geo_.pop("solder_mask", None)          # applied per case on the finished mesh (mask.split_case_mesh)
    geo_.pop("orientation", None)          # only natural-convection h (boundaries)
    for s in keys.get("sources") or []:
        if not with_mesh:
            s.pop("mesh_size", None)
        s.pop("power", None)
        s["body"].pop("k", None)
        s["attach"].pop("k", None)
        s.pop("preset", None)
        bm = s.pop("body_model", None)
        if bm and bm.get("enabled", True) and bm.get("solids"):
            # only what changes the geometry: the file, the split, which
            # solids are left out and the mesh size (not powers, k, materials)
            s["body_model"] = dict(file=bm.get("file") or "", key=bm.get("key") or "", split=bm.get("split") or {},
                                   fill_gap=bm.get("fill_gap", 0.2) if bm.get("fill_gap") is not None else 0.2,
                                   heal=bm.get("heal") or 0, mesh_size=bm.get("mesh_size") or 0,
                                   fillet=fillet_height(bm),
                                   kept=sorted(r["id"] for r in bm["solids"] if r.get("role") in ("source", "conductor")))
            if not with_mesh:
                # a floating solid is kept only if it makes heat (_drop_floating)
                s["body_model"].pop("mesh_size")
                s["body_model"]["powered"] = sorted(r["id"] for r in bm["solids"]
                                                    if r.get("role") == "source" and float(r.get("power") or 0) > 0)
            s.pop("body", None)
    keys.pop("materials", None)
    if not with_mesh:
        keys.pop("mesh", None)
        keys["_geometry_cache"] = 1
    else:
        # surface groups are classified after the cached geometry is loaded:
        # 2 = top split into top_cu / top_bare (meshes rebuild, geometry caches stay)
        keys["_surface_groups"] = 3          # 3: part tops by face direction (_faces_away)

    def norm(v):              # 1 and 1.0 must hash the same (the browser writes 1)
        if isinstance(v, bool) or v is None or isinstance(v, str):
            return v
        if isinstance(v, (int, float)):
            return round(float(v), 9)
        if isinstance(v, dict):
            return {k: norm(x) for k, x in v.items()}
        return [norm(x) for x in v]
    keys["_model_version"] = MODEL_VERSION
    if (proj.get("geometry") or {}).get("copper_source", "kicad") == "kicad":
        # the copper comes from kicad-cli when it is there (else the built-in reader)
        from . import kicad_step
        keys["_kicad_cli"] = kicad_step.version_key()
    keys["_via_sides"] = os.environ.get("KT_VIA_SIDES", "8")
    data = board_file.read_bytes()
    # custom pads are read from their outlines (when on): only boards that have
    # them get a new fingerprint, so other meshes stay valid
    n_custom = len(re.findall(rb'\(pad\s+"[^"]*"\s+\w+\s+custom', data))
    if n_custom and (proj.get("geometry") or {}).get("custom_pads", True):
        keys["_custom_pads"] = n_custom
    h = hashlib.sha1(json.dumps(norm(keys), sort_keys=True).encode())
    h.update(data)
    return h.hexdigest()[:16]


def stack_levels(board: kicad.Board):
    """List of layers bottom -> top with z0, z1 (mm from the board bottom)."""
    lz = board.layer_z()
    out = []
    for l in reversed(board.stackup):
        z0, z1 = lz[l.name]
        out.append(dict(name=l.name, type=l.type, z0=z0, z1=z1, material=l.material))
    return out


def _bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _overlap(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _covered(pts, zones):
    """True if the polygon lies inside one zone's outline and clear of all its holes."""
    bb = _bbox(pts)
    for outer, holes, obb, hbbs in zones:
        if not (obb[0] <= bb[0] and obb[1] <= bb[1] and obb[2] >= bb[2] and obb[3] >= bb[3]):
            continue
        if any(_overlap(bb, h) for h in hbbs):
            continue
        if all(kicad.point_in_poly(p, outer) for p in pts):
            return True
    return False


FUSE_TOL = 1e-5     # mm: tolerance of the 2D fuse of touching KiCad copper faces (10 nm; KiCad's vertices sit ~1 nm off)
REGION_EDGE_TOL = 5e-3     # mm: a region edge this close to a copper vertex ...
REGION_EDGE_SHIFT = 1e-2   # mm: ... is moved outward by this much (_clear_region_edges)


def _copper_polygons(board):
    """(points, what) for every copper outline of the board, in KiCad mm:
    zone fills, copper graphics, tracks, pads and via lands."""
    for z in board.zones:
        yield z.pts, f"{z.layer} zone"
    for g in board.graphics:
        if g.layer.endswith(".Cu"):
            yield g.pts, f"{g.layer} graphic"
    for t in board.tracks:
        yield kicad.track_polygon(*t[2:7]), f"{t[0]} track"
    for fp in board.footprints:
        for p in fp.pads:
            if not kicad.pad_has_copper(p):
                continue
            for poly in kicad.pad_polygons(p):
                yield poly, f"{fp.ref} pad {p.number}"
    for v in board.vias:          # (16 points: the four extremes are exact)
        yield kicad.circle_points(v.x, v.y, v.size / 2, 16), "via"


def _sliver_hit(polys, axis: int, val: float, lo: float, hi: float, tol: float):
    """The copper outline that would leave a sliver against the line
    (axis = 0: x = val, 1: y = val) between lo and hi on the other axis:
    an outline edge lying along the line (both ends within tol, and running
    along it rather than across: flattened arcs have um-short edges), or an
    outline whose outermost point on the axis is within tol of it (copper
    touching the line from one side: a via land, a round pad's tip). Copper
    crossing the line, flattened arcs included, leaves no sliver and does
    not count. -> (distance, what) of the nearest, or None."""
    o = 1 - axis
    best = None
    for pts, what in polys:
        if not pts:
            continue
        cs = [p[axis] for p in pts]
        if min(cs) > val + tol or max(cs) < val - tol:
            continue
        ds = [abs(c - val) for c in cs]
        for k in range(len(pts)):
            j = k - 1
            if (ds[k] < tol and ds[j] < tol and abs(cs[k] - cs[j]) <= 0.2 * abs(pts[k][o] - pts[j][o])
                    and max(pts[k][o], pts[j][o]) >= lo and min(pts[k][o], pts[j][o]) <= hi):
                d = max(ds[k], ds[j])
            elif ds[k] < tol and lo <= pts[k][o] <= hi and (cs[k] == min(cs) or cs[k] == max(cs)):
                d = ds[k]
            else:
                continue
            if best is None or d < best[0]:
                best = (d, what)
    return best


def _clear_region_edges(board, region, log=print, tol: float = REGION_EDGE_TOL,
                        shift: float = REGION_EDGE_SHIFT) -> list:
    """The region to model: `region` ([x0, y0, x1, y1], KiCad mm) with each
    edge that copper runs along or touches (within `tol`, `_sliver_hit`)
    moved outward by `shift` (again, at most 5 times, if the moved edge
    lands on more copper).

    KiCad's STEP export puts copper vertices 1 nm to 1 um off the board grid,
    and `_kicad_copper` places them unsnapped (only the built-in reader goes
    through `local()`'s 2 um snap). A region edge on such a copper edge then
    leaves a face under 1 um wide between the crop face and the copper wall,
    and the volume mesh fails with "Invalid boundary mesh (overlapping
    facets)" (LibreSolar BMS C1, region x1 = 142, copper at 141.9994).
    Edges at or beyond the board's own edge crop nothing and are left alone."""
    r = [float(v) for v in region]
    bb = board.bbox
    polys = list(_copper_polygons(board))
    m = 0.5                                 # copper this far past the edge's ends still counts
    for i, (name, axis, sgn) in enumerate((("x0", 0, -1), ("y0", 1, -1), ("x1", 0, 1), ("y1", 1, 1))):
        for _ in range(5):
            val = r[i]
            if (val - bb[i]) * sgn > -tol:      # at or beyond the board's edge: nothing is cropped there
                break
            lo, hi = (r[1], r[3]) if axis == 0 else (r[0], r[2])
            hit = _sliver_hit(polys, axis, val, lo - m, hi + m, tol)
            if hit is None:
                break
            r[i] = round(val + sgn * shift, 6)
            log(f"region {name} {val:g} -> {r[i]:g} mm: a copper edge ({hit[1]}) {1000 * hit[0]:.1f} um from it "
                f"would leave a sliver face, so the edge is moved {1000 * shift:g} um outward")
    return r


def _kicad_copper(gmsh, step: Path, z_of: dict, copper_names: list, cx: float, cy: float, board,
                  extrude, log) -> dict:
    """Copper from KiCad's fused STEP export (kicad_step.export).

    For each copper layer, the faces lying in its bottom plane are its copper,
    already merged by KiCad. Each is rebuilt here as its outer outline minus
    its real holes (antipads, clearances), moved into the model frame and
    extruded; no 3D booleans (splitting the fused solids per layer took over
    10 min). KiCad drills the copper at every via and plated hole: those holes
    are left out, so the copper is solid there and the model's own via prisms
    overlap it as with the built-in reader (cylinders fitted into the holes
    failed to mesh on thin boards). Faces no larger than a via pad on a via
    are isolated lands and are left out on the inner layers.

    Two scratch Gmsh models do the work, as an OCC boolean (and each
    remove) costs in proportion to the entities bound in the model, not just
    to its arguments: one reads the import into plain loops of lines and
    arcs, the other rebuilds the faces from them, with no boolean (see
    `_kicad_copper_faces`), and merges overlapping ones. The faces come back
    into this model through a BREP file. -> {layer: [(3, tag), ...]}"""
    import tempfile
    occ = gmsh.model.occ
    cur = gmsh.model.getCurrent()
    gmsh.model.add("_kt_copper_read")
    try:
        planes_of, plan, counts = _kicad_copper_read(gmsh, step, z_of, copper_names, board, log)
    finally:
        gmsh.model.remove()
        gmsh.model.setCurrent(cur)
    tmp = Path(tempfile.mkdtemp(prefix="kt_cu_"))
    brep = tmp / "copper.brep"
    gmsh.model.add("_kt_copper")
    try:
        faces_of = _kicad_copper_faces(gmsh, planes_of, plan, log)
        occ.synchronize()
        # write only the copper faces (not failed attempts, or leftover curves)
        gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
        gmsh.model.setVisibility([e for fs in faces_of.values() for e in fs], 1, recursive=True)
        vis0 = gmsh.option.getNumber("Geometry.OCCExportOnlyVisible")
        gmsh.option.setNumber("Geometry.OCCExportOnlyVisible", 1)
        try:
            gmsh.write(str(brep))
        finally:
            gmsh.option.setNumber("Geometry.OCCExportOnlyVisible", vis0)
    finally:
        gmsh.model.remove()
        gmsh.model.setCurrent(cur)
    try:
        faces = [e for e in occ.importShapes(str(brep), highestDimOnly=True) if e[0] == 2]
    finally:
        brep.unlink(missing_ok=True)
        tmp.rmdir()
    by_layer: dict = {c: [] for c in planes_of}
    for e in faces:
        z = occ.getBoundingBox(*e)[2]
        by_layer[min(planes_of, key=lambda k: abs(planes_of[k] - z))].append(e)
    vols = {}
    for c, zb in planes_of.items():
        fs = by_layer[c]
        n_iso, n_fill = counts[c]
        if len(fs) != len(faces_of[c]):
            log(f"note: {c}: {len(fs)} KiCad copper face(s) read back, {len(faces_of[c])} written")
        z0, z1 = z_of[c]
        if fs:
            occ.translate(fs, -cx, cy, z0 - zb)
        vols[c] = [e for _, f in fs for e in extrude(f, z1 - z0)]
        log(f"copper {c}: {len(faces_of[c])} shape(s) from KiCad, {n_fill} drill holes filled"
            + (f", {n_iso} isolated via lands left out" if n_iso else ""))
    return vols


def _loop_chain(gmsh, curves):
    """A curve loop of an imported OCC face as a head-to-tail chain of
    segments, for rebuilding it with a known winding (OCC's addCurveLoop
    orients a wire by its first curve, and getCurveLoops gives no signs).
    Only lines and circle arcs (all KiCad's STEP export holds); a full circle
    becomes two arcs. -> ([(x, y), ...] junctions, [None | (x, y) arc middle per
    segment], exact signed area), or None for another curve type."""
    segs = []
    for c in curves:
        kind = gmsh.model.getType(1, c)
        lo, hi = gmsh.model.getParametrizationBounds(1, c)
        u0, u1 = float(lo[0]), float(hi[0])
        if kind == "Line":
            v = gmsh.model.getValue(1, c, [u0, u1])
            segs.append([(v[0], v[1]), (v[3], v[4])])
        elif kind == "Circle":
            v = gmsh.model.getValue(1, c, [u0 + (u1 - u0) * k / 4 for k in range(5)])
            p = [(v[3 * k], v[3 * k + 1]) for k in range(5)]
            if math.dist(p[0], p[4]) < 1e-9:          # a full circle: two half arcs
                segs.append([p[0], p[1], p[2]])
                segs.append([p[2], p[3], p[0]])
            else:
                segs.append([p[0], p[2], p[4]])
        else:
            return None
    # chain them head to tail; getCurveLoops lists a loop's curves in order
    # (either way round), each running either way
    chain = [segs[0]]
    fwd = len(segs) < 2 or min(math.dist(segs[0][-1], q) for q in (segs[1][0], segs[1][-1])) < 1e-7
    rest = segs[:0:-1] if fwd else segs[1:]      # the next curve is popped from the end
    while rest:
        end = chain[-1][-1]
        if math.dist(end, rest[-1][0]) < 1e-7:
            k, flip = len(rest) - 1, False
        elif math.dist(end, rest[-1][-1]) < 1e-7:
            k, flip = len(rest) - 1, True
        else:
            k, flip = min(((i, f) for i in range(len(rest)) for f in (False, True)),
                          key=lambda t: math.dist(end, rest[t[0]][-1] if t[1] else rest[t[0]][0]))
        s = rest.pop(k)
        chain.append(s[::-1] if flip else s)
    if max(math.dist(chain[i][-1], chain[(i + 1) % len(chain)][0]) for i in range(len(chain))) > 1e-6:
        return None
    pts = [s[0] for s in chain]
    mids = [s[1] if len(s) == 3 else None for s in chain]
    return pts, mids, _chain_area(pts, mids)


def _arc_geom(p0, m, p1):
    """Circle arc from p0 through m to p1 -> (cx, cy, r, start angle, signed
    sweep, counter-clockwise > 0), or None for three collinear points."""
    (x0, y0), (xm, ym), (x1, y1) = p0, m, p1
    d = 2 * (x0 * (ym - y1) + xm * (y1 - y0) + x1 * (y0 - ym))
    if abs(d) < 1e-18:
        return None
    s0, sm, s1 = x0 * x0 + y0 * y0, xm * xm + ym * ym, x1 * x1 + y1 * y1
    ux = (s0 * (ym - y1) + sm * (y1 - y0) + s1 * (y0 - ym)) / d
    uy = (s0 * (x1 - xm) + sm * (x0 - x1) + s1 * (xm - x0)) / d
    tau = 2 * math.pi
    a0, am, a1 = (math.atan2(y - uy, x - ux) for x, y in (p0, m, p1))
    d01, d0m = (a1 - a0) % tau, (am - a0) % tau
    return ux, uy, math.hypot(x0 - ux, y0 - uy), a0, (d01 if d0m < d01 else d01 - tau)


def _chain_area(pts, mids):
    """Exact signed area (counter-clockwise > 0) of a loop of lines and circle
    arcs: the chord polygon plus each arc's circular segment."""
    n = len(pts)
    a = 0.0
    for i in range(n):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
        a += 0.5 * (x0 * y1 - x1 * y0)
        g = _arc_geom(pts[i], mids[i], pts[(i + 1) % n]) if mids[i] is not None else None
        if g is not None:
            r, th = g[2], g[4]
            # a counter-clockwise arc bulges to the right of its chord, adding area
            a += math.copysign(0.5 * r * r * (abs(th) - math.sin(abs(th))), th)
    return a


def _chain_ring(pts, mids, sag=0.02):
    """A chain as a closed polyline, arcs split so that no chord strays more
    than `sag` from its arc. -> ([(x, y), ...], [how far each chord may stray])"""
    out, slack = [], []
    n = len(pts)
    for i in range(n):
        out.append(pts[i])
        g = _arc_geom(pts[i], mids[i], pts[(i + 1) % n]) if mids[i] is not None else None
        if g is None:
            slack.append(0.0)
            continue
        ux, uy, r, a0, th = g
        step = 2 * math.acos(max(-1.0, 1 - sag / r)) if r > sag else math.pi
        k = max(1, math.ceil(abs(th) / step))
        out += [(ux + r * math.cos(a0 + th * j / k), uy + r * math.sin(a0 + th * j / k)) for j in range(1, k)]
        slack += [r * (1 - math.cos(abs(th) / (2 * k)))] * k
    return out, slack


def _touch_groups(rings_of: list, tol: float) -> list:
    """Group the faces that touch or overlap: their outlines come within tol
    (plus how far the chords may stray from the arcs), or one holds a point of
    the other. rings_of[i] = [outer ring, hole rings...] from `_chain_ring`.
    Errs on the side of grouping. -> a group index per face"""
    n = len(rings_of)
    parent = list(range(n))

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    bb = [_bbox(r[0][0]) for r in rings_of]
    h = 0.5                                   # mm: spatial hash cell
    cells: dict = {}
    for i, rings in enumerate(rings_of):
        for pts, slack in rings:
            m = len(pts)
            for k in range(m):
                a, b = pts[k], pts[(k + 1) % m]
                e = slack[k] + tol
                for cx_ in range(math.floor((min(a[0], b[0]) - e) / h), math.floor((max(a[0], b[0]) + e) / h) + 1):
                    for cy_ in range(math.floor((min(a[1], b[1]) - e) / h), math.floor((max(a[1], b[1]) + e) / h) + 1):
                        cells.setdefault((cx_, cy_), []).append((i, a, b, slack[k]))
    for items in cells.values():
        if len({it[0] for it in items}) < 2:
            continue
        for x in range(len(items)):
            i, a, b, sa = items[x]
            for y in range(x + 1, len(items)):
                j, c, d, sb = items[y]
                if i == j or root(i) == root(j):
                    continue
                if _segs_dist(a, b, c, d) <= tol + sa + sb:
                    parent[root(i)] = root(j)

    def inside(p, rings):
        return kicad.point_in_poly(p, rings[0][0]) and not any(
            kicad.point_in_poly(p, hp) for hp, _ in rings[1:])
    for i in range(n):
        for j in range(i + 1, n):
            if root(i) != root(j) and _overlap(bb[i], bb[j]) and (
                    inside(rings_of[i][0][0][0], rings_of[j]) or inside(rings_of[j][0][0][0], rings_of[i])):
                parent[root(i)] = root(j)
    return [root(i) for i in range(n)]


def _segs_dist(a, b, c, d) -> float:
    """Distance between the 2D segments ab and cd."""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0) and o1 and o2 and o3 and o4:
        return 0.0
    return min(_seg_dist(c, a, b), _seg_dist(d, a, b), _seg_dist(a, c, d), _seg_dist(b, c, d))


def _chain_loop(occ, pts, mids, z, reverse=False):
    """A curve loop of new lines / arcs along the chain (reversed if asked)."""
    n = len(pts)
    if reverse:
        pts = [pts[0]] + pts[:0:-1]
        mids = mids[::-1]
    p = [occ.addPoint(x, y, z) for x, y in pts]
    cs = []
    for i in range(n):
        m = mids[i]
        if m is None:
            cs.append(occ.addLine(p[i], p[(i + 1) % n]))
        else:
            cs.append(occ.addCircleArc(p[i], occ.addPoint(m[0], m[1], z), p[(i + 1) % n], center=False))
    return occ.addCurveLoop(cs)


def _kicad_copper_read(gmsh, step: Path, z_of: dict, copper_names: list, board, log):
    """Read KiCad's copper STEP export (into the current, scratch model) as
    plain data: per layer, the z of its bottom plane and, for each face there,
    its outer loop and real holes as `_loop_chain`s and the area it must have
    once its drill holes are filled.
    -> ({layer: z}, {layer: [(outer, [holes], area)]}, {layer: (isolated lands, drill holes filled)})"""
    occ = gmsh.model.occ
    occ.importShapes(str(step))
    occ.synchronize()
    fb = {f: gmsh.model.getBoundingBox(2, f) for _, f in gmsh.model.getEntities(2)}
    planes = sorted({round(q[2], 6) for q in fb.values() if abs(q[5] - q[2]) < 1e-6})
    layers = sorted(copper_names, key=lambda c: z_of[c][0])
    if len(planes) != 2 * len(layers):
        raise RuntimeError(f"the KiCad export has {len(planes)} copper planes, {2 * len(layers)} expected")
    # KiCad's STEP frame: x as on the board, y up
    vias = [(v.x, -v.y, v.size / 2) for v in board.vias]
    drills = [(v.x, -v.y, v.drill / 2) for v in board.vias] + \
             [(p.x, -p.y, p.drill / 2) for fp in board.footprints for p in fp.pads if p.type == "thru_hole" and p.drill > 0]
    keep_lands = bool(os.environ.get("KT_KEEP_ISOLATED_LANDS"))
    plan, planes_of, counts = {}, {}, {}
    for i, c in enumerate(layers):
        zlo, zhi = planes[2 * i], planes[2 * i + 1]
        # each layer is read in the plane that faces the laminate: there KiCad's
        # copper has a hole of the drill's radius at every via and plated hole
        # (where the barrel joins it), which is filled below. On the bottom
        # layer's outer face a plated hole shows only its bore (the drill less
        # the plating, 0.775 mm for a 0.8 mm hole) and no via at all, so read
        # there (as it was), no hole was filled and every plated through-hole
        # was cut off from the bottom copper.
        zb = zhi if i == 0 and len(layers) > 1 else zlo
        z0, z1 = z_of[c]
        if abs((zhi - zlo) - (z1 - z0)) > 2e-4:
            log(f"note: {c} is {1000 * (zhi - zlo):.1f} um thick in the KiCad export and {1000 * (z1 - z0):.1f} um in the "
                "model's stack-up (a thickness override, or a differently read stack-up); using the model's")
        todo, n_iso, n_fill = [], 0, 0
        for f, q in fb.items():
            if abs(q[2] - zb) > 1e-6 or abs(q[5] - zb) > 1e-6:
                continue
            w, h, mx, my = q[3] - q[0], q[4] - q[1], (q[0] + q[3]) / 2, (q[1] + q[4]) / 2
            # isolated lands are dropped on inner layers only: on an outer layer a
            # land is the via's face to a cold plate, a heatsink or the air
            if not keep_lands and 0 < i < len(layers) - 1 and any(w <= 2 * r + 2e-3 and h <= 2 * r + 2e-3 and abs(mx - x) < 2e-3
                                      and abs(my - y) < 2e-3 for x, y, r in vias):
                n_iso += 1
                continue
            _, curves = occ.getCurveLoops(f)
            curves = [[abs(int(cc)) for cc in cs] for cs in curves]
            boxes = []
            for cs in curves:
                qq = [gmsh.model.getBoundingBox(1, cc) for cc in cs]
                boxes.append((min(a[0] for a in qq), min(a[1] for a in qq), max(a[3] for a in qq), max(a[4] for a in qq)))
            k_out = max(range(len(boxes)), key=lambda k: (boxes[k][2] - boxes[k][0]) * (boxes[k][3] - boxes[k][1]))
            holes, area = [], occ.getMass(2, f)
            for k, bb in enumerate(boxes):
                if k == k_out:
                    continue
                hx, hy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
                hr = max(bb[2] - bb[0], bb[3] - bb[1]) / 2
                ch = _loop_chain(gmsh, curves[k])
                if ch is None:
                    raise RuntimeError(f"a copper outline on {c} has a curve other than lines and arcs")
                if any(abs(hx - x) < 2e-3 and abs(hy - y) < 2e-3 and abs(hr - d) < 2e-3 for x, y, d in drills):
                    n_fill += 1          # a drill hole: left solid (the via prism goes here)
                    area += abs(ch[2])
                else:
                    holes.append(ch)
            outer = _loop_chain(gmsh, curves[k_out])
            if outer is None:
                raise RuntimeError(f"a copper outline on {c} has a curve other than lines and arcs")
            todo.append((outer, holes, area))
        plan[c] = todo
        planes_of[c] = zb
        counts[c] = (n_iso, n_fill)
    return planes_of, plan, counts


def _kicad_copper_faces(gmsh, planes_of: dict, plan: dict, log) -> dict:
    """The copper faces of `_kicad_copper_read`'s data, built in the current
    (scratch) model at KiCad's coordinates. -> {layer: [(2, tag), ...]}

    Each face is its outer loop and its real holes, all made of new lines and
    arcs and wound counter-clockwise: Gmsh wants hole loops wound the same way
    as the outer loop (it reverses them itself). Loops read back from an OCC
    face cannot be reused for this: OCC orients a loop of existing curves by
    its first curve, and getCurveLoops gives no signs, so about one hole in
    three came out added rather than cut. The face must come out with the
    imported face's area plus its filled drill holes; otherwise it is made by
    a 2D cut of the outline by the holes, as before (no face needed it on the
    boards tried)."""
    occ = gmsh.model.occ
    faces_of, redo = {}, 0
    for c, todo in plan.items():
        zb = planes_of[c]
        built = []
        for outer, holes, want in todo:
            loops = [_chain_loop(occ, q[0], q[1], zb, reverse=q[2] < 0) for q in [outer, *holes]]
            face = occ.addPlaneSurface(loops)
            if abs(abs(occ.getMass(2, face)) - want) <= 1e-7 * want + 1e-9:
                built.append([(2, face)])
                continue
            redo += 1
            occ.remove([(2, face)])
            face = occ.addPlaneSurface(loops[:1])
            tools = [(2, occ.addPlaneSurface([lo])) for lo in loops[1:]]
            res, _ = occ.cut([(2, face)], tools)
            built.append([e for e in res if e[0] == 2])
        # KiCad's fusing can leave overlapping solids (its log then shows
        # BOPAlgo_AlertFaceBuilderUnusedEdges; a part's exposed pad and a
        # track): merge the faces that touch or overlap, one 2D fuse per
        # group. The fuse is fuzzy (FUSE_TOL): two fills of one net that touch
        # along an edge KiCad left about 1 nm off (MHz inverter: a GND island
        # against a GND pour) stay apart in an exact fuse, and their extruded
        # walls then meet as near-coincident faces the volume mesher rejects
        # ("Invalid boundary mesh (overlapping facets)"). Groups were once all
        # faces whose boxes overlap: on a board with pours that is the whole
        # layer, 4-7 s a fuse with nothing to merge (BMS C1); faces that do not
        # touch come out of a fuse unchanged.
        rings = [[_chain_ring(q[0], q[1]) for q in [outer, *holes]] for outer, holes, _ in todo]
        grp: dict = {}
        for k, g_ in enumerate(_touch_groups(rings, FUSE_TOL)):
            grp.setdefault(g_, []).extend(built[k])
        out = []
        for g in grp.values():
            if len(g) > 1:
                tol0 = gmsh.option.getNumber("Geometry.ToleranceBoolean")
                gmsh.option.setNumber("Geometry.ToleranceBoolean", FUSE_TOL)
                try:
                    res, _ = occ.fuse(g[:1], g[1:])
                    g = [e for e in res if e[0] == 2]
                except Exception as e:     # noqa: BLE001
                    log(f"note: {c}: could not merge overlapping KiCad copper ({e})")
                finally:
                    gmsh.option.setNumber("Geometry.ToleranceBoolean", tol0)
            out += g
        faces_of[c] = out
    if redo:
        log(f"note: {redo} KiCad copper face(s) made by a 2D cut (the direct rebuild missed the area)")
    return faces_of


def _near(vals: list, v: float, tol: float = 2e-3) -> float:
    """The value in the sorted list vals nearest to v, if within tol, else v."""
    import bisect
    k = bisect.bisect_left(vals, v)
    best = min((vals[j] for j in (k - 1, k) if 0 <= j < len(vals)), key=lambda w: abs(w - v), default=None)
    return best if best is not None and abs(best - v) <= tol else v


def _plane_vertices(gmsh, dts, z: float):
    """Sorted x and y values of the vertices of solids dts lying in plane z."""
    xs, ys = set(), set()
    for _, t in gmsh.model.getBoundary(dts, combined=False, oriented=False, recursive=True):
        x, y, zz = gmsh.model.getValue(0, t, [])
        if abs(zz - z) <= 1e-6:
            xs.add(round(x, 9))
            ys.add(round(y, 9))
    return sorted(xs), sorted(ys)


def _land_touches(c, r, zones, others) -> bool:
    """Does a via land (centre c, radius r) touch other copper on its layer?
    zones: [(outer, holes)] fill polygons; others: pad / track polygons."""
    x, y = c

    def near(poly):
        return min(_seg_dist(c, poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))) < r

    def boxed(poly):
        bb = _bbox(poly)
        return not (x + r < bb[0] or x - r > bb[2] or y + r < bb[1] or y - r > bb[3])
    for outer, holes in zones:
        if not boxed(outer):
            continue
        if near(outer):
            return True
        if kicad.point_in_poly(c, outer):
            hole = next((h for h in holes if boxed(h) and kicad.point_in_poly(c, h)), None)
            if hole is None or near(hole):
                return True
    return any(boxed(q) and (kicad.point_in_poly(c, q) or near(q)) for q in others)


def _seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _step_source(gmsh, board, board_file, fp, src, groups, kinds, part_size, poly_surface, extrude, local,
                 cx, cy, z_top, top_cu, bot_cu, mesh, log, custom=True):
    """Add a heat source built from its STEP model: solder under the pads,
    then each kept solid as its own group src_<REF>_<solid id>."""
    from . import parts3d
    occ = gmsh.model.occ
    bm = src["body_model"]
    ref = P.safe(src["ref"])
    side = fp.side
    sgn = 1 if side == "top" else -1
    z_base = z_top if side == "top" else 0.0
    ta = max(0.0, src["attach"].get("t", 0.0))
    m = parts3d.find_model(board, board_file.parent, fp, bm.get("file") or None)
    if m["file"] is None:
        raise ValueError(f"{src['ref']}: its 3D model cannot be read ({m['note']}). "
                         "Pick the STEP file in the Part models step, or switch the part back to a box.")
    rows = parts3d.load_shapes(gmsh, m["file"], bm.get("split") or {}, float(bm.get("heal") or 0), log)
    want = {r["id"]: r for r in bm["solids"]}
    keep, drop = [], []
    for r in rows:
        w = want.get(r["id"])
        if w is None:
            log(f"warning: {src['ref']}: solid '{r['name']}' ({r['id']}) is new in the STEP file and has no "
                "role yet; left out (review the part in the Part models step)")
        if w is None or w.get("role") not in ("source", "conductor"):
            drop += [(3, v) for v in r["vols"]]
        else:
            keep.append(r)
    missing = set(want) - {r["id"] for r in rows}
    if missing:
        log(f"warning: {src['ref']}: solids {', '.join(sorted(missing))} are no longer in the STEP file")
    if drop:
        occ.remove(drop, recursive=True)
    if not keep:
        raise ValueError(f"{src['ref']}: no solid of the 3D model is kept")
    T = parts3d.placement(fp, m["model"], cx, cy, z_top, ta)
    dts = [(3, v) for r in keep for v in r["vols"]]
    parts3d.transform(gmsh, dts, T, log)
    occ.synchronize()
    # Before merging with the board: how do the part's solids touch? Pairs the
    # booleans cannot merge (curved faces touching tangentially) lose their
    # heat-free member; solids with no face contact leading to the board are
    # left out now, so their line contacts do not cut the other solids' faces.
    # how the solids touch does not depend on where the part sits: use the
    # Part models analysis (cached per file + split; filled before the board
    # model was started), else work it out here (slow inside a big model)
    cached = parts3d.cached_inspect(m["key"], bm.get("split") or {}, float(bm.get("heal") or 0))
    if cached is not None and "areas" in cached:
        kept_ids = {r["id"] for r in keep}
        pairs = [p for p in cached.get("conflicts", []) if p[0] in kept_ids and p[1] in kept_ids]
        areas = {(x, y): (math.inf if ar < 0 else ar) for x, y, ar in cached["areas"]}
    else:
        pairs, areas = parts3d.contacts(gmsh, keep)
    names = {r["id"]: r["name"] for r in keep}
    roles = {r["id"]: want[r["id"]]["role"] for r in keep}
    drop2, bad = parts3d.resolve_conflicts(pairs, roles)
    if bad:
        raise ValueError(f"{src['ref']}: solids {', '.join(names[a] + ' / ' + names[b] for a, b in bad)} touch only "
                         "along curved faces and cannot be merged; set one of each pair to 'left out'")
    for k in drop2:
        log(f"warning: {src['ref']}: '{names[k]}' touches another solid only along curved faces, which cannot be "
            "merged (and carries no heat); left out")
    live = [r for r in keep if r["id"] not in drop2]
    z_reach = (z_top + 2 * ta + 0.02) if side == "top" else (-2 * ta - 0.02)
    grounded = set()
    for r in live:
        for v in r["vols"]:
            b = gmsh.model.getBoundingBox(3, v)
            if (b[2] <= z_reach) if side == "top" else (b[5] >= z_reach):
                grounded.add(r["id"])
    for k in parts3d.floating(live, areas, grounded):
        if roles[k] == "source":
            log(f"warning: {src['ref']}: '{names[k]}' makes heat but touches nothing that leads to the board; "
                "its heat can only leave through a convection boundary on that part's faces")
        else:
            drop2.add(k)
            log(f"note: {src['ref']}: '{names[k]}' touches nothing that leads to the board (air gaps or line "
                "contacts in the model); left out")
    if drop2:
        occ.remove([(3, v) for r in keep if r["id"] in drop2 for v in r["vols"]], recursive=True)
        occ.synchronize()
        keep = [r for r in keep if r["id"] not in drop2]
        dts = [(3, v) for r in keep for v in r["vols"]]
    if not keep:
        raise ValueError(f"{src['ref']}: no solid of the 3D model is left")
    if ta > 0:
        # the gap above each pad, from the cached tessellation (vertical rays,
        # no OCC): probing with OCC booleans inside the board model takes
        # minutes for a part with many pads and solids
        gaps = None
        if cached is not None and cached.get("rows"):
            fill = bm.get("fill_gap")
            fill = 0.2 if fill is None else float(fill)
            try:
                rows_k = [r for r in cached["rows"] if r["id"] in {k["id"] for k in keep}]
                B = parts3d.board_placement(fp, m["model"], ta)
                gaps = {d["i"]: d["gap_mm"] for d in parts3d.pad_contacts(fp, cached, B, side, rows_k, ta, fill, custom)}
            except Exception as e:     # noqa: BLE001
                log(f"note: {src['ref']}: pad gap check from the cached tessellation failed ({e}); probing with OCC")
                gaps = None
        _solder(gmsh, fp, src, ref, side, sgn, z_base, ta, keep, groups, kinds, poly_surface, extrude,
                top_cu, bot_cu, log, custom, gaps, local)
    _fillets(gmsh, fp, src, ref, side, z_top, groups, kinds, local, log)
    lo, hi = [1e9] * 3, [-1e9] * 3
    for d in dts:
        b = gmsh.model.getBoundingBox(*d)
        lo = [min(lo[k], b[k]) for k in range(3)]
        hi = [max(hi[k], b[k + 3]) for k in range(3)]
    diag = math.dist(lo, hi)
    user = float(bm.get("mesh_size") or 0)
    sizes = []
    for r in keep:
        name = f"src_{ref}_{r['id']}"
        groups[name] = [(3, v) for v in r["vols"]]
        kinds[name] = dict(kind="source", ref=src["ref"], solid=r["id"], solid_name=want[r["id"]].get("name") or r["name"],
                           role=want[r["id"]]["role"], pre_volume=sum(occ.getMass(3, v) for v in r["vols"]))
        # auto size: the part's size / 40, but no larger than the solid's
        # thickness (2 V / A: a plate's thickness, a wire's radius). Kept with
        # the geometry, so a cached geometry can be re-meshed at new sizes.
        vol = sum(occ.getMass(3, v) for v in r["vols"])
        area = sum(occ.getMass(2, f) for v in r["vols"]
                   for _, f in gmsh.model.getBoundary([(3, v)], oriented=False, combined=False))
        thick = 2 * vol / area if area > 0 else diag
        kinds[name]["auto_size"] = round(min(diag / 40, thick), 3)
        part_size[name] = _part_size(kinds[name], user, mesh)
        sizes.append(part_size[name])
    gap = (lo[2] - z_top) if side == "top" else (0.0 - hi[2])
    if gap > ta + 1e-3:
        log(f"note: {src['ref']}: the lowest point of its model is {gap - ta:.3f} mm above the solder; "
            "only solids touching the solder or the board conduct heat into it")
    log(f"{src['ref']}: 3D model {m['file'].name}: {len(keep)} solid group(s) kept, {len(rows) - len(keep)} left out, "
        f"element size {min(sizes):.3g}" + (f"..{max(sizes):.3g}" if max(sizes) > min(sizes) else "") + " mm")
    z_far = hi[2] if side == "top" else lo[2]
    return dict(ref=src["ref"], group=None, groups=[f"src_{ref}_{r['id']}" for r in keep], side=side, z_far=z_far,
                outline=[(lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1])], step=True)


def _part_size(kind: dict, user: float, mesh: dict) -> float:
    """Element size inside a STEP solid: the part's own size if set, else
    its auto size, no finer than the 'in heat sources' size (or, per part,
    half that part's near size: mesh["_near"]), capped at max."""
    near = (mesh.get("_near") or {}).get(kind.get("ref"))
    floor = 0.5 * near if near else float(mesh.get("source") or mesh["fine"])
    size = user if user > 0 else max(floor, kind["auto_size"])
    return min(size, mesh["max"])


def _clusters(boxes):
    """Groups of indices whose 2D boxes (x0, y0, x1, y1) overlap, transitively."""
    n = len(boxes)
    parent = list(range(n))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    order = sorted(range(n), key=lambda i: boxes[i][0])
    active = []
    for i in order:
        b = boxes[i]
        active = [j for j in active if boxes[j][2] >= b[0] - 1e-9]
        for j in active:
            c = boxes[j]
            if c[1] <= b[3] + 1e-9 and b[1] <= c[3] + 1e-9:
                parent[root(i)] = root(j)
        active.append(i)
    out = {}
    for i in range(n):
        out.setdefault(root(i), []).append(i)
    return list(out.values())


def _merge_extrude(occ, faces, extrude):
    """Solder prisms from [(plane surface tag, dz)]: faces of the same height
    whose boxes overlap are fused in 2D first (an exposed pad drawn as one
    big square plus 12 paste squares inside it), then everything is extruded;
    only prisms of different heights that still overlap are fused in 3D.
    Fusing all 61 prisms of a QFN-48 in 3D took 14 s on a crop and about
    2 min inside the full board model, most of them not even touching."""
    def box2(tag):
        b = occ.getBoundingBox(2, tag)
        return (b[0], b[1], b[3], b[4])
    by_h = {}
    for s, dz in faces:
        by_h.setdefault(round(dz, 9), []).append(s)
    solids = []
    for dz, tags in by_h.items():
        for cl in _clusters([box2(t) for t in tags]):
            ft = [(2, tags[i]) for i in cl]
            if len(ft) > 1:
                try:
                    res, _ = occ.fuse(ft[:1], ft[1:])
                    ft = [e for e in res if e[0] == 2]
                except Exception:      # noqa: BLE001  (extrude them as they are; the 3D step fuses them)
                    pass
            for _, t in ft:
                solids += extrude(t, dz)
    if len(solids) < 2:
        return solids
    def box3(e):
        b = occ.getBoundingBox(*e)
        return (b[0], b[1], b[3], b[4])
    att = []
    for cl in _clusters([box3(e) for e in solids]):
        grp = [solids[i] for i in cl]
        if len(grp) > 1:
            grp, _ = occ.fuse(grp[:1], grp[1:])
            grp = [e for e in grp if e[0] == 3]
        att += grp
    return att


def _segs_cross(a, b, c, d) -> bool:
    """True if segments ab and cd cross at a point inside both (touching ends do not count)."""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2 = orient(c, d, a), orient(c, d, b)
    d3, d4 = orient(a, b, c), orient(a, b, d)
    return d1 * d2 < 0 and d3 * d4 < 0


def _inside_poly(inner, outer, ibb, obb, eps=1e-6) -> bool:
    """True if polygon inner lies inside polygon outer, clear of its edges by eps:
    every vertex inside and no edge crossing (outer may be concave)."""
    if not (obb[0] <= ibb[0] and obb[1] <= ibb[1] and obb[2] >= ibb[2] and obb[3] >= ibb[3]):
        return False
    m = len(outer)
    edges = [(outer[j], outer[(j + 1) % m]) for j in range(m)]
    for p in inner:
        if not kicad.point_in_poly(p, outer) or any(_seg_dist(p, a, b) <= eps for a, b in edges):
            return False
    n = len(inner)
    return not any(_segs_cross(inner[i], inner[(i + 1) % n], a, b) for i in range(n) for a, b in edges)


def _drop_contained(polys: list) -> list:
    """The polygons less those lying wholly inside a larger one. Their union is
    unchanged. A TOLL footprint (PG-HSOF-8-1 with thermal vias) has 42 plated-hole
    circles inside its tab: as separate attach prisms, one boolean each, they
    took minutes in a board model (see _pad_attach)."""
    order = sorted(range(len(polys)), key=lambda i: -abs(kicad.poly_area(polys[i])))
    kept = []                      # (index, bbox)
    for i in order:
        bb = _bbox(polys[i])
        if not any(_inside_poly(polys[i], polys[j], bb, jb) for j, jb in kept):
            kept.append((i, bb))
    return [polys[i] for i in sorted(i for i, _ in kept)]


def _union_polys(gmsh, polys: list) -> list:
    """2D union of polygons -> [(outer, [holes])], computed in a separate,
    empty Gmsh model: an OCC boolean costs in proportion to the model it runs
    in (19 polygons: 0.03 s alone, 6.7 s next to 58k entities)."""
    cur = gmsh.model.getCurrent()
    gmsh.model.add("_kt_union")
    try:
        occ = gmsh.model.occ

        def face(pts):
            pp = [occ.addPoint(x, y, 0) for x, y in pts]
            return occ.addPlaneSurface([occ.addCurveLoop([occ.addLine(pp[i], pp[(i + 1) % len(pp)])
                                                          for i in range(len(pp))])])
        faces = [(2, face(p)) for p in polys]
        res, _ = occ.fuse(faces[:1], faces[1:])
        occ.synchronize()
        out = []
        for d, f in res:
            if d != 2:
                continue
            loops = []
            for curves in occ.getCurveLoops(f)[1]:
                # chain the loop's straight edges by their shared end points
                ends = [tuple(gmsh.model.getAdjacencies(1, abs(int(c)))[1]) for c in curves]
                ring = list(ends[0])
                rest = ends[1:]
                while rest:
                    k = next(i for i, e in enumerate(rest) if ring[-1] in e)
                    a, b = rest.pop(k)
                    ring.append(b if a == ring[-1] else a)
                if ring[-1] == ring[0]:
                    ring.pop()
                loops.append([tuple(gmsh.model.getValue(0, p, [])[:2]) for p in ring])
            loops.sort(key=lambda l_: -abs(kicad.poly_area(l_)))
            out.append((loops[0], loops[1:]))
        return out
    finally:
        gmsh.model.remove()
        gmsh.model.setCurrent(cur)


def _pad_attach(gmsh, pads, z, dz, poly_surface, extrude, snap=None):
    """Prisms of height dz on the pad outlines at z, overlapping pads merged.
    -> (solids, number of pads kept).

    Pads inside a larger pad are dropped (_drop_contained), the rest are
    united in 2D in a scratch model (_union_polys), and each merged outline is
    built in the board model (snapped onto the copper's vertices like the pads)
    and extruded once: no boolean runs in the board model.

    The box attach used to extrude every pad and fuse all prisms in 3D: on the
    TOLL FETs of a 4-layer BMS board (tab of 3 polygons plus 42 plated holes)
    that one fuse ran for over 20 min. Fusing in 2D in the board model instead
    still took ~18 s per fuse with KiCad's copper loaded."""
    kept = _drop_contained(pads)
    merged = [(kept[0], [])] if len(kept) == 1 else None
    if merged is None:
        try:
            merged = _union_polys(gmsh, kept)
        except Exception:      # noqa: BLE001  (fall back to fusing in the board model)
            faces = [(s, dz) for s in (poly_surface(p, z, snap=snap) for p in kept) if s]
            return _merge_extrude(gmsh.model.occ, faces, extrude), len(kept)
    solids = []
    for outer, holes in merged:
        s = poly_surface(outer, z, holes, snap=snap)
        if s:
            solids += extrude(s, dz)
    return solids, len(kept)


def _solder(gmsh, fp, src, ref, side, sgn, z_base, ta, keep, groups, kinds, poly_surface, extrude,
            top_cu, bot_cu, log, custom=True, gaps=None, local=None):
    """Solder under the pads of a STEP-model part. The model sits on it
    (lifted by ta) and the solder rises ta higher, wetting the bottom of the
    leads like a fillet: a round wire or a curved lead only touches a flat
    pad along a line, which would conduct no heat. Where solder and model
    overlap the model wins (it comes later in the fragment).

    Faces with a pole (zero-length edges: spline caps, sphere-like corners)
    are kept clear of the solder: once cut, Gmsh cannot mesh them."""
    occ = gmsh.model.occ
    layer = top_cu if side == "top" else bot_cu
    # not on a non-plated hole (a TO-220's tab hole): no copper there to wet, so
    # the solder would float in the hole, touching nothing
    # a plated through-hole pad's solder stays FILLET_INSET inside the pad:
    # its outline here is a polygon, KiCad's copper has true arcs, and an
    # oval pad's chords touching the arc left crescents of bare copper with
    # zero-angle tips round the solder, which crashed Gmsh's surface mesher
    # (TO-247's oval pads, 4 threads)
    def outlines(p):
        if p.type == "thru_hole" and p.shape != "custom" and min(p.w, p.h) > 2 * FILLET_INSET + p.drill:
            return [kicad.pad_polygon(dataclasses.replace(p, w=p.w - 2 * FILLET_INSET, h=p.h - 2 * FILLET_INSET))]
        return kicad.pad_polygons(p, custom)
    pad_list = [(pts, p, i) for i, p in enumerate(fp.pads) if layer in p.layers and kicad.pad_solderable(p)
                for pts in outlines(p)]
    pads = [pts for pts, _, _ in pad_list]
    if not pads:
        log(f"warning: {src['ref']} has no pads on {layer}; its model sits on the board without solder")
        return
    z_hi = z_base + sgn * 2 * ta
    keepout = []
    for r in keep:
        for v in r["vols"]:
            for _, f in gmsh.model.getBoundary([(3, v)], oriented=False, combined=False):
                bb = gmsh.model.getBoundingBox(2, f)
                near = bb[2] <= z_hi + 1e-6 if side == "top" else bb[5] >= z_hi - 1e-6
                if not near:
                    continue
                curves = gmsh.model.getBoundary([(2, f)], oriented=False, combined=False)
                if any(occ.getMass(1, abs(c)) < 1e-9 for _, c in curves):
                    keepout.append(bb)
    # Pads the fillet does not reach (an exposed pad under a body that stands
    # off the board, or a model without one): the solder rises to meet the
    # lowest model surface above the pad, if it is within fill_gap more.
    fill = float(src["body_model"].get("fill_gap", 0.2) if src["body_model"].get("fill_gap") is not None else 0.2)
    kept_dts = [(3, v) for r in keep for v in r["vols"]]
    # STEP leads often end a fraction of a micron off the pad edge (a QFN pin
    # 0.1 um inside its pad): merged as they are, that leaves faces 0.1 um wide
    # whose triangles duplicate their neighbours' and the volume mesher fails
    # ("Found two overlapping facets"). Snap the solder outline's x and y to
    # the model's vertices within 2 um, so the walls coincide exactly.
    # ... and onto the copper under it first: KiCad's exported copper sits
    # about 1 nm off the coordinates read here (e.g. 1.849999 vs
    # 1.85), which left a zero-width sliver between solder and pad
    snap = None
    try:
        z_lo, z_hi2 = sorted((z_base, z_base + sgn * (2 * ta + fill + 0.05)))
        xs, ys = set(), set()
        for _, t in gmsh.model.getBoundary(kept_dts, combined=False, oriented=False, recursive=True):
            x, y, z = gmsh.model.getValue(0, t, [])
            if z_lo - 1e-6 <= z <= z_hi2 + 1e-6:
                xs.add(round(x, 9))
                ys.add(round(y, 9))
        xs, ys = sorted(xs), sorted(ys)
        cxs, cys = _plane_vertices(gmsh, groups.get("cu_" + P.safe(layer), []), z_base)

        def snap(p):
            x = _near(cxs, p[0])
            y = _near(cys, p[1])
            return (x if x != p[0] else _near(xs, p[0]), y if y != p[1] else _near(ys, p[1]))
    except Exception as e:     # noqa: BLE001
        log(f"note: {src['ref']}: could not line the solder up with the model ({e})")
    # Leads with a flat underside resting on the solder (QFN pins, exposed
    # pads, most gull-wing feet) already touch it over their whole bottom: the
    # solder stays at their underside instead of rising beside them. A rising
    # wall next to a QFN pin's rounded end (as wide as its pad) is tangent to
    # it and leaves a crescent of solder thinning to nothing, which Gmsh
    # cannot mesh. Round or curved leads still get the fillet.
    flats = []
    z_lead = z_base + sgn * ta
    for v in (t for _, t in kept_dts):
        for _, f in gmsh.model.getBoundary([(3, v)], oriented=False, combined=False):
            bb = gmsh.model.getBoundingBox(2, f)
            if abs(bb[2] - z_lead) < 2e-4 and abs(bb[5] - z_lead) < 2e-4 and gmsh.model.getType(2, f) == "Plane":
                flats.append((bb[0], bb[1], bb[3], bb[4], occ.getMass(2, f)))

    def flat_under(pts):
        q = [local(*p) for p in pts]
        x0, x1 = min(x for x, _ in q), max(x for x, _ in q)
        y0, y1 = min(y for _, y in q), max(y for _, y in q)
        for a0, b0, a1, b1, area in flats:
            ov = max(0.0, min(x1, a1) - max(x0, a0)) * max(0.0, min(y1, b1) - max(y0, b0))
            if area > 1e-4 and ov > 0.3 * min(area, (x1 - x0) * (y1 - y0)):
                return True
        return False

    faces, n_flat = [], 0
    for pts, pad, i in pad_list:
        height = 2 * ta
        if flats and local is not None and flat_under(pts):
            height = ta
            n_flat += 1
        if fill > 0 and gaps is not None:      # measured beforehand (pad_contacts): no OCC work
            g = gaps.get(i)
            h0 = g if g is not None and g <= 2 * ta + fill + 1e-6 else None
        elif fill > 0 and kept_dts:
            h0 = _lowest_above(gmsh, poly_surface, extrude, pts, z_base, sgn, 2 * ta + fill, kept_dts)
        else:
            h0 = None
        if h0 is not None and h0 > 2 * ta - 1e-6:
            height = h0 + ta
            log(f"{src['ref']}: solder under pad {pad.number or '?'} raised to {h0 * 1000:.0f} um to meet the model "
                f"({(h0 - 2 * ta) * 1000:.0f} um above the normal fillet)")
        s = poly_surface(pts, z_base, snap=snap)
        if s:
            faces.append((s, sgn * height))
    if n_flat:
        log(f"{src['ref']}: {n_flat} pad(s) under flat-bottomed leads: solder up to the lead underside, no fillet")
    att = _merge_extrude(occ, faces, extrude)
    if keepout and att:
        m = 0.05
        tools = [(3, occ.addBox(b[0] - m, b[1] - m, min(z_base, z_hi) - 1, b[3] - b[0] + 2 * m, b[4] - b[1] + 2 * m,
                                abs(z_hi - z_base) + 2)) for b in keepout]
        try:
            att, _ = occ.cut(att, tools, removeObject=True, removeTool=True)
            att = [e for e in att if e[0] == 3]
            log(f"{src['ref']}: solder kept clear of {len(keepout)} model face(s) with poles (they cannot be meshed once cut)")
        except Exception as e:     # noqa: BLE001
            log(f"note: {src['ref']}: could not keep the solder clear of curved caps ({e})")
    if att:
        groups[f"att_{ref}"] = att
        kinds[f"att_{ref}"] = dict(kind="attach", ref=src["ref"])


FILLET_DEFAULT = 0.5       # mm: the solder cone round a through-hole lead on the far side
FILLET_INSET = 0.05        # mm: the cone's foot, and the near side's solder, inside a through-hole pad's edge


def fillet_height(bm: dict) -> float:
    """Height (mm) of the solder fillets on the far side of a STEP part's
    through-hole pads: body_model["fillet"], 0 = none."""
    v = (bm or {}).get("fillet")
    return FILLET_DEFAULT if v is None else max(0.0, float(v))


def _fillets(gmsh, fp, src, ref, side, z_top, groups, kinds, local, log):
    """Solder fillets on the far side of a through-hole part: a cone on each
    plated pad, from a circle inside the pad (its smaller half-size less
    FILLET_INSET) up to the
    drill's radius at fillet_height, round the lead that comes through the
    hole (where they overlap the lead wins: it comes later in the fragment).
    The solder inside the hole is the hole's own fill (materials.pth_fill_k)."""
    occ = gmsh.model.occ
    h = fillet_height(src.get("body_model"))
    if h <= 0 or local is None:
        return
    z0, dz = (0.0, -h) if side == "top" else (z_top, h)
    cones = []
    for p in fp.pads:
        if p.type != "thru_hole" or p.drill <= 0 or not kicad.pad_solderable(p):
            continue
        # 50 um inside the pad's edge: a circle tangent to a pad's straight
        # edges (r = half its width) crashed Gmsh's surface mesher
        r1 = 0.5 * min(p.w, p.h) - FILLET_INSET
        r2 = 0.5 * p.drill
        if r1 <= r2 + 0.02:
            continue                         # no annular ring to wet
        u, w = local(p.x, p.y)
        cones.append((3, occ.addCone(u, w, z0, 0, 0, dz, r1, r2)))
    if not cones:
        return
    occ.synchronize()
    groups.setdefault(f"att_{ref}", []).extend(cones)
    kinds.setdefault(f"att_{ref}", dict(kind="attach", ref=src["ref"]))
    log(f"{src['ref']}: solder fillets {h:.2f} mm high on {len(cones)} through-hole pad(s) on the far side")


def _lowest_above(gmsh, poly_surface, extrude, pts, z_base, sgn, reach, solids):
    """Height above the board surface of the lowest model surface over a pad,
    within reach; None if nothing is there. Works on copies only."""
    occ = gmsh.model.occ
    s = poly_surface(pts, z_base)
    if not s:
        return None
    prism = extrude(s, sgn * reach)
    if not prism:
        return None
    try:
        res, _ = occ.intersect(prism, occ.copy(solids), removeObject=True, removeTool=True)
    except Exception:          # noqa: BLE001
        return None
    res = [e for e in res if e[0] == 3]
    if not res:
        return None
    occ.synchronize()
    lo = min((gmsh.model.getBoundingBox(*e)[2] - z_base) if sgn > 0 else (z_base - gmsh.model.getBoundingBox(*e)[5])
             for e in res)
    occ.remove(res, recursive=True)
    occ.synchronize()
    return max(0.0, lo)


PAD_EDGE_FRACTION = 0.25        # pad-edge element size = this x the part's near size


def _pad_edge_fields(gmsh, owner, sources_meta, levels, per_part, fine, size_max, board_vols, mesh):
    """Size fields along the edges of the outer copper under and right next to
    each heat source (pads, the edge of a pour under it): the part's near size
    x PAD_EDGE_FRACTION at the edge, growing to the near size over a few
    near sizes. mesh["pad_edges"] = False turns it off; mesh["pad_edge_frac"]
    changes the fraction (0.25: near / 10 gave 0.4-1 % more on the analytic
    cases and the 4-layer buck DC-DC board for 30-70 % more elements).
    -> ([field tags], log text)."""
    if mesh.get("pad_edges") is False or not board_vols or not sources_meta:
        return [], ""
    mdl = gmsh.model
    out, notes = [], []
    cu_tags = {t for t, k in owner.items() if k.startswith("cu_")}
    for sm in sources_meta:
        ref = sm["ref"]
        near = (per_part.get(ref) or {}).get("near") if per_part else None
        near = float(near or fine)
        h = max(0.005, float(mesh.get("pad_edge_frac") or PAD_EDGE_FRACTION) * near)
        lev = levels[-1] if sm.get("side", "top") == "top" else levels[0]
        if lev["type"] != "copper":
            continue
        xs = [q[0] for q in sm["outline"]]
        ys = [q[1] for q in sm["outline"]]
        m = near                       # copper edges up to one near size outside the part count too
        eps = 1e-4
        ents = mdl.getEntitiesInBoundingBox(min(xs) - m, min(ys) - m, lev["z0"] - eps,
                                            max(xs) + m, max(ys) + m, lev["z1"] + eps, dim=1)
        curves = []
        for _, c in ents:
            surfs = mdl.getAdjacencies(1, c)[0]
            if any(v in cu_tags for f in surfs for v in mdl.getAdjacencies(2, f)[0]):
                curves.append(c)
        if not curves:
            continue
        fd = mdl.mesh.field.add("Distance")
        mdl.mesh.field.setNumbers(fd, "CurvesList", curves)
        mdl.mesh.field.setNumber(fd, "Sampling", 40)
        ft = mdl.mesh.field.add("Threshold")
        mdl.mesh.field.setNumber(ft, "InField", fd)
        mdl.mesh.field.setNumber(ft, "SizeMin", h)
        mdl.mesh.field.setNumber(ft, "SizeMax", size_max)
        mdl.mesh.field.setNumber(ft, "DistMin", h)
        mdl.mesh.field.setNumber(ft, "DistMax", h + 4 * near + 2 * size_max)
        fr = mdl.mesh.field.add("Restrict")
        mdl.mesh.field.setNumber(fr, "InField", ft)
        mdl.mesh.field.setNumbers(fr, "VolumesList", board_vols)
        mdl.mesh.field.setNumber(fr, "IncludeBoundary", 1)
        out.append(fr)
        notes.append(f"{ref} {h:g}")
    return out, ("pad edges " + ", ".join(notes) + " mm") if notes else ""

def _faces_away(gmsh, face, vol, side) -> bool:
    """Is this face of a heat source a flat face looking away from the board
    (its outward normal along +z for a part on top, -z on the bottom)? Normal
    and point from the surface itself, inside / outside from the volume."""
    try:
        lo, hi = gmsh.model.getParametrizationBounds(2, face)
        uv = [0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1])]
        n = gmsh.model.getNormal(face, uv)
        if abs(n[2]) < 0.95:
            return False
        p = gmsh.model.getValue(2, face, uv)
        sgn = 1.0 if side == "top" else -1.0
        e = 1e-4
        below = gmsh.model.isInside(3, vol, [p[0], p[1], p[2] - sgn * e])
        above = gmsh.model.isInside(3, vol, [p[0], p[1], p[2] + sgn * e])
        return bool(below) and not above
    except Exception:          # noqa: BLE001  (a face gmsh cannot evaluate: keep the bounding-box rule)
        return False


def _check_box_sources(gmsh, owner, kinds):
    """A box heat source (body and attach) must share a face with the board
    (dielectric, copper or a via): otherwise its heat has nowhere to go and
    the solve is singular (stop here, before meshing). STEP parts have their
    own check (_drop_floating)."""
    board = {v for v, k in owner.items() if k.startswith(("diel_", "cu_", "via_"))}
    boxes = {v for v, k in owner.items() if k.startswith(("src_", "att_")) and not kinds.get(k, {}).get("solid")}
    if not boxes or not board:
        return
    adj: dict[int, set] = {v: set() for v in owner}
    for _, s in gmsh.model.getEntities(2):
        up = [v for v in gmsh.model.getAdjacencies(2, s)[0] if v in owner]
        for a in up:
            adj[a].update(x for x in up if x != a)
    seen, stack = set(board), list(board)
    while stack:
        for w in adj[stack.pop()]:
            if w not in seen:
                seen.add(w)
                stack.append(w)
    lone = sorted({kinds[owner[v]].get("ref") or owner[v] for v in boxes if v not in seen})
    if lone:
        gmsh.finalize()
        raise ValueError(f"heat source {', '.join(lone)} touches nothing that leads to the board (a gap between "
                         "its body or attach and the copper / laminate): its heat would have nowhere to go. "
                         "Check its contact (pads / whole body) and that the copper under it is in the model.")


def _drop_floating(gmsh, owner, kinds, proj, log, crossed=()):
    """Remove STEP solids that touch nothing (no shared face with the board,
    the solder or another solid that does): they cannot exchange heat with
    the model. A floating solid that makes heat is kept but reported, unless
    the region's edge cut its part away from what it touched (crossed: refs
    of parts the crop cut), which is an error: its heat would have nowhere
    to go."""
    adj: dict[int, set] = {v: set() for v in owner}
    for _, s in gmsh.model.getEntities(2):
        up, _ = gmsh.model.getAdjacencies(2, s)
        up = [v for v in up if v in owner]
        for a in up:
            for b in up:
                if a != b:
                    adj[a].add(b)
    seen = {v for v, k in owner.items() if not kinds[k].get("solid")}
    stack = list(seen)
    while stack:
        v = stack.pop()
        for w in adj[v]:
            if w not in seen:
                seen.add(w)
                stack.append(w)
    floating = [v for v in owner if v not in seen]
    if not floating:
        return
    roles = {}
    for s in proj.get("sources", []):
        bm = P.step_model(s)
        if bm:
            for r in bm["solids"]:
                roles[(s["ref"], r["id"])] = r
    drop, warn = [], []
    for v in floating:
        k = owner[v]
        r = roles.get((kinds[k]["ref"], kinds[k]["solid"]), {})
        label = f"{kinds[k]['ref']} '{kinds[k].get('solid_name')}'"
        if r.get("role") == "source" and float(r.get("power") or 0) > 0:
            warn.append(label)
        else:
            drop.append(v)
            log(f"note: {label} touches nothing else in the model (an air gap in the STEP model); left out")
    if drop:
        gmsh.model.occ.remove([(3, v) for v in drop], recursive=True)
        gmsh.model.occ.synchronize()
        for v in drop:
            owner.pop(v)
    cut = [label for label in dict.fromkeys(warn) if label.split(" ", 1)[0] in set(crossed)]
    if cut:
        gmsh.finalize()
        ref = cut[0].split(" ", 1)[0]
        raise ValueError(f"{ref} crosses the edge of the region simulated, and what is left of it inside the region "
                         f"({', '.join(cut)}) touches nothing that leads to the board: its heat has nowhere to go. "
                         "Widen the region to take in the whole part (Fit around heat sources), or move it so the "
                         "part is wholly outside (then it is left out).")
    for label in dict.fromkeys(warn):
        log(f"warning: {label} makes heat but touches nothing else in the model; its heat can only leave "
            "through a convection boundary on that part's faces")


def _volume_signatures(gmsh, tags):
    """[centroid x, y, z, volume, bbox x0, y0, z0, x1, y1, z1] per volume."""
    occ = gmsh.model.occ
    return [[*occ.getCenterOfMass(3, t), occ.getMass(3, t), *occ.getBoundingBox(3, t)] for t in tags]


def _save_geometry(gmsh, out: Path, key: str, owner: dict, kinds: dict, sources_meta, via_meta, log):
    """Write the merged geometry (geometry.brep) and what each volume is
    (geometry.json), so a build that changes only mesh sizes skips the board
    construction and the fragment. Each volume is matched again by its
    centroid, volume and box on reading: tags are not kept by a BREP file."""
    try:
        tags = sorted(owner)
        sig = _volume_signatures(gmsh, tags)
        (out / "geometry.json").unlink(missing_ok=True)
        gmsh.write(str(out / "geometry.brep"))
        (out / "geometry.json").write_text(json.dumps(dict(
            key=key, vols=[s_ + [owner[t]] for s_, t in zip(sig, tags)], kinds=kinds, sources=sources_meta,
            vias=via_meta)))
    except Exception as e:     # noqa: BLE001  (a cache only)
        log(f"note: geometry cache not written ({e})")


def _load_geometry(gmsh, out: Path, key: str, log):
    """The cached merged geometry, if it was made from the same inputs:
    -> (owner, kinds, sources_meta, via_meta), or None (then build as usual)."""
    import numpy as np
    try:
        meta = json.loads((out / "geometry.json").read_text())
    except (OSError, ValueError):
        return None
    if meta.get("key") != key or not (out / "geometry.brep").exists():
        return None
    try:
        gmsh.model.occ.importShapes(str(out / "geometry.brep"))
        gmsh.model.occ.synchronize()
        vols = [t for _, t in gmsh.model.getEntities(3)]
        S = np.array([v[:10] for v in meta["vols"]], dtype=float)
        if len(vols) != len(S):
            raise ValueError(f"{len(vols)} volumes in the file, {len(S)} expected")
        used = np.zeros(len(S), dtype=bool)
        owner = {}
        for t, sig in zip(vols, _volume_signatures(gmsh, vols)):
            g = np.array(sig)
            ok = (~used) & (np.abs(S[:, :3] - g[:3]).max(axis=1) < 1e-5) \
                & (np.abs(S[:, 3] - g[3]) <= 1e-6 * max(g[3], 1e-9) + 1e-12) \
                & (np.abs(S[:, 4:] - g[4:]).max(axis=1) < 1e-3)
            idx = np.nonzero(ok)[0]
            if not len(idx):
                raise ValueError(f"volume {t} matches nothing in the cache")
            used[idx[0]] = True
            owner[t] = meta["vols"][idx[0]][10]
        return owner, meta["kinds"], meta["sources"], meta["vias"]
    except Exception as e:     # noqa: BLE001
        log(f"note: cached geometry not usable ({e}); building it again")
        gmsh.clear()
        gmsh.model.add("board")
        gmsh.option.setNumber("Geometry.ToleranceBoolean", float(os.environ.get("KT_TOL", "0")))
        return None


def build(proj: dict, out_dir: Path | None = None, log=print, mesh_override: dict | None = None,
          size_map: dict | None = None, adapt: dict | None = None, _use_cache: bool = True) -> dict:
    """Build the board model and mesh it. mesh_override replaces the
    project's element sizes (the fingerprint stays the project's: used by
    the adaptive passes); size_map = dict(X, T, h) is a background size field
    on an earlier mesh (nodal sizes, mm), used in place of the board sizes."""
    import gmsh

    t_start = time.time()
    _log = log

    def log(msg):                     # prefix every line with the elapsed time
        _log(f"[{time.time() - t_start:6.0f} s] {msg}")
    board_file = P.board_path(proj)
    board = P.load_board(proj, board_file)      # with the stack-up thickness overrides
    for w in board.warnings:
        log("warning: " + w)
    out = Path(out_dir) if out_dir else P.output_dir(proj)
    out.mkdir(parents=True, exist_ok=True)
    (out / "model.json").unlink(missing_ok=True)   # never leave a stale model behind
    geo = proj.get("geometry", {})
    mesh = mesh_override or proj["mesh"]
    # "auto (per part)": each heat source's own sizes (P.part_sizes)
    per_part = P.part_sizes(proj, mesh) if mesh.get("per_part") else {}
    if per_part:
        mesh = dict(mesh, _near={r: v["near"] for r, v in per_part.items()})

    # ---- frame -----------------------------------------------------------
    region = geo.get("region")
    if region:
        # (proj keeps the region as set; model.json records the one modelled)
        region = _clear_region_edges(board, region, log)
        rx0, ry0, rx1, ry1 = region
    else:
        rx0, ry0, rx1, ry1 = board.bbox
    cx, cy = (rx0 + rx1) / 2, (ry0 + ry1) / 2
    margin = 0.5

    def in_region(pts):
        if not region:
            return True
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return not (max(xs) < rx0 - margin or min(xs) > rx1 + margin or
                    max(ys) < ry0 - margin or min(ys) > ry1 + margin)

    # heat sources wholly outside the region are left out (not meshed, no heat):
    # their body outline on the board, as the UI draws it
    left_out = []
    if region:
        for src in proj.get("sources", []):
            fp_ = board.footprint(src["ref"])
            b_ = src.get("body") or {}
            if fp_ is None or not (b_.get("w", 0) > 0 and b_.get("h", 0) > 0):
                continue
            ol = fp_.box_board((b_["cx"] - b_["w"] / 2, b_["cy"] - b_["h"] / 2, b_["cx"] + b_["w"] / 2, b_["cy"] + b_["h"] / 2))
            if not in_region(ol):
                left_out.append(dict(ref=src["ref"], power_W=P.source_power(src), why="outside the region simulated"))
        if left_out:
            log("note: outside the region simulated, left out (not meshed, their heat is not in the model): "
                + ", ".join(f"{d['ref']} ({d['power_W']:.3g} W)" for d in left_out))
    skip_refs = {d["ref"] for d in left_out}

    bx0, by0, bx1, by1 = board.bbox
    snap_x = [v - cx for v in (bx0, bx1)] + ([rx0 - cx, rx1 - cx] if region else [])
    snap_y = [cy - v for v in (by0, by1)] + ([cy - ry0, cy - ry1] if region else [])

    def local(x, y, grid=1e-5, snap=2e-3):
        """Board mm -> model mm on a 10 nm grid. Points within 2 um of the
        board (or region) edge are snapped onto it, which avoids sliver
        volumes where copper meets the edge."""
        u, v = round((x - cx) / grid) * grid, round((cy - y) / grid) * grid
        for s in snap_x:
            if abs(u - s) < snap:
                u = s
        for s in snap_y:
            if abs(v - s) < snap:
                v = s
        return u, v

    levels = stack_levels(board)
    # copper nets to model (Materials & geometry > Copper nets): None = all
    keep_nets = P.selected_nets(proj, board)

    def on_net(n):
        return keep_nets is None or n in keep_nets
    if keep_nets is not None:
        st_ = kicad.net_stats(board)
        tot = sum(v["zone_total_mm2"] for v in st_.values()) or 1.0
        kept = sum(v["zone_total_mm2"] for k, v in st_.items() if k in keep_nets)
        log(f"copper nets: {len(keep_nets & set(st_))} of {len(st_)} nets ({100 * kept / tot:.0f} % of the zone area), "
            f"{sum(1 for v in board.vias if on_net(v.net))} of {len(board.vias)} vias: {', '.join(sorted(keep_nets))}")
    copper_names = [l["name"] for l in levels if l["type"] == "copper"]
    z_of = {l["name"]: (l["z0"], l["z1"]) for l in levels}
    z_top = levels[-1]["z1"]
    z_mid = z_top / 2
    top_cu, bot_cu = "F.Cu", "B.Cu"
    if top_cu not in z_of:
        top_cu = copper_names[-1]
    if bot_cu not in z_of:
        bot_cu = copper_names[0]

    log(f"board: {kicad.summary(board)}")
    log("stack-up (bottom -> top): " + ", ".join(
        f"{l['name']} {1000 * (l['z1'] - l['z0']):.0f} um" for l in levels))

    # analyse each STEP part on its own first (own Gmsh session, cached): the
    # board model then reuses how its solids touch
    for src in proj.get("sources", []):
        bm = P.step_model(src)
        fp = board.footprint(src["ref"])
        if not bm or fp is None or src["ref"] in skip_refs:
            continue
        from . import parts3d
        mm = parts3d.find_model(board, board_file.parent, fp, bm.get("file") or None)
        if mm["file"] is not None:
            t0 = time.time()
            parts3d.inspect(mm["file"], mm["key"], bm.get("split") or {}, float(bm.get("heal") or 0), log=lambda *a: None)
            if time.time() - t0 > 2:
                log(f"{src['ref']}: 3D model analysed in {time.time() - t0:.0f} s")
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 1)
    gmsh.option.setNumber("General.Verbosity", 1 if os.environ.get("KITHERM_QUIET") else 2)
    gmsh.model.add("board")
    # faces closer than 1 um are treated as touching in the booleans, so
    # nearly coincident copper edges become shared faces, not overlaps
    gmsh.option.setNumber("Geometry.ToleranceBoolean", float(os.environ.get("KT_TOL", "0")))
    occ = gmsh.model.occ

    gkey = geometry_key(proj, board_file)

    def user_size(ref):            # a STEP part's own element size (0 = auto)
        s_ = next((x for x in proj.get("sources", []) if x["ref"] == ref), None)
        bm_ = P.step_model(s_) if s_ else None
        return float(bm_.get("mesh_size") or 0) if bm_ else 0.0

    cache = _load_geometry(gmsh, out, gkey, log) if _use_cache else None
    if cache is not None:
        owner, kinds, sources_meta, via_meta = cache
        part_size = {k: _part_size(kd, user_size(kd["ref"]), mesh) for k, kd in kinds.items()
                     if kd.get("auto_size") is not None}
        log(f"geometry from cache ({len(owner)} volumes): board construction and fragment skipped")
    else:
        skipped: list[str] = []

        def poly_surface(pts, z, holes=(), snap=None):
            pts = [local(*p) for p in pts]
            if snap is not None:
                pts = [snap(p) for p in pts]
            pts = kicad.simplify_loop(kicad.clean_loop(pts, 2e-4))
            if len(pts) < 3 or abs(kicad.poly_area(pts)) < 1e-6:
                return None

            def loop(ps):
                pp = [occ.addPoint(x, y, z) for x, y in ps]
                ll = [occ.addLine(pp[i], pp[(i + 1) % len(pp)]) for i in range(len(pp))]
                return occ.addCurveLoop(ll)
            try:
                loops = [loop(pts)]
                for h in holes:
                    hp = [local(*p) for p in h]
                    if snap is not None:     # holes of merged pad outlines (_pad_attach) snap like the outer loop
                        hp = [snap(p) for p in hp]
                    hp = kicad.simplify_loop(kicad.clean_loop(hp, 2e-4))
                    if len(hp) >= 3 and abs(kicad.poly_area(hp)) > 1e-6:
                        # Gmsh wants hole loops wound the same way as the outer
                        # loop (it reverses them itself); KiCad winds them opposite
                        if (kicad.poly_area(hp) > 0) != (kicad.poly_area(pts) > 0):
                            hp = hp[::-1]
                        loops.append(loop(hp))
                return occ.addPlaneSurface(loops)
            except Exception as e:      # noqa: BLE001
                skipped.append(str(e))
                return None

        if region:
            cu0, cv1 = local(rx0, ry0)
            cu1, cv0 = local(rx1, ry1)

        def crop2d(faces):
            """Clip planar faces to the region rectangle (2D booleans are fast)."""
            if not region or not faces:
                return faces
            z = occ.getBoundingBox(*faces[0])[2]
            rect = occ.addRectangle(cu0, cv0, z, cu1 - cu0, cv1 - cv0)
            try:
                res, _ = occ.intersect(faces, [(2, rect)], removeObject=True, removeTool=True)
            except Exception:          # noqa: BLE001  (nothing left inside the region)
                return []
            return [f for f in res if f[0] == 2]

        def extrude(surf, dz):
            out_ = []
            for f in crop2d([(2, surf)]):
                out_ += [e for e in occ.extrude([f], 0, 0, dz) if e[0] == 3]
            return out_

        groups: dict[str, list] = {}
        kinds: dict[str, dict] = {}
        fused3d: set[str] = set()

        # ---- dielectric slabs -----------------------------------------------------
        outer, holes = board.outline[0], board.outline[1:]
        for i, l in enumerate(levels):
            if l["type"] != "dielectric":
                continue
            z0, z1 = l["z0"], l["z1"]
            # embed the inner copper layer directly above (not the top layer)
            if i + 1 < len(levels) - 1 and levels[i + 1]["type"] == "copper":
                z1 = levels[i + 1]["z1"]
            s = poly_surface(outer, z0, holes)
            name = "diel_" + P.safe(l["name"])
            groups[name] = extrude(s, z1 - z0)
            kinds[name] = dict(kind="dielectric", layer=l["name"])
        log(f"dielectric slabs: {sum(1 for k in kinds.values() if k['kind'] == 'dielectric')}")

        # ---- copper source: KiCad's own export (kicad-cli), else the built-in reader
        cu_step = None
        if geo.get("copper_source", "kicad") == "kicad":
            from . import kicad_step
            try:
                cu_step = kicad_step.export(board_file, out, geo.get("include_tracks", True),
                                            geo.get("include_zones", True), log, nets=keep_nets)
            except Exception as e:     # noqa: BLE001
                log(f"note: copper from KiCad not available ({e}); using the built-in copper reader")

        # ---- vias and plated holes ------------------------------------------------
        via_groups: dict[float, list] = {}
        pth_groups: dict = {}       # components' plated holes, same keys
        via_meta: list = []               # (board x, board y, drill, z0, z1) for previews
        n_via = 0
        lands: dict[str, list] = {c: [] for c in copper_names}
        if geo.get("include_vias", True):
            holes_list = []      # (x, y, drill, lower layer, upper layer)
            for v in board.vias:
                if not on_net(v.net):
                    continue
                la, lb = v.layers
                if la not in z_of or lb not in z_of:
                    la, lb = top_cu, bot_cu
                holes_list.append((v.x, v.y, v.drill, la, lb, False))
                span = sorted([copper_names.index(la), copper_names.index(lb)])
                for c in copper_names[span[0]:span[1] + 1]:
                    lands[c].append((kicad.circle_points(v.x, v.y, v.size / 2, 16), (v.x, v.y), v.size / 2))
            for fp in board.footprints:
                for p in fp.pads:
                    if p.type == "thru_hole" and p.drill > 0 and on_net(p.net):
                        # a component's plated hole: soldered (materials.pth_fill_k)
                        holes_list.append((p.x, p.y, p.drill, top_cu, bot_cu, True))
            holes_list = [h for h in holes_list if h[2] > 0 and in_region([(h[0], h[1])])]
            n_blk = 0
            if geo.get("via_mode", "prisms") == "blocks":
                # Experimental: each dense via array becomes one block (anisotropic
                # conductivity, elmer.body_conductivity) instead of one prism per via
                for blk, members in _via_blocks([h for h in holes_list if not h[5]]).items():
                    d, la, lb = blk[:3]
                    za, zb = sorted([z_of[la], z_of[lb]])
                    z0, z1 = za[1], zb[0]
                    if z1 - z0 <= 1e-6:
                        continue
                    pts_b = [(x, y) for x, y, *_ in members]
                    pitch = blk[3]
                    corners = [local(x + sx * pitch / 2, y + sy * pitch / 2) for x, y in pts_b for sx in (-1, 1) for sy in (-1, 1)]
                    hull = _convex_hull(corners)
                    area = abs(kicad.poly_area(hull))
                    pp = [occ.addPoint(u_, w_, z0) for u_, w_ in hull]
                    ll = [occ.addLine(pp[k], pp[(k + 1) % len(pp)]) for k in range(len(pp))]
                    face = occ.addPlaneSurface([occ.addCurveLoop(ll)])
                    n_blk += 1
                    name = f"via_blk_{n_blk}"
                    groups[name] = extrude(face, z1 - z0)
                    kinds[name] = dict(kind="via", block=True, drill=round(d, 4), count=len(members),
                                       area=round(area, 4), pitch=round(pitch, 4), layers=[la, lb],
                                       z0=round(z0, 5), z1=round(z1, 5))
                    for x, y, *_ in members:
                        via_meta.append((round(x, 4), round(y, 4), d, round(z0, 5), round(z1, 5)))
                    done = {(round(x, 6), round(y, 6)) for x, y, *_ in members}
                    holes_list = [h for h in holes_list if (round(h[0], 6), round(h[1], 6)) not in done]
                log(f"via blocks: {n_blk} (dense arrays as one anisotropic block each)")
            for x, y, d, la, lb, pth in holes_list:
                za, zb = sorted([z_of[la], z_of[lb]])
                z0, z1 = za[1], zb[0]          # dielectric between the outer lands
                if z1 - z0 <= 1e-6:
                    continue
                via_meta.append((round(x, 4), round(y, 4), d, round(z0, 5), round(z1, 5)))
                u, w = local(x, y)
                # 8-sided prism with the drill's area (not a true cylinder): all
                # faces planar, so the thin bands where a via crosses 35 um copper
                # levels mesh cleanly
                n_side = int(os.environ.get("KT_VIA_SIDES", "8"))
                r_eq = d / 2 * math.sqrt(2 * math.pi / (n_side * math.sin(2 * math.pi / n_side)))
                ring = [(u + r_eq * math.cos(2 * math.pi * k / n_side), w + r_eq * math.sin(2 * math.pi * k / n_side))
                        for k in range(n_side)]
                pp = [occ.addPoint(x, y, z0) for x, y in ring]
                ll = [occ.addLine(pp[k], pp[(k + 1) % n_side]) for k in range(n_side)]
                face = occ.addPlaneSurface([occ.addCurveLoop(ll)])
                prism = [e for e in occ.extrude([(2, face)], 0, 0, z1 - z0) if e[0] == 3]
                # one group per drill size, and per span for blind / buried /
                # micro vias (through-only boards keep the names via_1, via_2, ...)
                full = abs(z0 - z_of[bot_cu][1]) < 1e-6 and abs(z1 - z_of[top_cu][0]) < 1e-6
                vkey = (round(d, 4),) if full else (round(d, 4), round(z0, 5), round(z1, 5))
                (pth_groups if pth else via_groups).setdefault(vkey, []).extend(prism)
                n_via += 1
        full_span = (round(z_of[bot_cu][1], 5), round(z_of[top_cu][0], 5)) if copper_names else (0, 0)
        for i, (gk, ents) in enumerate(sorted(via_groups.items(), key=lambda kv: (kv[0][0], kv[0][1:] or full_span))):
            z0g, z1g = gk[1:] or full_span
            groups[f"via_{i + 1}"] = ents
            kinds[f"via_{i + 1}"] = dict(kind="via", drill=gk[0], count=len(ents), z0=z0g, z1=z1g,
                                         span="through" if len(gk) == 1 else "partial")
        # components' plated holes (the lead's solder fills what the lead leaves)
        for i, (gk, ents) in enumerate(sorted(pth_groups.items(), key=lambda kv: (kv[0][0], kv[0][1:] or full_span))):
            z0g, z1g = gk[1:] or full_span
            groups[f"via_pth_{i + 1}"] = ents
            kinds[f"via_pth_{i + 1}"] = dict(kind="via", pth=True, drill=gk[0], count=len(ents), z0=z0g, z1=z1g,
                                             span="through" if len(gk) == 1 else "partial")
        log(f"vias/plated holes: {n_via} in {len(via_groups) + len(pth_groups)} drill size / span group(s)"
            + (f" ({len(pth_groups)} of component holes)" if pth_groups else ""))

        # ---- copper ----------------------------------------------------------------
        cu_kicad = None
        if cu_step is not None:
            try:
                cu_kicad = _kicad_copper(gmsh, cu_step, z_of, copper_names, cx, cy, board, extrude, log)
            except Exception as e:     # noqa: BLE001
                log(f"note: the KiCad copper could not be used ({e}); using the built-in copper reader")
        for c, vols in (cu_kicad or {}).items():
            if vols:
                groups["cu_" + P.safe(c)] = vols
                kinds["cu_" + P.safe(c)] = dict(kind="copper", layer=c, source="kicad")
        for c in ([] if cu_kicad is not None else copper_names):
            z0, z1 = z_of[c]
            polys = []
            if geo.get("include_zones", True):
                polys += [kicad.unfracture(p.pts) for p in board.zones if p.layer == c and on_net(p.net)]
                polys += [kicad.unfracture(g.pts) for g in board.graphics if g.layer == c and on_net(g.net)]
            zones_c = [(o, h, _bbox(o), [_bbox(x) for x in h]) for o, h in polys]
            small = []
            for fp in board.footprints:
                for p in fp.pads:
                    if c in p.layers and on_net(p.net) and kicad.pad_has_copper(p):
                        small += kicad.pad_polygons(p, geo.get("custom_pads", True))
            if geo.get("include_tracks", True):
                small += [kicad.track_polygon(*t[2:]) for t in board.tracks if t[0] == c and on_net(t[1])]
            # A via's land on a layer where it touches no other copper (the via
            # passes through a plane's clearance hole) is an isolated ring that
            # carries no heat, and the board can be fabricated without it. Each
            # one is a separate small solid pierced by the via: on the 4-layer buck DC-DC board the
            # 263 isolated lands took 445 s of the 727 s fragment.
            # On an outer layer the land is kept: it is the via's face to a cold
            # plate, a heatsink or the air (dropped, the via touched a cold plate
            # only through its drill-sized end, 71 um up in the laminate: on the
            # buck DC-DC board under a cold plate Q2 read 2.1 K too hot).
            keep_all = bool(os.environ.get("KT_KEEP_ISOLATED_LANDS")) or c in (top_cu, bot_cu)
            n_iso = 0
            for pts, cxy, r in lands[c]:
                if keep_all or _covered(pts, zones_c) or _land_touches(cxy, r, polys, small):
                    small.append(pts)
                else:
                    n_iso += 1
            # pads, tracks and lands lying wholly inside a zone add nothing and make
            # the boolean operations much slower on boards with copper planes
            n_cov = 0
            for pts in small:
                if _covered(pts, zones_c):
                    n_cov += 1
                else:
                    polys.append((pts, []))
            faces = []
            for pts, holes_ in polys:
                if not in_region(pts):
                    continue
                s = poly_surface(pts, z0, holes_)
                if s:
                    faces.append((2, s))
            if not faces:
                continue
            # merge the outlines in 2D, then extrude once: much faster than
            # fusing 3D solids. Fall back to 3D if the 2D union fails.
            vols = []
            try:
                merged = faces
                if len(faces) > 1:
                    merged, _ = occ.fuse(faces[:1], faces[1:])
                for f in merged:
                    if f[0] == 2:
                        vols += extrude(f[1], z1 - z0)
            except Exception as e:     # noqa: BLE001
                log(f"note: 2D copper union on {c} failed ({e}); fusing in 3D")
                fused3d.add("cu_" + P.safe(c))
                vols = [e for f in faces for e in occ.extrude([f], 0, 0, z1 - z0) if e[0] == 3]
                if len(vols) > 1:
                    try:
                        vols, _ = occ.fuse(vols[:1], vols[1:])
                    except Exception as e2:     # noqa: BLE001  (fragment resolves overlaps anyway)
                        log(f"warning: copper fuse on {c} failed ({e2}); continuing unfused")
            name = "cu_" + P.safe(c)
            groups[name] = vols
            kinds[name] = dict(kind="copper", layer=c)
            log(f"copper {c}: {len(polys)} shapes ({n_cov} pads/tracks inside zones skipped"
                + (f", {n_iso} isolated via lands left out" if n_iso else "") + ")")

        # ---- heat sources -----------------------------------------------------------
        sources_meta = []
        part_size: dict[str, float] = {}          # STEP-model group -> mesh size
        for src in proj.get("sources", []):
            if src["ref"] in skip_refs:
                continue
            fp = board.footprint(src["ref"])
            if fp is None:
                raise ValueError(f"heat source {src['ref']} not found on the board")
            if P.step_model(src):
                sources_meta.append(_step_source(gmsh, board, board_file, fp, src, groups, kinds, part_size,
                                                 poly_surface, extrude, local, cx, cy, z_top, top_cu, bot_cu,
                                                 mesh, log, geo.get("custom_pads", True)))
                continue
            b, a = src["body"], src["attach"]
            box = (b["cx"] - b["w"] / 2, b["cy"] - b["h"] / 2, b["cx"] + b["w"] / 2, b["cy"] + b["h"] / 2)
            outline = fp.box_board(box)
            ta = max(0.0, a.get("t", 0.0))
            side = fp.side
            sgn = 1 if side == "top" else -1
            z_base = z_top if side == "top" else 0.0
            ref = P.safe(src["ref"])
            if ta > 0:
                if src.get("contact") == "pads":
                    layer = top_cu if side == "top" else bot_cu
                    pads = [pts for p in fp.pads if layer in p.layers and kicad.pad_solderable(p)
                            for pts in kicad.pad_polygons(p, geo.get("custom_pads", True))]
                    if not pads:
                        log(f"warning: {src['ref']} has no pads on {layer}; using full contact")
                        pads = [outline]
                    else:
                        # pads beyond the body (a package's leads, with a body sized to the
                        # package outline) still get attach, standing alone outside the body
                        n_out = sum(1 for q in pads if not kicad.point_in_poly(
                            (sum(x for x, _ in q) / len(q), sum(y for _, y in q) / len(q)), outline))
                        if n_out:
                            log(f"note: {src['ref']}: {n_out} of its {len(pads)} pad shapes on {layer} lie outside "
                                "its body; their attach stands alone there (a lead outside the package)")
                else:
                    pads = [outline]
                occ.synchronize()
                cxs, cys = _plane_vertices(gmsh, groups.get("cu_" + P.safe(layer if src.get("contact") == "pads" else
                                                                        (top_cu if side == "top" else bot_cu)), []), z_base)

                # snapped onto the copper's own vertices (KiCad's copper is ~1 nm off)
                def snap(q):
                    return (_near(cxs, q[0]), _near(cys, q[1]))
                att, n_kept = _pad_attach(gmsh, pads, z_base, sgn * ta, poly_surface, extrude, snap)
                if len(pads) > 1:
                    a_att = sum(occ.getMass(*e) for e in att) / ta
                    log(f"{src['ref']}: attach on {len(pads)} pad shapes"
                        + (f" ({len(pads) - n_kept} inside larger pads left out)" if n_kept < len(pads) else "")
                        + f", {a_att:.4g} mm²")
                # Where no copper lies under the attach (bare laminate, a pad on a net left
                # out), the outer copper level is empty there and the attach, which starts
                # at the copper's top, would float above the laminate: fill that gap with
                # the attach material, down to the laminate. Under pad contact only the
                # pads on nets left out can lack copper (both copper readers keep every
                # pad of a kept net), so the fill and its cut against the copper, ~45 s
                # per TOLL FET with KiCad's copper, are skipped for the others.
                if src.get("contact") == "pads" and pads[0] is not outline:
                    fill_pads = [pts for p in fp.pads if layer in p.layers and not on_net(p.net)
                                 and kicad.pad_solderable(p) for pts in kicad.pad_polygons(p, geo.get("custom_pads", True))]
                else:
                    fill_pads = pads
                lev = levels[-1] if side == "top" else levels[0]
                t_lev = lev["z1"] - lev["z0"]
                if lev["type"] == "copper" and t_lev > 0 and fill_pads:
                    z_lam = lev["z0"] if side == "top" else lev["z1"]
                    fill, _ = _pad_attach(gmsh, fill_pads, z_lam, sgn * t_lev, poly_surface, extrude, snap)
                    if fill:
                        occ.synchronize()
                        fb = [occ.getBoundingBox(*e) for e in fill]
                        flo = [min(b_[k] for b_ in fb) for k in range(3)]
                        fhi = [max(b_[k + 3] for b_ in fb) for k in range(3)]
                        cu_here = []
                        for e in groups.get("cu_" + P.safe(top_cu if side == "top" else bot_cu), []):
                            cb = occ.getBoundingBox(*e)
                            if all(cb[k] <= fhi[k] and cb[k + 3] >= flo[k] for k in range(3)):
                                cu_here.append(e)
                        a0 = sum(occ.getMass(*e) for e in fill)
                        if cu_here:
                            try:
                                fill, _ = occ.cut(fill, cu_here, removeObject=True, removeTool=False)
                            except Exception:      # noqa: BLE001  (the whole footprint is copper)
                                fill = []
                            fill = [e for e in fill if e[0] == 3]
                        occ.synchronize()
                        a1 = sum(occ.getMass(*e) for e in fill)
                        if fill and a1 > 1e-6 * max(a0, 1e-12):
                            att += fill
                            log(f"note: {src['ref']}: {a1 / t_lev:.3g} mm² of its attach has no copper under it; "
                                "the attach reaches down to the laminate there")
                        elif fill:
                            occ.remove(fill, recursive=True)
                groups[f"att_{ref}"] = att
                kinds[f"att_{ref}"] = dict(kind="attach", ref=src["ref"])
            s = poly_surface(outline, z_base + sgn * ta)
            groups[f"src_{ref}"] = extrude(s, sgn * b["t"])
            kinds[f"src_{ref}"] = dict(kind="source", ref=src["ref"])
            z_far = z_base + sgn * (ta + b["t"])
            sources_meta.append(dict(ref=src["ref"], group=f"src_{ref}", side=side, z_far=z_far,
                                     outline=[local(*p) for p in outline]))
        occ.synchronize()
        log(f"heat sources: {len(sources_meta)}")
        if skipped:
            log(f"warning: {len(skipped)} copper shape(s) could not be built and were skipped "
                f"(first error: {skipped[0]})")

        # ---- crop to region ---------------------------------------------------------
        crossed: set[str] = set()
        if region:
            u0, v1 = local(rx0, ry0)
            u1, v0 = local(rx1, ry1)
            zlo = min([0.0] + [s["z_far"] for s in sources_meta]) - 1
            zhi = max([z_top] + [s["z_far"] for s in sources_meta]) + 1
            # faces were already clipped in 2D; only vias crossing the edge and
            # copper that fell back to 3D fusing still need a 3D crop
            def crosses(name):         # a STEP solid needs cropping only if it reaches past the region
                for d in groups[name]:
                    bb = occ.getBoundingBox(*d)
                    if bb[0] < u0 or bb[1] < v0 or bb[3] > u1 or bb[4] > v1:
                        return True
                return False
            cut_parts = [n for n in groups if n in part_size and crosses(n)]
            for ref_ in dict.fromkeys(kinds[n]["ref"] for n in cut_parts):
                crossed.add(ref_)
                log(f"warning: {ref_} crosses the edge of the region simulated: only its part inside the region is "
                    "modelled")
            for name in [n for n in groups if n.startswith("via_") or n in fused3d or n in cut_parts]:
                box = occ.addBox(u0, v0, zlo, u1 - u0, v1 - v0, zhi - zlo)
                try:
                    res, _ = occ.intersect(groups[name], [(3, box)], removeObject=True, removeTool=True)
                except Exception:          # noqa: BLE001
                    res = []
                res = [e for e in res if e[0] == 3]
                if res:
                    groups[name] = res
                else:
                    del groups[name]
                if name in part_size:     # (the damage check compares with what the crop left)
                    occ.synchronize()
                    kinds[name]["pre_volume"] = sum(occ.getMass(*e) for e in res)
                    if not res:
                        part_size.pop(name)
                        log(f"note: {kinds[name]['ref']}: solid '{kinds[name].get('solid_name')}' lies outside the "
                            "region simulated; left out")
            occ.synchronize()
            log(f"cropped to region x {rx0}..{rx1}, y {ry0}..{ry1} mm")

        # ---- fragment: one conformal model, later groups win overlaps ---------------
        order = [k for k in groups if k.startswith("diel_")] + \
                [k for k in groups if k.startswith("via_")] + \
                [k for k in groups if k.startswith("cu_")] + \
                [k for k in groups if k.startswith("att_")] + \
                [k for k in groups if k.startswith("src_")]
        obj = [e for k in order for e in groups[k]]
        # OpenCASCADE's own switches (experiments: KT_OCC_PARALLEL, KT_OCC_SIMPLIFY)
        if os.environ.get("KT_OCC_PARALLEL"):
            gmsh.option.setNumber("General.NumThreads", gmsh_threads())
            gmsh.option.setNumber("Geometry.OCCParallel", int(os.environ["KT_OCC_PARALLEL"]))
        if os.environ.get("KT_OCC_SIMPLIFY") is not None:
            gmsh.option.setNumber("Geometry.OCCBooleanSimplify", int(os.environ["KT_OCC_SIMPLIFY"]))
        log(f"fragmenting {len(obj)} solids ...")
        t_frag = time.time()
        _, mapping = occ.fragment(obj, [])
        occ.synchronize()
        log("fragment done")
        if os.environ.get("KT_DEBUG"):
            import collections
            for d, v in gmsh.model.getEntities(3):
                b = gmsh.model.getBoundary([(3, v)], oriented=False, combined=False)
                c = collections.Counter(t for _, t in b)
                for t, n in c.items():
                    if n > 1:
                        bb = gmsh.model.getBoundingBox(2, t)
                        log(f"DEBUG face {t} appears {n}x in volume {v}: bbox {[round(x, 4) for x in bb]}")
            for d, v in gmsh.model.getEntities(3):
                m = occ.getMass(3, v)
                bb = gmsh.model.getBoundingBox(3, v)
                ext = min(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
                if m < 1e-6 or ext < 1e-4:
                    log(f"DEBUG tiny volume {v} ({owner.get(v, '?') if 'owner' in dir() else '?'}): mass {m:.3g} mm3, bbox {[round(x, 4) for x in bb]}")
            for d, sface in gmsh.model.getEntities(2):
                up, _ = gmsh.model.getAdjacencies(2, sface)
                if len(up) == 0 or len(up) > 2:
                    bb = gmsh.model.getBoundingBox(2, sface)
                    log(f"DEBUG face {sface} has {len(up)} volumes: bbox {[round(x, 4) for x in bb]}")
        if os.environ.get("KT_STOP_AFTER") == "fragment_raw":
            gmsh.write(str(out / "debug_geometry.brep"))
            gmsh.finalize()
            raise SystemExit("stopped after fragment (KT_STOP_AFTER)")
        owner: dict[int, str] = {}
        pieces_of: dict[str, set] = {}        # every piece each group's solids became (shared ones included)
        i = 0
        for k in order:
            for _ in groups[k]:
                for e in mapping[i]:
                    if e[0] == 3:
                        owner[e[1]] = k
                        pieces_of.setdefault(k, set()).add(e[1])
                i += 1
        if os.environ.get("KT_STOP_AFTER") == "fragment_stats":
            vol_by = {}
            for t, k in owner.items():
                g = k.split("_")[0] if k.startswith(("via_", "src_", "att_")) else k
                vol_by.setdefault(g, [0, 0.0])
                vol_by[g][0] += 1
                vol_by[g][1] += occ.getMass(3, t)
            stats = dict(fragment_s=round(time.time() - t_frag, 1), solids_in=len(obj),
                         volumes=len(gmsh.model.getEntities(3)), faces=len(gmsh.model.getEntities(2)),
                         curves=len(gmsh.model.getEntities(1)), groups=vol_by,
                         build_s=round(time.time() - t_start, 1))
            (out / "fragment_stats.json").write_text(json.dumps(stats, indent=1))
            log(f"fragment stats: {stats['fragment_s']} s, {stats['volumes']} volumes, {stats['faces']} faces")
            gmsh.finalize()
            raise SystemExit(0)
        if part_size:
            # A STEP solid is damaged if its pieces no longer add up to its volume
            # (the boolean failed on it). Pieces it shares with another solid
            # (solids drawn overlapping, e.g. IHLP terminals reaching into the
            # body) are fine: the overlap goes to the later group.
            for k in part_size:
                pre = kinds[k]["pre_volume"]
                got = sum(occ.getMass(3, t) for t in pieces_of.get(k, ()))
                if pre > 0 and got < 0.99 * pre:
                    gmsh.finalize()
                    raise RuntimeError(
                        f"{kinds[k]['ref']}: solid '{kinds[k]['solid_name']}' was damaged when merging it with the board "
                        f"({got:.3g} of {pre:.3g} mm3 left). This happens with solids that touch others only "
                        "along curved faces. Leave out the solid it touches, or the solid itself (Part models step).")
                kept = sum(occ.getMass(3, t) for t, kk in owner.items() if kk == k)
                if pre > 0 and kept < 0.99 * pre:
                    others = sorted({kinds[owner[t]].get("solid_name") or owner[t]
                                     for t in pieces_of.get(k, ()) if owner.get(t) != k})
                    log(f"note: {kinds[k]['ref']}: {pre - kept:.3g} mm3 of '{kinds[k]['solid_name']}' overlaps "
                        f"{', '.join(others) or 'another body'} in the model; the overlap belongs to the latter")
            _drop_floating(gmsh, owner, kinds, proj, log, crossed)
        _check_box_sources(gmsh, owner, kinds)
        _save_geometry(gmsh, out, gkey, owner, kinds, sources_meta, via_meta, log)
        # mesh the geometry as read back from the file, exactly like a build
        # from the cache: one path for both (and a fresh build meshing the
        # model straight after the fragment crashed inside Gmsh now and then)
        if _use_cache and (out / "geometry.json").exists():
            gmsh.clear()
            gmsh.model.add("board")
            again = _load_geometry(gmsh, out, gkey, log)
            if again is None:
                gmsh.finalize()
                for f in ("geometry.brep", "geometry.json"):
                    (out / f).unlink(missing_ok=True)
                log("note: the geometry could not be read back; building once more without the cache")
                return build(proj, out_dir, _log, mesh_override, size_map, adapt, _use_cache=False)
            owner = again[0]
    if part_size:
        # tight bounding boxes for curved STEP faces (the default ones are
        # loose). Only now: with this on, affineTransform crashes (Gmsh 4.15).
        gmsh.option.setNumber("Geometry.OCCBoundsUseStl", 1)
    vol_groups: dict[str, list] = {}
    for tag, k in owner.items():
        vol_groups.setdefault(k, []).append(tag)
    volumes = {}
    for k, tags in vol_groups.items():
        gmsh.model.addPhysicalGroup(3, tags, name=k)
        volumes[k] = dict(kinds[k], volume_mm3=sum(occ.getMass(3, t) for t in tags))

    # ---- classify exposed surfaces ----------------------------------------------
    edge_loops = [[local(*p) for p in l] for l in board.outline]
    if region:
        u0, v1 = local(rx0, ry0)
        u1, v0 = local(rx1, ry1)
        edge_loops.append([(u0, v0), (u1, v0), (u1, v1), (u0, v1)])
    segs = [(l[j], l[(j + 1) % len(l)]) for l in edge_loops for j in range(len(l))]
    src_far = {g: s["z_far"] for s in sources_meta for g in (s.get("groups") or [s["group"]])}
    src_side = {g: s.get("side", "top") for s in sources_meta for g in (s.get("groups") or [s["group"]])}
    surf_groups: dict[str, list] = {}
    for _, s in gmsh.model.getEntities(2):
        up, _down = gmsh.model.getAdjacencies(2, s)
        up = [v for v in up if v in owner]
        if len(up) != 1:
            continue
        k = owner[up[0]]
        bb = gmsh.model.getBoundingBox(2, s)
        horiz = abs(bb[5] - bb[2]) < 1e-6
        zc = (bb[2] + bb[5]) / 2
        if k.startswith(("src_", "att_")):
            ref = P.safe(kinds[k]["ref"])
            g = f"src_{ref}_sides"
            # a part's top: a flat face looking away from the board (the part below it), at
            # any height; or, failing that test, the flat face at its far end. Bounding boxes
            # are padded by the model's tolerance (5 µm on some STEP models), so "flat" and
            # "at the far end" by bounding box alone missed the tops of e.g. the TDSON-8 parts
            if k.startswith("src_") and (_faces_away(gmsh, s, up[0], src_side.get(k, "top"))
                                         or (abs(bb[5] - bb[2]) < 1e-4 and abs(zc - src_far[k]) < 1e-4)):
                g = f"src_{ref}_top"
        else:
            pc = ((bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2)
            if not horiz and min(_seg_dist(pc, a, b) for a, b in segs) < 5e-3:
                g = "edges"
            elif zc < z_mid:
                g = "bottom_cu" if horiz and k.startswith(("cu_", "via_")) else "bottom_bare"
            else:
                g = "top_cu" if horiz and k.startswith(("cu_", "via_")) else "top_bare"
        surf_groups.setdefault(g, []).append(s)
    # faces that should have been merged by the fragment but were not show up
    # as pairs of 'exposed' faces with the same bounding box
    seen, dups = {}, []
    for g, tags in surf_groups.items():
        for t in tags:
            bb = gmsh.model.getBoundingBox(2, t)
            key = tuple(round(v, 4) for v in bb)
            if key in seen:
                dups.append((seen[key], t, bb))
            else:
                seen[key] = t
    if dups:
        locs = "; ".join(f"x {(b[0] + b[3]) / 2 + cx:.3f}, y {cy - (b[1] + b[4]) / 2:.3f}, z {(b[2] + b[5]) / 2:.3f}"
                         for _, _, b in dups[:5])
        log(f"warning: {len(dups)} pairs of coincident unmerged faces (non-conformal geometry), e.g. at {locs}")
        dup_info = [dict(faces=[a, b], bbox=bb) for a, b, bb in dups[:50]]
    else:
        dup_info = []
    surfaces = {}
    for g, tags in sorted(surf_groups.items()):
        gmsh.model.addPhysicalGroup(2, tags, name=g)
        surfaces[g] = dict(area_mm2=sum(occ.getMass(2, t) for t in tags), count=len(tags))
    log("surfaces: " + ", ".join(f"{g} ({v['area_mm2']:.2f} mm2)" for g, v in surfaces.items()))
    if os.environ.get("KT_STOP_AFTER") == "fragment":
        gmsh.write(str(out / "debug_geometry.brep"))
        (out / "debug_dups.json").write_text(json.dumps(dup_info, indent=1))
        gmsh.finalize()
        raise SystemExit("stopped after surface classification (KT_STOP_AFTER)")

    # ---- mesh sizes ---------------------------------------------------------------
    fine, size_cu, size_max = mesh["fine"], mesh["copper"], mesh["max"]
    # inside heat-source bodies and attach layers; unset = as before: fine at
    # the bodies' surfaces, growing inside them like on the board
    size_src = float(mesh["source"]) if mesh.get("source") else None
    src_vols = [t for t, k in owner.items() if k.startswith(("src_", "att_")) and k not in part_size]
    src_surfs = sorted({s for v in src_vols for s in gmsh.model.getAdjacencies(3, v)[1]})
    fields = []
    board_vols = [t for t, k in owner.items() if not k.startswith(("src_", "att_"))]
    if per_part:
        # each heat source: its own near size on the board next to it, its own
        # size inside a box body, its near size in its attach / solder layer
        by_ref: dict[str, list] = {}
        for t, k in owner.items():
            if k.startswith(("src_", "att_")) and kinds.get(k, {}).get("ref") in per_part:
                by_ref.setdefault(kinds[k]["ref"], []).append((t, k))
        for ref_, vk in by_ref.items():
            ps = per_part[ref_]
            surfs = sorted({f for t, _ in vk for f in gmsh.model.getAdjacencies(3, t)[1]})
            if surfs and board_vols:
                fd_ = gmsh.model.mesh.field.add("Distance")
                gmsh.model.mesh.field.setNumbers(fd_, "SurfacesList", surfs)
                ft_ = gmsh.model.mesh.field.add("Threshold")
                gmsh.model.mesh.field.setNumber(ft_, "InField", fd_)
                gmsh.model.mesh.field.setNumber(ft_, "SizeMin", ps["near"])
                gmsh.model.mesh.field.setNumber(ft_, "SizeMax", size_max)
                gmsh.model.mesh.field.setNumber(ft_, "DistMin", 2 * ps["near"])
                gmsh.model.mesh.field.setNumber(ft_, "DistMax", 2 * ps["near"] + 5 * size_max)
                fr_ = gmsh.model.mesh.field.add("Restrict")
                gmsh.model.mesh.field.setNumber(fr_, "InField", ft_)
                gmsh.model.mesh.field.setNumbers(fr_, "VolumesList", board_vols)
                gmsh.model.mesh.field.setNumber(fr_, "IncludeBoundary", 1)
                fields.append(fr_)
            for size_, tags_ in ((ps["inside"], [t for t, k in vk if k.startswith("src_") and k not in part_size]),
                                 (min(ps["near"], size_cu), [t for t, k in vk if k.startswith("att_")])):
                if size_ and tags_:
                    fc_ = gmsh.model.mesh.field.add("Constant")
                    gmsh.model.mesh.field.setNumber(fc_, "VIn", size_)
                    gmsh.model.mesh.field.setNumber(fc_, "VOut", size_max)
                    gmsh.model.mesh.field.setNumber(fc_, "IncludeBoundary", 1)
                    gmsh.model.mesh.field.setNumbers(fc_, "VolumesList", tags_)
                    fields.append(fc_)
    elif src_surfs:
        # "near heat sources": fine on the board next to the bodies, growing to
        # max; restricted to the board, so the bodies keep their own size
        f1 = gmsh.model.mesh.field.add("Distance")
        gmsh.model.mesh.field.setNumbers(f1, "SurfacesList", src_surfs)
        f2 = gmsh.model.mesh.field.add("Threshold")
        gmsh.model.mesh.field.setNumber(f2, "InField", f1)
        gmsh.model.mesh.field.setNumber(f2, "SizeMin", fine)
        gmsh.model.mesh.field.setNumber(f2, "SizeMax", size_max)
        gmsh.model.mesh.field.setNumber(f2, "DistMin", 2 * fine)
        gmsh.model.mesh.field.setNumber(f2, "DistMax", 2 * fine + 5 * size_max)
        board_vols = [t for t, k in owner.items() if not k.startswith(("src_", "att_"))]
        if size_src is None:
            fields.append(f2)
        elif board_vols:
            f2r = gmsh.model.mesh.field.add("Restrict")
            gmsh.model.mesh.field.setNumber(f2r, "InField", f2)
            gmsh.model.mesh.field.setNumbers(f2r, "VolumesList", board_vols)
            gmsh.model.mesh.field.setNumber(f2r, "IncludeBoundary", 1)
            fields.append(f2r)
    # pad edges under the heat sources: the copper under a part is nearly
    # isothermal, and the laminate elements sharing nodes with its edge carry
    # that temperature one element past the pad, so the board under a small
    # part on its own copper read 4-13 % cool (analytic verification study).
    # A fine size along the edges of the outer copper under and next to each
    # source fixes the spreading at its root.
    edge_fields, edge_txt = _pad_edge_fields(gmsh, owner, sources_meta, levels, per_part, fine, size_max,
                                             board_vols, mesh)
    fields += edge_fields
    # "in heat sources": one size inside the bodies and attach layers
    if src_vols and size_src is not None and not per_part:
        f6 = gmsh.model.mesh.field.add("Constant")
        gmsh.model.mesh.field.setNumber(f6, "VIn", size_src)
        gmsh.model.mesh.field.setNumber(f6, "VOut", size_max)
        gmsh.model.mesh.field.setNumber(f6, "IncludeBoundary", 1)
        gmsh.model.mesh.field.setNumbers(f6, "VolumesList", src_vols)
        fields.append(f6)
    cu_vols = [t for t, k in owner.items() if k.startswith(("cu_", "via_"))]
    # graded copper: the copper size near the heat sources, growing to
    # copper_far away from them (most of the copper, and the dielectric it
    # bounds, carries almost no temperature change: one size everywhere put
    # 45 % of the 4-layer buck DC-DC board tets in copper)
    size_cu_far = max(size_cu, float(mesh.get("copper_far") or 0) or size_cu)
    g_near, g_far = (mesh.get("grade_mm") or [3.0, 15.0])[:2]
    heat_surfs = sorted({f for t, k in owner.items() if k.startswith(("src_", "att_"))
                         for f in gmsh.model.getAdjacencies(3, t)[1]}) if size_cu_far > size_cu else []
    if cu_vols and heat_surfs:
        fd = gmsh.model.mesh.field.add("Distance")
        gmsh.model.mesh.field.setNumbers(fd, "SurfacesList", heat_surfs)
        ft = gmsh.model.mesh.field.add("Threshold")
        gmsh.model.mesh.field.setNumber(ft, "InField", fd)
        gmsh.model.mesh.field.setNumber(ft, "SizeMin", size_cu)
        gmsh.model.mesh.field.setNumber(ft, "SizeMax", size_cu_far)
        gmsh.model.mesh.field.setNumber(ft, "DistMin", float(g_near))
        gmsh.model.mesh.field.setNumber(ft, "DistMax", max(float(g_far), float(g_near) + 1e-3))
        fr = gmsh.model.mesh.field.add("Restrict")
        gmsh.model.mesh.field.setNumber(fr, "InField", ft)
        gmsh.model.mesh.field.setNumbers(fr, "VolumesList", cu_vols)
        gmsh.model.mesh.field.setNumber(fr, "IncludeBoundary", 1)
        fields.append(fr)
    elif cu_vols:
        f3 = gmsh.model.mesh.field.add("Constant")
        gmsh.model.mesh.field.setNumber(f3, "VIn", size_cu)
        gmsh.model.mesh.field.setNumber(f3, "VOut", size_max)
        gmsh.model.mesh.field.setNumbers(f3, "VolumesList", cu_vols)
        fields.append(f3)
    part_fields = []
    for k, size in part_size.items():         # STEP solids: their own size
        tags = [t for t, kk in owner.items() if kk == k]
        if tags:
            f5 = gmsh.model.mesh.field.add("Constant")
            gmsh.model.mesh.field.setNumber(f5, "VIn", size)
            gmsh.model.mesh.field.setNumber(f5, "VOut", size_max)
            gmsh.model.mesh.field.setNumber(f5, "IncludeBoundary", 1)
            gmsh.model.mesh.field.setNumbers(f5, "VolumesList", tags)
            fields.append(f5)
            part_fields.append(f5)
    if size_map is not None:
        # adaptive pass: sizes from the error estimate on the previous mesh,
        # as a background view (all x, then all y, then all z of each tet's
        # corners, then its 4 nodal sizes); STEP solids still no coarser than
        # their own size
        import numpy as _np
        X_, T_, h_ = _np.asarray(size_map["X"]), _np.asarray(size_map["T"]), _np.asarray(size_map["h"])
        P4 = X_[T_]
        data = _np.hstack([P4.transpose(0, 2, 1).reshape(len(T_), 12), h_[T_]]).ravel()
        vtag = gmsh.view.add("adaptive sizes")
        gmsh.view.addListData(vtag, "SS", len(T_), data)
        fv = gmsh.model.mesh.field.add("PostView")
        gmsh.model.mesh.field.setNumber(fv, "ViewTag", vtag)
        fields = [fv] + part_fields + edge_fields     # (pad edges stay fine)
    if fields:
        f4 = gmsh.model.mesh.field.add("Min")
        gmsh.model.mesh.field.setNumbers(f4, "FieldsList", fields)
        gmsh.model.mesh.field.setAsBackgroundMesh(f4)
    gmsh.option.setNumber("Mesh.MeshSizeMax", size_max)
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
    # curvature sizing for the STEP models' curved faces (KiCad's copper has
    # arcs too, but the copper size already resolves pad and track corners)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 8 if part_size else 0)
    if part_size:
        # without a minimum, curvature sizing explodes on tiny spline details
        fine_ = min(v["near"] for v in per_part.values()) if per_part else fine
        gmsh.option.setNumber("Mesh.MeshSizeMin", min(fine_, 0.5 * min(part_size.values())))
    gmsh.option.setNumber("Mesh.Algorithm", int(os.environ.get("KT_ALGO2D") or 6))
    gmsh.option.setNumber("General.NumThreads", gmsh_threads())
    gmsh.option.setNumber("General.Verbosity", 1 if os.environ.get("KITHERM_QUIET") else 3)
    cu_txt = (f"{size_cu:g}..{size_cu_far:g} (graded {float(g_near):g}-{float(g_far):g} mm from the heat sources)"
              if heat_surfs and cu_vols else f"{size_cu:g}")
    if size_map is not None:
        log(f"element sizes: from the error estimate on the previous mesh ({len(size_map['T'])} tets), "
            f"{float(_np.percentile(h_, 5)):.3g}..{float(_np.percentile(h_, 95)):.3g} mm (5-95 %), max {size_max:g}")
    elif per_part:
        def _pp(r, v):
            ins = (f"inside {v['inside']:g}" if v["inside"] else
                   "inside " + "/".join(sorted({f"{part_size[k]:g}" for k in part_size if kinds[k].get("ref") == r})))
            return f"{r} near {v['near']:g} {ins}"
        log("element sizes per part (mm): " + ", ".join(_pp(r, v) for r, v in per_part.items()
                                                      if any(kd.get("ref") == r for kd in kinds.values()))
            + f"; copper {cu_txt}, max {size_max:g}" + (f"; {edge_txt}" if edge_txt else ""))
    else:
        log(f"element sizes: in heat sources {f'{size_src:g} mm' if size_src else 'as near them'}, near them {fine:g}, "
            f"copper {cu_txt}, max {size_max:g}" + (f"; {edge_txt}" if edge_txt else ""))
    log(f"geometry ready in {time.time() - t_start:.0f} s; meshing surfaces ...")
    t_mesh = time.time()
    try:
        gmsh.model.mesh.generate(2)
    except Exception as e:     # noqa: BLE001
        bad = []
        for _, f in gmsh.model.getEntities(2):
            if not sum(len(t) for t in gmsh.model.mesh.getElements(2, f)[1]):
                up, _ = gmsh.model.getAdjacencies(2, f)
                bad += [owner.get(v, "?") for v in up]
                if len(bad) <= 6:
                    bb = gmsh.model.getBoundingBox(2, f)
                    log(f"unmeshed face {f} ({gmsh.model.getType(2, f)}) of {[owner.get(v, '?') for v in up]} near "
                        f"x {(bb[0] + bb[3]) / 2 + cx:.3f}, y {cy - (bb[1] + bb[4]) / 2:.3f}, z {bb[2]:.3f}..{bb[5]:.3f}; "
                        "edges: " + ", ".join(f"{gmsh.model.getType(1, abs(c))} {occ.getMass(1, abs(c)):.3g}"
                                              for _, c in gmsh.model.getBoundary([(2, f)], oriented=False)))
        names = sorted(set(bad))
        parts = [f"{kinds[k]['ref']} '{kinds[k].get('solid_name', k)}'" for k in names if k in kinds and kinds[k].get("solid")]
        gmsh.finalize()
        raise RuntimeError(f"Gmsh could not mesh the surfaces ({e}). Faces left unmeshed belong to: "
                           f"{', '.join(parts or names[:8])}. For a 3D part model: leave out that solid, try another "
                           "STEP model, or use the box instead.")
    n_tri = sum(len(t) for t in gmsh.model.mesh.getElements(2)[1])
    log(f"surface mesh: {n_tri} triangles in {time.time() - t_mesh:.0f} s; meshing volume ...")

    def n_tets():
        return sum(len(t) for t in gmsh.model.mesh.getElements(3)[1])
    import re as _re
    gmsh.logger.start()

    def named_surfaces(msgs):
        """The surfaces Gmsh names in "... (overlapping facets) on surface A
        surface B": where they are, how thin, and what they bound."""
        tags = []
        for m in msgs:
            for mm in _re.finditer(r"surface (\d+)(?: and|,)? surface (\d+)|surfaces? (\d+) and (\d+)", m):
                for t in mm.groups():
                    if t and int(t) not in tags:
                        tags.append(int(t))
        have = {t for _, t in gmsh.model.getEntities(2)}
        if region:
            ru0, rv1 = local(rx0, ry0)
            ru1, rv0 = local(rx1, ry1)
        for f in tags[:4]:
            if f not in have:
                continue
            try:
                bb = gmsh.model.getBoundingBox(2, f)
                ext = [bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]]
                vols = gmsh.model.getAdjacencies(2, f)[0]
                desc = [f"{kinds[k]['ref']} '{kinds[k].get('solid_name', k)}'" if k in kinds and kinds[k].get("solid")
                        else k for k in (owner.get(v, "?") for v in vols)]
                planar = sorted(e for e in ext if e > 1e-9)
                thin = planar[0] if planar else 0.0
                msg = (f"surface {f}: x {bb[0] + cx:.4f}..{bb[3] + cx:.4f}, y {cy - bb[4]:.4f}..{cy - bb[1]:.4f} mm "
                       f"(KiCad coords), z {bb[2]:.3f}..{bb[5]:.3f} mm, {1000 * ext[0]:.1f} x {1000 * ext[1]:.1f} x "
                       f"{1000 * ext[2]:.1f} um, area {occ.getMass(2, f):.3g} mm2; it bounds: {', '.join(desc) or 'nothing'}")
                if thin < 5e-3:
                    msg += f". Only {1000 * thin:.2f} um wide"
                    if region:
                        for nm, val, lo, hi in (("x", ru0, bb[0], bb[3]), ("x", ru1, bb[0], bb[3]),
                                                ("y", rv0, bb[1], bb[4]), ("y", rv1, bb[1], bb[4])):
                            if hi - lo < 5e-3 and min(abs(lo - val), abs(hi - val)) < 5e-3:
                                edge = val + cx if nm == "x" else cy - val
                                msg += (f": a copper edge {1000 * (hi - lo):.2f} um from the region edge {nm} = "
                                        f"{edge:g} mm leaves this sliver; move that region edge by about 0.1 mm")
                                break
                log(msg)
            except Exception as e:     # noqa: BLE001
                log(f"note: could not describe surface {f} ({e})")

    def overlap_hint(extra=()):
        msgs = gmsh.logger.get()
        gmsh.logger.stop()
        gmsh.logger.start()
        named_surfaces(list(msgs) + [str(x) for x in extra])
        pts = []
        for m in msgs:
            mm = _re.search(r"1st: \[(\d+), (\d+), (\d+)\]", m)
            if mm:
                try:
                    xyz = gmsh.model.mesh.getNode(int(mm.group(1)))[0]
                    pts.append(f"x {xyz[0] + cx:.3f}, y {cy - xyz[1]:.3f} mm (KiCad coords), z {xyz[2]:.3f} mm")
                except Exception:      # noqa: BLE001
                    pass
        if pts:
            log("overlapping surface facets near: " + "; ".join(pts[:3]))
        # HXT prints "Found two overlapping facets" straight to stdout, so the
        # logger may not have it: find surfaces that share a triangle directly
        # (two coincident faces the fragment did not merge)
        try:
            seen, dup = {}, {}
            for _, f in gmsh.model.getEntities(2):
                _, _, nodes = gmsh.model.mesh.getElements(2, f)
                for blk in nodes:
                    for k in range(0, len(blk) - 2, 3):
                        key = tuple(sorted(int(n) for n in blk[k:k + 3]))
                        g = seen.setdefault(key, f)
                        if g != f:
                            dup.setdefault(tuple(sorted((g, f))), key)
            for (f1, f2), key in list(dup.items())[:4]:
                xyz = gmsh.model.mesh.getNode(key[0])[0]
                who = sorted({owner.get(v, "?") for f in (f1, f2) for v in gmsh.model.getAdjacencies(2, f)[0]})
                desc = [f"{kinds[k]['ref']} '{kinds[k].get('solid_name', k)}'" if k in kinds and kinds[k].get("solid")
                        else k for k in who]
                log(f"faces {f1} and {f2} lie on top of each other (not merged by the fragment) near x {xyz[0] + cx:.3f}, "
                    f"y {cy - xyz[1]:.3f} mm (KiCad coords), z {xyz[2]:.3f} mm; they bound: {', '.join(desc)}")
                if os.environ.get("KT_DEBUG"):
                    for f in (f1, f2):
                        log(f"DEBUG   face {f} {gmsh.model.getType(2, f)} area {occ.getMass(2, f):.3g} bbox "
                            f"{[round(v, 4) for v in gmsh.model.getBoundingBox(2, f)]} vols "
                            f"{[(int(v), owner.get(v), round(occ.getMass(3, v), 5)) for v in gmsh.model.getAdjacencies(2, f)[0]]} "
                            f"curves {[(gmsh.model.getType(1, abs(c)), round(occ.getMass(1, abs(c)), 4)) for _, c in gmsh.model.getBoundary([(2, f)], oriented=False)]}")
            if len(dup) > 4:
                log(f"... {len(dup)} pairs of coincident faces in all")
        except Exception as e:     # noqa: BLE001
            log(f"note: coincident face check failed ({e})")
    def unmeshed():
        return [v for v in owner if not sum(len(t) for t in gmsh.model.mesh.getElements(3, v)[1])]
    # Delaunay first by default: on the 4-layer buck DC-DC board it meshed in 90 s
    # on one core where HXT took 146 s on 3, and HXT crashed with heap
    # corruption in about 2 of 5 full-board runs (Gmsh 4.15.2). On LibreSolar
    # BMS C1 HXT was 3x faster (162 vs 485 s, Gmsh 4.15.2): Settings ›
    # Meshing (mesh_algo3d) or KT_ALGO3D=hxt puts it first
    # (case_studies/gmsh5_nightly). KT_ALGO3D_RETRY (set by the server /
    # adaptive retries after a crash) swaps the order.
    first = algo3d()
    algos = (ALGO3D[first], ALGO3D["hxt" if first == "delaunay" else "delaunay"])
    if os.environ.get("KT_ALGO3D_RETRY"):
        algos = algos[::-1]
        log(f"volume mesher: {algos[0][1]} first (the other one crashed on the previous attempt)")
    else:
        log(f"volume mesher: {algos[0][1]} ({algos[1][1]} if it fails), Gmsh threads {gmsh_threads()}")
    used_algo = algos[0][0]
    for algo, label in algos:
        used_algo = algo
        gmsh.option.setNumber("Mesh.Algorithm3D", algo)
        raised = []
        try:
            gmsh.model.mesh.generate(3)
        except Exception as e:     # noqa: BLE001
            log(f"{label} volume mesher raised: {e}")
            raised.append(str(e))
        miss = unmeshed() if n_tets() > 0 else []
        if n_tets() > 0 and not miss:
            break
        if miss:
            log(f"{label} left {len(miss)} volume(s) unmeshed ({', '.join(sorted({owner[v] for v in miss}))})")
        overlap_hint(raised)
        if not miss:
            log(f"{label} volume mesher produced no tetrahedra; trying the next one")
        gmsh.model.mesh.clear()
        gmsh.model.mesh.generate(2)
    miss = unmeshed() if n_tets() > 0 else []
    if miss:
        gmsh.finalize()
        raise RuntimeError(
            "Gmsh could not mesh " + ", ".join(sorted({owner[v] for v in miss})) + ". For a 3D part model, try a "
            "smaller element size for the part (Part models step), or leave out solids with very fine detail.")
    if n_tets() == 0:
        if os.environ.get("KT_DEBUG"):
            gmsh.model.mesh.clear()
            gmsh.model.mesh.generate(2)
            gmsh.option.setNumber("Mesh.SaveAll", 1)
            gmsh.write(str(out / "debug_surface.msh"))
            gmsh.write(str(out / "debug_geometry.brep"))
        gmsh.finalize()
        raise RuntimeError(
            "Gmsh could not mesh the volume (usually overlapping or near-touching copper "
            "features). Try: excluding tracks, cropping the region, moving the region's edges away "
            "from copper edges, or a coarser copper size.")
    gmsh.model.mesh.optimize("")
    log(f"volume mesh done in {time.time() - t_mesh:.0f} s")

    # flat (zero-volume) tetrahedra sometimes survive where coplanar faces
    # meet; Elmer reports them as 'Degenerate 3D element'. Try harder to
    # remove them, then report what is left.
    import numpy as _np

    def bad_tets(limit=1e-6):
        out_ = []
        for _, e in gmsh.model.getEntities(3):
            _, tags, nodes = gmsh.model.mesh.getElements(3, e)
            if not len(tags):
                continue
            q = _np.array(gmsh.model.mesh.getElementQualities(tags[0], "minSICN"))
            for i in _np.nonzero(q < limit)[0]:
                out_.append((e, int(tags[0][i]), [int(n) for n in nodes[0][4 * i:4 * i + 4]]))
        return out_
    bad = bad_tets()
    # Re-mesh the volume a different way rather than calling the Netgen
    # optimizer: Netgen crashed (segfault, uncatchable) with some Gmsh builds,
    # e.g. Homebrew's. Set KT_NETGEN=1 to try it anyway.
    # the other volume mesher first, then the same one with 3 % smaller elements
    other = (10, "HXT volume mesher") if used_algo == 1 else (1, "Delaunay volume mesher")
    same = "Delaunay" if used_algo == 1 else "HXT"
    attempts = [(other[1], other[0], 1.0), (f"{same} with 3 % smaller elements", used_algo, 0.97)]
    if os.environ.get("KT_NETGEN") == "1":
        attempts.insert(0, ("Netgen optimizer", None, None))
    for label, algo, factor in attempts:
        if not bad:
            break
        log(f"{len(bad)} degenerate tetrahedra; retrying with the {label} ...")
        try:
            if algo is None:
                gmsh.model.mesh.optimize("Netgen", niter=3)
            else:
                gmsh.model.mesh.clear()
                gmsh.option.setNumber("Mesh.MeshSizeFactor", factor)
                gmsh.option.setNumber("Mesh.Algorithm3D", algo)
                gmsh.model.mesh.generate(3)
                if n_tets() == 0:
                    log(f"  the {label} produced no tetrahedra; going back to the first mesh")
                    gmsh.model.mesh.clear()
                    gmsh.option.setNumber("Mesh.MeshSizeFactor", 1.0)
                    gmsh.option.setNumber("Mesh.Algorithm3D", used_algo)
                    gmsh.model.mesh.generate(3)
                gmsh.model.mesh.optimize("")
        except Exception as e:     # noqa: BLE001
            log(f"  {label} failed: {e}")
        bad = bad_tets()
    if bad:
        where = []
        for e, t, nodes in bad[:5]:
            corners = _np.array([gmsh.model.mesh.getNode(n)[0] for n in nodes])
            c = corners.mean(axis=0)
            where.append(f"{owner.get(e, '?')} at x {c[0] + cx:.3f}, y {cy - c[1]:.3f}, z {c[2]:.3f}")
        log(f"warning: {len(bad)} degenerate (flat) tetrahedra remain: " + "; ".join(where) +
            ". Elmer will report them; they hold no volume, so results are usually unaffected.")
    else:
        log("mesh quality check: no degenerate tetrahedra")

    # volume of each body as meshed: curved STEP faces are approximated by
    # flat facets, so the meshed volume is a little smaller than the CAD one.
    # Heat sources use it, so the power Elmer integrates is exactly P.
    tags_, xyz_, _ = gmsh.model.mesh.getNodes()
    X = _np.asarray(xyz_).reshape(-1, 3)
    order = _np.argsort(tags_)
    st = _np.asarray(tags_)[order]
    for k, v in volumes.items():
        tot = 0.0
        for t in vol_groups.get(k, []):
            if t not in owner:
                continue
            types, _, nodes = gmsh.model.mesh.getElements(3, t)
            for et, nd in zip(types, nodes):
                if et != 4:
                    continue
                idx = order[_np.searchsorted(st, _np.asarray(nd))].reshape(-1, 4)
                P4 = X[idx]
                tot += float(_np.abs(_np.einsum("ij,ij->i", _np.cross(P4[:, 1] - P4[:, 0], P4[:, 2] - P4[:, 0]),
                                               P4[:, 3] - P4[:, 0])).sum() / 6)
        if tot > 0:
            v["cad_volume_mm3"] = v["volume_mm3"]
            v["volume_mm3"] = tot

    gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
    gmsh.option.setNumber("Mesh.Binary", 0)
    gmsh.option.setNumber("Mesh.SaveAll", 0)
    gmsh.write(str(out / "model.msh"))
    ntet = sum(len(t) for t in gmsh.model.mesh.getElements(3)[1])
    if part_size:
        per = {}
        for t, k in owner.items():
            if k in part_size:
                r = kinds[k]["ref"]
                per[r] = per.get(r, 0) + sum(len(x) for x in gmsh.model.mesh.getElements(3, t)[1])
        log("elements in 3D models: " + ", ".join(f"{r} {n}" for r, n in per.items()))
    nnode = len(gmsh.model.mesh.getNodes()[0])
    gmsh.finalize()

    info = dict(
        board=board_file.name, hash=geometry_hash(proj, board_file),
        frame=dict(cx=cx, cy=cy), thickness=z_top, levels=levels,
        top_layer=top_cu, bottom_layer=bot_cu,
        volumes=volumes, surfaces=surfaces, sources=sources_meta,
        nodes=nnode, elements=ntet, mesh={k: v for k, v in mesh.items() if not k.startswith("_")}, region=region,
        part_sizes=per_part or None,
        outline=edge_loops, vias=via_meta, left_out=left_out,
        seconds=round(time.time() - t_start, 1), peak_mem=sysmem.peak_self(),
        adapt=adapt,
    )
    (out / "model.json").write_text(json.dumps(info, indent=1))
    log(f"mesh: {nnode} nodes, {ntet} tetrahedra in {info['seconds']} s, peak memory {sysmem.fmt(info['peak_mem'])} "
        f"-> {out / 'model.msh'}")
    return info
