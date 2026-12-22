# Modified by EasyEDA PowerToys on 2026-12-22 under GPL-3.0-or-later. Use the installed Gmsh module only.
"""Via conductivity from a 2D axisymmetric cell, one cell per via type.

The 3D model builds every via as a solid 8-sided prism of drill area. Its
default conductivity is the area formula (model.via_k_eff). For vias that
formula can't describe well, each via type is solved here as a detailed r-z
cell with Elmer (Axi Symmetric):

  - the plated barrel and its core (air, resin, solder, copper), as axial
    segments: tapered laser microvias with a plated floor, solder wicked into
    part of the hole, thinner plating over the middle, a back-drilled stub
  - the board's copper planes and dielectric layers over the via's span,
    the planes cut at the hole and fused with the barrel
  - a 50 um solder pad (k 58) on the entry side, not drilled
  - resin out to the equal-area cell radius r_c = p / sqrt(pi) of the via
    pitch (one via of a via field: outer radius adiabatic)
  - 1 W into the pad, the far face at a fixed temperature
  -> R_ref = mean T entry - T far side

The same cell with a solid via (0..r_o) is solved for k until R(k) = R_ref
(secant): k_cal, used for that via type's prisms. A via block (via_mode
"blocks") gets k_z such that a homogeneous column (pad, planes, block) has
R_ref.

Validated in case_studies/via_validation (axisym.py): within 1.7 % of a 3D
detailed barrel on 36 via types; the area formula is 11-30 % off for laser
microvias and cannot express wicking, thin plating or back-drilling. For
ordinary through vias the gain is nil, so materials.via_model "auto" (the
default) uses the cell only for blind / micro vias and via types with
options set (materials.via_types).

Results are cached in <out>/via_cells/<key>.json (key: every input of the
cell), so re-solves and sweeps reuse them.
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

VIA_CELL_VERSION = 1
K_LID, T_LID = 58.0, 0.050            # solder pad on the entry side (k, mm)
PITCH_CAP = 3.0                       # an isolated via: cell of 3 mm pitch
K0 = 273.15


@dataclass
class ViaType:
    """One via type as a cell: layers listed from the entry side (z = 0 at the
    far face, so the pad sits on top), the via over its own span."""
    drill: float                       # mm, the KiCad drill (entry diameter)
    plating: float                     # mm
    fill_k: float                      # W/mK of the core (0: open hole, air)
    pitch: float                       # mm, median nearest-neighbour spacing
    k_cu: float
    layers: list                       # [(z0, z1, "cu"|"diel", k)] far face (z=0) to entry side
    span: tuple                        # (z0, z1) of the via (drilled layers)
    kind: str = "through"              # through | blind | micro | buried
    taper_bottom: float = 0.0          # mm, diameter at the far end (0: straight)
    solder_fill: float = 0.0           # 0..1, top (entry) fraction of the hole filled with solder
    plating_mid: float = 0.0           # mm, plating over the middle half (0: uniform)
    backdrill: float = 0.0             # mm removed from the far end
    backdrill_d: float = 0.0           # mm, back-drill diameter (0: drill + 0.1)
    label: str = ""
    volumes: list = field(default_factory=list)   # model volume names of this type
    count: int = 0

    def key(self) -> str:
        d = asdict(self)
        for k in ("label", "volumes", "count"):
            d.pop(k)
        d["v"] = VIA_CELL_VERSION
        return hashlib.sha1(json.dumps(d, sort_keys=True, default=float).encode()).hexdigest()[:16]

    @property
    def options(self) -> bool:
        return bool(self.taper_bottom or self.solder_fill or self.plating_mid or self.backdrill)

    @property
    def r_cell(self) -> float:
        return self.pitch / math.sqrt(math.pi)

    @property
    def H(self) -> float:
        return max(z1 for _, z1, *_ in self.layers)


def k_area(vt: ViaType) -> float:
    from .model import via_k_eff
    return via_k_eff(vt.drill, vt.plating, vt.k_cu, vt.fill_k)


# ------------------------------------------------------------------ geometry
def segments(vt: ViaType) -> list[dict]:
    """Axial pieces of the real via, far end (z0) to entry (z1): r0/r1 outer
    radius at z0/z1, t wall (t >= r: solid copper, 0: no barrel), core k."""
    z0, z1 = vt.span
    r_top = vt.drill / 2
    r_bot = (vt.taper_bottom / 2) if vt.taper_bottom else r_top
    t = min(vt.plating, r_top)
    core = vt.fill_k
    out = []
    zb = z0
    if vt.backdrill > 0:                              # the stub, drilled out (air)
        rb = (vt.backdrill_d or vt.drill + 0.1) / 2
        zb = min(z0 + vt.backdrill, z1 - 1e-3)
        out.append(dict(z0=z0, z1=zb, r0=rb, r1=rb, t=0.0, core=0.0))
    elif vt.kind in ("blind", "micro") and core < 300:   # plated floor on the capture pad
        rf = r_bot + (r_top - r_bot) * t / (z1 - z0)
        out.append(dict(z0=z0, z1=z0 + t, r0=r_bot, r1=rf, t=1.0, core=0.0))
        zb, r_bot = z0 + t, rf

    def rad(z):
        return r_bot + (r_top - r_bot) * (z - zb) / max(z1 - zb, 1e-12)
    cuts = [zb, z1]
    if vt.plating_mid:
        L = z1 - zb
        cuts = sorted(set(cuts + [zb + L / 4, zb + 3 * L / 4]))
    if vt.solder_fill:
        cuts = sorted(set(cuts + [z1 - vt.solder_fill * (z1 - zb)]))
    for a, b in zip(cuts[:-1], cuts[1:]):
        if b - a < 1e-6:
            continue
        mid = (a + b) / 2
        tt = t
        if vt.plating_mid and zb + (z1 - zb) / 4 - 1e-9 <= mid <= zb + 3 * (z1 - zb) / 4 + 1e-9:
            tt = min(vt.plating_mid, r_top)
        kc = 58.0 if (vt.solder_fill and mid >= z1 - vt.solder_fill * (z1 - zb) - 1e-9) else core
        if kc >= 300:                                 # copper-filled: solid copper
            tt = 1.0
        out.append(dict(z0=a, z1=b, r0=rad(a), r1=rad(b), t=tt, core=kc))
    return out


def _layers(vt: ViaType):
    lay = [tuple(l[:4]) for l in vt.layers]
    top = vt.H
    lay.append((top, top + T_LID, "lid", K_LID))
    return lay


def build(vt: ViaType, model: str, msh: Path) -> int:
    """2D r-z model (x = r, y = z) -> msh 2.2. model: 'ref' (the real via) or
    'rod' (a solid cylinder of drill area over the span: the prism in 2D)."""
    import gmsh
    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("viacell")
    occ = gmsh.model.occ
    rc, ro = vt.r_cell, vt.drill / 2
    lay = _layers(vt)

    def poly(pts):
        pp = [occ.addPoint(x, y, 0) for x, y in pts]
        ll = [occ.addLine(pp[k], pp[(k + 1) % len(pp)]) for k in range(len(pp))]
        return occ.addPlaneSurface([occ.addCurveLoop(ll)])
    holes, via = [], []
    if model == "ref":
        for i, sg in enumerate(segments(vt)):
            z0, z1, r0, r1, t = sg["z0"], sg["z1"], sg["r0"], sg["r1"], sg["t"]
            holes.append(poly([(0, z0), (r0, z0), (r1, z1), (0, z1)]))
            if t >= min(r0, r1) - 1e-9:
                via.append((poly([(0, z0), (r0, z0), (r1, z1), (0, z1)]), "barrel"))
            elif t <= 1e-9:
                via.append((poly([(0, z0), (r0, z0), (r1, z1), (0, z1)]), f"core_{i}"))
            else:
                via.append((poly([(r0 - t, z0), (r0, z0), (r1, z1), (r1 - t, z1)]), "barrel"))
                via.append((poly([(0, z0), (r0 - t, z0), (r1 - t, z1), (0, z1)]), f"core_{i}"))
    else:
        zs0, zs1 = vt.span
        holes.append(occ.addRectangle(0, zs0, 0, ro, zs1 - zs0))
        via.append((occ.addRectangle(0, zs0, 0, ro, zs1 - zs0), "via"))
    full = [(occ.addRectangle(0, z0, 0, rc, z1 - z0), f"L{j}") for j, (z0, z1, m, k) in enumerate(lay)]
    keep = [(t, n) for (t, n), l in zip(full, lay) if l[2] == "lid"]
    cutl = [(t, n) for (t, n), l in zip(full, lay) if l[2] != "lid"]
    occ.synchronize()
    _, rmap = occ.cut([(2, t) for t, _ in cutl], [(2, h) for h in holes], removeObject=True, removeTool=True)
    occ.synchronize()
    rects = []
    for (_, n), children in zip(cutl, rmap):
        rects += [(t, n) for d, t in children]
    rects += keep
    objs = rects + via
    _, omap = occ.fragment([(2, t) for t, _ in objs], [])
    occ.synchronize()
    groups: dict[str, list[int]] = {}
    for (_, g), children in zip(objs, omap):
        for d, t in children:
            groups.setdefault(g, []).append(t)
    for g, tags in groups.items():
        pg = gmsh.model.addPhysicalGroup(2, sorted(set(tags)))
        gmsh.model.setPhysicalName(2, pg, g)
    eps = 1e-7
    zt = max(l[1] for l in lay)

    def lines(x0, y0, x1, y1):
        return [t for d, t in gmsh.model.getEntitiesInBoundingBox(x0 - eps, y0 - eps, -eps, x1 + eps, y1 + eps, eps, 1)]
    for g, tags in dict(top=lines(0, zt, rc, zt), bottom=lines(0, 0, rc, 0)).items():
        pg = gmsh.model.addPhysicalGroup(1, tags)
        gmsh.model.setPhysicalName(1, pg, g)
    # sizes as validated: plating / 4 at the via, copper / 4 through each plane
    tcu = min([z1 - z0 for z0, z1, m, k in lay if m == "cu"] or [0.035])
    h_via = (vt.plating / 4 if model == "ref" else vt.drill / 16)
    h_far = min(rc / 25, 0.05)
    F = gmsh.model.mesh.field
    vs = [t for g in groups if g in ("barrel", "via") or g.startswith("core_") for t in groups[g]]
    vl = sorted({t for v in vs for d, t in gmsh.model.getBoundary([(2, v)], oriented=False)})
    fd = F.add("Distance")
    F.setNumbers(fd, "CurvesList", vl)
    F.setNumber(fd, "Sampling", 200)
    ft = F.add("Threshold")
    F.setNumber(ft, "InField", fd)
    F.setNumber(ft, "SizeMin", h_via)
    F.setNumber(ft, "SizeMax", h_far)
    F.setNumber(ft, "DistMin", vt.plating / 2)
    F.setNumber(ft, "DistMax", 2 * vt.drill)
    fc = F.add("Constant")
    F.setNumber(fc, "VIn", tcu / 4)
    F.setNumber(fc, "VOut", 1e9)
    F.setNumbers(fc, "SurfacesList", [t for (g, tags) in groups.items() if g.startswith("L")
                                      and lay[int(g[1:])][2] in ("cu", "lid") for t in tags])
    fm = F.add("Min")
    F.setNumbers(fm, "FieldsList", [ft, fc])
    F.setAsBackgroundMesh(fm)
    for k in ("Mesh.MeshSizeExtendFromBoundary", "Mesh.MeshSizeFromPoints", "Mesh.MeshSizeFromCurvature"):
        gmsh.option.setNumber(k, 0)
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
    gmsh.model.mesh.generate(2)
    ntri = sum(len(x) for x in gmsh.model.mesh.getElements(2)[1])
    gmsh.write(str(msh))
    gmsh.finalize()
    return ntri


def _conductivity(vt: ViaType, name: str, k_rod=None) -> float:
    if name == "via":
        return k_rod
    if name == "barrel":
        return vt.k_cu
    if name.startswith("core_"):
        k = segments(vt)[int(name[5:])]["core"]
        return k if k > 0 else 0.026                  # an open hole: air
    if name.startswith("L"):
        return float(_layers(vt)[int(name[1:])][3])
    raise KeyError(name)


def _solve(vt: ViaType, d: Path, k_rod=None, base=None, engine=None) -> float:
    from . import elmer
    from .results import read_vtu
    bodies, bcs = elmer.read_names(d / "mesh")
    rc = vt.r_cell
    q = 1.0 / (math.pi * rc * rc * 1e-6)
    L = ["Header", '  Mesh DB "." "mesh"', "End", "",
         "Simulation", '  Coordinate System = "Axi Symmetric"', "  Coordinate Scaling = Real 0.001",
         "  Simulation Type = Steady State", "  Steady State Max Iterations = 1", "  Output Intervals = 1", "End", "",
         "Initial Condition 1", f"  Temperature = Real {K0 + 25}", "End", "",
         "Equation 1", "  Active Solvers(1) = 1", "End", ""]
    for n, (name, bid) in enumerate(sorted(bodies.items(), key=lambda x: x[1]), 1):
        L += [f"Material {n}", f"  Heat Conductivity = Real {_conductivity(vt, name, k_rod):.9g}", "  Density = Real 1.0", "End", "",
              f"Body {n}", f"  Target Bodies(1) = {bid}", "  Equation = 1", f"  Material = {n}",
              "  Initial Condition = 1", "End", ""]
    L += ["Boundary Condition 1", f"  Target Boundaries(1) = {bcs['top']}", f"  Heat Flux = Real {q:.9g}", "End", "",
          "Boundary Condition 2", f"  Target Boundaries(1) = {bcs['bottom']}", f"  Temperature = Real {K0 + 25}", "End", "",
          "Solver 1", '  Equation = "Heat Equation"', '  Procedure = "HeatSolve" "HeatSolver"', '  Variable = "Temperature"',
          "  Calculate Loads = Logical True", *elmer.SOLVERS["direct"],
          "  Nonlinear System Max Iterations = 1", "End", "",
          "Solver 2", '  Exec Solver = "After Simulation"', '  Equation = "ResultOutput"',
          '  Procedure = "ResultOutputSolve" "ResultOutputSolver"', '  Output File Name = "case"',
          "  Vtu Format = Logical True", "  Ascii Output = Logical True",
          "  Coordinate Scaling Revert = Logical True", "End", ""]
    (d / "case.sif").write_text("\n".join(L))
    (d / "ELMERSOLVER_STARTINFO").write_text("case.sif\n1\n")
    for v in d.rglob("case*.vtu"):
        v.unlink()
    engine = elmer.solver_engine(engine)    # "own": fem.py solves the axisymmetric cell too
    ok, problem, _ = elmer._run_case(d, engine, lambda m: None, base)
    vtu = sorted(d.rglob("case*.vtu"))
    if not ok or not vtu:
        raise RuntimeError(f"via cell: {'the SPARTA solver' if engine == 'own' else 'ElmerSolver'} failed in {d} "
                           f"({problem or 'no result'}; see solver.log)")
    X, _, _, temp, _, _, _ = read_vtu(vtu[-1])
    temp = temp - K0
    zt = X[:, 1].max()
    top = np.nonzero(np.abs(X[:, 1] - zt) < 1e-6)[0]
    o = np.argsort(X[top, 0])
    r, T = X[top[o], 0], temp[top[o]]
    trap = getattr(np, "trapezoid", None) or np.trapz
    return float(trap(T * r, r) * 2 / (r[-1] ** 2)) - 25.0


def _mesh(vt: ViaType, model: str, d: Path, base=None):
    from . import elmer
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    build(vt, model, d / "cell.msh")
    try:
        elmer.convert_mesh(d, "cell.msh", "mesh", log=lambda m: None, base=base)
    except RuntimeError as e:
        raise RuntimeError(f"via cell: mesh conversion failed in {d}: {e}") from e


def block_kz(vt: ViaType, R_ref: float) -> float:
    """k_z of a homogeneous block (resin + vias) that gives the cell's R_ref,
    the planes and the pad in series (the cell has the p x p cell's area)."""
    A = vt.pitch ** 2 * 1e-6
    t_d = sum(z1 - z0 for z0, z1, m, k in vt.layers if m == "diel") * 1e-3
    R_s = sum((z1 - z0) * 1e-3 / (k * A) for z0, z1, m, k in vt.layers if m == "cu") + T_LID * 1e-3 / (K_LID * A)
    return t_d / max((R_ref - R_s) * A, 1e-30)


def compute(vt: ViaType, cache_dir: Path, base=None, log=print, tol=2e-5, engine=None) -> dict:
    """k_cal (and R_ref, block k_z) of one via type, cached."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = vt.key()
    f = cache_dir / f"{key}.json"
    if f.exists():
        try:
            return json.loads(f.read_text())
        except json.JSONDecodeError:
            pass
    t0 = time.time()
    work = cache_dir / key
    _mesh(vt, "ref", work / "ref", base)
    R_ref = _solve(vt, work / "ref", base=base, engine=engine)
    _mesh(vt, "rod", work / "rod", base)
    ka = k_area(vt) or 1.0
    k0, k1 = ka, ka * 1.05
    r0, r1 = _solve(vt, work / "rod", k0, base, engine), _solve(vt, work / "rod", k1, base, engine)
    n = 2
    for _ in range(12):
        if abs(r1 - R_ref) / R_ref < tol:
            break
        x0, x1 = 1 / k0, 1 / k1                     # R is close to linear in 1/k
        x2 = x1 + (R_ref - r1) * (x1 - x0) / (r1 - r0)
        if x2 <= 0:
            x2 = x1 / 2
        k0, r0, k1 = k1, r1, 1 / x2
        r1 = _solve(vt, work / "rod", k1, base, engine)
        n += 1
    res = dict(key=key, k_cal=k1, k_area=ka, R_ref=R_ref, R_rod_area=None, kz_block=block_kz(vt, R_ref),
               solves=n, seconds=round(time.time() - t0, 1), version=VIA_CELL_VERSION, type=_describe(vt))
    f.write_text(json.dumps(res, indent=1))
    shutil.rmtree(work, ignore_errors=True)            # keep the result only
    log(f"via cell {vt.label or key}: k_cal {k1:.1f} W/mK (area formula {ka:.1f}, {100 * (k1 / ka - 1):+.1f} %), {res['seconds']:.0f} s")
    return res


def cached(vt: ViaType, cache_dir: Path) -> dict | None:
    f = Path(cache_dir) / f"{vt.key()}.json"
    try:
        return json.loads(f.read_text()) if f.exists() else None
    except json.JSONDecodeError:
        return None


def _describe(vt: ViaType) -> dict:
    d = asdict(vt)
    d.pop("volumes")
    return d


# ------------------------------------------------------------------ via types of a board
def _median_pitch(pts) -> float:
    if len(pts) < 2:
        return PITCH_CAP
    xy = np.asarray(pts, dtype=float)
    dist = np.sqrt(((xy[:, None, :] - xy[None, :, :]) ** 2).sum(-1))
    np.fill_diagonal(dist, np.inf)
    return float(min(np.median(dist.min(axis=1)), PITCH_CAP))


def type_key(drill: float, z0: float, z1: float, through: bool) -> str:
    """The key of a via type in materials.via_types: "<drill>" for a through
    via, "<drill>@<z0>-<z1>" (mm, board z) otherwise."""
    return f"{drill:g}" if through else f"{drill:g}@{z0:.4g}-{z1:.4g}"


def _kind(levels_cu, z0, z1, H):
    """through / blind / buried / micro from the span between the outer lands."""
    lo = abs(z0 - levels_cu[0][1]) < 1e-6           # starts on the bottom copper
    hi = abs(z1 - levels_cu[-1][0]) < 1e-6          # ends on the top copper
    inner = sum(1 for a, b in levels_cu if a > z0 + 1e-9 and b < z1 - 1e-9)
    if lo and hi:
        return "through"
    if inner == 0 and (lo or hi):
        return "micro"
    return "blind" if (lo or hi) else "buried"


def via_types(levels: list, holes: list, proj: dict, groups: dict | None = None) -> list[ViaType]:
    """Via types of a board.
    levels: model.json "levels" (name, type, z0, z1; bottom to top);
    holes: [(x, y, drill, z0, z1)] (model.json "vias": z0/z1 the dielectric
    between the outer lands); groups: {volume name: kinds entry} to map each
    type to its model volumes."""
    mat = proj["materials"]
    over = mat.get("via_types") or {}
    cu = [(l["z0"], l["z1"]) for l in levels if l["type"] == "copper"]
    H = levels[-1]["z1"]
    by: dict = {}
    for x, y, d, z0, z1 in holes:
        by.setdefault((round(d, 4), round(z0, 5), round(z1, 5)), []).append((x, y))
    out = []
    for (d, z0, z1), pts in sorted(by.items()):
        kind = _kind(cu, z0, z1, H)
        # the cell: from the far land to the entry land; entry = the outer
        # side the via reaches (top for through and buried)
        c_lo = max((c for c in cu if c[1] <= z0 + 1e-6), key=lambda c: c[1])
        c_hi = min((c for c in cu if c[0] >= z1 - 1e-6), key=lambda c: c[0])
        flip = kind in ("blind", "micro") and abs(z0 - cu[0][1]) < 1e-6 and not abs(z1 - cu[-1][0]) < 1e-6
        lay = []
        for l in levels:
            a, b = max(l["z0"], c_lo[0]), min(l["z1"], c_hi[1])
            if b - a <= 1e-9:
                continue
            if l["type"] == "copper":
                lay.append((a, b, "cu", float(mat["copper_k"])))
            else:
                lay.append((a, b, "diel", float((mat.get("dielectric_k") or {}).get(l["name"], 0.3))))
        base = c_lo[0]
        lay = [(a - base, b - base, m, k) for a, b, m, k in lay]
        # drilled layers: both lands for through and buried vias; a blind or
        # micro via stops on its capture pad (the far land is not drilled)
        if kind in ("blind", "micro") and not flip:
            span = (c_lo[1] - base, c_hi[1] - base)
        elif kind in ("blind", "micro"):
            span = (c_lo[0] - base, c_hi[0] - base)
        else:
            span = (c_lo[0] - base, c_hi[1] - base)
        if flip:                                          # entry at the bottom: mirror the stack
            Hc = lay[-1][1]
            lay = [(Hc - b, Hc - a, m, k) for a, b, m, k in reversed(lay)]
            span = (Hc - span[1], Hc - span[0])
        through = kind == "through"
        key = type_key(d, z0, z1, through)
        o = over.get(key) or {}
        vt = ViaType(drill=d, plating=float(mat.get("via_plating", 0.025)), fill_k=float(mat.get("via_fill_k", 0) or 0),
                     pitch=round(max(_median_pitch(pts), 1.5 * d), 4), k_cu=float(mat["copper_k"]),
                     layers=[(round(a, 6), round(b, 6), m, k) for a, b, m, k in lay],
                     span=(round(span[0], 6), round(span[1], 6)), kind=kind,
                     taper_bottom=float(o.get("taper_bottom") or 0), solder_fill=float(o.get("solder_fill") or 0),
                     plating_mid=float(o.get("plating_mid") or 0), backdrill=float(o.get("backdrill") or 0),
                     backdrill_d=float(o.get("backdrill_d") or 0), label=key, count=len(pts))
        if groups:
            vt.volumes = [n for n, k in groups.items() if k.get("kind") == "via" and not k.get("pth")
                          and abs(k.get("drill", -1) - d) < 1e-4
                          and abs(k.get("z0", z0) - z0) < 1e-5 and abs(k.get("z1", z1) - z1) < 1e-5]
        out.append(vt)
    return out


def use_cell(vt: ViaType, mode: str) -> bool:
    """Does this via type get the 2D cell? auto: blind / micro / buried vias
    and any type with options; 2d: all; area: none."""
    if mode == "area":
        return False
    if mode == "2d":
        return True
    return vt.kind != "through" or vt.options


def model_types(info: dict, proj: dict) -> list[ViaType]:
    """Via types of a built model (model.json)."""
    return via_types(info["levels"], info.get("vias") or [], proj, info.get("volumes"))


def resolve(proj: dict, info: dict, out: Path, log=print, base=None, engine=None) -> dict:
    """{volume name: k (W/mK) or (kx, ky, kz)} for the via volumes that do
    not use the area formula, plus "_types" (a summary for results). Explicit
    materials.via_k entries win; via blocks get k_z from the cell unless
    via_model is "area" (then the closed form in elmer.body_conductivity)."""
    from .model import via_block_k
    mat = proj["materials"]
    mode = mat.get("via_model") or "auto"
    explicit = {float(k): float(v) for k, v in (mat.get("via_k") or {}).items()}
    vols = info.get("volumes") or {}
    has_blocks = any(v.get("block") for v in vols.values())
    types = model_types(info, proj)
    res, summary = {}, []
    for vt in types:
        is_block = any(vols.get(n, {}).get("block") for n in vt.volumes)
        expl = next((k for d, k in explicit.items() if abs(d - vt.drill) < 1e-4), None)
        want = expl is None and (use_cell(vt, mode) or (is_block and mode != "area"))
        row = dict(type=vt.label, drill=vt.drill, kind=vt.kind, count=vt.count, pitch=vt.pitch,
                   k_area=k_area(vt), model="area formula")
        if expl is not None:
            row.update(model="materials.via_k", k=expl)
        elif want:
            r = compute(vt, Path(out) / "via_cells", base=base, log=log, engine=engine)
            row.update(model="2D cell", k=r["k_cal"], k_cal=r["k_cal"], R_ref=r["R_ref"], kz_block=r["kz_block"])
        for n in vt.volumes:
            v = vols[n]
            if v.get("block"):
                if expl is not None or want:
                    d = v["drill"]
                    phi = v["count"] * math.pi * d * d / 4 / v["area"]
                    kd = [float(x) for x in (mat.get("dielectric_k") or {}).values()] or [0.3]
                    kz = row.get("kz_block") if want else None
                    res[n] = via_block_k(d, vt.plating, vt.k_cu, sum(kd) / len(kd), phi, vt.fill_k,
                                         k_via=expl, kz=kz)
            elif expl is not None or want:
                res[n] = row["k"]
        summary.append(row)
    res["_types"] = summary
    res["_blocks"] = has_blocks
    return res


# ------------------------------------------------------------------ before / without a mesh
def _levels(b):
    st = [l for l in b.stackup if l.type in ("copper", "dielectric")][::-1]
    out, z = [], 0.0
    for l in st:
        out.append(dict(name=l.name, type=l.type, z0=z, z1=z + l.thickness))
        z += l.thickness
    return out


def board_levels_holes(proj: dict, with_pth: bool = False):
    """(levels, holes) from the board file and the project's stack-up
    overrides, as model.py builds them (levels bottom to top; holes with the
    dielectric span between their outer lands). Filtered as model.py does:
    no holes with vias off, only the nets modelled, only inside the region.
    with_pth: each hole gets a sixth item, True for a component's plated hole."""
    from . import project as P
    b = P.load_board(proj)
    geo = proj.get("geometry") or {}
    if geo.get("include_vias", True) is False:
        return _levels(b), []
    keep = P.selected_nets(proj, b)
    reg = geo.get("region")
    def kept(x, y, net):
        if keep is not None and net not in keep:
            return False
        if reg:
            x0, y0, x1, y1 = min(reg[0], reg[2]), min(reg[1], reg[3]), max(reg[0], reg[2]), max(reg[1], reg[3])
            if x < x0 - 0.5 or x > x1 + 0.5 or y < y0 - 0.5 or y > y1 + 0.5:
                return False
        return True
    st = [l for l in b.stackup if l.type in ("copper", "dielectric")][::-1]
    levels, z = [], 0.0
    for l in st:
        levels.append(dict(name=l.name, type=l.type, z0=z, z1=z + l.thickness))
        z += l.thickness
    z_of = {l["name"]: (l["z0"], l["z1"]) for l in levels}
    cu = [l["name"] for l in levels if l["type"] == "copper"]
    top, bot = ("F.Cu" if "F.Cu" in z_of else cu[-1]), ("B.Cu" if "B.Cu" in z_of else cu[0])
    raw = [(v.x, v.y, v.drill, *v.layers, False) for v in b.vias if v.drill > 0 and kept(v.x, v.y, v.net)]
    raw += [(p.x, p.y, p.drill, top, bot, True) for fp in b.footprints for p in fp.pads
            if p.type == "thru_hole" and p.drill > 0 and kept(p.x, p.y, p.net)]
    holes = []
    for x, y, d, la, lb, pth in raw:
        if la not in z_of or lb not in z_of:
            la, lb = top, bot
        za, zb = sorted([z_of[la], z_of[lb]])
        if zb[0] - za[1] > 1e-6:
            holes.append((x, y, d, za[1], zb[0], pth) if with_pth else (x, y, d, za[1], zb[0]))
    return levels, holes


def project_types(proj: dict) -> tuple[list[ViaType], str]:
    """Via types from the built model if it is up to date, else from the board."""
    from . import project as P
    from .model import geometry_hash
    out = P.output_dir(proj)
    f = out / "model.json"
    if f.exists():
        try:
            info = json.loads(f.read_text())
            if info.get("hash") == geometry_hash(proj, P.board_path(proj)):
                return model_types(info, proj), "mesh"
        except (OSError, ValueError, KeyError):
            pass
    levels, holes = board_levels_holes(proj)
    return via_types(levels, holes, proj), "board"


def table(proj: dict) -> list[dict]:
    """Every via type with the model it gets and, if cached, its 2D-cell k
    (the UI's via table)."""
    from . import project as P
    mode = proj["materials"].get("via_model") or "auto"
    cache = P.output_dir(proj) / "via_cells"
    types, src = project_types(proj)
    rows = []
    for vt in types:
        c = cached(vt, cache)
        rows.append(dict(key=vt.label, drill=vt.drill, kind=vt.kind, count=vt.count, pitch=vt.pitch,
                         k_area=k_area(vt), cell=use_cell(vt, mode), k_cal=c["k_cal"] if c else None, r_ref=c.get("R_ref") if c else None,
                         seconds=c.get("seconds") if c else None, source=src,
                         options=dict(taper_bottom=vt.taper_bottom, solder_fill=vt.solder_fill,
                                      plating_mid=vt.plating_mid, backdrill=vt.backdrill, backdrill_d=vt.backdrill_d)))
    return rows


def compute_project(proj: dict, everything: bool = False, log=print) -> list[dict]:
    """Solve the 2D cells of the via types that need one (all with everything)."""
    from . import project as P
    out = P.output_dir(proj)
    mode = proj["materials"].get("via_model") or "auto"
    types, src = project_types(proj)
    try:
        import subprocess
        top = subprocess.run(["git", "-C", str(out.parent), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:      # noqa: BLE001
        top = ""
    base = Path(top) if top else out.parent
    todo = [vt for vt in types if everything or use_cell(vt, mode)]
    log(f"via types ({src}): {len(types)}; 2D cells to compute: {len(todo)}")
    from .elmer import solver_engine
    engine = solver_engine(None, proj)
    return [dict(compute(vt, out / "via_cells", base=base, log=log, engine=engine), label=vt.label) for vt in todo]
