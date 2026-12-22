"""Solder mask: where a board is masked and where its copper (or laminate) is
exposed, and the split of each case's board-face surfaces into those parts.

The 3D model has no mask layer. Its effect is on the boundaries:
  - convection / radiation: masked surfaces radiate like the mask (the
    boundary's own emissivity, ~0.9); exposed copper radiates like its finish
    (bare copper, HASL, ENIG: ~0.05-0.15), and the mask adds its small
    conduction resistance t/k in series with 1/h
  - a fixed temperature (cold plate, heatsink): exposed copper touches it
    (through any interface layers); masked areas touch it through the mask
    as well, or not at all (bc["masked"] = "none")

Openings are read from the board file: every pad on F.Mask / B.Mask (grown by
its solder-mask margin) and every filled shape or zone drawn on a mask layer,
which is how exposed copper areas for a heatsink are made. Vias follow
their tenting: a via's own (tenting (front ..) (back ..)) setting, else the
board's (setup (tenting ..)), else KiCad 8's plot setting viasonmask; a via
that is not tented on a side gets an opening of its land (grown by the
board's pad-to-mask clearance) on that side, if it reaches that outer layer.

The split is made per case on the finished mesh (split_case_mesh): every
board-face triangle of top_cu / top_bare / bottom_cu / bottom_bare whose
centre lies in an opening moves to "<group>_open". The mesh itself is not
changed; opening edges are as sharp as the elements there.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from . import kicad as K

FINISHES = {          # exposed-copper emissivity by surface finish (typical, clean)
    "osp": ("Bare copper / OSP", 0.10),
    "hasl": ("HASL (tin-lead or lead-free)", 0.10),
    "enig": ("ENIG (gold)", 0.05),
    "silver": ("Immersion silver", 0.05),
    "tin": ("Immersion tin", 0.07),
    "custom": ("Custom", None),
}
MASK_K = 0.25          # W/mK, typical liquid photoimageable mask
MASK_T = 0.02          # mm, when the stack-up gives none
SPLIT = {"top_cu": "F", "top_bare": "F", "bottom_cu": "B", "bottom_bare": "B"}


def mode(proj: dict) -> str:
    """"board" (read the mask from the board file) or "none" (no mask: every
    board face is one surface, the behaviour before masks were read)."""
    return (proj.get("geometry") or {}).get("solder_mask") or "none"


def finish_emissivity(proj: dict) -> float:
    m = proj.get("materials") or {}
    if m.get("finish_emissivity") is not None:
        return float(m["finish_emissivity"])
    return FINISHES.get(m.get("finish") or "hasl", FINISHES["hasl"])[1] or 0.1


def _on_mask(layers, side):
    want = f"{side}.Mask"
    return any(l in (want, "*.Mask", "F&B.Mask") for l in layers)


def openings(board_path) -> dict:
    """{"F": [polygon...], "B": [...], "t": {"F": mm, "B": mm}, "count": {...}}
    in board coordinates (mm)."""
    root = K.parse_sexpr(Path(board_path).read_text(encoding="utf-8"))
    setup = K.child(root, "setup")
    clear = K._f(K.child(setup, "pad_to_mask_clearance")) if setup and K.child(setup, "pad_to_mask_clearance") else 0.0
    t = {"F": None, "B": None}
    st = K.child(setup, "stackup") if setup else None
    for l in K.children(st, "layer") if st else []:
        if l[1] in ("F.Mask", "B.Mask"):
            ts = K.children(l, "thickness")
            if ts:
                t[l[1][0]] = sum(K._f(x) for x in ts)
    out = {"F": [], "B": []}
    cnt = {"F": {"pads": 0, "shapes": 0, "vias": 0}, "B": {"pads": 0, "shapes": 0, "vias": 0}}

    def add(side, pts, what):
        if len(pts) >= 3 and abs(K.poly_area(pts)) > 1e-6:
            out[side].append([(float(x), float(y)) for x, y in pts])
            cnt[side][what] += 1

    for kind in ("gr_rect", "gr_circle", "gr_poly"):
        for g in K.children(root, kind):
            lays = K._layers_of(g)
            pts, closed = K._shape_points(g)
            fill = K.child(g, "fill")
            filled = fill is not None and len(fill) > 1 and fill[1] in ("yes", "solid")
            if closed and (filled or kind == "gr_poly"):
                for side in ("F", "B"):
                    if _on_mask(lays, side):
                        add(side, pts, "shapes")
    for z in K.children(root, "zone"):
        zl = K._layers_of(z)
        for fpoly in K.children(z, "filled_polygon"):
            lay = K.child(fpoly, "layer")
            lay = lay[1] if lay else (zl[0] if zl else "")
            for side in ("F", "B"):
                if lay == f"{side}.Mask":
                    add(side, K._xy_list(K.child(fpoly, "pts")), "shapes")
    for f in K.children(root, "footprint"):
        at = K.child(f, "at")
        fx, fy = K._f(at, 1), K._f(at, 2)
        fa = K._f(at, 3) if len(at) > 3 else 0.0
        fm = K.child(f, "solder_mask_margin")
        f_margin = K._f(fm) if fm else None
        for kind in ("fp_rect", "fp_circle", "fp_poly"):
            for g in K.children(f, kind):
                lay = K.child(g, "layer")
                lay = lay[1] if lay else ""
                pts, closed = K._shape_points(g)
                if closed and lay in ("F.Mask", "B.Mask"):
                    bp = [(fx + rx, fy + ry) for rx, ry in (K.rot(x, y, fa) for x, y in pts)]
                    add(lay[0], bp, "shapes")
        for p in K.children(f, "pad"):
            lays = K._layers_of(p)
            sides = [s for s in ("F", "B") if _on_mask(lays, s)]
            if not sides:
                continue
            pat = K.child(p, "at")
            px, py = K._f(pat, 1), K._f(pat, 2)
            pa = K._f(pat, 3) if len(pat) > 3 else 0.0
            sz = K.child(p, "size")
            rx, ry = K.rot(px, py, fa)
            pm = K.child(p, "solder_mask_margin")
            m = K._f(pm) if pm else (f_margin if f_margin is not None else clear)
            pad = K.Pad(str(p[1]), p[2], p[3] if p[3] != "custom" else "rect", fx + rx, fy + ry,
                        max(K._f(sz, 1) + 2 * m, 1e-3), max(K._f(sz, 2) + 2 * m, 1e-3), pa, [], "")
            for side in sides:
                add(side, K.pad_polygon(pad), "pads")
    # vias: tented (masked) unless their own or the board's tenting says no
    board_tent = via_tenting(K.child(setup, "tenting") if setup else None, None)
    if board_tent is None:
        pp = K.child(setup, "pcbplotparams") if setup else None
        vom = K.child(pp, "viasonmask") if pp else None
        board_tent = {"F": True, "B": True} if vom is None or str(vom[1]) in ("no", "false") else {"F": False, "B": False}
    for v in K.children(root, "via"):
        tent = via_tenting(K.child(v, "tenting"), board_tent)
        lays = K._layers_of(v)
        lays = list(lays[:2]) if len(lays) >= 2 else ["F.Cu", "B.Cu"]
        at = K.child(v, "at")
        r = K._f(K.child(v, "size")) / 2 + clear
        for side in ("F", "B"):
            if not tent[side] and f"{side}.Cu" in lays and r > 0:
                add(side, K.circle_points(K._f(at, 1), K._f(at, 2), r, 16), "vias")
    return dict(F=out["F"], B=out["B"], t=t, count=cnt)


def via_tenting(node, default):
    """{"F": bool, "B": bool} tented per side from a (tenting ...) node: KiCad 9+
    (tenting (front yes) (back no)), KiCad 8 (tenting front back: the sides
    listed are tented). A side the node does not give takes `default`; no node
    (or default None and nothing given) -> default."""
    if node is None:
        return default
    out = dict(default) if default else {}
    subs = {str(x[0]): str(x[1]) for x in node[1:] if isinstance(x, list) and len(x) > 1}
    bare = [str(x) for x in node[1:] if not isinstance(x, list)]
    if subs:
        for key, side in (("front", "F"), ("back", "B")):
            if key in subs:
                out[side] = subs[key] in ("yes", "true")
    elif bare or len(node) == 1:
        out = {"F": "front" in bare, "B": "back" in bare}
    if "F" not in out or "B" not in out:
        return default if not out else {"F": out.get("F", True), "B": out.get("B", True)}
    return out


def _in_any(px, py, polys):
    """Vectorised point-in-polygon (even-odd per polygon, union over polygons)."""
    inside = np.zeros(len(px), dtype=bool)
    for poly in polys:
        q = np.asarray(poly, dtype=float)
        x0, y0 = q[:, 0].min(), q[:, 1].min()
        x1, y1 = q[:, 0].max(), q[:, 1].max()
        cand = np.nonzero(~inside & (px >= x0) & (px <= x1) & (py >= y0) & (py <= y1))[0]
        if not len(cand):
            continue
        x, y = px[cand], py[cand]
        c = np.zeros(len(cand), dtype=bool)
        xj, yj = q[-1]
        for xi, yi in q:
            cross = ((yi > y) != (yj > y)) & (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-30) + xi)
            c ^= cross
            xj, yj = xi, yi
        inside[cand[c]] = True
    return inside


def _cached_openings(proj: dict, out: Path) -> dict:
    from . import project as P
    bp = Path(P.board_path(proj))
    f = out / "mask_openings.json"
    key = f"{bp}:{bp.stat().st_mtime_ns}:vias"      # ":vias": via tenting read (older caches are re-read)
    try:
        d = json.loads(f.read_text())
        if d.get("key") == key:
            return d
    except (OSError, ValueError):
        pass
    d = openings(bp)
    d["key"] = key
    try:
        f.write_text(json.dumps(d))
    except OSError:
        pass
    return d


def split_case_mesh(case_dir: Path, proj: dict, info: dict, out: Path, log=print) -> dict:
    """Move the exposed board-face triangles of a case's Elmer mesh to
    "<group>_open" surfaces. Returns {group: open group} for the groups that
    have exposed parts (empty when the mask is not read). The case's
    mesh.boundary / mesh.names are rewritten as new files (they are hard links
    to the shared mesh)."""
    if mode(proj) != "board":
        return {}
    op = _cached_openings(proj, out)
    if not op["F"] and not op["B"]:
        log("solder mask: the board has no mask openings: every board face is masked")
    mdir = Path(case_dir) / "mesh"
    if (mdir / "mesh.npz").exists():               # own solver: binary mesh, no Elmer text files
        return _split_npz(mdir, op, info, log)
    names_txt = (mdir / "mesh.names").read_text()
    from .elmer import read_names
    _, bcs = read_names(mdir)
    nodes = np.loadtxt(mdir / "mesh.nodes", usecols=(0, 2, 3), ndmin=2)
    xy = np.zeros((int(nodes[:, 0].max()) + 1, 2))
    xy[nodes[:, 0].astype(int)] = nodes[:, 1:3]
    lines = (mdir / "mesh.boundary").read_text().splitlines()
    rows = [l.split() for l in lines]
    tag = np.array([int(r[1]) for r in rows])
    cx, cy = info["frame"]["cx"], info["frame"]["cy"]
    nxt = max(bcs.values()) + 1
    new_names, split, stats = [], {}, {}
    for grp, side in SPLIT.items():
        gid = bcs.get(grp)
        if gid is None:
            continue
        sel = np.nonzero(tag == gid)[0]
        if not len(sel) or not op[side]:
            continue
        cen = np.array([xy[[int(v) for v in rows[i][5:8]]].mean(axis=0) for i in sel])
        bx, by = cen[:, 0] + cx, cy - cen[:, 1]               # model frame -> board mm
        inside = _in_any(bx, by, op[side])
        if not inside.any():
            continue
        oid = nxt
        nxt += 1
        for i in sel[inside]:
            rows[i][1] = str(oid)
        new_names.append(f"$ {grp}_open = {oid}")
        split[grp] = f"{grp}_open"
        stats[grp] = (int(inside.sum()), len(sel))
    if not split:
        return {}
    tmp = mdir / "mesh.boundary.tmp"
    tmp.write_text("\n".join(" ".join(r) for r in rows) + "\n")
    os.replace(tmp, mdir / "mesh.boundary")             # a new file: the shared mesh is untouched
    tmp = mdir / "mesh.names.tmp"
    tmp.write_text(names_txt.rstrip("\n") + "\n" + "\n".join(new_names) + "\n")
    os.replace(tmp, mdir / "mesh.names")
    log("solder mask: exposed triangles " + ", ".join(f"{g} {a} of {n}" for g, (a, n) in stats.items()) +
        f" (openings: top {len(op['F'])}, bottom {len(op['B'])})")
    return split


def _split_npz(mdir: Path, op: dict, info: dict, log=print) -> dict:
    """split_case_mesh for a case with mesh.npz (mesh_io): the same rule on
    arrays; the case gets its own new mesh.npz and mesh.names."""
    from . import mesh_io
    m = mesh_io.load_npz(mdir / "mesh.npz")
    bcs = dict(m["boundaries"])
    cx, cy = info["frame"]["cx"], info["frame"]["cy"]
    cen = m["X"][m["bnd"]][:, :, :2].mean(axis=1)
    bx, by = cen[:, 0] + cx, cy - cen[:, 1]
    nxt = max(bcs.values()) + 1
    split, stats = {}, {}
    ids = m["bnd_id"].copy()
    for grp, side in SPLIT.items():
        gid = bcs.get(grp)
        if gid is None or not op[side]:
            continue
        sel = np.nonzero(m["bnd_id"] == gid)[0]
        if not len(sel):
            continue
        inside = _in_any(bx[sel], by[sel], op[side])
        if not inside.any():
            continue
        ids[sel[inside]] = nxt
        bcs[f"{grp}_open"] = nxt
        split[grp] = f"{grp}_open"
        stats[grp] = (int(inside.sum()), len(sel))
        nxt += 1
    if not split:
        return {}
    m["bnd_id"], m["boundaries"] = ids, bcs
    mesh_io.save_npz(m, mdir / "mesh.npz")          # a new file: the shared mesh.npz is untouched
    mesh_io.write_names(m, mdir)
    log("solder mask: exposed triangles " + ", ".join(f"{g} {a} of {n}" for g, (a, n) in stats.items()) +
        f" (openings: top {len(op['F'])}, bottom {len(op['B'])})")
    return split


def mask_resistance(proj: dict, side: str, op: dict | None = None) -> float:
    """Mask conduction t / k (m2K/W) on a side ("F"/"B")."""
    m = proj.get("materials") or {}
    t = m.get("mask_t")
    if t is None and op is not None:
        t = (op.get("t") or {}).get(side)
    t = float(t if t else MASK_T)
    return t * 1e-3 / float(m.get("mask_k") or MASK_K)
