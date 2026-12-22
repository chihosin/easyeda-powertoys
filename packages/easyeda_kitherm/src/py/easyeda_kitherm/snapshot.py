"""Write only the S-expression subset read by KiTherm's built-in solver."""

from dataclasses import replace
from math import dist, isfinite

from ._vendor.kitherm.mask import openings


def _quote(value):
    # KiTherm 0.3/0.4 retains escape sequences verbatim in parsed strings.
    if any(c in '"\\' or ord(c) < 32 for c in value):
        raise ValueError(f"Unrepresentable KiTherm identifier {value!r}")
    return f'"{value}"'


def _points(points):
    if not all(isfinite(x) and isfinite(y) for x, y in points):
        raise ValueError("Non-finite thermal polygon")
    return "(pts " + " ".join(f"(xy {x} {y})" for x, y in points) + ")"


def _footprint(fp):
    yield f'(footprint {_quote(fp.lib_id)} (layer "{fp.layer}") (at {fp.x} {fp.y} {fp.angle})'
    yield f'(property "Reference" {_quote(fp.ref)}) (property "Value" {_quote(fp.value)})'
    if fp.courtyard:
        x, y, r, b = fp.courtyard
        yield f'(fp_rect (start {x} {y}) (end {r} {b}) (layer "{fp.layer[0]}.CrtYd"))'
    for p in fp.pads:
        layers = " ".join(map(_quote, p.layers))
        yield f"(pad {_quote(p.number)} {p.type} {p.shape} (at {p.lx} {p.ly} {p.angle})"
        yield f"(size {p.w} {p.h}) (layers {layers}) (net {_quote(p.net)})"
        if p.drill:
            yield f"(drill {p.drill})"
        if p.prims:
            yield "(primitives"
            for poly in p.prims:
                yield f"(gr_poly {_points(poly)} (width 0) (fill yes))"
            yield ")"
        yield ")"
    yield ")"


def _lines(board, masks):
    yield '(kicad_pcb (generator "easyeda_kitherm") (setup (stackup'
    for layer in board.stackup:
        kind = "core" if layer.type == "dielectric" else "copper"
        yield f'(layer "{layer.name}" (type "{kind}") (thickness {layer.thickness}))'
    yield "))"
    for loop in board.outline:
        yield f'(gr_poly {_points(loop)} (layer "Edge.Cuts") (fill no))'
    for m in masks:
        yield f'(gr_poly {_points(m.pts)} (layer "{m.layer}") (fill yes))'
    for fp in board.footprints:
        yield from _footprint(fp)
    for layer, net, x, y, u, v, width in board.tracks:
        yield (
            f"(segment (start {x} {y}) (end {u} {v}) (width {width}) "
            f'(layer "{layer}") (net {_quote(net)}))'
        )
    for v in board.vias:
        yield (
            f"(via (at {v.x} {v.y}) (size {v.size}) (drill {v.drill}) "
            f'(layers "F.Cu" "B.Cu") (net {_quote(v.net)}))'
        )
    for z in board.zones:
        yield (
            f'(zone (net {_quote(z.net)}) (layer "{z.layer}") '
            f'(filled_polygon (layer "{z.layer}") {_points(z.pts)}))'
        )
    yield ")"


def write_snapshot(path, board, masks):
    with path.open("x", encoding="utf-8") as stream:
        for line in _lines(board, masks):
            print(line, file=stream)


def verify_snapshot(expected, actual, masks):
    exposed = openings(actual.path)
    for side in ("F", "B"):
        if exposed[side] != [m.pts for m in masks if m.layer == f"{side}.Mask"]:
            raise ValueError(f"KiTherm changed {side}.Mask openings on reload")
    # The file stores footprint-local offsets. Rotating back may round a center.
    for fp, other in zip(expected.footprints, actual.footprints, strict=True):
        for p, q in zip(fp.pads, other.pads, strict=True):
            if not dist((p.x, p.y), (q.x, q.y)) <= 1e-8:
                raise ValueError(f"Pad moved on reload: {fp.ref}.{p.number}")
            q.x, q.y = p.x, p.y
    if replace(expected, path=actual.path, warnings=[]) != actual:
        raise ValueError("KiTherm readback does not match the thermal geometry")
