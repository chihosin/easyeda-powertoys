"""Natural convection: h of each surface from its solved temperature.

A convection boundary with h_mode "natural" gets, for every surface group it
covers, h from a textbook correlation at that group's area-weighted mean
temperature rise over the air (elmer.run iterates: solve, update h, solve
again until every h moves by less than 1 %).

  up-facing hot plate     Nu = 0.54 Ra^1/4 (Ra < 1e7), 0.15 Ra^1/3 above
  down-facing hot plate   Nu = 0.27 Ra^1/4
  vertical surface        Churchill-Chu: Nu = (0.825 + 0.387 Ra^1/6 /
                          (1 + (0.492/Pr)^(9/16))^(8/27))^2

with Ra = g beta dT L^3 / (nu alpha), air properties at the film temperature,
beta = 1 / T_film, and the length L of each group:

  group                  horizontal board            vertical board
  top_* / bottom_*       up / down, L = A / P        vertical, L = board height
  edges                  vertical, L = thickness     vertical, L = thickness
  src_<REF>_top          up, L = body A / P          vertical, L = body length
  src_<REF>_sides        vertical, L = body height   vertical, L = body length

A face colder than the air uses |dT| (same correlation).
"""
from __future__ import annotations

import math

G = 9.81
DT0 = 20.0                       # K, the first guess
TOL = 0.01                       # relative change in h that ends the iteration
MAX_SOLVES = 6


def air(t_film_c: float):
    """(k W/mK, nu m2/s, alpha m2/s, Pr) of air at about 1 atm."""
    T = t_film_c + 273.15
    k = 0.0241 * (T / 273.15) ** 0.81
    nu = 1.33e-5 * (T / 273.15) ** 1.75
    pr = 0.71
    return k, nu, nu / pr, pr


def h_value(kind: str, L_mm: float, dT: float, t_air: float) -> float:
    """Heat-transfer coefficient (W/m2K) of a surface of orientation kind
    ("up", "down", "vertical") and length L (mm) dT above the air."""
    dT = max(abs(dT), 0.05)
    L = max(L_mm, 0.1) * 1e-3
    k, nu, alpha, pr = air(t_air + dT / 2)
    ra = G * dT * L ** 3 / ((t_air + dT / 2 + 273.15) * nu * alpha)
    if kind == "up":
        nu_ = 0.54 * ra ** 0.25 if ra < 1e7 else 0.15 * ra ** (1 / 3)
    elif kind == "down":
        nu_ = 0.27 * ra ** 0.25
    else:
        nu_ = (0.825 + 0.387 * ra ** (1 / 6) / (1 + (0.492 / pr) ** (9 / 16)) ** (8 / 27)) ** 2
    return nu_ * k / L


SMALL_FACES = ("own", "board")


def small_faces(proj: dict) -> str:
    """How the board's edges and the parts' faces get their h
    (proj["natural"]["small_faces"]):
      "own"           their own orientation and length (the edges' thickness,
                      the body's size): the textbook rule for an isolated face;
      "board"         the board top's: they sit in the board's own warm, slow
                      air rather than in open air. (Their own orientation over
                      the board's length gives within about 1 % of the same.)"""
    v = ((proj.get("natural") or {}).get("small_faces") or "own")
    return v if v in SMALL_FACES else "own"


def group_geometry(group: str, proj: dict, info: dict) -> tuple[str, float]:
    """(orientation kind, length mm) of a surface group."""
    vertical = ((proj.get("geometry") or {}).get("orientation") or "horizontal") == "vertical"
    thick = float(info.get("thickness") or 1.6)
    if group.startswith(("top_", "bottom_")):
        if vertical:
            return "vertical", _board_height(info)
        return ("up" if group.startswith("top_") else "down"), _board_ap(info)
    mode = small_faces(proj)
    if mode != "own":
        L_board = _board_height(info) if vertical else _board_ap(info)
        return ("vertical" if vertical else "up"), L_board
    return _own_geometry(group, proj, vertical, thick)


def _own_geometry(group: str, proj: dict, vertical: bool, thick: float) -> tuple[str, float]:
    """A small face's own (orientation kind, length mm)."""
    if group == "edges":
        return "vertical", thick
    if group.startswith("src_") or group.startswith("sources_"):
        ref = group[4:].rsplit("_", 1)[0] if group.startswith("src_") else None
        body = _body(proj, ref)
        w, l, t = body
        if group.endswith("_top"):
            return ("vertical", max(w, l)) if vertical else ("up", w * l / (2 * (w + l)))
        return ("vertical", max(w, l)) if vertical else ("vertical", t)
    return "vertical", thick


def _board_ap(info: dict) -> float:
    pts = info.get("outline") or []
    if pts and isinstance(pts[0], (list, tuple)) and len(pts[0]) and isinstance(pts[0][0], (list, tuple)):
        pts = pts[0]
    if len(pts) >= 3:
        a = 0.5 * abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1])))
        p = sum(math.hypot(x1 - x0, y1 - y0) for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]))
        if p > 0:
            return a / p
    return 10.0


def _board_height(info: dict) -> float:
    pts = info.get("outline") or []
    if pts and isinstance(pts[0], (list, tuple)) and len(pts[0]) and isinstance(pts[0][0], (list, tuple)):
        pts = pts[0]
    ys = [p[1] for p in pts]
    return (max(ys) - min(ys)) if ys else 50.0


def _body(proj: dict, ref: str | None):
    srcs = [s for s in proj.get("sources", []) if ref is None or s.get("ref") == ref] or proj.get("sources", [])
    if not srcs:
        return 5.0, 5.0, 2.0
    b = srcs[0].get("body") or {}
    return float(b.get("w") or 5), float(b.get("h") or 5), float(b.get("t") or 2)


def mixed(h_natural: float, h_forced) -> float:
    """Mixed convection (Churchill-Usagi, n = 3, transverse / assisting
    flow): h = (h_N^3 + h_F^3)^(1/3). A natural-convection boundary with
    "h_forced" (W/m2K, a fan's forced-convection h) gets this blend: the
    forced h at high air speed, natural convection as the fan stops."""
    if not h_forced:
        return h_natural
    return (h_natural ** 3 + float(h_forced) ** 3) ** (1.0 / 3.0)


def initial(proj: dict, info: dict, group: str, t_air: float) -> float:
    kind, L = group_geometry(group, proj, info)
    return h_value(kind, L, DT0, t_air)
