"""The voxel grid for the app's Grid step: grid lines and what fills each cell.

build(proj) rasterises the project as the solve will (same settings, same
reader) and keeps the last grid, so moving a plane slider only slices an
array. Cell classes (CLASSES): 0 nothing, 1 laminate, 2 copper, 3 via,
4 solder / attach, 5 part. Coordinates in mm, model frame: x right, y up
(the board as KiCad shows it), z up from the lowest cell.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time

import numpy as np

CLASSES = ["nothing", "laminate", "copper", "via", "solder / attach", "part"]
BYTES_PER_CELL = 400      # GPU + host memory per cell: 1.2 GB peak for 3.15 M cells (buck, M4)

_CACHE: dict = {}


def _key(proj: dict) -> str:
    from .. import project as P
    keep = {k: v for k, v in proj.items() if not k.startswith("_") and k not in ("boundaries", "case", "ambient_C", "study")}
    try:
        mt = P.board_path(proj).stat().st_mtime
    except OSError:
        mt = 0
    return hashlib.sha1((json.dumps(keep, sort_keys=True, default=str) + str(mt)).encode()).hexdigest()


def build(proj: dict, log=lambda *_: None) -> dict:
    """The grid of the project as it is in the browser (cached by content)."""
    key = _key(proj)
    if _CACHE.get("key") == key:
        return _CACHE["grid"]
    from . import raster as RA
    from .solve import settings, build_args
    s = settings(proj)
    t0 = time.perf_counter()
    r = RA.build(proj, log=log, **build_args(s))
    dt = time.perf_counter() - t0
    m, g = r.model, r.model.grid
    act = m.active
    cls = np.zeros(g.shape, np.uint8)
    levels = []
    for i, L in enumerate(r.levels):
        k0, k1 = L["k0"], L["k1"]
        a = act[k0:k1]
        if L["type"] == "copper":
            f = r.frac.get(L["name"])
            outer = i == 0 or i == len(r.levels) - 1
            c = np.where(f >= 0.5, 2, 0 if outer else 1).astype(np.uint8)
            cls[k0:k1] = np.where(a, c[None], 0)
        else:
            cls[k0:k1][a] = 1
        levels.append(dict(name=L["name"], type=L["type"], k0=k0, k1=k1,
                           z0=float(g.zf[k0] * 1e3), z1=float(g.zf[k1] * 1e3)))
    vc = r.frame.get("via_cells")
    if vc is not None:
        cls[vc & (cls == 1)] = 3
    parts = []
    for ref, sd in r.sources.items():
        cls[sd["attach"] & act] = 4
        cls[sd["body"] & act] = 5
        b = sd["body"]
        if b.any():
            ks, js, is_ = (np.nonzero(b.any(axis=ax))[0] for ax in ((1, 2), (0, 2), (0, 1)))
            parts.append(dict(ref=ref, side=sd.get("side"), i=[int(is_[0]), int(is_[-1])],
                              j=[int(js[0]), int(js[-1])], k=[int(ks[0]), int(ks[-1])]))
    n_act = int(act.sum())
    stats = dict(cells=int(g.size), active=n_act, nx=g.nx, ny=g.ny, nz=g.nz,
                 dx=[float(g.dx.min() * 1e3), float(g.dx.max() * 1e3)],
                 dy=[float(g.dy.min() * 1e3), float(g.dy.max() * 1e3)],
                 dz=[float(g.dz.min() * 1e3), float(g.dz.max() * 1e3)],
                 memory_MB=round(g.size * BYTES_PER_CELL / 1e6), seconds=round(dt, 2),
                 vias=r.frame.get("vias", 0))
    out = dict(xf=g.xf * 1e3, yf=g.yf * 1e3, zf=g.zf * 1e3, cls=cls, levels=levels, parts=parts,
               stats=stats, settings=s, via_types=r.frame.get("via_types") or [],
               frame=dict(cx=float(r.frame["frame"]["cx_mm"]), cy=float(r.frame["frame"]["cy_mm"])),
               auto=auto_info(proj, s))
    _CACHE.update(key=key, grid=out)
    return out


def auto_info(proj: dict, s: dict) -> dict | None:
    """What the automatic cell size picks for the project (also when the
    project sets its own size: the step shows both), with every feature
    looked at and the GPU's cell budget."""
    from . import autosize
    from .solve import settings
    try:
        base = settings(proj, resolve=False)
        a = autosize.choose(proj, settings={k: v for k, v in base.items() if k != "cell_mm"})
    except Exception as e:                    # noqa: BLE001  (the grid itself is still shown)
        return dict(error=str(e))
    feats = [dict(ref=f["ref"], kind=f["kind"], width_mm=f["width_mm"], cell_mm=round(f["cell_mm"], 4), why=f["why"])
             for f in a["features"]]
    return dict(on=bool(s.get("auto")), cell_mm=a["cell_mm"], wanted_mm=a["wanted_mm"], why=a["why"],
                cells=a["cells"], max_cells=a["max_cells"], max_cells_why=a["max_cells_why"],
                coarsened=a["coarsened"], over_budget=a["over_budget"], features=feats, rule=a["rule"],
                driver=(a.get("driver") or {}).get("ref"))


def describe(proj: dict) -> dict:
    """Grid lines, levels, parts and sizes (JSON)."""
    G = build(proj)
    r = lambda a: [round(float(v), 4) for v in a]
    return dict(xf=r(G["xf"]), yf=r(G["yf"]), zf=r(G["zf"]), levels=G["levels"], parts=G["parts"],
                stats=G["stats"], settings=G["settings"], classes=CLASSES, via_types=G["via_types"],
                frame=G["frame"], auto=G.get("auto"))


def plane(proj: dict, ax: str, idx: int) -> dict:
    """Cell classes on one plane of cells: ax "z" -> [ny, nx] at cell row k;
    "y" -> [nz, nx] at row j; "x" -> [nz, ny] at column i. Base64 uint8,
    row-major, first row at the lowest y / z."""
    G = build(proj)
    c = G["cls"]
    n = {"z": c.shape[0], "y": c.shape[1], "x": c.shape[2]}[ax]
    idx = int(min(max(idx, 0), n - 1))
    a = c[idx] if ax == "z" else c[:, idx, :] if ax == "y" else c[:, :, idx]
    a = np.ascontiguousarray(a)
    return dict(ax=ax, index=idx, rows=a.shape[0], cols=a.shape[1],
                data=base64.b64encode(a.tobytes()).decode())
