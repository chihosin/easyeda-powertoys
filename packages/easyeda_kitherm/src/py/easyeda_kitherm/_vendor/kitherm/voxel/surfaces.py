"""Boundary faces of a rasterised board -> KiTherm's surface groups and BCs.

Groups follow model.py (2148-2180):
  top_cu / bottom_cu     horizontal faces of the outer copper
  top_bare / bottom_bare bare laminate faces and copper walls
  edges                  faces on the board outline
  src_<REF>_top          the body's far face
  src_<REF>_sides        every other exposed body or attach face
With the solder mask read from the board (geometry.solder_mask "board"),
board faces whose centre lies in a mask opening move to "<group>_open"
(as mask.split_case_mesh does with triangle centres). The boundary
settings themselves come from KiTherm's elmer.bc_parts, so the mask's
series resistance, the finish emissivity and the natural-convection
grouping are KiTherm's own.
"""
import numpy as np

from .fv import Faces, boundary_faces

SIGMA = 5.670374419e-8


def _sub(f: Faces, sel):
    return Faces(f.dir, f.cell[sel], f.area[sel], f.rhalf[sel], f.x[sel], f.y[sel], f.z[sel], f.dirs[sel])


def _cat(fs):
    fs = [f for f in fs if len(f.cell)]
    if not fs:
        return None
    d = fs[0].dir if all(f.dir == fs[0].dir for f in fs) else "mixed"      # per face: Faces.dirs
    return Faces(d, *(np.concatenate([getattr(f, a) for f in fs]) for a in ("cell", "area", "rhalf", "x", "y", "z", "dirs")))


def classify(r):
    """{group: Faces} for a voxel.raster.Raster."""
    m = r.model
    g = m.grid
    nz, ny, nx = g.shape
    faces = boundary_faces(m)
    kb0, kb1 = r.levels[0]["k0"], r.levels[-1]["k1"]
    top_cu = (r.levels[-1]["k0"], r.levels[-1]["k1"])
    bot_cu = (r.levels[0]["k0"], r.levels[0]["k1"])
    k_mid = 0.5 * (kb0 + kb1)
    label = np.full(g.size, "", dtype=object)
    for ref, s in r.sources.items():
        label[s["body"].ravel()] = f"body:{ref}:{s['side']}"
        label[s["attach"].ravel()] = f"att:{ref}"
    inside = r.frame["inside_board"]
    out = {}
    def put(name, f):
        if f is not None and len(f.cell):
            out.setdefault(name, []).append(f)
    for d, f in faces.items():
        k = f.cell // (nx * ny); j = (f.cell // nx) % ny; i = f.cell % nx
        lab = label[f.cell]
        is_src = np.array([bool(l) for l in lab])
        # parts
        for l in np.unique(lab[is_src]):
            sel = lab == l
            kind, ref = l.split(":")[:2]
            if kind == "body":
                far = "+z" if l.endswith(":top") else "-z"
                put(f"src_{ref}_top" if d == far else f"src_{ref}_sides", _sub(f, sel))
            else:
                put(f"src_{ref}_sides", _sub(f, sel))
        b = ~is_src & (k >= kb0) & (k < kb1)
        if d in ("+z", "-z"):
            if d == "+z":
                cu = b & (k >= top_cu[0]) & (k < top_cu[1])
                put("top_cu", _sub(f, cu)); put("top_bare", _sub(f, b & ~cu))
            else:
                cu = b & (k >= bot_cu[0]) & (k < bot_cu[1])
                put("bottom_cu", _sub(f, cu)); put("bottom_bare", _sub(f, b & ~cu))
        else:
            di = {"+x": (0, 1), "-x": (0, -1), "+y": (1, 0), "-y": (-1, 0)}[d]
            jn, in_ = j + di[0], i + di[1]
            ok = (jn >= 0) & (jn < ny) & (in_ >= 0) & (in_ < nx)
            out_nb = np.ones(len(f.cell), bool)
            out_nb[ok] = ~inside[jn[ok], in_[ok]]
            put("edges", _sub(f, b & out_nb))
            wall = b & ~out_nb
            put("top_bare", _sub(f, wall & (k + 0.5 > k_mid)))
            put("bottom_bare", _sub(f, wall & (k + 0.5 <= k_mid)))
    # copper walls of the outer layers (inside cells, not on the grid's faces) -> *_bare
    walls = r.frame.get("walls") or {}
    for L, grp in ((r.levels[-1], "top_bare"), (r.levels[0], "bottom_bare")):
        W = walls.get(L["name"])
        if W is None:
            continue
        W = np.where(inside, W, 0.0)
        jj, ii = np.nonzero(W > 0)
        k = L["k0"]
        cell = (k * ny + jj) * nx + ii
        kcu = m.kz.ravel()[cell] / np.maximum(m.fill.ravel()[cell], 1e-9) if m.fill is not None else m.kz.ravel()[cell]
        ok = kcu > 0
        rh = np.where(ok, 0.25 * np.minimum(g.dx[ii], g.dy[jj]) / np.where(ok, kcu, 1.0), np.inf)
        put(grp, Faces("wall", cell[ok], W[jj, ii][ok], rh[ok], g.xc[ii][ok], g.yc[jj][ok], g.zc[k] * np.ones(ok.sum())))
    return {k: _cat(v) for k, v in out.items() if _cat(v) is not None}


def _in_polygon(pts, poly):
    """Even-odd point-in-polygon for many points (pts [n, 2], poly [m, 2])."""
    x, y = pts[:, 0][:, None], pts[:, 1][:, None]
    x0, y0 = poly[:, 0][None, :], poly[:, 1][None, :]
    x1, y1 = np.roll(poly[:, 0], -1)[None, :], np.roll(poly[:, 1], -1)[None, :]
    cross = (y0 > y) != (y1 > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        xi = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
    return ((cross & (x < xi)).sum(axis=1) % 2) == 1


def split_mask(groups, proj, frame, log=print):
    """Move board faces whose centre lies in a solder-mask opening to "<group>_open"."""
    from .. import mask as M, project as P
    if M.mode(proj) != "board":
        return groups, {}, None
    op = M.openings(P.board_path(proj))
    cx, cy = frame["frame"]["cx_mm"], frame["frame"]["cy_mm"]
    split = {}
    for gname, side in M.SPLIT.items():
        f = groups.get(gname)
        if f is None or not op.get(side):
            continue
        pts = np.column_stack([f.x * 1e3 + cx, cy - f.y * 1e3])
        hit = np.zeros(len(pts), bool)
        for poly in op[side]:
            pp = np.asarray(poly)
            bb = (pts[:, 0] >= pp[:, 0].min()) & (pts[:, 0] <= pp[:, 0].max()) & (pts[:, 1] >= pp[:, 1].min()) & (pts[:, 1] <= pp[:, 1].max())
            if bb.any():
                hit[bb] |= _in_polygon(pts[bb], pp)
        if hit.any():
            groups[gname + "_open"] = _sub(f, hit)
            groups[gname] = _sub(f, ~hit)
            split[gname] = gname + "_open"
            log(f"solder mask: {gname} {int(hit.sum())} of {len(hit)} faces in openings")
    return groups, split, op


def board_info(r, proj):
    """The info dict natural.group_geometry needs: thickness (mm) and the outline (local mm)."""
    from .. import project as P
    board = P.load_board(proj)
    cx, cy = r.frame["frame"]["cx_mm"], r.frame["frame"]["cy_mm"]
    outline = [[(x - cx, cy - y) for x, y in lp] for lp in board.outline]
    reg = r.frame.get("region")
    if reg:                             # the region's rectangle, as model.py adds it to the outline
        x0, y0, x1, y1 = reg
        outline.append([(x0 - cx, cy - y1), (x1 - cx, cy - y1), (x1 - cx, cy - y0), (x0 - cx, cy - y0)])
    return dict(thickness=board.thickness, outline=outline)


def parts(proj, groups, split, op, info, nat_h=None):
    from .. import elmer
    bcs = {g: i + 1 for i, g in enumerate(sorted(groups))}
    return elmer.bc_parts(proj, bcs, split, op, log=lambda *a: None, info=info, nat_h=nat_h)
