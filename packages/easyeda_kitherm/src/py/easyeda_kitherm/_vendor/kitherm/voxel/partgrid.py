"""A part from its STEP model on the voxel grid.

KiTherm already turns every solid of a part (the colour split and an added die
included) into a closed triangle surface for its viewer (parts3d.inspect). Each
cell layer of the grid slices these surfaces at its mid-height; the same
scanline that rasterises the copper then gives each solid's share of every
cell. A cell takes the conductivity of the solid with the largest share when
the solids fill at least half of it.

Solder follows KiTherm's rules for STEP parts (model._solder): the part stands
one solder thickness above the board; under flat-bottomed leads the solder ends
at their underside, elsewhere it rises one thickness more, and pads the solder
cannot reach are filled up to the model within fill_gap. The model wins over
the solder.
"""
import numpy as np


def slice_edges(tri, z):
    """Outline of a closed triangle surface at height z: edges (x0, y0, x1, y1)."""
    lo, hi = tri[..., 2].min(1), tri[..., 2].max(1)
    t = tri[(lo < z) & (hi > z)]
    if not len(t):
        return np.zeros((0, 4))
    up = t[..., 2] > z
    alone = np.where(up.sum(1) == 1, up.argmax(1), (~up).argmax(1))     # the corner on its own side
    n = np.arange(len(t))
    a, b, c = t[n, alone], t[n, (alone + 1) % 3], t[n, (alone + 2) % 3]
    cut = lambda p, q: p[:, :2] + ((z - p[:, 2]) / (q[:, 2] - p[:, 2]))[:, None] * (q[:, :2] - p[:, :2])
    return np.concatenate([cut(a, b), cut(a, c)], axis=1)


def _plan_area(t):
    """Area of each triangle seen from above."""
    u, v = t[:, 1, :2] - t[:, 0, :2], t[:, 2, :2] - t[:, 0, :2]
    return 0.5 * np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])


def flat_levels(tri, min_area=1e-9, tol=1e-8):
    """Heights of a surface's horizontal faces (m), where a grid plane should lie."""
    flat = np.ptp(tri[..., 2], axis=1) < tol
    t = tri[flat]
    if not len(t):
        return []
    ar = _plan_area(t)
    z = np.round(t[:, 0, 2], 8)
    return [float(v) for v in np.unique(z) if ar[z == v].sum() > min_area]


def read_part(proj, board, src, cx, cy, z_top):
    """The kept solids (triangles in the board model's frame, metres; z from the board's
    bottom), their k and power, and the solder columns, for one source with a body_model."""
    from .. import kicad, parts3d as X, project as P
    bm = src["body_model"]
    fp = board.footprint(src["ref"])
    try:
        info = X.part_info(proj, src["ref"], cached_only=True)
    except X.NeedsInspect:
        info = X.part_info(proj, src["ref"], log=lambda *a: None)
    if not info.get("ok"):
        raise ValueError(f"{src['ref']}: its 3D model cannot be read ({info['note']})")
    ta = max(0.0, float(src["attach"].get("t", 0.0)))
    T = np.array(X.placement(fp, info["model"], cx, cy, z_top, ta)).reshape(3, 4)
    mesh = X._row_meshes(info)
    solids = []
    for w in bm["solids"]:
        if w.get("role") not in ("source", "conductor"):
            continue
        p, t = mesh[w["id"]]
        q = (p @ T[:, :3].T + T[:, 3]) * 1e-3
        solids.append(dict(id=w["id"], name=w["name"], k=float(w["k"]), tri=q[t],
                           power=float(w.get("power") or 0) if w["role"] == "source" else 0.0))
    # overlap order: the STEP file's order (the mesh method's fragment: later
    # solids win), the added die and its attach last (cut out of the others)
    order = {r["id"]: n for n, r in enumerate(info["rows"])}
    solids.sort(key=lambda sd: (sd["id"] in ("die_attach", "die"), sd["id"] == "die", order.get(sd["id"], 1 << 20)))
    side = fp.side
    sgn = 1 if side == "top" else -1
    base = z_top * 1e-3 if side == "top" else 0.0
    layer = "F.Cu" if side == "top" else "B.Cu"
    custom = (proj.get("geometry") or {}).get("custom_pads", True)
    fill = 0.2 if bm.get("fill_gap") is None else float(bm["fill_gap"])
    rows = [r for r in info["rows"] if r["id"] in {s["id"] for s in solids}]
    gaps = {d["i"]: d["gap_mm"] for d in X.pad_contacts(fp, info, X.board_placement(fp, info["model"], ta), side, rows, ta,
                                                       fill, custom)}
    under = []                                     # flat undersides resting on the solder
    for s in solids:
        z = s["tri"][..., 2]
        t = s["tri"][np.abs(z - (base + sgn * ta * 1e-3)).max(1) < 2e-7]
        if len(t):
            under.append(t)
    under = np.concatenate(under) if under else np.zeros((0, 3, 3))
    cen = under.mean(1)[:, :2] if len(under) else np.zeros((0, 2))
    ar = _plan_area(under)
    solder = []
    for i, p in enumerate(fp.pads):
        if layer not in p.layers or not kicad.pad_solderable(p):
            continue
        for pts in kicad.pad_polygons(p, custom):
            q = np.asarray(pts, float)
            q = np.column_stack([(q[:, 0] - cx) * 1e-3, (cy - q[:, 1]) * 1e-3])
            lo, hi = q.min(0), q.max(0)
            flat = False
            if len(under):                       # triangles reach past a pad: test their boxes' overlap by area
                b0, b1 = under[..., :2].min(1), under[..., :2].max(1)
                ov = np.clip(np.minimum(b1, hi) - np.maximum(b0, lo), 0, None).prod(1)
                box = np.maximum((b1 - b0).prod(1), 1e-18)
                flat = float((ar * ov / box).sum()) > 0.3 * min(float(ar.sum()), float((hi - lo).prod()))
            h = ta if flat else 2 * ta
            g = gaps.get(i)
            if fill > 0 and g is not None and 2 * ta - 1e-6 < g <= 2 * ta + fill + 1e-6:
                h = g + ta
            solder.append((q, h * 1e-3))
    levels = sorted({z for s in solids for z in flat_levels(s["tri"])} | {base + sgn * h for _, h in solder})
    ext = np.concatenate([s["tri"].reshape(-1, 3) for s in solids])
    die = next((s for s in solids if s["id"] == "die"), None)
    box = (ext.min(0), ext.max(0))
    lines = ([], [])
    for ax in (0, 1):
        lines[ax].extend([box[0][ax], box[1][ax]])
        if die is not None:
            lines[ax].extend([die["tri"][..., ax].min(), die["tri"][..., ax].max()])
    return dict(ref=src["ref"], side=side, solids=solids, solder=solder, ks=float(src["attach"].get("k", 58)), levels=levels,
                box=box, lines=lines)


def merge_levels(levels, tol=5e-6):
    """Heights closer than tol become one grid plane."""
    out = []
    for z in sorted(levels):
        if not out or z - out[-1] > tol:
            out.append(z)
    return out


def _subcells(edges_list, xs_f, ys, n_rows):
    """Sub-cells inside an outline: [len(ys), len(xs_f) - 1] booleans, a sub-cell
    being inside when its sub-row's even-odd intervals cover half of it."""
    from .raster import row_intervals, cell_lengths
    r, a, b = row_intervals(edges_list, ys)
    L = cell_lengths(r, a, b, xs_f, n_rows)
    return L >= 0.5 * np.diff(xs_f)[None, :]


def _window(f, lo, hi):
    """Cell index range [i0, i1) of faces f that overlaps [lo, hi]."""
    i0 = max(0, int(np.searchsorted(f, lo, side="right")) - 1)
    i1 = min(len(f) - 1, int(np.searchsorted(f, hi, side="left")))
    return i0, max(i0 + 1, i1)


def fill_part(part, g, zc, xf, yf, s, kx, ky, kz, q, fill, coverage=None):
    """Write one part into the grid. zc: cell mid-heights from the board's bottom (m).

    Each cell layer is sampled on s x s sub-cells per cell (at the layer's
    mid-height). A sub-cell belongs to the last solid (in the Part models
    step's order, the added die and its attach last) whose outline covers it,
    else to the solder: where solids overlap, the later one wins, as in the
    mesh method's fragment (model.py: later groups win overlaps; the die is cut
    out of the solids it sits in). A cell at least half filled is part of the
    part; its empty sub-cells take the cell's main material, and its
    conductivities mix the materials it holds the way the copper does
    (raster.mix): along x, sub-rows in parallel, each a series of its sub-cells;
    along y the same; along z every sub-cell in parallel. A heat-making solid's
    power goes to its sub-cells' volume share.

    Returns the masks {solid id: cells where it is the main material}, the
    solder's cells and {solid id: volume share per cell} for the solids that
    make heat."""
    nz, ny, nx = kx.shape
    vol = g.volumes()
    sol = part["solids"]
    ns = len(sol)
    own = {sd["id"]: np.zeros(kx.shape, bool) for sd in sol}
    share = {sd["id"]: np.zeros(kx.shape) for sd in sol if sd["power"] > 0}
    att = np.zeros(kx.shape, bool)
    base_side = part["side"] == "top"
    z0, z1 = part["box"][0][2], part["box"][1][2]
    zs = [h for _, h in part["solder"]]
    reach = max(zs) if zs else 0.0
    zb = part["zb"]
    # the window of cells the part (and its solder) can reach
    pts = [p for p, _ in part["solder"]] + [sd["tri"][..., :2].reshape(-1, 2) for sd in sol]
    allp = np.concatenate(pts)
    i0, i1 = _window(xf, allp[:, 0].min(), allp[:, 0].max())
    j0, j1 = _window(yf, allp[:, 1].min(), allp[:, 1].max())
    wx, wy = xf[i0:i1 + 1], yf[j0:j1 + 1]
    mx, my = i1 - i0, j1 - j0
    t = (np.arange(s) + 0.5) / s
    ys = (wy[:-1, None] + t[None, :] * np.diff(wy)[:, None]).ravel()           # sub-row centres
    xs_f = np.concatenate([wx[:-1, None] + (np.arange(s)[None, :] / s) * np.diff(wx)[:, None], ]).ravel()
    xs_f = np.append(xs_f, wx[-1])                                             # sub-column faces
    ks_all = np.array([sd["k"] for sd in sol] + [part["ks"]])
    win = (slice(j0, j1), slice(i0, i1))
    for k in range(nz):
        z = zc[k]
        h = (z - zb) if base_side else (zb - z)
        if h <= 0 or (h > reach and not (z0 < z < z1)):
            continue
        lab = np.full((my * s, mx * s), -1, np.int16)
        here = [[p] for p, top in part["solder"] if h < top]
        if here:
            lab[_subcells(here, xs_f, ys, my * s)] = ns
        for n, sd in enumerate(sol):
            e = slice_edges(sd["tri"], z)
            if len(e):
                lab[_subcells([e], xs_f, ys, my * s)] = n
        if (lab < 0).all():
            continue
        L = lab.reshape(my, s, mx, s)
        cnt = np.stack([(L == n).sum(axis=(1, 3)) for n in range(ns + 1)])       # [ns + 1, my, mx]
        filled = cnt.sum(0) >= 0.5 * s * s
        if not filled.any():
            continue
        main = cnt.argmax(0)
        # empty sub-cells of a filled cell take its main material
        Lf = np.where(L < 0, main[:, None, :, None], L)
        K = ks_all[Lf]                                                          # [my, s, mx, s]
        kx_w = (s / (1.0 / K).sum(axis=3)).mean(axis=1)                         # rows of series, in parallel
        ky_w = (s / (1.0 / K).sum(axis=1)).mean(axis=2)
        kz_w = K.mean(axis=(1, 3))
        for arr, val in ((kx, kx_w), (ky, ky_w), (kz, kz_w)):
            a = arr[k][win]
            a[filled] = val[filled]
        fill[k][win][filled] = 1.0
        for n, sd in enumerate(sol):
            own[sd["id"]][k][win] = filled & (main == n)
            if sd["id"] in share:
                share[sd["id"]][k][win] = np.where(filled, cnt[n] / (s * s), 0.0)
        att[k][win] = filled & (main == ns)
    for sd in sol:
        if sd["power"] > 0:
            v = vol * share[sd["id"]]
            if v.sum() <= 0:
                raise ValueError(f"{part['ref']}: '{sd['name']}' makes heat but fills no cell; use smaller cells")
            q += sd["power"] * v / v.sum()
    return own, att
