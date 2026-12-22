"""Reader for KiCad .kicad_pcb files (KiCad 7-10 s-expression format).

Plain Python, no dependencies. Generalised from tools/kicad_parse.py:
multilayer stack-ups, any Edge.Cuts outline (lines, arcs, circles, polygons,
cut-outs), round/oval/rect pads, through-hole pad drills, arc tracks and
blind/buried vias.

Coordinates are KiCad board millimetres (x right, y DOWN).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def parse_sexpr(text: str):
    stack: list[list] = [[]]
    pos, n = 0, len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip() == "":
                break
            raise ValueError(f"cannot parse at {pos}: {text[pos:pos + 40]!r}")
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            done = stack.pop()
            stack[-1].append(done)
        elif m.group(3) is not None:
            stack[-1].append(m.group(3))
        else:
            stack[-1].append(m.group(4))
    return stack[0][0]


def children(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def child(node, name, default=None):
    for c in node:
        if isinstance(c, list) and c and c[0] == name:
            return c
    return default


def _f(node, i=1, default=0.0):
    try:
        return float(node[i])
    except (TypeError, IndexError, ValueError):
        return default


def _xy(node):
    return (float(node[1]), float(node[2]))


def _xy_list(pts_node):
    return [(float(p[1]), float(p[2])) for p in children(pts_node, "xy")]


def rot(x, y, deg):
    """KiCad rotation (positive = CCW on screen, y down)."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return x * c + y * s, -x * s + y * c


def arc_points(a, m, b, max_seg_deg=10.0):
    """Points along the circular arc start a -> mid m -> end b."""
    (x1, y1), (x2, y2), (x3, y3) = a, m, b
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return [a, b]
    ux = ((x1**2 + y1**2) * (y2 - y3) + (x2**2 + y2**2) * (y3 - y1) + (x3**2 + y3**2) * (y1 - y2)) / d
    uy = ((x1**2 + y1**2) * (x3 - x2) + (x2**2 + y2**2) * (x1 - x3) + (x3**2 + y3**2) * (x2 - x1)) / d
    r = math.hypot(x1 - ux, y1 - uy)
    t1 = math.atan2(y1 - uy, x1 - ux)
    t2 = math.atan2(y2 - uy, x2 - ux)
    t3 = math.atan2(y3 - uy, x3 - ux)

    def ccw(s, e):
        return (e - s) % (2 * math.pi)
    if ccw(t1, t2) <= ccw(t1, t3):
        sweep = ccw(t1, t3)
    else:
        sweep = -ccw(t3, t1)
    n = max(2, int(math.ceil(abs(math.degrees(sweep)) / max_seg_deg)))
    return [(ux + r * math.cos(t1 + sweep * i / n), uy + r * math.sin(t1 + sweep * i / n)) for i in range(n + 1)]


def circle_points(cx, cy, r, n=24):
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def poly_area(pts):
    a = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        a += x0 * y1 - x1 * y0
    return a / 2


# --------------------------------------------------------------------------
@dataclass
class Pad:
    number: str
    type: str          # smd / thru_hole / np_thru_hole / connect
    shape: str
    x: float           # board coords (centre)
    y: float
    w: float
    h: float
    angle: float       # absolute rotation (deg)
    layers: list[str]
    net: str
    drill: float = 0.0  # round-equivalent drill (min dimension for oval)
    lx: float = 0.0    # footprint-local position
    ly: float = 0.0
    prims: list = field(default_factory=list)   # custom pads: primitive outlines, pad frame (not rotated)


@dataclass
class Footprint:
    lib_id: str
    ref: str
    value: str
    layer: str
    x: float
    y: float
    angle: float
    pads: list[Pad] = field(default_factory=list)
    courtyard: tuple | None = None   # (xmin, ymin, xmax, ymax) local
    fab: tuple | None = None
    models: list = field(default_factory=list)   # [{path, offset, scale, rotate}]

    @property
    def side(self):
        return "bottom" if self.layer.startswith("B.") else "top"

    def pads_box(self):
        """Bounding box of the pads (footprint-local), or None without pads."""
        if not self.pads:
            return None
        xs, ys = [], []
        for p in self.pads:
            xs += [p.lx - p.w / 2, p.lx + p.w / 2]
            ys += [p.ly - p.h / 2, p.ly + p.h / 2]
        return (min(xs), min(ys), max(xs), max(ys))

    def local_box(self):
        """The part's keep-out outline, footprint-local: the courtyard, else
        the fab outline, else the pads (part outlines, heights, airflow
        obstacles). A heat source's body uses body_box."""
        if self.courtyard:
            return self.courtyard
        if self.fab:
            return self.fab
        return self.pads_box() or (-0.5, -0.5, 0.5, 0.5)

    def fab_is_package(self) -> bool:
        """Is the fab box a credible package outline? Not when the fab layer
        holds only a pin-1 mark or a fragment: it must span at least 35 % of
        the pads' extent on each axis (a gull-wing SOT-363 body is ~48 % of
        its pad span) and lie within the courtyard, when there is one."""
        f = self.fab
        if not f or f[2] - f[0] < 0.2 or f[3] - f[1] < 0.2:
            return False
        pb = self.pads_box()
        if pb and (f[2] - f[0] < 0.35 * (pb[2] - pb[0]) or f[3] - f[1] < 0.35 * (pb[3] - pb[1])):
            return False
        c = self.courtyard
        if c and (f[0] < c[0] - 0.05 or f[1] < c[1] - 0.05 or f[2] > c[2] + 0.05 or f[3] > c[3] + 0.05):
            return False
        return True

    def body_box(self, outline: str = "fab"):
        """A heat source's body outline, footprint-local. outline "fab" (the
        default; the project's body_outline): the package outline on the fab
        layer (F.Fab / B.Fab) when it is credible, else the courtyard, else
        the pads. The courtyard adds the placement margin (a TOLL: courtyard
        13.8 x 10.6 mm, package 10.375 x 9.9 mm), so a body sized from it
        puts its attach over bare laminate. outline "courtyard": local_box
        (the courtyard, else the fab outline, else the pads)."""
        if outline == "courtyard":
            return self.local_box()
        if self.fab_is_package():
            return self.fab
        return self.courtyard or self.pads_box() or (-0.5, -0.5, 0.5, 0.5)

    def body_from(self, outline: str = "fab") -> str:
        """Where body_box(outline) comes from: "fab", "courtyard", "pads" or "none"."""
        if outline == "courtyard":
            return "courtyard" if self.courtyard else ("fab" if self.fab else ("pads" if self.pads else "none"))
        if self.fab_is_package():
            return "fab"
        return "courtyard" if self.courtyard else ("pads" if self.pads else "none")

    def to_board(self, lx, ly):
        rx, ry = rot(lx, ly, self.angle)
        return self.x + rx, self.y + ry

    def box_board(self, box):
        x0, y0, x1, y1 = box
        return [self.to_board(lx, ly) for lx, ly in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


@dataclass
class Via:
    x: float
    y: float
    size: float
    drill: float
    net: str
    layers: tuple[str, str] = ("F.Cu", "B.Cu")
    kind: str = "through"     # through | blind | micro (KiCad's via type token)


@dataclass
class Layer:
    name: str
    type: str          # "copper" or "dielectric"
    thickness: float
    material: str | None = None
    file_thickness: float | None = None     # as in the board file, when overridden (apply_thickness)


@dataclass
class Poly:
    layer: str
    net: str
    pts: list[tuple[float, float]]


@dataclass
class Board:
    path: Path
    outline: list[list[tuple[float, float]]]  # closed loops; [0] = outer
    stackup: list[Layer]                       # copper + dielectric only, top to bottom
    footprints: list[Footprint]
    vias: list[Via]
    zones: list[Poly]
    graphics: list[Poly]
    tracks: list[tuple]                        # (layer, net, x0, y0, x1, y1, width)
    warnings: list[str] = field(default_factory=list)
    embedded: dict = field(default_factory=dict)   # embedded file name -> base64 (zstd) text

    @property
    def bbox(self):
        pts = self.outline[0]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    @property
    def size(self):
        x0, y0, x1, y1 = self.bbox
        return x1 - x0, y1 - y0

    @property
    def thickness(self):
        return sum(l.thickness for l in self.stackup)

    def copper_layers(self):
        return [l.name for l in self.stackup if l.type == "copper"]

    def layer_z(self):
        """{layer name: (z_bottom, z_top)} measured from the board bottom."""
        out, z = {}, self.thickness
        for l in self.stackup:
            out[l.name] = (z - l.thickness, z)
            z -= l.thickness
        return out

    def footprint(self, ref):
        for f in self.footprints:
            if f.ref == ref:
                return f
        return None


# --------------------------------------------------------------------------
def _layers_of(node):
    lay = child(node, "layers")
    if lay:
        return list(lay[1:])
    l1 = child(node, "layer")
    return [l1[1]] if l1 else []


def _net_of(node):
    n = child(node, "net")
    if not n:
        return ""
    return n[-1] if len(n) > 1 else ""   # KiCad <=8: (net 3 "name"); 10: (net "name")


def expand_layers(layers, copper):
    out = []
    for l in layers:
        if l == "*.Cu":
            out += copper
        elif l == "F&B.Cu":
            out += ["F.Cu", "B.Cu"]
        elif l.endswith(".Cu"):
            out.append(l)
    return [l for l in dict.fromkeys(out) if l in copper]


def _shape_points(g, local=False):
    """Points of a graphic item (line/arc -> open polyline, rect/circle/poly
    -> closed loop). Returns (points, closed)."""
    kind = g[0].split("_", 1)[1]
    if kind == "line":
        return [_xy(child(g, "start")), _xy(child(g, "end"))], False
    if kind == "arc":
        s, m, e = child(g, "start"), child(g, "mid"), child(g, "end")
        if m is not None:
            return arc_points(_xy(s), _xy(m), _xy(e)), False
        # KiCad 6 style: start = centre, end = start point, angle
        c, p = _xy(s), _xy(e)
        ang = math.radians(_f(child(g, "angle")))
        r = math.hypot(p[0] - c[0], p[1] - c[1])
        t0 = math.atan2(p[1] - c[1], p[0] - c[0])
        n = max(2, int(abs(math.degrees(ang)) / 10))
        return [(c[0] + r * math.cos(t0 + ang * i / n), c[1] + r * math.sin(t0 + ang * i / n)) for i in range(n + 1)], False
    if kind == "rect":
        (x0, y0), (x1, y1) = _xy(child(g, "start")), _xy(child(g, "end"))
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True
    if kind == "circle":
        c, e = _xy(child(g, "center")), _xy(child(g, "end"))
        return circle_points(c[0], c[1], math.hypot(e[0] - c[0], e[1] - c[1]), 48), True
    if kind == "poly":
        return _xy_list(child(g, "pts")), True
    return [], False


def _bezier(pts, n=16):
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = pts[:4]
    out = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
        out.append((a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3))
    return out


def _thick(polyline, w):
    """An open polyline of width w as one rectangle per segment."""
    return [track_polygon(a[0], a[1], b[0], b[1], w) for a, b in zip(polyline, polyline[1:]) if w > 0]


def _pad_primitives(p) -> list:
    """Outlines of a custom pad's primitives, in the pad's own frame (before
    the pad rotation). Closed shapes (poly, rect, circle) count as filled;
    lines, arcs and curves are thickened by their width. The outline width
    of closed shapes is ignored (0 in common footprints)."""
    prim = child(p, "primitives")
    out = []
    if prim is None:
        return out
    for g in prim[1:]:
        if not (isinstance(g, list) and g and isinstance(g[0], str) and g[0].startswith("gr_")):
            continue
        w = child(g, "width")
        if w is None:
            st = child(g, "stroke")
            w = child(st, "width") if st is not None else None
        width = _f(w, 1) if w is not None else 0.0
        if g[0] == "gr_curve":
            pts = _xy_list(child(g, "pts"))
            if len(pts) >= 4:
                out += _thick(_bezier(pts), width)
            continue
        pts, closed = _shape_points(g)
        if closed and len(pts) >= 3:
            out.append(pts)
        elif len(pts) >= 2:
            out += _thick(pts, width)
    return out


def chain_loops(polylines, tol=0.01):
    """Join open polylines end to end into closed loops."""
    segs = [list(p) for p in polylines if len(p) >= 2]
    loops = []
    while segs:
        cur = segs.pop(0)
        changed = True
        while changed:
            changed = False
            if math.dist(cur[0], cur[-1]) < tol and len(cur) > 2:
                break
            for i, s in enumerate(segs):
                if math.dist(cur[-1], s[0]) < tol:
                    cur += s[1:]
                elif math.dist(cur[-1], s[-1]) < tol:
                    cur += s[-2::-1]
                elif math.dist(cur[0], s[-1]) < tol:
                    cur = s[:-1] + cur
                elif math.dist(cur[0], s[0]) < tol:
                    cur = s[:0:-1] + cur
                else:
                    continue
                segs.pop(i)
                changed = True
                break
        if len(cur) > 3 and math.dist(cur[0], cur[-1]) < tol:
            loops.append(cur[:-1])
    return loops


def clean_loop(pts, tol=1e-4):
    out = []
    for p in pts:
        if not out or math.dist(p, out[-1]) > tol:
            out.append(p)
    if len(out) > 1 and math.dist(out[0], out[-1]) < tol:
        out.pop()
    return out


def simplify_loop(pts, tol=5e-3):
    """Douglas-Peucker simplification of a closed loop: drop points that lie
    within tol (mm) of the line through their neighbours. KiCad zone fills
    are drawn with very finely spaced points, which otherwise turn into
    sliver faces and tiny mesh elements."""
    n = len(pts)
    if n <= 4 or tol <= 0:
        return pts
    # split the loop at the point farthest from pts[0]
    far = max(range(n), key=lambda i: (pts[i][0] - pts[0][0]) ** 2 + (pts[i][1] - pts[0][1]) ** 2)
    keep = [False] * n
    keep[0] = keep[far] = True

    def dp(i0, i1):
        stack = [(i0, i1)]
        while stack:
            a, b = stack.pop()
            ax, ay = pts[a % n]
            bx, by = pts[b % n]
            dx, dy = bx - ax, by - ay
            L = math.hypot(dx, dy)
            best, bi = -1.0, None
            for k in range(a + 1, b):
                px, py = pts[k % n]
                d = abs(dy * (px - ax) - dx * (py - ay)) / L if L > 0 else math.hypot(px - ax, py - ay)
                if d > best:
                    best, bi = d, k
            if bi is not None and best > tol:
                keep[bi % n] = True
                stack += [(a, bi), (bi, b)]
    dp(0, far)
    dp(far, n)
    out = [p for p, k in zip(pts, keep) if k]
    return out if len(out) >= 3 else pts


def _stackup(root):
    layers = []
    setup = child(root, "setup")
    st = child(setup, "stackup") if setup else None
    if st:
        for l in children(st, "layer"):
            typ = child(l, "type")
            typ = typ[1] if typ else ""
            ts = children(l, "thickness")
            if not ts:
                continue
            t = sum(_f(x) for x in ts)    # sum of sub-layers
            mat = child(l, "material")
            name = l[1]
            if typ == "copper" or name.endswith(".Cu"):
                layers.append(Layer(name, "copper", t, None))
            elif typ in ("core", "prepreg") or name.startswith("dielectric"):
                layers.append(Layer(name, "dielectric", t, mat[1] if mat else None))
    return layers


def _default_stackup(root, warnings):
    cu = []
    lay = child(root, "layers")
    if lay:
        for l in lay[1:]:
            if isinstance(l, list) and len(l) > 1 and str(l[1]).endswith(".Cu"):
                cu.append(l[1])
    if not cu:
        cu = ["F.Cu", "B.Cu"]
    # order: F.Cu, In1..InN, B.Cu
    inner = sorted([c for c in cu if c.startswith("In")], key=lambda s: int(re.sub(r"\D", "", s) or 0))
    cu = ["F.Cu"] + inner + ["B.Cu"]
    gen = child(root, "general")
    total = _f(child(gen, "thickness")) if gen and child(gen, "thickness") else 1.6
    t_cu = 0.035
    n_d = len(cu) - 1
    t_d = max(0.05, (total - len(cu) * t_cu) / n_d)
    out = []
    for i, c in enumerate(cu):
        out.append(Layer(c, "copper", t_cu))
        if i < n_d:
            out.append(Layer(f"dielectric {i + 1}", "dielectric", t_d, "FR4"))
    warnings.append(f"No stack-up in the board file: assumed {len(cu)} copper layers of 35 um, "
                    f"{total:.2f} mm total. Set it in KiCad (Board Setup > Physical Stackup) for accuracy.")
    return out


def load_board(path) -> Board:
    path = Path(path)
    root = parse_sexpr(path.read_text(encoding="utf-8"))
    warnings: list[str] = []

    stackup = _stackup(root) or _default_stackup(root, warnings)
    copper = [l.name for l in stackup if l.type == "copper"]

    open_lines, closed, graphics = [], [], []
    for kind in ("gr_line", "gr_arc", "gr_rect", "gr_circle", "gr_poly"):
        for g in children(root, kind):
            layers = _layers_of(g)
            pts, is_closed = _shape_points(g)
            if not pts:
                continue
            if "Edge.Cuts" in layers:
                (closed if is_closed else open_lines).append(pts)
                continue
            fill = child(g, "fill")
            filled = fill is not None and len(fill) > 1 and fill[1] in ("yes", "solid")
            if is_closed and filled:
                for lay in expand_layers(layers, copper):
                    graphics.append(Poly(lay, _net_of(g), pts))

    footprints = []
    for f in children(root, "footprint"):
        at = child(f, "at")
        fx, fy = _f(at, 1), _f(at, 2)
        fa = _f(at, 3) if len(at) > 3 else 0.0
        props = {p[1]: p[2] for p in children(f, "property") if len(p) > 2}
        for t in children(f, "fp_text"):            # KiCad 6/7
            if len(t) > 2 and t[1] in ("reference", "value"):
                props.setdefault(t[1].capitalize(), t[2])
        layer = child(f, "layer")
        fp = Footprint(f[1], props.get("Reference", ""), props.get("Value", ""),
                       layer[1] if layer else "F.Cu", fx, fy, fa)
        for p in children(f, "pad"):
            pat = child(p, "at")
            px, py = _f(pat, 1), _f(pat, 2)
            pa = _f(pat, 3) if len(pat) > 3 else 0.0
            sz = child(p, "size")
            rx, ry = rot(px, py, fa)
            dr = child(p, "drill")
            drill = 0.0
            if dr is not None:
                nums = [float(x) for x in dr[1:] if isinstance(x, str) and re.fullmatch(r"-?[\d.]+", x)]
                drill = min(nums) if nums else 0.0
            fp.pads.append(Pad(str(p[1]), p[2], p[3], fx + rx, fy + ry,
                               _f(sz, 1), _f(sz, 2), pa,
                               expand_layers(_layers_of(p), copper), _net_of(p), drill, px, py,
                               _pad_primitives(p) if p[3] == "custom" else []))
        crt, fab = [], []
        for kind in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
            for g in children(f, kind):
                lay = child(g, "layer")
                lay = lay[1] if lay else ""
                pts, is_closed = _shape_points(g)
                if lay.endswith("CrtYd"):
                    crt += pts
                elif lay.endswith("Fab"):
                    fab += pts
                elif lay == "Edge.Cuts":
                    gp = [fp.to_board(*q) for q in pts]
                    (closed if is_closed else open_lines).append(gp)
        for m in children(f, "model"):
            def _xyz(name, default):
                n = child(m, name)
                xyz = child(n, "xyz") if n else None
                return tuple(float(v) for v in xyz[1:4]) if xyz else default
            if child(m, "hide") is not None or "hide" in m[2:]:
                continue
            fp.models.append(dict(path=m[1], offset=_xyz("offset", (0.0, 0.0, 0.0)),
                                  scale=_xyz("scale", (1.0, 1.0, 1.0)), rotate=_xyz("rotate", (0.0, 0.0, 0.0))))
        if crt:
            fp.courtyard = (min(p[0] for p in crt), min(p[1] for p in crt),
                            max(p[0] for p in crt), max(p[1] for p in crt))
        if fab:
            fp.fab = (min(p[0] for p in fab), min(p[1] for p in fab),
                      max(p[0] for p in fab), max(p[1] for p in fab))
        footprints.append(fp)

    loops = [clean_loop(l) for l in closed + chain_loops(open_lines)]
    loops = [l for l in loops if len(l) >= 3 and abs(poly_area(l)) > 1e-6]
    loops.sort(key=lambda l: -abs(poly_area(l)))
    if not loops:
        xs, ys = [], []
        for fp in footprints:
            for p in fp.pads:
                xs.append(p.x), ys.append(p.y)
        if not xs:
            raise ValueError("board has no Edge.Cuts outline and no pads")
        m = 1.0
        loops = [[(min(xs) - m, min(ys) - m), (max(xs) + m, min(ys) - m),
                  (max(xs) + m, max(ys) + m), (min(xs) - m, max(ys) + m)]]
        warnings.append("No closed Edge.Cuts outline found: used the pad bounding box + 1 mm.")
    # keep only loops inside the outer loop (cut-outs)
    outer = loops[0]
    loops = [outer] + [l for l in loops[1:] if point_in_poly(l[0], outer)]

    vias = []
    for v in children(root, "via"):
        at = child(v, "at")
        lay = _layers_of(v)
        lay = tuple(lay[:2]) if len(lay) >= 2 else ("F.Cu", "B.Cu")
        vk = v[1] if len(v) > 1 and v[1] in ("micro", "blind") else "through"
        vias.append(Via(_f(at, 1), _f(at, 2), _f(child(v, "size")),
                        _f(child(v, "drill")), _net_of(v), lay, vk))

    zones = []
    for z in children(root, "zone"):
        net = _net_of(z)
        zl = _layers_of(z)
        for fpoly in children(z, "filled_polygon"):
            lay = child(fpoly, "layer")
            lay = lay[1] if lay else (zl[0] if zl else "")
            if lay in copper:
                zones.append(Poly(lay, net, _xy_list(child(fpoly, "pts"))))

    tracks = []
    for s in children(root, "segment"):
        a, b = _xy(child(s, "start")), _xy(child(s, "end"))
        tracks.append((child(s, "layer")[1], _net_of(s), a[0], a[1], b[0], b[1], _f(child(s, "width"))))
    for s in children(root, "arc"):
        pts = arc_points(_xy(child(s, "start")), _xy(child(s, "mid")), _xy(child(s, "end")), 15)
        lay, net, w = child(s, "layer")[1], _net_of(s), _f(child(s, "width"))
        for p, q in zip(pts[:-1], pts[1:]):
            tracks.append((lay, net, p[0], p[1], q[0], q[1], w))

    embedded = {}
    ef = child(root, "embedded_files")
    for f in children(ef, "file") if ef else []:
        name, data = child(f, "name"), child(f, "data")
        if name and data:
            embedded[name[1]] = "".join(str(t) for t in data[1:]).strip("|")

    return Board(path, loops, stackup, footprints, vias, zones, graphics, tracks, warnings, embedded)


# --------------------------------------------------------------------------
def pad_polygon(p: Pad):
    """Pad outline in board coords (circle and oval approximated)."""
    hw, hh = p.w / 2, p.h / 2
    if p.shape == "circle":
        loc = circle_points(0, 0, hw, 16)
    elif p.shape == "oval" and abs(hw - hh) > 1e-6:
        r = min(hw, hh)
        loc = []
        if hw > hh:
            c = hw - r
            loc += [(c + r * math.cos(t), r * math.sin(t)) for t in [math.radians(a) for a in range(-90, 91, 30)]]
            loc += [(-c + r * math.cos(t), r * math.sin(t)) for t in [math.radians(a) for a in range(90, 271, 30)]]
        else:
            c = hh - r
            loc += [(r * math.cos(t), c + r * math.sin(t)) for t in [math.radians(a) for a in range(0, 181, 30)]]
            loc += [(r * math.cos(t), -c + r * math.sin(t)) for t in [math.radians(a) for a in range(180, 361, 30)]]
    elif p.shape == "oval":
        loc = circle_points(0, 0, hw, 16)
    else:
        loc = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return [(p.x + rx, p.y + ry) for rx, ry in (rot(x, y, p.angle) for x, y in loc)]


def pad_has_copper(p: Pad) -> bool:
    """Whether a pad puts copper on its layers. A non-plated hole
    (np_thru_hole: a mounting hole, a TO-220's tab hole) has none unless the
    pad is larger than its drill (an unplated ring, modelled as the whole pad
    shape). KiCad's own copper export has no copper there either."""
    return p.type != "np_thru_hole" or min(p.w, p.h) > p.drill + 1e-3


def pad_solderable(p: Pad) -> bool:
    """Whether a pad is soldered to its part: not a non-plated hole."""
    return p.type != "np_thru_hole"


def pad_polygons(p: Pad, custom: bool = True) -> list:
    """All shapes of a pad in board coordinates. Plain pads: [pad_polygon];
    custom pads: the anchor (unless it is a sub-micron placeholder) plus each
    primitive, rotated and placed like the pad. custom=False reads only the
    anchor (the old behaviour)."""
    if p.shape != "custom":
        return [pad_polygon(p)]
    out = [pad_polygon(p)] if p.w * p.h > 1e-6 else []
    if custom:
        for loc in p.prims:
            out.append([(p.x + rx, p.y + ry) for rx, ry in (rot(x, y, p.angle) for x, y in loc)])
    return out


def track_polygon(x0, y0, x1, y1, w):
    """Track as a rectangle extended by w/2 at both ends (closes joints)."""
    dx, dy = x1 - x0, y1 - y0
    L = math.hypot(dx, dy) or 1e-9
    ux, uy = dx / L * w / 2, dy / L * w / 2
    nx, ny = -uy, ux
    a = (x0 - ux, y0 - uy)
    b = (x1 + ux, y1 + uy)
    return [(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)]


def unfracture(pts, q=1e-6):
    """KiCad stores a zone with holes as one 'fractured' outline: each hole is
    joined to the outside by a zero-width bridge (an edge walked once in each
    direction). Remove the bridges and return (outer, [holes])."""
    pts = clean_loop(pts, 1e-7)
    n = len(pts)
    if n < 3:
        return pts, []
    key = lambda p: (round(p[0] / q), round(p[1] / q))
    edges = [(key(pts[i]), key(pts[(i + 1) % n]), i) for i in range(n)]
    have = {}
    for a, b, i in edges:
        have.setdefault((a, b), []).append(i)
    keep = []
    for a, b, i in edges:
        if a == b:
            continue
        if (b, a) in have and have[(b, a)]:
            continue                      # bridge (or doubled edge): drop both directions
        keep.append((a, b, i))
    if len(keep) == n:
        return pts, []
    nxt = {}
    for a, b, i in keep:
        nxt.setdefault(a, []).append((b, i))
    loops, used = [], set()
    for a, b, i in keep:
        if i in used:
            continue
        loop, cur, start = [], i, a
        while cur is not None and cur not in used:
            used.add(cur)
            loop.append(pts[cur])
            end = key(pts[(cur + 1) % n])
            if end == start:
                break
            cands = [j for _, j in nxt.get(end, []) if j not in used]
            cur = cands[0] if cands else None
        if len(loop) >= 3 and abs(poly_area(loop)) > 1e-9:
            loops.append(loop)
    if not loops:
        return pts, []
    loops.sort(key=lambda l: -abs(poly_area(l)))
    return loops[0], loops[1:]


def point_in_poly(pt, poly):
    x, y = pt
    inside = False
    for i in range(len(poly)):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % len(poly)]
        if (y0 > y) != (y1 > y):
            if x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                inside = not inside
    return inside


def summary(b: Board):
    return (f"{b.path.name}: {b.size[0]:.2f} x {b.size[1]:.2f} mm, {b.thickness:.3f} mm thick, "
            f"{len(b.copper_layers())} copper layers, {len(b.footprints)} footprints, "
            f"{len(b.vias)} vias, {len(b.zones)} zone polygons, {len(b.tracks)} track segments")


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        b = load_board(p)
        print(summary(b))
        for w in b.warnings:
            print("  warning:", w)


# ---------------------------------------------------------------- nets
def pad_area(p: Pad, custom: bool = True) -> float:
    return sum(abs(poly_area(q)) for q in pad_polygons(p, custom))


def power_pads(fp: Footprint, frac: float = 0.10, custom: bool = True) -> list:
    """A footprint's large pads (exposed pads, tabs, inductor terminals):
    pads with a net whose area is at least `frac` of the footprint's total
    pad area, or the largest one. -> [(pad, area)]"""
    pads = [(p, pad_area(p, custom)) for p in fp.pads if p.net]
    if not pads:
        return []
    tot = sum(a for _, a in pads)
    big = max(a for _, a in pads)
    return [(p, a) for p, a in pads if a >= frac * tot or a >= big - 1e-9]


def net_stats(board: Board) -> dict:
    """Per net: zone area per layer (mm2), track length (mm), vias, pads."""
    out: dict = {}

    def st(n):
        return out.setdefault(n, dict(zone_mm2={}, zone_total_mm2=0.0, track_mm=0.0, vias=0, pads=0))
    for z in board.zones:
        if not z.net:
            continue
        o, hs = unfracture(z.pts)
        a = abs(poly_area(o)) - sum(abs(poly_area(h)) for h in hs)
        s = st(z.net)
        s["zone_mm2"][z.layer] = s["zone_mm2"].get(z.layer, 0.0) + a
        s["zone_total_mm2"] += a
    for t in board.tracks:
        if t[1]:
            st(t[1])["track_mm"] += math.hypot(t[4] - t[2], t[5] - t[3])
    for v in board.vias:
        if v.net:
            st(v.net)["vias"] += 1
    for fp in board.footprints:
        for p in fp.pads:
            if p.net:
                st(p.net)["pads"] += 1
    return out


def apply_thickness(board: Board, overrides: dict | None) -> Board:
    """Override stack-up layer thicknesses ({layer name: mm}); the board file's
    value is kept in Layer.file_thickness. Board.thickness and layer_z follow."""
    for l in board.stackup:
        v = (overrides or {}).get(l.name)
        if v is not None and float(v) > 0 and abs(float(v) - l.thickness) > 1e-9:
            l.file_thickness = l.thickness if l.file_thickness is None else l.file_thickness
            l.thickness = float(v)
    return board
