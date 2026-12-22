"""The automatic voxel cell size ("cell_mm": "auto", the default).

The in-plane cell size comes from the board itself, in three steps:

1. Copper bottlenecks next to each heat source: the narrowest copper the
   heat must pass through on its way out of the source's pads (a track
   leaving the pad, thermal-relief spokes, a narrow neck in a pour, or the
   pad itself when it is that narrow), within MARGIN_MM of the part, on
   the part's own copper layer. Copper beside a wide path (a thin track
   next to a pour) is not a bottleneck and does not count. The cells must
   be at most width / CELLS_ACROSS: on an outer copper layer a sub-row
   conducts only where copper fills both half cells along it
   (raster.face_G_inplane), so a track narrower than about a cell and a
   half loses its conduction when it runs at 45 degrees
   (case_studies/voxel_autosize, trace check).
2. The heat source itself: at most its smaller side / CELLS_PER_SOURCE
   (the hot spot at the edge of the contact).
3. The smallest of those, kept within MIN_MM..MAX_MM and rounded down to a
   size in NICE_MM. Then the grid's cell count: when it would pass the
   GPU's budget (gpu_cells(): its working-set size / BYTES_PER_CELL, or the
   project's "max_cells"), the cells grow to the next size in NICE_MM until
   it fits.

Heat pads: the pads of a heat source that carry most of its heat, those
with at least HEAT_PAD_SHARE of the largest pad's area (a QFN's or a
TDSON's exposed pad, not their signal pins; all the pads of a SOT-23, a
SOIC or a chip resistor). A source in full contact uses
the copper under its body.

choose(proj) -> dict(cell_mm, why, driver, features, cells, max_cells,
coarsened, ...); cached by the project's content and the board file.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np

CELLS_ACROSS = 2.5          # cells across the narrowest copper the heat must pass through (sweep: 2 left 3.5 %)
CELLS_PER_SOURCE = 16.0     # cells across a heat source's smaller side
MARGIN_MM = 2.0             # how far from a part its copper is looked at
MIN_MM, MAX_MM = 0.05, 0.5
NICE_MM = (0.05, 0.06, 0.08, 0.1, 0.12, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0)
HEAT_PAD_SHARE = 0.25       # heat pads: pads with at least this share of the largest pad's area
RES_MM = 0.02               # the raster the copper is measured on
W_MAX_MM = CELLS_ACROSS * MAX_MM        # wider copper never sets the size
from .gridview import BYTES_PER_CELL  # noqa: E402  GPU + host memory a cell (1.2 GB for 3.15 M cells, buck, M4)
MEMORY_SHARE = 0.6          # of the GPU's working set (or of the computer's memory) the grid may use

_CACHE: dict = {}


SLACK = 0.08                # a size within 8 % above what is asked still counts (the copper is measured on RES_MM)


def nice_floor(v: float) -> float:
    """The largest size in NICE_MM not above v (+ SLACK; the smallest when v is below them all)."""
    best = NICE_MM[0]
    for n in NICE_MM:
        if n <= v * (1 + SLACK) + 1e-9:
            best = n
    return best


def nice_up(v: float) -> float | None:
    """The next size in NICE_MM above v (None past the last)."""
    for n in NICE_MM:
        if n > v + 1e-9:
            return n
    return None


# ------------------------------------------------------------------ copper
def _raster(polys, x0, y0, nx, ny, r):
    """Union of polygons (lists of loops, mm) on an nx x ny raster of pixel r from (x0, y0): bool [ny, nx]."""
    from .raster import row_intervals
    ys = y0 + (np.arange(ny) + 0.5) * r
    row, a, b = row_intervals(polys, ys)
    m = np.zeros((ny, nx), bool)
    if not len(row):
        return m
    # pixel i is in when its centre x0 + (i + 0.5) r lies in [a, b)
    i0 = np.clip(np.ceil((a - x0) / r - 0.5).astype(int), 0, nx)
    i1 = np.clip(np.ceil((b - x0) / r - 0.5).astype(int), 0, nx)
    D = np.zeros((ny, nx + 1), np.int32)
    np.add.at(D, (row, i0), 1)
    np.add.at(D, (row, i1), -1)
    return np.cumsum(D[:, :nx], axis=1) > 0


def _opening(mask, D, rho):
    """Union of the discs of radius rho (pixels) that fit inside mask: discs
    centred on pixels whose distance to the nearest pixel outside, D, leaves
    rho to the boundary (half a pixel short of that pixel's centre)."""
    from scipy import ndimage as ndi
    core = D >= rho + 0.5
    if not core.any():
        return np.zeros_like(mask)
    return (ndi.distance_transform_edt(~core) <= rho + 1e-9) & mask


def bottleneck(copper, seed, r=RES_MM, w_max=W_MAX_MM):
    """The narrowest width (mm) the copper connected to `seed` narrows to on
    the way out of it, or None. copper, seed: bool rasters (pixel r mm).

    Width w is a bottleneck when, with every part of the copper narrower
    than w taken away (a morphological opening by a disc of diameter w),
    the seed keeps less than half its own area, or keeps less than half of
    the copper it reached beyond itself (when that is at least a w x w
    square of copper)."""
    from scipy import ndimage as ndi
    seed = seed & copper
    if not seed.any():
        return None
    lab, _ = ndi.label(copper)
    ids = np.unique(lab[seed])
    R = np.isin(lab, ids[ids > 0])
    js, is_ = np.nonzero(R)                       # work on R's own box (and a pixel round it)
    sl = (slice(max(js.min() - 1, 0), js.max() + 2), slice(max(is_.min() - 1, 0), is_.max() + 2))
    R, seed = R[sl], seed[sl]
    a_seed = seed.sum()
    beyond = R & ~ndi.binary_dilation(seed, iterations=2)
    a_beyond = beyond.sum()
    D = ndi.distance_transform_edt(R)
    for k in range(2, int(math.ceil(w_max / r)) + 2):        # discs k pixels across
        w = (k - 0.25) * r                                   # fails at k: between k - 1 and k (+ the pixel bias)
        op = _opening(R, D, k / 2)
        if not op.any():
            return w
        lab2, _ = ndi.label(op)
        keep = np.unique(lab2[seed & op])
        C = np.isin(lab2, keep[keep > 0])
        if (C & seed).sum() < 0.5 * a_seed:
            return w                                          # the pad itself is this narrow
        if a_beyond * r * r >= w * w and (C & beyond).sum() < 0.5 * a_beyond:
            return w                                          # the way out narrows to this
    return None


def heat_pads(fp, layer, custom=True):
    """The pads of footprint fp on copper `layer` that carry most of its heat:
    those with at least HEAT_PAD_SHARE of the largest pad's area, and every
    other piece of the same pad number (a TDSON's tab can be several)."""
    from .. import kicad
    rows = []
    for p in fp.pads:
        if p.type == "np_thru_hole" or layer not in p.layers:
            continue
        polys = [q for q in kicad.pad_polygons(p, custom) if abs(kicad.poly_area(q)) > 0]
        if polys:
            rows.append((sum(abs(kicad.poly_area(q)) for q in polys), p, polys))
    if not rows:
        return []
    big = max(a for a, _, _ in rows)
    nums = {p.number for a, p, _ in rows if a >= HEAT_PAD_SHARE * big}
    return [(p, pl) for _, p, pl in rows if p.number in nums]


def _outline(fp, src, proj):
    from .. import project as P
    b = src.get("body") or {}
    if b.get("w") and b.get("h"):
        box = (b["cx"] - b["w"] / 2, b["cy"] - b["h"] / 2, b["cx"] + b["w"] / 2, b["cy"] + b["h"] / 2)
    else:
        box = fp.body_box(P.body_outline(proj))
    return fp.box_board(box), min(box[2] - box[0], box[3] - box[1])


def features(proj: dict, board=None, log=lambda *_: None) -> list[dict]:
    """Per heat source: its size and the copper bottleneck next to it, each
    with the cell size it asks for (mm) and why."""
    from .. import project as P
    from .raster import copper_polygons, crop_region
    board = board or P.load_board(proj)
    region, left_out = crop_region(proj, board, log=lambda *_: None)
    skip = {d["ref"] for d in left_out}
    cu = copper_polygons(board, proj)
    custom = (proj.get("geometry") or {}).get("custom_pads", True)
    cu_names = [l.name for l in board.stackup if l.type == "copper"]
    out, todo = [], []
    for src in proj.get("sources") or []:
        ref = src["ref"]
        fp = board.footprint(ref)
        if ref in skip or fp is None:
            continue
        outline, side_mm = _outline(fp, src, proj)
        out.append(dict(ref=ref, kind="source", width_mm=round(side_mm, 3),
                        cell_mm=side_mm / CELLS_PER_SOURCE,
                        why=f"{ref}'s body, {side_mm:.3g} mm across its smaller side / {CELLS_PER_SOURCE:g}"))
        todo.append((side_mm, src, fp, outline))
    from scipy import ndimage as ndi
    for _, src, fp, outline in sorted(todo, key=lambda t: t[0]):          # small parts first: they lower w_max
        ref = src["ref"]
        # copper wider than this cannot set the size any more
        w_max = CELLS_ACROSS * min([MAX_MM] + [f["cell_mm"] for f in out])
        layer = cu_names[0] if fp.side == "top" else cu_names[-1]
        if src.get("contact") == "pads" or P.step_model(src):
            by = {}
            for p, pl in heat_pads(fp, layer, custom):
                by.setdefault(p.number, []).extend(pl)
            seeds = [(f"pad {n}", pl) for n, pl in by.items()]
        else:
            seeds = [("body", [outline])]
        if not seeds:
            continue
        r = RES_MM
        pts = np.array([q for _, pl in seeds for poly in pl for q in poly] + list(outline), float)
        m = MARGIN_MM + 3 * r
        x0, y0 = pts[:, 0].min() - m, pts[:, 1].min() - m
        nx = int(math.ceil((pts[:, 0].max() + m - x0) / r))
        ny = int(math.ceil((pts[:, 1].max() + m - y0) / r))
        copper = _raster(cu.get(layer, []), x0, y0, nx, ny, r)
        # only the copper within MARGIN_MM of the part counts as its way out
        near = _raster([[outline]] + [[q] for _, pl in seeds for q in pl], x0, y0, nx, ny, r)
        copper &= ndi.distance_transform_edt(~near) * r <= MARGIN_MM
        best = None
        for name, pl in seeds:
            seed = _raster([[q] for q in pl], x0, y0, nx, ny, r)
            w = bottleneck(copper, seed, r, w_max)
            if w is not None and (best is None or w < best[0]):
                best = (w, name)
        if best is not None:
            w, name = best
            out.append(dict(ref=ref, kind="copper", width_mm=round(w, 3), cell_mm=w / CELLS_ACROSS, layer=layer,
                            why=f"the heat leaves {ref}'s {name} through copper {w:.2g} mm wide on {layer} "
                                f"(a track, spokes or a neck) / {CELLS_ACROSS:g} cells across"))
    return out


# ------------------------------------------------------------------ budget
def gpu_cells(proj: dict | None = None) -> tuple[float, str]:
    """(max cells, why): the project's "max_cells" (millions, under "voxel"),
    else MEMORY_SHARE of the GPU's working set (Metal), else of the
    computer's memory, / BYTES_PER_CELL."""
    v = (proj or {}).get("voxel") or {}
    if v.get("max_cells"):
        n = float(v["max_cells"]) * 1e6
        return n, f"the project's limit, {n / 1e6:g} M cells"
    try:
        from . import gpu_info
        gi = gpu_info()
    except Exception:              # noqa: BLE001
        gi = {}
    ws = gi.get("working_set_bytes")
    if ws:
        n = MEMORY_SHARE * ws / BYTES_PER_CELL
        return n, f"{MEMORY_SHARE:.0%} of the GPU's {ws / 2**30:.1f} GB working set at {BYTES_PER_CELL} bytes a cell"
    mem = _ram_bytes()
    n = MEMORY_SHARE * mem / BYTES_PER_CELL
    return n, f"{MEMORY_SHARE:.0%} of this computer's {mem / 2**30:.0f} GB at {BYTES_PER_CELL} bytes a cell"


def _ram_bytes() -> float:
    import os
    try:
        return float(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        return 16 * 2**30


# ------------------------------------------------------------------ choose
def _key(proj: dict) -> str:
    from .. import project as P
    keep = {k: proj.get(k) for k in ("board", "sources", "geometry", "body_outline", "voxel", "materials")}
    try:
        mt = P.board_path(proj).stat().st_mtime
    except (OSError, KeyError, TypeError):
        mt = 0
    return hashlib.sha1((json.dumps(keep, sort_keys=True, default=str) + str(mt)).encode()).hexdigest()


def choose(proj: dict, log=lambda *_: None, settings: dict | None = None) -> dict:
    """The automatic in-plane cell size for the project, with the reasons."""
    key = _key(proj)
    if key in _CACHE:
        return _CACHE[key]
    from .. import project as P
    from . import raster as RA
    board = P.load_board(proj)
    feats = features(proj, board, log=log)
    if feats:
        drv = min(feats, key=lambda f: f["cell_mm"])
        raw = drv["cell_mm"]
        why = drv["why"]
    else:
        drv, raw, why = None, MAX_MM, "no heat sources: the largest automatic size"
    want = nice_floor(min(max(raw, MIN_MM), MAX_MM))
    cap, cap_why = gpu_cells(proj)
    shape = RA.grid_counter(proj, board, settings or {})
    cell, coarsened = want, None
    n = shape(cell)
    while n > cap:
        up = nice_up(cell)
        if up is None:
            break
        coarsened = coarsened or dict(from_mm=want, cells=n)
        cell = up
        n = shape(cell)
    out = dict(cell_mm=cell, wanted_mm=want, raw_mm=round(raw, 4), why=why, driver=drv, features=feats,
               cells=int(n), max_cells=int(cap), max_cells_why=cap_why, coarsened=coarsened,
               over_budget=n > cap,
               rule=dict(cells_across=CELLS_ACROSS, cells_per_source=CELLS_PER_SOURCE, margin_mm=MARGIN_MM,
                         min_mm=MIN_MM, max_mm=MAX_MM))
    if len(_CACHE) > 32:
        _CACHE.clear()
    _CACHE[key] = out
    return out


def brief(a: dict) -> dict:
    """What a case keeps of choose()'s answer (results.json "voxel" > "auto")."""
    return dict(cell_mm=a["cell_mm"], wanted_mm=a["wanted_mm"], why=a["why"], cells=a["cells"],
                max_cells=a["max_cells"], coarsened=a["coarsened"],
                driver=(a.get("driver") or {}).get("ref"), kind=(a.get("driver") or {}).get("kind"))


def summary(a: dict) -> str:
    """One line for the logs."""
    s = f"auto cell size {a['cell_mm']:g} mm"
    if a.get("coarsened"):
        c = a["coarsened"]
        s += (f" (the copper asks for {c['from_mm']:g} mm, but that grid would hold {c['cells'] / 1e6:.1f} M cells, "
              f"over the {a['max_cells'] / 1e6:.0f} M this GPU can hold)")
    else:
        s += f": {a['why']}"
    return s + f"; about {a['cells'] / 1e6:.2f} M cells"
