"""Measurements on drilled copper. Units are millimetres and square millimetres."""

from __future__ import annotations

from collections import defaultdict
from heapq import heappop, heappush
from itertools import combinations, count, pairwise
from math import dist, isfinite

from shapely import LineString, Point, STRtree, get_coordinates, get_parts, union_all

from .copper import CopperBoard


def _require_physical(board):
    if board.evidence == "plan":
        raise ValueError("Unfilled plan requires physical copper evidence")


def metal(board: CopperBoard, net: str, layer: int):
    """Union of one net on one layer, with drilled holes removed."""
    _require_physical(board)
    if layer not in board.layers:
        raise ValueError(f"Unknown copper layer {layer}")
    return union_all(
        [g for n, l, g, _, _ in board.conductors() if (n, l) == (net, layer)]
    )


def trace_path(
    board: CopperBoard,
    start: tuple[str, str],
    end: tuple[str, str],
    *,
    via_length: float | None = None,
):
    """Shortest centerline path via explicit tracks and vias, excluding plane shortcuts.

    Endpoints on pad copper are linked to the pad center. Same-layer crossings,
    T-junctions and vias on a segment are split before searching. No estimate is
    produced if only distributed copper or intermediate pads complete the path.
    """
    _require_physical(board)
    if via_length is None and board.stackup is None:
        raise ValueError("Supply a verified stackup or explicit via length")
    if start == end or (
        via_length is not None and (not isfinite(via_length) or via_length <= 0)
    ):
        raise ValueError("Invalid path parameters")
    first, second = (
        [p for p in board.pads if (p.ref, p.pin) == key] for key in (start, end)
    )
    if (
        len(first) != 1
        or len(second) != 1
        or not first[0].net
        or first[0].net != second[0].net
    ):
        raise ValueError("Expected two unique pads on one net")
    net = first[0].net
    graph = defaultdict(dict)

    def node(p, l):
        return (round(float(p[0]), 6), round(float(p[1]), 6), l)

    def add(a, b, via=False):
        if a != b:
            if via:
                length = (
                    via_length
                    if via_length is not None
                    else board.stackup.separation(a[2], b[2])
                )
            else:
                length = dist(a[:2], b[:2])
            graph[a][b] = graph[b][a] = (length, int(via))

    vias = [v for v in board.vias if v.net == net]

    # Preserve centerline splits, but don't bridge an insulating cutout.
    drills = STRtree([p.hole for p in board.pads if not p.plated])

    for v in vias:
        for a, b in combinations((l for l in board.layers if l not in v.unused), 2):
            add(node(v.at, a), node(v.at, b), True)
    for l in board.layers:
        tracks = [t for t in board.traces if t.net == net and t.layer == l]
        lines = [LineString([t.a, t.b]) for t in tracks]
        splits = [[node(t.a, l), node(t.b, l)] for t in tracks]
        for i, j in combinations(range(len(lines)), 2):
            for p in get_coordinates(lines[i].intersection(lines[j])):
                cut = node(p, l)
                splits[i].append(cut)
                splits[j].append(cut)
        for t, line, points in zip(tracks, lines, splits):
            holes = drills.query(line, predicate="intersects")
            intact = not len(holes) and board.edge.covers(line)
            for v in vias:
                if l not in v.unused and Point(v.at).distance(line) < 1e-6:
                    points.append(node(v.at, l))
            points = sorted(set(points), key=lambda p: line.project(Point(p[:2])))
            for a, b in pairwise(points):
                if not intact:
                    segment = LineString([a[:2], b[:2]])
                    strip = segment.buffer(t.width / 2, quad_segs=32).intersection(
                        board.edge
                    )
                    if len(holes):
                        strip = strip.difference(union_all(drills.geometries[holes]))
                    if not any(
                        part.covers(segment.boundary) for part in get_parts(strip)
                    ):
                        continue
                add(a, b)
    nodes = list(graph)

    def link(pad):
        key = (*pad.center, pad.ref + "." + pad.pin)
        for point in nodes:
            if (
                point[2] in pad.layers
                and pad.land(point[2]).distance(Point(point[:2])) < 1e-6
            ):
                add(key, point)
        return key

    src, dst = link(first[0]), link(second[0])
    seq = count()
    queue = [(0, 0, next(seq), src, [src])]
    seen = set()
    while queue:
        length, n, _, key, path = heappop(queue)
        if key == dst:
            return {
                "planar": sum(dist(a[:2], b[:2]) for a, b in pairwise(path)),
                "vias": n,
                "estimated": length,
                "nodes": path,
            }
        if key in seen:
            continue
        seen.add(key)
        # Each via already links every pair of layers it touches. Splitting
        # one barrel into two hops can appear shorter by a rounding error.
        previous = path[-2] if len(path) > 1 else None
        entered_via = previous is not None and graph[previous][key][1]
        for other, (cost, via) in graph[key].items():
            if via and entered_via and other in graph[previous]:
                continue
            if other not in seen:
                heappush(
                    queue, (length + cost, n + via, next(seq), other, path + [other])
                )
    return None


def _lengths(traces, layers):
    totals = defaultdict(float)
    for t in traces:
        if t.layer not in layers:
            raise ValueError(f"Unknown copper layer {t.layer}")
        totals[t.layer] += dist(t.a, t.b)
    return {layer: totals[layer] for layer in layers if layer in totals}


def layer_lengths(board: CopperBoard, net: str):
    """All drawn track lengths on a net, including branches, in physical layer order.

    Arcs use the chords in CopperBoard. Overlapping primitives count separately.
    Empty results mean no routed tracks, not a verified zero-length connection.
    """
    _require_physical(board)
    if not net:
        raise ValueError("Expected a named net")
    return _lengths((t for t in board.traces if t.net == net), board.layers)


def path_details(board: CopperBoard, start, end, *, via_length=None):
    """Explain a shortest explicit trace_path in mm, separating pad links and barrels.

    The geometry models centerlines (chords on arcs), not signal delay, impedance,
    plane paths, pad-to-pad conduction through intermediate lands or a short audit.
    The override changes routing cost, never the physical separation reported.
    """
    from .geometry import path_traces

    path = trace_path(board, start, end, via_length=via_length)
    pads = {(p.ref, p.pin): p for p in board.pads}
    net = pads[start].net
    stack = board.stackup
    report = {
        "net": net,
        "endpoints": (start, end),
        "centers": (pads[start].center, pads[end].center),
        "evidence": board.evidence,
        "source": "caller" if via_length is not None else stack.source,
        "via_length": via_length,
        "stackup_source": stack.source if stack else None,
    }
    if path is None:
        return {**report, "status": "no_explicit_path", "uncovered": ("length",)}
    segments = path_traces(board, path)
    steps = []
    nodes = path["nodes"]
    for a, b in pairwise(nodes[1:-1]):
        start_layer, end_layer = a[2], b[2]
        if start_layer == end_layer:
            continue
        vias = [
            v
            for v in board.vias
            if v.net == net
            and tuple(round(x, 6) for x in v.at) == a[:2]
            and not {start_layer, end_layer}.intersection(v.unused)
        ]
        if len(vias) != 1:
            raise ValueError(f"Ambiguous via at {a[:2]}")
        physical = stack.separation(start_layer, end_layer) if stack else None
        steps.append(
            {
                "primitive_id": vias[0].primitive_id,
                "xy": vias[0].at,
                "from_layer": start_layer,
                "to_layer": end_layer,
                "physical": physical,
                "estimated": physical if via_length is None else via_length,
            }
        )
    uncovered = []
    if steps and stack is None:
        uncovered.append("via_separation")
    if any(t.primitive_id is None for t in segments) or any(
        v["primitive_id"] is None for v in steps
    ):
        uncovered.append("primitive_ids")
    return {
        **report,
        **path,
        "uncovered": tuple(uncovered),
        "status": "routed",
        "segments": segments,
        "layers": _lengths(segments, board.layers),
        "via_steps": steps,
        "vertical": sum(v["estimated"] for v in steps),
        "pad_links": dist(nodes[0][:2], nodes[1][:2])
        + dist(nodes[-2][:2], nodes[-1][:2]),
    }


def matched_lengths(board: CopperBoard, paths, *, tolerance, via_length=None):
    """Compare named endpoint pairs using the caller's allowed max-minus-min in mm.

    Matching includes pad links and the selected via cost. Any absent route leaves
    both skew and the match decision unresolved.
    """
    if not isfinite(tolerance) or tolerance < 0:
        raise ValueError("Expected finite non-negative tolerance in mm")
    if len(paths) < 2:
        raise ValueError("Expected at least two paths")
    reports = {
        name: path_details(board, *pair, via_length=via_length)
        for name, pair in paths.items()
    }
    lengths = [r["estimated"] for r in reports.values() if r["status"] == "routed"]
    skew = max(lengths) - min(lengths) if len(lengths) == len(reports) else None
    return {
        "paths": reports,
        "skew": skew,
        "tolerance": tolerance,
        "source": "caller",
        "matched": None if skew is None else skew <= tolerance,
    }


def differential_pair(
    board: CopperBoard, positive, negative, *, tolerance, via_length=None
):
    """Length match two distinct nets and locate parallel same-layer edge gaps.

    Sections include distant parallel tracks. Overlapping projected intervals
    on the positive trace are counted once per layer. Length matching makes
    no assertion of coupling, spacing or impedance.
    """
    from .geometry import parallel_sections

    result = matched_lengths(
        board,
        {"positive": positive, "negative": negative},
        tolerance=tolerance,
        via_length=via_length,
    )
    first, second = result["paths"].values()
    if first["net"] == second["net"]:
        raise ValueError("Expected distinct differential nets")
    if result["matched"] is None:
        return {**result, "sections": None, "parallel_lengths": None}
    sections = list(parallel_sections(first["segments"], second["segments"]))
    by_layer = defaultdict(list)
    for section in sections:
        by_layer[section["layer"]].append(LineString((section["a"], section["b"])))
    result["sections"] = sections
    result["parallel_lengths"] = {
        layer: union_all(by_layer[layer]).length
        for layer in board.layers
        if layer in by_layer
    }
    return result


def manufacturing_gaps(board: CopperBoard):
    """Independent closest pairs. Compare these minima with the project's process limits.

    Excludes same-net copper from hole and mask-to-copper checks. Checks the
    annular outline before subtracting drill apertures. Unnamed objects are
    distinct. The edge test includes routed internal cutouts.
    """
    _require_physical(board)
    pieces = []
    holes = []
    masks = []
    for p in board.pads:
        name = f"{p.ref}.{p.pin}"
        if not p.hole.is_empty:
            holes.append((name, p.net, board.layers, p.hole))
        if p.hole.is_empty or p.plated:
            pieces.extend((name, p.net, (layer,), p.land(layer)) for layer in p.layers)
            masks.append(
                (name, p.net, tuple(l for l in p.layers if l in (1, 2)), p.opening)
            )
    for i, v in enumerate(board.vias):
        key = (f"via:{i}", v.net, tuple(l for l in board.layers if l not in v.unused))
        pieces.append((*key, Point(v.at).buffer(v.diameter / 2, quad_segs=48)))
        holes.append(
            (key[0], v.net, board.layers, Point(v.at).buffer(v.drill / 2, quad_segs=48))
        )
    for i, t in enumerate(board.traces):
        pieces.append(
            (
                f"track:{i}",
                t.net,
                (t.layer,),
                LineString([t.a, t.b]).buffer(t.width / 2, quad_segs=48),
            )
        )
    for i, (n, l, g) in enumerate(board.zones):
        pieces.append((f"zone:{i}", n, (l,), g))
    copper = STRtree([p[-1] for p in pieces])

    def closest(items):
        result = None
        for name, n, layers, geom in items:
            for j in copper.query(
                geom,
                predicate="dwithin",
                distance=result[0] if result else board.edge.length,
            ):
                tag, net, sides, shape = pieces[j]
                if (
                    (n and net == n)
                    or tag == name
                    or not set(layers).intersection(sides)
                ):
                    continue
                pair = (geom.distance(shape), name, tag)
                if result is None or pair < result:
                    result = pair
        return result

    return {
        "hole_to_copper": closest(holes),
        "mask_to_copper": closest(masks),
        "via_drill_to_opening": min(
            (
                (Point(v.at).distance(p.opening) - v.drill / 2, i, f"{p.ref}.{p.pin}")
                for i, v in enumerate(board.vias)
                for p in board.pads
                if not p.opening.is_empty
            ),
            default=None,
        ),
        "hole_to_hole": min(
            (
                (a.distance(b), i, j)
                for k, (i, _, _, a) in enumerate(holes)
                for j, _, _, b in holes[k + 1 :]
            ),
            default=None,
        ),
        "edge": min(
            (
                (board.edge.boundary.distance(g) if board.edge.covers(g) else 0, tag)
                for tag, _, _, g in pieces
            ),
            default=None,
        ),
    }


def path_through_pad(board: CopperBoard, start, end, *, through):
    """Estimate two explicit centerline legs joined on a named intermediate land.

    Requires a stackup and a straight, same-layer span inside one drilled
    copper fragment. Does not model plane shortcuts or distributed current.
    Never used for differential matching or as a connectivity verdict.
    """
    _require_physical(board)
    if through in (start, end) or start == end:
        raise ValueError("Expected three distinct terminals")
    left = trace_path(board, start, through)
    right = trace_path(board, through, end)
    result = {
        "endpoints": (start, end),
        "through": through,
        "evidence": board.evidence,
        "status": "unresolved",
    }
    if not left or not right:
        return {**result, "reason": "missing_leg"}
    a, b = left["nodes"][-2], right["nodes"][1]
    if a[2] != b[2]:
        return {**result, "reason": "different_layers"}
    if (set(left["nodes"][1:-1]) & set(right["nodes"][1:-1])) - (
        {a} if a == b else set()
    ):
        return {**result, "reason": "repeated_nodes"}
    span = LineString([a[:2], b[:2]]) if a != b else Point(a[:2])
    (pad,) = [p for p in board.pads if (p.ref, p.pin) == through]
    allowed = [
        g
        for n, l, g, name, kind in board.conductors()
        if kind == "pad"
        and name == f"{pad.ref}.{pad.pin}"
        and n == pad.net
        and l == a[2]
        and g.covers(span)
    ]
    if len(allowed) != 1 or not allowed[0].contains(span):
        return {**result, "reason": "no_continuous_land"}
    legs = (
        left["estimated"] - dist(a[:2], pad.center),
        right["estimated"] - dist(b[:2], pad.center),
    )
    return {
        **result,
        "status": "estimated",
        "net": pad.net,
        "layer": a[2],
        "bridge": (a[:2], b[:2]),
        "bridge_mm": span.length,
        "legs_mm": legs,
        "estimated": sum(legs) + span.length,
        "vias": left["vias"] + right["vias"],
        "stackup_source": board.stackup.source,
    }
