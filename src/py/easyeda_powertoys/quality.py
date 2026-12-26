"""Geometric evidence for design reviews. All distances in mm, areas in mm²."""

from collections import Counter, defaultdict
from itertools import combinations, pairwise
from math import dist, isfinite

from shapely import union_all

from ._assembly_geometry import body_clearance, mounting_clearance, pad_connections
from ._notches import artwork_pad_notches, pad_notches
from ._routes import bypass_paths, emc_review, route_inventory
from .geometry import parallel_sections, track_details
from .measurements import _require_physical, path_details

__all__ = [
    "artwork_pad_notches",
    "body_clearance",
    "bypass_paths",
    "compare_candidates",
    "courtyard_clearance",
    "decoupling",
    "emc_review",
    "mounting_clearance",
    "pad_connections",
    "pad_notches",
    "pair_geometry",
    "placement_group",
    "rail_profile",
    "route_inventory",
    "route_profile",
    "routing_profile",
    "validate_pair_target",
]


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def validate_pair_target(values):
    if (
        not isinstance(values, (tuple, list))
        or len(values) != 4
        or not all(map(_number, values))
    ):
        raise ValueError(
            "Supply pair width, edge gap, absolute band (mm) and minimum fraction"
        )
    width, gap, band, fraction = values
    if not 0 <= band < min(width, gap) or not 0 < fraction <= 1:
        raise ValueError(
            "Expected positive width and gap above the band, fraction in (0, 1]"
        )


def _segment(t):
    return {
        "id": t.primitive_id,
        "layer": t.layer,
        "a": t.a,
        "b": t.b,
        "width_mm": t.width,
        "length_mm": dist(t.a, t.b),
    }


def _projection(path, other, width, gap, band):
    """Merge on each segment in traversal order, carrying gaps across bends."""
    total = qualified = longest = run = 0.0
    deviations = []
    outside = []
    for t in path:
        length = dist(t.a, t.b)
        total += length
        intervals = []
        if abs(t.width - width) > band + 1e-9:
            deviations.append(_segment(t))
        else:
            for row in parallel_sections([t], other):
                if abs(row["gap"] - gap) <= band + 1e-9:
                    intervals.append((dist(t.a, row["a"]), dist(t.a, row["b"])))
        cursor = 0.0
        for lo, hi in [*sorted(intervals), (length, length)]:
            lo, hi = min(lo, length), min(hi, length)
            if lo > cursor + 1e-9:
                run += lo - cursor
                longest = max(longest, run)
                outside.append({**_segment(t), "from_mm": cursor, "to_mm": lo})
            if hi > max(cursor, lo):
                qualified += hi - max(cursor, lo)
                run = 0.0
            cursor = max(cursor, hi)
    return {
        "trace_mm": total,
        "qualified_mm": qualified,
        "longest_outside_mm": longest,
        "outside": outside,
        "width_deviations": deviations,
    }


def pair_geometry(pair, width_mm, gap_mm, band_mm, minimum_fraction):
    """Evaluate differential_pair() paths, excluding pad links, branches and barrels.

    The numerator is the smaller of two unique on-target parallel lengths.
    The denominator is the longer explicit path in the plane. This geometric
    proxy is neither a coupling coefficient nor an impedance calculation.
    """
    validate_pair_target((width_mm, gap_mm, band_mm, minimum_fraction))
    result = {
        "width_mm": width_mm,
        "gap_mm": gap_mm,
        "band_mm": band_mm,
        "minimum_fraction": minimum_fraction,
        "fraction": None,
        "within": None,
    }
    paths = pair["paths"]
    pos, neg = (paths[side].get("segments") for side in ("positive", "negative"))
    if not pos or not neg:
        return result
    for side, route, peer in (("positive", pos, neg), ("negative", neg, pos)):
        eligible = [t for t in peer if abs(t.width - width_mm) <= band_mm + 1e-9]
        result[side] = _projection(route, eligible, width_mm, gap_mm, band_mm)
    first, second = result["positive"], result["negative"]
    denominator = max(first["trace_mm"], second["trace_mm"])
    value = min(first["qualified_mm"], second["qualified_mm"]) / denominator
    result.update(fraction=value, within=value + 1e-12 >= minimum_fraction)
    return result


def _widths(traces, minimum_width_mm):
    if minimum_width_mm is not None and (
        not _number(minimum_width_mm) or minimum_width_mm <= 0
    ):
        raise ValueError("Supply a positive minimum track width")
    widths = defaultdict(float)
    narrow = []
    for t in traces:
        widths[t.width] += dist(t.a, t.b)
        if minimum_width_mm is not None and t.width < minimum_width_mm - 1e-9:
            narrow.append(_segment(t))
    return {
        "length_mm": sum(widths.values()),
        "widths": [{"width_mm": w, "length_mm": l} for w, l in sorted(widths.items())],
        "min_width_mm": min(widths, default=None),
        "minimum_width_mm": minimum_width_mm,
        "narrow": narrow,
        "narrow_mm": None
        if minimum_width_mm is None
        else sum(x["length_mm"] for x in narrow),
    }


def route_profile(board, start, end, *, minimum_width_mm=None, via_length=None):
    """Explicit centerline detour and sum of L/W, with local width exceptions.

    Squares exclude pad links, vias and pours. This does not model parallel
    paths, thickness or sheet resistance. The detour uses planar length
    including pad links over center distance, omitting vertical travel.
    """
    path = path_details(board, start, end, via_length=via_length)
    widths = _widths(path.get("segments", ()), minimum_width_mm)
    if path["status"] != "routed":
        return path
    direct = dist(*path["centers"])
    return {
        **path,
        **widths,
        "detour": path["planar"] / direct if direct else None,
        "trace_squares": sum(
            item["length_mm"] / item["width_mm"] for item in widths["widths"]
        ),
    }


def rail_profile(board, net, *, minimum_width_mm=None):
    """Report all trace widths, barrels and drilled fill area of a supply net.

    Includes branches. A narrow track might be bypassed in a plane. No current,
    bottleneck, drop or thermal rating follows from these planar measurements.
    """
    _require_physical(board)
    if not net or not any(p.net == net for p in board.pads):
        raise ValueError("Expected a named rail with pads")
    areas = defaultdict(list)
    for n, layer, shape, _, kind in board.conductors():
        if n == net and kind == "pour":
            areas[layer].append(shape)
    return dict(
        net=net,
        evidence=board.evidence,
        **_widths((t for t in board.traces if t.net == net), minimum_width_mm),
        vias=[
            {
                "id": v.primitive_id,
                "at": v.at,
                "drill_mm": v.drill,
                "diameter_mm": v.diameter,
            }
            for v in board.vias
            if v.net == net
        ],
        fill_mm2={layer: union_all(areas[layer]).area for layer in board.layers},
    )


def decoupling(board, load, capacitor, ground, *, reference):
    """Measure a specified supply pin to capacitor and its nearest return via.

    Center distances are layout evidence only. A nearby via need not belong
    to the same connected component. Verify electrical continuity separately.
    """

    def find(key):
        (p,) = [p for p in board.pads if (p.ref, p.pin) == key]
        return p

    pin, cap, gnd = map(find, (load, capacitor, ground))
    if (
        not reference
        or not pin.net
        or pin.net != cap.net
        or gnd.net != reference
        or cap.net == reference
        or pin.ref == cap.ref
        or cap.ref != gnd.ref
    ):
        raise ValueError(
            "Expected a load pin and both terminals of one bypass capacitor"
        )
    candidates = [
        v
        for v in board.vias
        if v.net == reference and set(gnd.layers).difference(v.unused)
    ]
    nearest = min(candidates, key=lambda v: dist(v.at, gnd.center), default=None)
    return {
        "load": load,
        "capacitor": capacitor,
        "ground": ground,
        "reference": reference,
        "net": pin.net,
        "evidence": board.evidence,
        "supply_distance_mm": dist(pin.center, cap.center),
        "same_layer": bool(set(pin.layers) & set(cap.layers)),
        "return_via": None
        if nearest is None
        else {
            "id": nearest.primitive_id,
            "at": nearest.at,
            "distance_mm": dist(gnd.center, nearest.at),
        },
    }


def routing_profile(traces, *, shorter_than):
    """Use acute_junctions for all angles below 90 degrees. acute retains two-way bends."""
    details = track_details(traces, shorter_than=shorter_than)
    segments = details["segments"]
    corners = [row for row in details["junctions"] if row["degree"] == 2]
    acute = [r for r in details["junctions"] if r["angle"] < 90 - 1e-5]
    return {
        "segments": len(segments),
        "length_mm": sum(row["length"] for row in segments),
        "shorter_than_mm": shorter_than,
        "short": [row for row in segments if row["short"]],
        "acute": [r for r in acute if r["degree"] == 2],
        "acute_junctions": acute,
        "collinear": [r for r in corners if r["angle"] > 180 - 1e-5],
    }


def placement_group(poses, *, axis):
    """Measure one user-selected group of comparable (x, y, angle) datums.

    Axis is the intended row direction. Pitch is signed along the sorted row,
    offsets use the perpendicular axis. Report orientation without folding
    polarity. Neither body outlines nor a preferred spacing are inferred.
    """
    if (
        axis not in ("x", "y")
        or not isinstance(poses, dict)
        or len(poses) < 2
        or not all(isinstance(ref, str) and ref for ref in poses)
        or not all(
            isinstance(p, (tuple, list)) and len(p) == 3 and all(map(_number, p))
            for p in poses.values()
        )
    ):
        raise ValueError("Supply a row axis and at least two named (x, y, angle) poses")
    i = 0 if axis == "x" else 1
    order = sorted(poses, key=lambda ref: (poses[ref][i], ref))
    x, y, angles = zip(*poses.values())
    spans = [max(v) - min(v) for v in (x, y)]
    return {
        "axis": axis,
        "order": order,
        "pitch_mm": [poses[b][i] - poses[a][i] for a, b in pairwise(order)],
        "offset_span_mm": spans[1 - i],
        "span_mm": spans,
        "furthest_mm": max(
            dist(a[:2], b[:2]) for a, b in combinations(poses.values(), 2)
        ),
        "angle_counts": dict(Counter(a % 360 for a in angles)),
    }


def compare_candidates(candidates, *, minimize=(), maximize=()):
    """Compare like-for-like measurements after explicit failure and evidence gates.

    Each named row must supply metrics, failed and missing. Only finite values
    on all requested axes participate. Return the Pareto frontier and direct
    dominance relations. This neither chooses a winner nor authorizes release.
    """
    if (
        not isinstance(candidates, dict)
        or not candidates
        or not all(isinstance(names, (list, tuple)) for names in (minimize, maximize))
    ):
        raise ValueError("Supply named candidates and lists of metric names")
    names = (*minimize, *maximize)
    if (
        not names
        or not all(isinstance(name, str) and name for name in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError("Expected distinct objectives with one direction each")
    eligible = {}
    excluded = {}
    for key, row in candidates.items():
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(row, dict)
            or not isinstance(row.get("metrics"), dict)
            or not all(
                isinstance(row.get(k), (list, tuple)) for k in ("failed", "missing")
            )
        ):
            raise ValueError(
                "Each candidate needs a name, metrics and explicit failed and missing lists"
            )
        values = row["metrics"]
        unknown = [n for n in names if not _number(values.get(n))]
        if row["failed"] or row["missing"] or unknown:
            excluded[key] = {
                "failed": list(row["failed"]),
                "missing": list(row["missing"]),
                "unmeasured": unknown,
            }
        else:
            eligible[key] = tuple(
                values[n] if n in minimize else -values[n] for n in names
            )
    dominated = {}
    for key, point in eligible.items():
        dominated[key] = [
            peer
            for peer, v in eligible.items()
            if point != v and all(a <= b for a, b in zip(v, point))
        ]
    return {
        "minimize": list(minimize),
        "maximize": list(maximize),
        "frontier": [k for k, v in dominated.items() if not v],
        "dominated_by": dominated,
        "excluded": excluded,
    }


def courtyard_clearance(design, layer, minimum_mm):
    """Measure closed same-side courtyard contours, retaining contact witnesses."""
    from .geometry import courtyard

    if not _number(minimum_mm) or minimum_mm < 0:
        raise ValueError("Expected a non-negative courtyard gap")
    contours = [courtyard(design, ref, layer) for ref in sorted(design.parts)]
    nearest = None
    conflicts = []
    for a, b in combinations(contours, 2):
        if a.layers != b.layers:
            continue
        gap = a.geometry.distance(b.geometry)
        record = {"refs": [a.name, b.name], "side": a.layers[0], "mm": gap}
        if nearest is None or gap < nearest["mm"]:
            nearest = record
        if gap == 0 or gap < minimum_mm - 1e-9:
            conflicts.append(record)
    if nearest is None:
        raise ValueError("No comparable same-side courtyards")
    return {"layer": layer, "minimum": nearest, "conflicts": conflicts}
