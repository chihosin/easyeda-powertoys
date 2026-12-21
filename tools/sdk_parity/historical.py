"""Observations for the external two-layer layout regression, without fixture paths."""

from __future__ import annotations

from math import dist


def compare_erc(sheets, designators, terminals, expected=None):
    """Bind each reported primitive to its saved sheet and physical terminal nets."""
    rows = []
    for page, sheet in sheets.items():
        for item in sheet["erc"]:
            members = []
            for entry in item["primitives"]:
                key = entry["sheet"], entry["primitiveId"]
                ref = designators.get(key)
                if (
                    not ref
                    or entry["name"].partition("(")[0] != ref
                    or ref not in terminals
                ):
                    raise ValueError(f"Unresolved ERC primitive {entry}")
                members.append((*key, entry["name"], tuple(sorted(terminals[ref]))))
            if not members:
                raise ValueError("Missing ERC primitives")
            rows.append((page, item["type"], item["rule"], tuple(sorted(members))))
    rows.sort()
    if expected is not None and rows != expected:
        raise ValueError("Changed ERC diagnostics or terminal assignments")
    return rows


def route_metrics(traces, vias, guard, pair, rf, *, ground):
    """Apply E1's top-route and 1 mm via conventions to saved two-layer copper.

    Ground is the actual bottom ground fill. Subtract the antenna clearance
    before checking the return path. Report all incursions for policy review.
    """
    from shapely import LineString, Point, union_all

    if any(p.is_empty or not p.is_valid for p in (ground, guard)):
        raise ValueError("Missing or invalid ground fill or antenna clearance")
    positive, negative = pair
    selected = {name: [] for name in {*pair, *rf}}
    lengths = dict.fromkeys(pair, 0.0)
    total = lengths.copy()
    crossings = []
    for line in traces:
        net = line.net
        main = line.width >= 0.28
        if net in lengths:
            length = dist(line.a, line.b)
            total[net] += length
            if main:
                lengths[net] += length
        path = LineString([line.a, line.b]).buffer(line.width / 2)
        if path.intersection(guard).area > 0:
            crossings.append((net, line.layer, line.a, line.b))
        if line.layer == 1 and (net in rf or net in lengths and main):
            selected[net].append(path)
    if any(not paths for paths in selected.values()):
        raise ValueError("Missing top-layer route")
    inside = []
    for via in vias:
        if via.net in total:
            total[via.net] += 1
        if guard.distance(Point(via.at)) <= via.diameter / 2:
            inside.append(via.at)
    return {
        "main_mm": lengths,
        "with_vias_mm": total,
        "skew_mm": abs(lengths[positive] - lengths[negative]),
        "skew_with_vias_mm": abs(total[positive] - total[negative]),
        "guard_tracks": sorted(crossings),
        "guard_vias": sorted(inside),
        "return_gap_mm2": {
            name: union_all(paths).difference(guard).difference(ground).area
            for name, paths in sorted(selected.items())
        },
    }
