"""Rasterise a KiTherm project onto a rectilinear grid.

Reuses KiTherm's own readers: project.load / load_board (stack-up overrides),
kicad.unfracture / track_polygon / pad_polygons / circle_points,
Footprint.box_board, model.stack_levels, model.via_k_eff and
via_cell.board_levels_holes, so the geometry is what KiTherm's built-in
copper reader sees.

Frame: KiTherm's local frame in metres, x right, y UP (KiCad y is down),
centred on the board's bounding box (as model.build's local()); z from the
board's bottom.

Copper per layer: an exact scanline (x-intervals on s sub-rows per cell row,
then y-intervals on s sub-columns) gives each cell's copper lengths, from
which
    kx = mean over sub-rows of the series value along x,
    ky = the same along y,
    kz = area fraction * k_cu + (1 - fraction) * k_fill        (parallel).
k_fill is the dielectric below for inner copper (KiTherm embeds inner
copper in that slab), and 0 (air, not modelled) for outer copper.

Vias: each (drill, z-span) group's drill disks give a fraction phi per cell
column; in the dielectric cells of the span
    kz = phi * via_k_eff + (1 - phi) * k_d,   kxy = Maxwell-Garnett (2D).
Overlap priority as in model.build: dielectric < via < copper < attach < source.
"""
from dataclasses import dataclass, field

import numpy as np

from . import grid as G
from .fv import Model


# ------------------------------------------------------------------ scanline
def _edges(loops):
    """All edges (x0, y0, x1, y1) of a list of closed loops, as one array."""
    out = []
    for lp in loops:
        p = np.asarray(lp, dtype=float)
        if len(p) < 3:
            continue
        q = np.roll(p, -1, axis=0)
        out.append(np.column_stack([p, q]))
    return np.concatenate(out) if out else np.zeros((0, 4))


def row_intervals(polys, ys, max_work=2e7):
    """Even-odd intervals of each polygon (a list of loops) on each sample row ys.
    Returns arrays (row, a, b), the union over polygons, merged per row."""
    R, A, B = [], [], []
    for loops in polys:
        E = loops if isinstance(loops, np.ndarray) else _edges(loops)      # an (n, 4) array is edges already
        if not len(E):
            continue
        y_lo, y_hi = min(E[:, 1].min(), E[:, 3].min()), max(E[:, 1].max(), E[:, 3].max())
        r0, r1 = np.searchsorted(ys, y_lo), np.searchsorted(ys, y_hi, side="right")
        if r1 <= r0:
            continue
        step = max(1, int(max_work // max(1, len(E))))
        for s in range(r0, r1, step):
            rr = np.arange(s, min(r1, s + step))
            y = ys[rr][None, :]
            y0, y1 = E[:, 1:2], E[:, 3:4]
            hit = (y0 > y) != (y1 > y)
            ei, ri = np.nonzero(hit)
            if not len(ei):
                continue
            e = E[ei]
            yy = ys[rr[ri]]
            x = e[:, 0] + (yy - e[:, 1]) * (e[:, 2] - e[:, 0]) / (e[:, 3] - e[:, 1])
            row = rr[ri]
            o = np.lexsort((x, row))
            x, row = x[o], row[o]
            # pair consecutive crossings within a row (even-odd)
            first = np.concatenate([[True], row[1:] != row[:-1]])
            pos = np.arange(len(row)) - np.maximum.accumulate(np.where(first, np.arange(len(row)), 0))
            st = (pos % 2 == 0)
            st_idx = np.nonzero(st)[0]
            st_idx = st_idx[st_idx + 1 < len(row)]
            st_idx = st_idx[row[st_idx + 1] == row[st_idx]]
            R.append(row[st_idx]); A.append(x[st_idx]); B.append(x[st_idx + 1])
    if not R:
        return np.zeros(0, int), np.zeros(0), np.zeros(0)
    row, a, b = np.concatenate(R), np.concatenate(A), np.concatenate(B)
    keep = b > a
    row, a, b = row[keep], a[keep], b[keep]
    o = np.lexsort((a, row))
    row, a, b = row[o], a[o], b[o]
    off = (np.abs(np.concatenate([a, b])).max() + 1.0) * 4.0
    run = np.maximum.accumulate(b + row * off)
    prev = np.concatenate([[-np.inf], run[:-1]]) - row * off
    new = np.concatenate([[True], row[1:] != row[:-1]]) | (a > prev)
    gid = np.cumsum(new) - 1
    starts = np.nonzero(new)[0]
    return row[starts], a[starts], np.maximum.reduceat(b, starts) if len(starts) else b


def cell_lengths(row, a, b, faces, nrows):
    """Covered length per (sample row, cell) from merged intervals."""
    n = len(faces) - 1
    L = np.zeros((nrows, n))
    if not len(row):
        return L
    a = np.clip(a, faces[0], faces[-1]); b = np.clip(b, faces[0], faces[-1])
    i0 = np.clip(np.searchsorted(faces, a, side="right") - 1, 0, n - 1)
    i1 = np.clip(np.searchsorted(faces, b, side="left") - 1, 0, n - 1)
    same = i0 == i1
    np.add.at(L, (row[same], i0[same]), (b - a)[same])
    d = ~same
    np.add.at(L, (row[d], i0[d]), faces[i0[d] + 1] - a[d])
    np.add.at(L, (row[d], i1[d]), b[d] - faces[i1[d]])
    full = d & (i1 > i0 + 1)
    D = np.zeros((nrows, n + 1))
    np.add.at(D, (row[full], i0[full] + 1), 1.0)
    np.add.at(D, (row[full], i1[full]), -1.0)
    L += np.cumsum(D, axis=1)[:, :n] * np.diff(faces)[None, :]
    return L


def wall_count(row, a, b, faces, nrows, tol=1e-9):
    """Interval ends (copper walls) per (sample row, cell), leaving out ends on the domain edges."""
    n = len(faces) - 1
    E = np.zeros((nrows, n))
    for e in (a, b):
        keep = (e > faces[0] + tol) & (e < faces[-1] - tol)
        i = np.clip(np.searchsorted(faces, e[keep], side="right") - 1, 0, n - 1)
        np.add.at(E, (row[keep], i), 1.0)
    return E


def coverage(polys, xf, yf, s=4, walls=False):
    """Copper lengths along x per sub-row (Lx: [ny*s, nx]) and along y per
    sub-column (Ly: [nx*s, ny]) for polygons in model metres. With walls,
    also the vertical copper wall area per cell per unit height [ny, nx]."""
    ny, nx = len(yf) - 1, len(xf) - 1
    ys = (yf[:-1, None] + (np.arange(s)[None, :] + 0.5) / s * np.diff(yf)[:, None]).ravel()
    xs = (xf[:-1, None] + (np.arange(s)[None, :] + 0.5) / s * np.diff(xf)[:, None]).ravel()
    r, a, b = row_intervals(polys, ys)
    Lx = cell_lengths(r, a, b, xf, ny * s)
    if walls:
        Wx = wall_count(r, a, b, xf, ny * s).reshape(ny, s, nx).sum(axis=1) * (np.diff(yf) / s)[:, None]
    swapped = [loops[:, [1, 0, 3, 2]] if isinstance(loops, np.ndarray) else [np.asarray(lp)[:, ::-1] for lp in loops]
               for loops in polys]
    r, a, b = row_intervals(swapped, xs)
    Ly = cell_lengths(r, a, b, yf, nx * s)
    if walls:
        Wy = wall_count(r, a, b, yf, nx * s).reshape(nx, s, ny).sum(axis=1).T * (np.diff(xf) / s)[None, :]
        return Lx, Ly, Wx + Wy
    return Lx, Ly


def mix(Lx, Ly, xf, yf, k_in, k_fill, s=4):
    """Directional conductivities of a layer of cells: material k_in on the
    covered lengths, k_fill elsewhere. Returns kx, ky, kz, fraction [ny, nx]."""
    ny, nx = len(yf) - 1, len(xf) - 1
    dx, dy = np.diff(xf), np.diff(yf)
    # round-off slivers (an outline lying on a cell face leaves ~1e-12 of a cell) are none:
    # such a cell would join the solid with no conductance and a whole face to the air
    snap = lambda f: np.where(f < 1e-6, 0.0, np.where(f > 1 - 1e-6, 1.0, f))
    fx = snap(np.clip(Lx / dx[None, :], 0, 1)).reshape(ny, s, nx)  # per sub-row
    fy = snap(np.clip(Ly / dy[None, :], 0, 1)).reshape(nx, s, ny)  # per sub-column
    frac = fx.mean(axis=1)
    def series(f):
        with np.errstate(divide="ignore", invalid="ignore"):
            if k_fill > 0:
                return 1.0 / (f / k_in + (1 - f) / k_fill)
            return np.where(f >= 1 - 1e-9, k_in, 0.0)
    kx = series(fx).mean(axis=1)
    ky = series(fy).mean(axis=1).T
    kz = frac * k_in + (1 - frac) * k_fill
    return kx, ky, kz, frac


def face_G_inplane(polys, xf, yf, s, k_in, k_fill, dz):
    """In-plane face conductances of one layer (thickness dz) of mixed cells, sub-row by
    sub-row: along each sub-row the path from cell i's centre to cell i+1's centre is
    the right half of i and the left half of i+1, in series; a gap of fill (air,
    k_fill = 0) anywhere on that path blocks that sub-row only. Sum over sub-rows.
    Returns Gx [ny, nx-1], Gy [ny-1, nx] (W/K)."""
    ny, nx = len(yf) - 1, len(xf) - 1
    def along(pl, fa, fb):
        # fa: the faces along the conduction axis (n+1); fb: across (m+1); s sub-rows per cell across
        n, mcells = len(fa) - 1, len(fb) - 1
        c = 0.5 * (fa[1:] + fa[:-1])
        fh = np.sort(np.concatenate([fa, c]))                 # half-cell faces: 2n + 1
        rows = (fb[:-1, None] + (np.arange(s)[None, :] + 0.5) / s * np.diff(fb)[:, None]).ravel()
        r, a, b = row_intervals(pl, rows)
        L = cell_lengths(r, a, b, fh, mcells * s)             # [m*s, 2n]
        hw = np.diff(fh)
        fr = np.clip(L / hw[None, :], 0, 1)
        fR, fL = fr[:, 1:-1:2], fr[:, 2::2]                   # right half of cell i, left half of cell i+1
        hR, hL = hw[1:-1:2], hw[2::2]
        with np.errstate(divide="ignore", invalid="ignore"):
            if k_fill > 0:
                R = hR * (fR / k_in + (1 - fR) / k_fill) + hL * (fL / k_in + (1 - fL) / k_fill)
            else:
                full = (fR >= 1 - 1e-9) & (fL >= 1 - 1e-9)
                R = np.where(full, (hR + hL) / k_in, np.inf)
            width = np.repeat(np.diff(fb) / s, s)[:, None]
            Gs = np.where(np.isfinite(R) & (R > 0), dz * width / R, 0.0)
        return Gs.reshape(mcells, s, n - 1).sum(axis=1)        # [m, n-1]
    Gx = along(polys, xf, yf)
    swapped = [[np.asarray(lp)[:, ::-1] for lp in loops] for loops in polys]
    Gy = along(swapped, yf, xf).T                              # [ny-1, nx]
    return Gx, Gy


# ------------------------------------------------------------------- project
@dataclass
class Raster:
    model: Model
    levels: list                       # KiTherm stack levels (mm, bottom -> top) + z cell ranges
    layer_k: dict = field(default_factory=dict)
    frac: dict = field(default_factory=dict)      # per copper layer: copper fraction [ny, nx]
    sources: dict = field(default_factory=dict)   # ref -> dict(body=mask, attach=mask, power, side)
    frame: dict = field(default_factory=dict)
    timings: dict = field(default_factory=dict)


def _poly_m(pts, cx, cy):
    p = np.asarray(pts, dtype=float)
    return np.column_stack([(p[:, 0] - cx) * 1e-3, (cy - p[:, 1]) * 1e-3])


def copper_polygons(board, proj):
    """{layer: [loops ...]} in KiCad mm, following model.py's built-in reader."""
    from .. import kicad, project as P
    geo = proj.get("geometry") or {}
    keep = P.selected_nets(proj, board)
    custom = geo.get("custom_pads", True)
    on = (lambda net: keep is None or net in keep)
    out = {}
    def add(layer, loops):
        out.setdefault(layer, []).append(loops)
    if geo.get("include_zones", True):
        for z in board.zones:
            if on(z.net):
                outer, holes = kicad.unfracture(z.pts)
                add(z.layer, [outer] + list(holes))
    for gph in board.graphics:
        if gph.layer.endswith(".Cu"):
            add(gph.layer, [gph.pts])
    if geo.get("include_tracks", True):
        for t in board.tracks:
            if on(t[1]):
                add(t[0], [kicad.track_polygon(*t[2:7])])
    for fp in board.footprints:
        for p in fp.pads:
            if p.type == "np_thru_hole" or not on(p.net):
                continue
            for poly in kicad.pad_polygons(p, custom):
                for L in p.layers:
                    if L.endswith(".Cu"):
                        add(L, [poly])
    if geo.get("include_vias", True):
        cu = [l.name for l in board.stackup if l.type == "copper"]
        for v in board.vias:
            if not on(v.net):
                continue
            la, lb = v.layers
            ia, ib = (cu.index(la), cu.index(lb)) if la in cu and lb in cu else (0, len(cu) - 1)
            for L in cu[min(ia, ib):max(ia, ib) + 1]:
                add(L, [kicad.circle_points(v.x, v.y, v.size / 2, 16)])
    return out


def layout(proj, board=None, nz_cu=1, dz_diel=0.2e-3, n_attach=1, dz_body=0.5e-3, air=None, ratio=1.25,
           dz_body_max=None, log=print):
    """Everything build() needs before it fills the cells: the board, its
    stack levels, the region, the sources (boxes and STEP parts), the z
    planes (zf, z_shift) and xy(h, h_part, margin, ratio) -> (xf, yf), the
    in-plane faces for a cell size. Cheap next to build(): grid_counter
    uses it to count cells for other cell sizes."""
    from .. import kicad, project as P, model as KM
    board = board or P.load_board(proj)
    levels = KM.stack_levels(board)                     # mm, bottom -> top
    bx0, by0, bx1, by1 = board.bbox
    region, left_out = crop_region(proj, board, log)
    if region:                          # the grid covers the region only; its edges are cut faces ("edges")
        bx0, by0, bx1, by1 = region
    cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
    W, H = (bx1 - bx0) * 1e-3, (by1 - by0) * 1e-3
    skip = {d["ref"] for d in left_out}

    # ---- sources: body boxes and attach (KiTherm box model)
    srcs = []
    z_top = levels[-1]["z1"]
    parts = []
    for src in proj.get("sources", []):
        if src["ref"] in skip:
            continue
        if P.step_model(src):                           # a real part, from its STEP model
            from . import partgrid
            parts.append(partgrid.read_part(proj, board, src, cx, cy, z_top))
            parts[-1]["zb"] = z_top * 1e-3 if parts[-1]["side"] == "top" else 0.0
            continue
        fp = board.footprint(src["ref"])
        if fp is None:
            raise ValueError(f"source {src['ref']} not on the board")
        b, a = src["body"], src["attach"]
        box = (b["cx"] - b["w"] / 2, b["cy"] - b["h"] / 2, b["cx"] + b["w"] / 2, b["cy"] + b["h"] / 2)
        outline = _poly_m(fp.box_board(box), cx, cy)
        side = fp.side
        top_cu = levels[-1]["name"] if side == "top" else levels[0]["name"]
        pads = [_poly_m(pts, cx, cy) for p in fp.pads if top_cu in p.layers
                for pts in kicad.pad_polygons(p, (proj.get("geometry") or {}).get("custom_pads", True))]
        if src.get("contact") != "pads" or not pads:
            pads = [outline]
            fill_pads = [outline]
        else:                       # the mesh method's rule (model.py): only pads on nets left out lack copper
            keep = P.selected_nets(proj, board)
            fill_pads = [_poly_m(pts, cx, cy) for p in fp.pads if top_cu in p.layers and keep is not None
                         and p.net not in keep and kicad.pad_solderable(p)
                         for pts in kicad.pad_polygons(p, (proj.get("geometry") or {}).get("custom_pads", True))]
        srcs.append(dict(ref=src["ref"], side=side, outline=outline, pads=pads, fill_pads=fill_pads,
                         ta=max(0.0, a.get("t", 0.0)) * 1e-3,
                         ka=float(a.get("k", 58)), tb=b["t"] * 1e-3, kb=float(b.get("k", 20)),
                         power=float(P.source_power(src))))

    from . import partgrid
    # ---- grid: x-y lines (board bbox, source body boxes), uniform h between them
    must_x = [-W / 2, W / 2] + [v for sdat in srcs for v in (sdat["outline"][:, 0].min(), sdat["outline"][:, 0].max())]
    must_y = [-H / 2, H / 2] + [v for sdat in srcs for v in (sdat["outline"][:, 1].min(), sdat["outline"][:, 1].max())]
    must_x += [v for p in parts for v in p["lines"][0]]
    must_y += [v for p in parts for v in p["lines"][1]]
    cl_x = lambda v: min(max(v, -W / 2), W / 2)
    cl_y = lambda v: min(max(v, -H / 2), H / 2)
    if region:                          # a part across the region's edge: no grid lines past it
        must_x = [cl_x(v) for v in must_x]
        must_y = [cl_y(v) for v in must_y]
    zcache = {}

    def xy(h, h_part=None, margin=1e-3, ratio=1.25):
        if h_part and h_part < h:
            if "zones" not in zcache or zcache["zones"][0] != (h_part, margin):
                zcache["zones"] = ((h_part, margin), _refine_zones(board, proj, srcs, parts, cx, cy, h_part, margin))
            zones, pads = zcache["zones"][1]
            if region:
                pads = ([cl_x(v) for v in pads[0]], [cl_y(v) for v in pads[1]])
                zones = [(cl_x(a), cl_x(b), cl_y(c), cl_y(d)) for a, b, c, d in zones]
            xf = local_lines(must_x + pads[0], [(a, b) for a, b, _, _ in zones if b > a], h, h_part, ratio)
            yf = local_lines(must_y + pads[1], [(c, d) for _, _, c, d in zones if d > c], h, h_part, ratio)
        else:
            xf = _lines(must_x, h); yf = _lines(must_y, h)
        if air is not None:                 # the air box: graded cells out to its faces
            xf = _extend_axis(xf, air["x0"], air["x1"], air.get("ratio", 1.15), air.get("far", 4e-3))
            yf = _extend_axis(yf, air["y0"], air["y1"], air.get("ratio", 1.15), air.get("far", 4e-3))
        return xf, yf

    # z: board layers, then attach + body cells above (top parts) / below (bottom parts)
    zl, lev_cells = [], []
    for L in levels:
        t = (L["z1"] - L["z0"]) * 1e-3
        n = nz_cu if L["type"] == "copper" else max(1, int(np.ceil(t / dz_diel - 1e-9)))
        zl.append((t, n)); lev_cells.append(n)
    zf = G.layered(zl)
    for p in parts:                     # planes at every flat face of a real part
        p["planes"] = partgrid.merge_levels([z for z in p["levels"] if (z > p["zb"] + 1e-7) == (p["side"] == "top")])
    tops = [sd for sd in srcs if sd["side"] == "top"]
    bots = [sd for sd in srcs if sd["side"] != "top"]
    zk = dict(ratio=ratio, dz_max=dz_body_max)
    zf = _extend_z(zf, tops, n_attach, dz_body, up=True, more=[z - z_top * 1e-3 for p in parts if p["side"] == "top" for z in p["planes"]], **zk)
    zf = _extend_z(zf, bots, n_attach, dz_body, up=False, more=[-z for p in parts if p["side"] != "top" for z in p["planes"]], **zk)
    if air is not None:
        zf = _extend_axis(zf, air["zb"], air["zt"], air.get("ratio", 1.15), air.get("far", 4e-3),
                          h0=air.get("dz_wall", None))
    z_shift = -zf[0]
    zf = zf + z_shift                                  # z = 0 at the lowest cell
    return dict(board=board, levels=levels, region=region, left_out=left_out, cx=cx, cy=cy, W=W, H=H,
                srcs=srcs, parts=parts, z_top=z_top, zf=zf, z_shift=z_shift, xy=xy)


def grid_counter(proj, board=None, settings=None, log=lambda *_: None):
    """-> cells(cell_mm): the grid's cell count for an in-plane cell size (mm),
    the other settings as `settings` (solve.settings' keys, defaults where
    missing), without rasterising anything."""
    from .solve import DEFAULTS
    s = dict(DEFAULTS)
    s.update({k: v for k, v in (settings or {}).items() if isinstance(v, (int, float)) and v})
    L = layout(proj, board, dz_diel=s["dz_dielectric_mm"] * 1e-3, dz_body=s["dz_part_mm"] * 1e-3,
               ratio=s["grading"], dz_body_max=(s["dz_part_max_mm"] * 1e-3) or None, log=log)
    nz = len(L["zf"]) - 1
    hp = (s.get("cell_part_mm") or 0) * 1e-3 or None

    def cells(cell_mm):
        xf, yf = L["xy"](cell_mm * 1e-3, hp, s["margin_mm"] * 1e-3, s["grading"])
        return (len(xf) - 1) * (len(yf) - 1) * nz
    return cells


def build(proj, h=0.2e-3, s=4, nz_cu=1, dz_diel=0.2e-3, n_attach=1, dz_body=0.5e-3,
          xy_lines=(), air=None, face_rows=True, log=print, h_part=None, ratio=1.25, margin=1e-3,
          dz_body_max=None):
    """Rasterise a KiTherm project (dict from kitherm.project.load) onto a grid with
    in-plane cell size h between mandatory lines (board bbox, source boxes, a
    real part's box and die).

    Local refinement (h_part, metres): cells of at most h_part under every
    heat source and `margin` around it, growing by `ratio` per cell away from
    it up to h; the pad edges of each source's footprint become grid lines
    there too (local_lines). h_part None: uniform h. dz_body_max: part cells
    grow in z from dz_body next to every flat face of a part up to this."""
    import time
    from .. import kicad
    t0 = time.perf_counter()
    mat = proj.get("materials") or {}
    k_cu = float(mat.get("copper_k", 385.0))
    kd_map = {k: float(v) for k, v in (mat.get("dielectric_k") or {}).items()}
    L_ = layout(proj, None, nz_cu=nz_cu, dz_diel=dz_diel, n_attach=n_attach, dz_body=dz_body, air=air, ratio=ratio,
                dz_body_max=dz_body_max, log=log)
    board, levels, region, left_out = L_["board"], L_["levels"], L_["region"], L_["left_out"]
    cx, cy, W, H = L_["cx"], L_["cy"], L_["W"], L_["H"]
    srcs, parts, zf, z_shift = L_["srcs"], L_["parts"], L_["zf"], L_["z_shift"]
    xf, yf = L_["xy"](h, h_part, margin, ratio)
    if parts:
        from . import partgrid
    g = G.Grid(xf, yf, zf)
    nz, ny, nx = g.shape
    kx = np.zeros(g.shape); ky = np.zeros(g.shape); kz = np.zeros(g.shape); q = np.zeros(g.shape)
    fill = np.ones(g.shape)

    # board level -> z cell range
    zc = g.zc - z_shift
    lv = []
    for L in levels:
        ks = np.nonzero((zc > L["z0"] * 1e-3) & (zc < L["z1"] * 1e-3))[0]
        lv.append(dict(L, k0=int(ks[0]), k1=int(ks[-1]) + 1))
    t1 = time.perf_counter()

    # ---- dielectric
    for i, L in enumerate(lv):
        if L["type"] == "dielectric":
            k = kd_map.get(L["name"], 0.3)
            kx[L["k0"]:L["k1"]] = ky[L["k0"]:L["k1"]] = kz[L["k0"]:L["k1"]] = k

    # ---- vias (in the dielectric between their outer lands)
    from .. import via_cell
    vlev, holes = via_cell.board_levels_holes(proj, with_pth=True)
    groups = {}
    for x, y, d, z0, z1, pth in holes:
        groups.setdefault((round(d, 4), round(z0, 5), round(z1, 5), pth), []).append((x, y))
    via_k, via_rows = via_conductivities(proj, vlev, groups, log=log)
    via_cell_mask = np.zeros(g.shape, bool)
    n_via = 0
    cu_cells = np.zeros(nz, bool)
    for L in lv:
        if L["type"] == "copper":
            cu_cells[L["k0"]:L["k1"]] = True
    via_maps = []
    for key, pts in groups.items():
        d, z0, z1, _ = key
        kv = via_k[key]
        polys = [[_poly_m(kicad.circle_points(x, y, d / 2, 16), cx, cy)] for x, y in pts]
        Lx, Ly = coverage(polys, xf, yf, s)
        phi = np.clip(Lx / g.dx[None, :], 0, 1).reshape(ny, s, nx).mean(axis=1)
        ks = np.nonzero((zc > z0 * 1e-3) & (zc < z1 * 1e-3))[0]
        via_maps.append((phi, kv, ks))
        via_cell_mask[ks] |= phi > 0          # cells holding any share of a via (the Grid view)
        for k in ks:
            if cu_cells[k]:
                continue                     # copper layers: after the copper (below)
            kd = kz[k]
            beta = (kv - kd) / (kv + kd)
            kxy = kd * (1 + phi * beta) / (1 - phi * beta)
            kz[k] = phi * kv + (1 - phi) * kd
            kx[k] = np.where(phi > 0, kxy, kx[k]); ky[k] = np.where(phi > 0, kxy, ky[k])
        n_via += len(pts)
    t2 = time.perf_counter()

    # ---- copper layers
    cu_polys = copper_polygons(board, proj)
    frac, walls = {}, {}
    G_over = {}
    for i, L in enumerate(lv):
        if L["type"] != "copper":
            continue
        outer = i == 0 or i == len(lv) - 1
        k_fill = 0.0 if outer else kd_map.get(lv[i - 1]["name"], 0.3)
        polys = [[_poly_m(lp, cx, cy) for lp in loops] for loops in cu_polys.get(L["name"], [])]
        if outer:
            Lx, Ly, Wl = coverage(polys, xf, yf, s, walls=True)
            walls[L["name"]] = Wl * (L["z1"] - L["z0"]) * 1e-3       # wall area per cell, m2
        else:
            Lx, Ly = coverage(polys, xf, yf, s)
        kx_l, ky_l, kz_l, f = mix(Lx, Ly, xf, yf, k_cu, k_fill, s)
        frac[L["name"]] = f
        for k in range(L["k0"], L["k1"]):
            kx[k], ky[k], kz[k] = kx_l, ky_l, kz_l
            if outer:
                fill[k] = f
            if face_rows:                       # sub-row face conductances (see face_G_inplane)
                Gxl, Gyl = face_G_inplane(polys, xf, yf, s, k_cu, k_fill, g.dz[k])
                G_over[k] = (Gxl, Gyl)
    # a via barrel through an inner copper layer's clearance: at least the via's kz there
    for phi, kv, ks in via_maps:
        for k in ks:
            if cu_cells[k] and 0 < k < nz - 1:
                kz[k] = np.maximum(kz[k], phi * kv + (1 - phi) * kz[k])
    # board outline: columns outside it hold no board
    outl = [[_poly_m(lp, cx, cy) for lp in board.outline]]
    Lx, _ = coverage(outl, xf, yf, s)
    inside_board = np.clip(Lx / g.dx[None, :], 0, 1).reshape(ny, s, nx).mean(axis=1) >= 0.5
    kb0, kb1 = lv[0]["k0"], lv[-1]["k1"]
    for k in range(kb0, kb1):
        kx[k][~inside_board] = ky[k][~inside_board] = kz[k][~inside_board] = 0.0
    t3 = time.perf_counter()

    # ---- attach and bodies
    sources = {}
    tags = {}
    for sd in srcs:
        up = sd["side"] == "top"
        zb = (levels[-1]["z1"] if up else levels[0]["z0"]) * 1e-3
        sgn = 1 if up else -1
        za0, za1 = sorted([zb, zb + sgn * sd["ta"]])
        zs0, zs1 = sorted([zb + sgn * sd["ta"], zb + sgn * (sd["ta"] + sd["tb"])])
        ka_cells = np.nonzero((zc > za0) & (zc < za1))[0]
        kb_cells = np.nonzero((zc > zs0) & (zc < zs1))[0]
        att = np.zeros(g.shape, bool); body = np.zeros(g.shape, bool)
        if len(ka_cells):
            Lx, Ly = coverage([[p] for p in sd["pads"]], xf, yf, s)
            ax_, ay_, az_, fa = mix(Lx, Ly, xf, yf, sd["ka"], 0.0, s)
            for k in ka_cells:
                sel = fa > 0
                kx[k][sel], ky[k][sel], kz[k][sel] = ax_[sel], ay_[sel], az_[sel]
                fill[k][sel] = fa[sel]
                att[k] = sel
            # where no copper lies under the attach, it reaches down through the
            # outer copper level to the laminate (as model.py does for box sources)
            L = lv[-1] if up else lv[0]
            if L["type"] == "copper" and sd["fill_pads"]:
                cu = [[_poly_m(lp, cx, cy) for lp in loops] for loops in cu_polys.get(L["name"], [])]
                for k in range(L["k0"], L["k1"]):
                    m_ = _fill_gap([[p_] for p_ in sd["fill_pads"]], cu, k_cu, sd["ka"], g, k, s, kx, ky, kz, fill,
                                   G_over if face_rows else None)
                    att[k] |= m_
        Lx, Ly = coverage([[sd["outline"]]], xf, yf, s)
        fb = np.clip(Lx / g.dx[None, :], 0, 1).reshape(ny, s, nx).mean(axis=1)
        inside = fb >= 0.5
        for k in kb_cells:
            kx[k][inside] = ky[k][inside] = kz[k][inside] = sd["kb"]
            body[k] = inside
        vol = g.volumes()
        vb = vol * body
        if vb.sum() > 0:
            q += sd["power"] * vb / vb.sum()
        sources[sd["ref"]] = dict(body=body, attach=att, power=sd["power"], side=sd["side"],
                                  z_body=(zs0 + z_shift, zs1 + z_shift))
        tags[f"src_{sd['ref']}"] = body
        tags[f"att_{sd['ref']}"] = att
    for p in parts:
        own, att = partgrid.fill_part(p, g, zc, xf, yf, s, kx, ky, kz, q, fill, coverage)
        body = np.any(list(own.values()), axis=0)
        ks_ = np.nonzero(body.any((1, 2)))[0]
        sources[p["ref"]] = dict(body=body, attach=att, power=sum(sd["power"] for sd in p["solids"]), side=p["side"],
                                 z_body=(float(g.zf[ks_[0]]), float(g.zf[ks_[-1] + 1])), solids=own,
                                 names={sd["id"]: sd["name"] for sd in p["solids"]})
        tags[f"src_{p['ref']}"] = body
        tags[f"att_{p['ref']}"] = att
    t4 = time.perf_counter()
    act = (kx > 0) | (ky > 0) | (kz > 0)
    fill[~act] = 0.0
    # the board outline cuts the overrides too
    for k, (Gxl, Gyl) in G_over.items():
        ib = inside_board
        G_over[k] = (Gxl * (ib[:, :-1] & ib[:, 1:]), Gyl * (ib[:-1, :] & ib[1:, :]))
    m = Model(g, kx, ky, kz, q, tags, fill)
    m.G_over = G_over
    info = dict(cells=g.size, active=int(m.active.sum()), grid=g.describe(), vias=n_via,
                via_groups=len(groups), z_shift=z_shift,
                frame=dict(cx_mm=cx, cy_mm=cy, W=W, H=H))
    info["inside_board"] = inside_board
    info["region"] = list(region) if region else None
    info["left_out"] = left_out
    info["via_cells"] = via_cell_mask
    info["via_types"] = via_rows
    info["walls"] = walls
    return Raster(m, lv, frac=frac, sources=sources, frame=info,
                  timings=dict(read_grid=t1 - t0, vias=t2 - t1, copper=t3 - t2, sources=t4 - t3, total=t4 - t0))


REGION_MARGIN = 0.5      # mm: a part this close to the region still counts as inside (model.py's rule)


def extent(proj, board):
    """(x0, y0, x1, y1, refs left out) in board mm: what the grid covers in x-y (the board's box, or the
    region within it) and the heat sources wholly outside the region."""
    reg, left = crop_region(proj, board, log=lambda *a: None)
    return (*(reg or board.bbox), {d["ref"] for d in left})


def crop_region(proj, board, log=print):
    """(region, left_out) for geometry.region, as the mesh method takes it
    (model.py): the rectangle [x0, y0, x1, y1] in board mm, kept within the
    board's box; heat sources whose body lies wholly outside it (by more than
    0.5 mm) are left out, with their heat; a part that crosses an edge is cut
    there (its heat stays in the part inside). (None, []) without a region."""
    from .. import project as P
    reg = (proj.get("geometry") or {}).get("region")
    if not reg:
        return None, []
    bx0, by0, bx1, by1 = board.bbox
    rx0, ry0, rx1, ry1 = (float(v) for v in reg)
    rx0, ry0, rx1, ry1 = max(rx0, bx0), max(ry0, by0), min(rx1, bx1), min(ry1, by1)
    if rx1 <= rx0 or ry1 <= ry0:
        raise ValueError("Region: the rectangle does not overlap the board")
    m = REGION_MARGIN
    left_out, crossed = [], []
    for src in proj.get("sources", []):
        fp = board.footprint(src["ref"])
        b = src.get("body") or {}
        if fp is None or not (b.get("w", 0) > 0 and b.get("h", 0) > 0):
            continue
        ol = fp.box_board((b["cx"] - b["w"] / 2, b["cy"] - b["h"] / 2, b["cx"] + b["w"] / 2, b["cy"] + b["h"] / 2))
        xs, ys = [p[0] for p in ol], [p[1] for p in ol]
        if max(xs) < rx0 - m or min(xs) > rx1 + m or max(ys) < ry0 - m or min(ys) > ry1 + m:
            left_out.append(dict(ref=src["ref"], power_W=P.source_power(src), why="outside the region simulated"))
        elif min(xs) < rx0 - 1e-6 or max(xs) > rx1 + 1e-6 or min(ys) < ry0 - 1e-6 or max(ys) > ry1 + 1e-6:
            crossed.append(src["ref"])
    if left_out:
        log("note: outside the region simulated, left out (not on the grid, their heat is not in the model): "
            + ", ".join(f"{d['ref']} ({d['power_W']:.3g} W)" for d in left_out))
    if crossed:
        log(f"warning: {', '.join(crossed)} cross{'es' if len(crossed) == 1 else ''} the edge of the region simulated: "
            "only the part inside the region is on the grid, with all of its heat")
    log(f"cropped to region x {rx0:g}..{rx1:g}, y {ry0:g}..{ry1:g} mm")
    return (rx0, ry0, rx1, ry1), left_out


def via_conductivities(proj, levels, groups, log=print):
    """({(drill, z0, z1, pth): k}, rows): each via group's k as the mesh
    method gives its via prisms (elmer.body_conductivity, via_cell.resolve):
    materials.via_k {drill: k} first; a component's plated hole: the area
    formula with materials.pth_fill_k (the lead's solder); otherwise the 2D
    via cell where materials.via_model asks for one (auto: blind, micro and
    buried vias and types with options; cached in <out>/via_cells), else the
    area formula. rows: one summary per group, as results "via_types"."""
    from .. import via_cell, model as KM, project as P
    mat = proj.get("materials") or {}
    mode = mat.get("via_model") or "auto"
    explicit = {float(k): float(v) for k, v in (mat.get("via_k") or {}).items()}
    plating = float(mat.get("via_plating", 0.025)); k_cu = float(mat.get("copper_k", 385.0))
    out, rows = {}, []
    for key, pts in sorted(groups.items()):
        d, z0, z1, pth = key
        expl = next((k for dd, k in explicit.items() if abs(dd - d) < 1e-4), None)
        if expl is not None:
            k, how = expl, "materials.via_k"
        elif pth:
            k, how = KM.via_k_eff(d, plating, k_cu, float(mat.get("pth_fill_k", 0.0) or 0.0)), "area formula + through-hole pad fill"
        else:
            vt = via_cell.via_types(levels, [(x, y, d, z0, z1) for x, y in pts], proj)[0]
            if via_cell.use_cell(vt, mode):
                r = via_cell.compute(vt, P.output_dir(proj) / "via_cells", log=log, engine="own")
                k, how = float(r["k_cal"]), "2D cell"
            else:
                k, how = via_cell.k_area(vt), "area formula"
        out[key] = float(k)
        rows.append(dict(drill=d, z0=z0, z1=z1, pth=bool(pth), count=len(pts), k=round(float(k), 3), model=how))
    return out, rows


def _fill_gap(fill_polys, cu_polys, k_cu, ka, g, k, s, kx, ky, kz, fill, G_over):
    """Fill the outer copper level's cells under fill_polys with attach material
    (conductivity ka) where they hold no copper. The cells are sampled on s x s
    sub-cells (empty, copper or attach); a cell's kx is its sub-rows in parallel,
    each a series of its sub-cells (an empty sub-cell blocks the row), ky the same,
    kz every sub-cell in parallel, fill the share that holds material. The layer's
    in-plane face conductances (G_over) are worked out again, sub-row by
    sub-row, on the faces next to such a cell. Returns the cells that took
    attach material."""
    from .partgrid import _subcells, _window
    nz, ny, nx = g.shape
    out = np.zeros((ny, nx), bool)
    pts = np.concatenate([np.asarray(p, float) for loops in fill_polys for p in loops])
    i0, i1 = _window(g.xf, pts[:, 0].min(), pts[:, 0].max())
    j0, j1 = _window(g.yf, pts[:, 1].min(), pts[:, 1].max())
    i0, j0 = max(0, i0 - 1), max(0, j0 - 1)               # one cell more: the faces around it
    i1, j1 = min(nx, i1 + 1), min(ny, j1 + 1)
    wx, wy = g.xf[i0:i1 + 1], g.yf[j0:j1 + 1]
    mx, my = i1 - i0, j1 - j0
    t = (np.arange(s) + 0.5) / s
    ys = (wy[:-1, None] + t[None, :] * np.diff(wy)[:, None]).ravel()
    xs_f = np.append((wx[:-1, None] + (np.arange(s)[None, :] / s) * np.diff(wx)[:, None]).ravel(), wx[-1])
    lab = np.zeros((my * s, mx * s), np.int8)
    lab[_subcells(fill_polys, xs_f, ys, my * s)] = 2
    if cu_polys:
        lab[_subcells(cu_polys, xs_f, ys, my * s)] = 1     # copper wins
    L = lab.reshape(my, s, mx, s)
    has = (L == 2).any(axis=(1, 3))
    if not has.any():
        return out
    K = np.array([0.0, k_cu, ka])[L]
    with np.errstate(divide="ignore"):
        inv = np.where(K > 0, 1.0 / np.where(K > 0, K, 1.0), np.inf)
    kx_w = np.where(np.isfinite(inv.sum(3)), s / inv.sum(3), 0.0).mean(axis=1)
    ky_w = np.where(np.isfinite(inv.sum(1)), s / inv.sum(1), 0.0).mean(axis=2)
    kz_w = K.mean(axis=(1, 3))
    fr = (L > 0).mean(axis=(1, 3))
    win = (slice(j0, j1), slice(i0, i1))
    for arr, val in ((kx, kx_w), (ky, ky_w), (kz, kz_w), (fill, fr)):
        a = arr[k][win]
        a[has] = val[has]
    out[win] = has
    if G_over is not None and k in G_over:
        Gx, Gy = G_over[k]
        dz = g.dz[k]
        h2 = s // 2
        dxs = np.repeat(np.diff(wx) / s, s)               # sub-cell widths along x
        dys = np.repeat(np.diff(wy) / s, s)
        # x faces: right half of cell i, left half of cell i+1, per sub-row
        rx = inv * dxs.reshape(mx, s)[None, None, :, :]    # [my, s, mx, s]
        Rr, Rl = rx[..., h2:].sum(-1), rx[..., :h2].sum(-1)
        R = Rr[:, :, :-1] + Rl[:, :, 1:]                  # [my, s, mx-1]
        gx = np.where(np.isfinite(R), dz * dys.reshape(my, s)[:, :, None] / R, 0.0).sum(1)
        ry = inv * dys.reshape(my, s)[:, :, None, None]
        Rt, Rb = ry[:, h2:].sum(1), ry[:, :h2].sum(1)     # [my, mx, s]
        R = Rt[:-1] + Rb[1:]
        gy = np.where(np.isfinite(R), dz * dxs.reshape(mx, s)[None] / R, 0.0).sum(-1)
        fx = has[:, :-1] | has[:, 1:]
        fy = has[:-1, :] | has[1:, :]
        Gx[j0:j1, i0:i1 - 1][fx] = gx[fx]
        Gy[j0:j1 - 1, i0:i1][fy] = gy[fy]
    return out


def _refine_zones(board, proj, srcs, parts, cx, cy, h_part, margin):
    """Boxes (x0, x1, y0, y1, model metres) to refine: each heat source's body
    (box model) or model (STEP part) and its pads, grown by margin; and the
    pad edges of those footprints (x lines, y lines), which the grid follows."""
    from .. import kicad
    custom = (proj.get("geometry") or {}).get("custom_pads", True)
    zones, px, py = [], [], []
    def add(lo, hi):
        zones.append((lo[0] - margin, hi[0] + margin, lo[1] - margin, hi[1] + margin))
    for sd in srcs:
        pts = np.concatenate([sd["outline"]] + list(sd["pads"]))
        add(pts.min(0), pts.max(0))
    for p in parts:
        lo, hi = np.array(p["box"][0][:2]), np.array(p["box"][1][:2])
        for q, _ in p["solder"]:
            lo, hi = np.minimum(lo, q.min(0)), np.maximum(hi, q.max(0))
        add(lo, hi)
    refs = {sd["ref"] for sd in srcs} | {p["ref"] for p in parts}
    for fp in board.footprints:
        if fp.ref not in refs:
            continue
        for pd in fp.pads:
            if pd.type == "np_thru_hole":
                continue
            for pts in kicad.pad_polygons(pd, custom):
                q = _poly_m(pts, cx, cy)
                lo, hi = q.min(0), q.max(0)
                if (hi - lo).min() < 0.5 * h_part:
                    continue
                px.extend([lo[0], hi[0]]); py.extend([lo[1], hi[1]])
    return zones, (px, py)


def local_lines(must, zones, h, h_part, ratio=1.25, tol=None):
    """Faces along one axis: the mandatory lines (merged within h_part / 4),
    cells of at most h_part inside the zones [(lo, hi)], growing by `ratio`
    per cell away from the nearest zone, at most h; each span between two
    mandatory lines is split to follow that size and lands on both lines."""
    tol = h_part / 4 if tol is None else tol
    m = np.sort(np.asarray(must, float))
    keep = [m[0]]
    for v in m[1:]:
        if v - keep[-1] > tol:
            keep.append(v)
    keep = np.array(keep)
    zl = np.array([z[0] for z in zones]) if zones else np.zeros(0)
    zh = np.array([z[1] for z in zones]) if zones else np.zeros(0)
    k = (ratio - 1.0) if ratio > 1 else 0.0

    def size(x):
        if not len(zl):
            return h
        d = np.maximum(0.0, np.maximum(zl - x, x - zh)).min()
        # a cell next to the zone is h_part; each further cell is `ratio` times larger:
        # size grows linearly with the distance, about h_part + (ratio - 1) d
        return min(h, h_part + k * d)

    out = [keep[0]]
    for a, b in zip(keep[:-1], keep[1:]):
        xs, x = [], a
        while True:                       # march from a with the local size
            st = min(size(x), size(min(b, x + size(x))))
            if x + st >= b - 0.25 * st:
                break
            x += st
            xs.append(x)
        n = len(xs) + 1
        if n == 1:
            out.append(b); continue
        # the marched points, stretched to end exactly on b
        pos = np.array([a] + xs + [x + st])
        pos = a + (pos - a) * (b - a) / (pos[-1] - a)
        out.extend(pos[1:])
        out[-1] = b
    return np.array(out)


def _lines(must, h, tol=None):
    """Faces: the mandatory lines (merged within h/4), cells of at most h between them."""
    tol = h / 4 if tol is None else tol
    m = np.sort(np.asarray(must, float))
    keep = [m[0]]
    for v in m[1:]:
        if v - keep[-1] > tol:
            keep.append(v)
    out = [keep[0]]
    for a, b in zip(keep[:-1], keep[1:]):
        n = max(1, int(np.ceil((b - a) / h - 1e-9)))
        out.extend(a + (b - a) * np.arange(1, n + 1) / n)
    return np.array(out)


def _extend_axis(f, lo, hi, ratio, far, h0=None):
    """Add graded cells beyond the faces f out to lo and hi (growth `ratio`, at most `far`)."""
    out = [f]
    if lo < f[0] - 1e-12:
        st = G._grow(f[0] - lo, h0 or (f[1] - f[0]), ratio, far)
        out.insert(0, f[0] - np.cumsum(st)[::-1])
    if hi > f[-1] + 1e-12:
        st = G._grow(hi - f[-1], h0 or (f[-1] - f[-2]), ratio, far)
        out.append(f[-1] + np.cumsum(st))
    xs = np.unique(np.round(np.concatenate(out), 12))
    xs[0], xs[-1] = min(lo, f[0]), max(hi, f[-1])
    return xs


def _span(L, h0, ratio, hmax):
    """Cell sizes filling a span of length L: about h0 next to both ends, growing
    by `ratio` per cell towards the middle, at most hmax."""
    n0 = max(1, int(np.ceil(L / h0 - 1e-9)))
    if hmax <= h0 or ratio <= 1 or n0 <= 2:
        return np.full(n0, L / n0)
    half = G._grow(L / 2, h0 / ratio, ratio, hmax)
    st = np.concatenate([half, half[::-1]])
    return st * (L / st.sum())


def _extend_z(zf, srcs, n_attach, dz_body, up=True, more=(), ratio=1.0, dz_max=None):
    """Add z planes for attach tops and body tops above (or below) the board.
    With dz_max (> dz_body): cells of dz_body next to each plane, growing by
    `ratio` towards the middle of the span, at most dz_max."""
    if not srcs and not len(more):
        return zf
    base = zf[-1] if up else zf[0]
    sgn = 1 if up else -1
    planes = set()
    for sd in srcs:
        planes.add(round(sd["ta"], 9))
        planes.add(round(sd["ta"] + sd["tb"], 9))
    planes |= {round(float(z), 9) for z in more}
    keep = []
    for p in sorted(p for p in planes if p > 0):        # planes within 5 um are one
        if not keep or p - keep[-1] > 5e-6:
            keep.append(p)
    planes = keep
    pts, last = [], 0.0
    for p in planes:
        span = p - last
        if last == 0.0:
            pts.extend(last + span * np.arange(1, n_attach + 1) / n_attach)
        elif dz_max and dz_max > dz_body:
            pts.extend(last + np.cumsum(_span(span, dz_body, ratio, dz_max)))
        else:
            n = max(1, int(np.ceil(span / dz_body - 1e-9)))
            pts.extend(last + span * np.arange(1, n + 1) / n)
        last = p
    new = base + sgn * np.array(pts)
    return np.sort(np.concatenate([zf, new]))
