"""Drilled component and explicit centerline queries for project inspections."""

from collections import defaultdict
from heapq import heappop, heappush
from itertools import pairwise
from math import dist

from shapely import (
    LineString,
    Point,
    Polygon,
    STRtree,
    get_parts,
    polygonize,
    union_all,
)

from ._assessment import assessment, pad_id
from .measurements import path_details


class Connections:
    def __init__(self, board):
        self.board = board
        self.graph = board.connectivity()
        self.items = self.graph["fragments"]
        self.adjacent = defaultdict(set)
        self.by_id = defaultdict(list)
        self.by_group = defaultdict(list)
        self.group = self.graph["components"]
        for i, (_, layer, g, name, kind) in enumerate(self.items):
            self.by_id[name].append(i)
            self.by_group[self.group[i]].append(i)
        for i, j in self.graph["contacts"]:
            self.adjacent[i].add(j)
            self.adjacent[j].add(i)
        self.vias = {v.primitive_id or f"via:{i}": v for i, v in enumerate(board.vias)}

        self.terminals = defaultdict(list)
        for pad in board.pads:
            for key in {
                pad_id(pad),
                f"{pad.ref}.{pad.pin}",
                (pad.ref, pad.pin),
                (pad.ref, pad.pin, pad.local_id),
            }:
                self.terminals[key].append(pad)

    def pad(self, key):
        matches = self.terminals.get(key, ())
        if len(matches) != 1:
            raise ValueError(f"Missing or ambiguous terminal {key}")
        return matches[0]

    def fragments(self, pad):
        return [
            i
            for i in self.by_id[f"{pad.ref}.{pad.pin}"]
            if self.items[i][4] == "pad"
            and self.items[i][1] in pad.layers
            and self.items[i][2].intersection(pad.land(self.items[i][1])).area > 0
        ]

    def check_link(self, ref, first, second):
        a, b = self.pad(first), self.pad(second)
        if a.ref != ref or b.ref != ref or a.pin == b.pin:
            raise ValueError(f"Expected distinct terminals on {ref}")

    def component(self, key):
        groups = {self.group[i] for i in self.fragments(self.pad(key))}
        if len(groups) != 1:
            raise ValueError(f"Split or missing terminal {key}")
        return next(iter(groups))

    def via_contacts(self, name):
        result = defaultdict(set)
        for i in self.by_id[name]:
            if self.items[i][4] != "via":
                continue
            for j in self.adjacent[i]:
                result[self.items[j][1]].add(j)
        for i in self.graph["walls"].get(name, ()):
            if self.items[i][3] != name:
                result[self.items[i][1]].add(i)
        return result

    def local(self, pad, layer):
        seen = set()
        todo = self.fragments(pad)
        while todo:
            i = todo.pop()
            if i in seen or self.items[i][1] != layer:
                continue
            seen.add(i)
            if self.items[i][4] not in ("via", "pour"):
                todo.extend(self.adjacent[i] - seen)
        return seen


def _runs(board, selected):
    groups = defaultdict(list)
    for i, t in enumerate(board.traces):
        if t.net in selected:
            groups[t.net, t.layer].append((t.primitive_id or f"track:{i}", t))
    cuts = union_all([p.hole for p in board.pads if not p.plated])
    for (net, layer), tracks in sorted(groups.items()):
        lines = [LineString([t.a, t.b]) for _, t in tracks]
        tree = STRtree(lines)
        merged = union_all(lines).intersection(board.edge).difference(cuts)
        for piece in get_parts(merged):
            if piece.geom_type != "LineString":
                continue
            for a, b in pairwise(piece.coords):
                section = LineString([a, b])
                if section.length <= 1e-6:
                    continue
                sources = sorted(
                    (tracks[j][0], tracks[j][1].width)
                    for j in tree.query(section)
                    if lines[j].distance(Point(a)) < 1e-7
                    and lines[j].distance(Point(b)) < 1e-7
                )
                if not sources:
                    continue
                widths = sorted(w for _, w in sources)
                yield {
                    "net": net,
                    "layer": layer,
                    "points": tuple(sorted((a, b))),
                    "objects": [key for key, _ in sources],
                    "widths_mm": widths,
                    "width_by_id": dict(sources),
                    "length_mm": section.length,
                    "repeated_area_mm2": section.length * sum(widths[:-1]),
                    "kind": "single"
                    if len(sources) == 1
                    else "contained"
                    if widths[0] < widths[-1]
                    else "overlap",
                }
        for poly in get_parts(polygonize(get_parts(merged))):
            yield {
                "net": net,
                "layer": layer,
                "kind": "cycle",
                "points": tuple(poly.exterior.coords),
                "area_mm2": poly.area,
                "terminals": sorted(
                    pad_id(p)
                    for p in board.pads
                    if p.net == net
                    and layer in p.layers
                    and p.land(layer).intersects(poly.boundary)
                ),
                "objects": sorted(
                    tracks[j][0]
                    for j in tree.query(poly.boundary)
                    if lines[j].intersection(poly.boundary).length > 0
                ),
            }


def route_inventory(board, nets=None):
    """Locate duplicate intervals and potential branches. No deletion recommendations."""
    conn = Connections(board)
    selected = {x[0] for x in conn.items if x[0]} if nets is None else set(nets)
    if not selected or selected - {x[0] for x in conn.items}:
        raise ValueError("Empty or unknown network selection")
    runs = list(_runs(board, selected))
    vias = []
    for name, v in sorted(conn.vias.items()):
        if v.net not in selected:
            continue
        contacts = conn.via_contacts(name)
        layers = [layer for layer in board.layers if layer in contacts]
        vias.append(
            {
                "id": name,
                "xy": v.at,
                "net": v.net,
                "layers": layers,
                "retained_layers": [
                    layer for layer in board.layers if layer not in v.unused
                ],
                "stitch": len(layers) > 1
                and all(
                    conn.items[j][4] == "pour" for ids in contacts.values() for j in ids
                ),
                "contacts": {
                    l: sorted(conn.items[j][3] for j in contacts[l]) for l in layers
                },
                "status": "connected"
                if len(layers) > 1
                else "one_sided"
                if layers
                else "unused",
            }
        )
    return {
        "evidence": board.evidence,
        "nets": sorted(selected),
        "audit": conn.graph["audit"],
        "vias": vias,
        "intervals": [r for r in runs if r["kind"] != "cycle"],
        "cycles": [r for r in runs if r["kind"] == "cycle"],
        "overlaps": [r for r in runs if r["kind"] in ("overlap", "contained")],
        "branches": [
            end for end in conn.graph["audit"]["open_ends"] if end[0] in selected
        ],
    }


def loop_area(points):
    if (
        not points
        or len(points) < 4
        or points[0] != points[-1]
        or any(len(p) != 2 for p in points)
    ):
        return None
    poly = Polygon(points)
    return poly.area if poly.is_valid and poly.area > 0 else None


def _lengths(conn, pad, layer, local):
    from .geometry import _contacts

    tracks = {conn.items[i][3] for i in local if conn.items[i][4] == "track"}
    edges = [
        {"a": t.a, "b": t.b, "id": t.primitive_id or f"track:{i}", "points": {t.a, t.b}}
        for i, t in enumerate(conn.board.traces)
        if (t.primitive_id or f"track:{i}") in tracks
    ]
    for a, b, p in _contacts(edges):
        a["points"].add(p)
        b["points"].add(p)
    vias = {conn.items[i][3] for i in local if conn.items[i][4] == "via"}
    links = defaultdict(list)

    def connect(a, b, key):
        links[a].append((b, key))
        links[b].append((a, key))

    for row in edges:
        axis = LineString([row["a"], row["b"]])
        for name in vias:
            at = conn.vias[name].at
            if axis.distance(Point(at)) < 1e-6:
                row["points"].add(at)
        for a, b in pairwise(sorted(row["points"], key=lambda p: dist(row["a"], p))):
            segment = LineString([a, b])
            if not conn.board.edge.covers(segment) or any(
                not p.plated and p.hole.intersects(segment) for p in conn.board.pads
            ):
                continue
            connect(a, b, row["id"])
    nodes = set(links) | {conn.vias[k].at for k in vias}
    for p in conn.board.pads:
        if p.net == pad.net and layer in p.layers:
            for node in nodes:
                if p.land(layer).distance(Point(node)) < 1e-6:
                    connect(p.center, node, pad_id(p))
    queue = [(0, pad.center, ())]
    lengths = {}
    while queue:
        length, at, path = heappop(queue)
        if at in lengths:
            continue
        lengths[at] = (length, path)
        for other, key in links[at]:
            if other not in lengths:
                heappush(queue, (length + dist(at, other), other, (*path, key)))
    return lengths


def bypass_paths(board, assignments, *, fitted, via_length=None, loads=()):
    """Keep explicit local exits, projected loops and nearest via distances separate."""
    conn = Connections(board)
    rows = []
    for a in assignments:
        row = {
            "check": "bypass",
            "objects": [a["load"], a["supply"], a["ground"]],
            "status": "unresolved",
            "first": [],
            "loop_mm2": None,
        }
        rows.append(row)
        try:
            load, supply, ground = map(conn.pad, row["objects"])
            if (
                any(p.ref not in fitted for p in (load, supply, ground))
                or supply.ref != ground.ref
                or load.net != a["net"]
                or supply.net != load.net
                or ground.net != a["reference"]
                or supply.net == ground.net
                or a["layer"] not in board.layers
            ):
                raise ValueError("Fitted terminal or domain mismatch")
            if conn.component(a["load"]) != conn.component(a["supply"]):
                raise ValueError("Disconnected supply terminals")
            from dataclasses import replace

            endpoints = {(p.ref, p.pin) for p in (load, supply)}
            selected = [
                p
                for p in board.pads
                if (p.ref, p.pin) not in endpoints or p is load or p is supply
            ]
            view = (
                board
                if len(selected) == len(board.pads)
                else replace(board, pads=selected)
            )
            row["supply"] = path_details(
                view,
                (load.ref, load.pin),
                (supply.ref, supply.pin),
                via_length=via_length,
            )
            layer = a.get("start_layer", ground.layers[0])
            if layer not in ground.layers or layer == a["layer"]:
                raise ValueError("Invalid return transition")
            local = conn.local(ground, layer)
            lengths = _lengths(conn, ground, layer, local)
            row["nearest_mm"] = min(
                (dist(ground.center, v.at) for v in board.vias if v.net == ground.net),
                default=None,
            )
            row["local_planes"] = sorted(
                conn.items[i][3] for i in local if conn.items[i][4] == "pour"
            )
            exits = []
            candidates = [
                j
                for j, (net, side, g, name, kind) in enumerate(conn.items)
                if side == a["layer"]
                and net == ground.net
                and kind == "pour"
                and (not a.get("plane") or name == a["plane"])
                and ("anchor" not in a or g.covers(Point(a["anchor"])))
            ]
            if len(candidates) > 1:
                raise ValueError(
                    "Split or ambiguous return plane, supply a region and anchor"
                )
            row["return_kind"] = (
                "local_plane" if row["local_planes"] else "no_local_exit"
            )
            for i in sorted(local):
                _, _, _, name, kind = conn.items[i]
                if kind != "via":
                    continue
                v = conn.vias[name]
                targets = [
                    conn.items[j][3]
                    for j in conn.via_contacts(name).get(a["layer"], ())
                    if j in candidates
                ]
                if (
                    not targets
                    or v.at not in lengths
                    or (a.get("plane") and a["plane"] not in targets)
                ):
                    continue
                length, path = lengths[v.at]
                exits.append(
                    {
                        "id": name,
                        "xy": v.at,
                        "length_mm": length,
                        "path": path,
                        "layers": [layer, a["layer"]],
                        "planes": sorted(targets),
                        "retained_layers": [
                            side for side in board.layers if side not in v.unused
                        ],
                        "pad_links": [k for k in path if k in conn.terminals],
                    }
                )
            row["exits"] = sorted(exits, key=lambda r: (r["length_mm"], r["id"]))
            row["first"] = [
                v
                for v in row["exits"]
                if v["length_mm"] <= row["exits"][0]["length_mm"] + 1e-8
            ]
            if row["first"]:
                row["return_kind"] = "explicit"
            elif candidates and conn.group[candidates[0]] == conn.component(
                a["ground"]
            ):
                row["return_kind"] = "distributed"
            if row["first"] and row["supply"]["status"] == "routed":
                row["loop_mm2"] = loop_area(a.get("loop"))
                if row["loop_mm2"] is not None:
                    row["projection"] = "XY"
                elif "loop" in a:
                    row["reason"] = "invalid or incomplete loop"
                row["status"] = (
                    "measured"
                    if "loop" not in a or row["loop_mm2"] is not None
                    else "unresolved"
                )
            else:
                row["reason"] = (
                    "no explicit supply route"
                    if row["first"]
                    else "no local return to requested plane"
                )
        except ValueError as error:
            row["reason"] = str(error)
    missing = [
        {"reason": "unassigned load", "objects": [key]}
        for key in loads
        if not any(a["load"] == key for a in assignments)
    ]
    return assessment(board.evidence, assignments, rows, unresolved=missing)


def _intervals(length, positions, exclude):
    from ._assessment import dimension

    if length <= 0:
        raise ValueError("Empty perimeter")
    points = sorted({x % length for x in positions})
    if not exclude:
        return (
            [b - a for a, b in pairwise(points + [points[0] + length])]
            if points
            else [length]
        )
    spans = []
    for start, end in exclude:
        if max(dimension(start), dimension(end)) > length or start == end:
            raise ValueError("Invalid perimeter exclusion")
        spans.extend([(start, end)] if start < end else [(start, length), (0, end)])
    merged = []
    for x, y in sorted(spans):
        if merged and x <= merged[-1][1]:
            merged[-1][1] = max(y, merged[-1][1])
        else:
            merged.append([x, y])
    result = []
    for (_, a), (b, _) in pairwise(merged + [[merged[0][0] + length, 0]]):
        if b > a:
            inside = [x for x in points + [p + length for p in points] if a < x < b]
            result.extend(y - x for x, y in pairwise([a, *inside, b]))
    return result


def _stitches(conn, net, layers, regions=None, anchors=None):
    for name, via in sorted(conn.vias.items()):
        if via.net != net:
            continue
        contacts = conn.via_contacts(name)
        valid = all(
            any(
                conn.items[j][4] == "pour"
                and (not regions or conn.items[j][3] == regions[layer])
                and (not anchors or conn.items[j][2].covers(Point(anchors[layer])))
                for j in contacts.get(layer, ())
            )
            for layer in layers
        )
        yield name, via, valid


def emc_review(
    board, *, signals=(), transitions=(), perimeters=(), loops=(), cables=(), fitted=()
):
    """Advisory evidence only. Geometry cannot establish regulatory compliance."""
    from ._assessment import dimension
    from .geometry import _coverage

    conn = Connections(board)
    rows = []
    conductors = defaultdict(list)
    by_net = defaultdict(list)
    for item in conn.items:
        conductors[item[0]].append(item)
    for trace in board.traces:
        by_net[trace.net].append(trace)
    references = defaultdict(set)
    for spec in signals:
        selected = by_net[spec["net"]]
        if not selected:
            rows.append(
                {
                    "check": "coverage",
                    "net": spec["net"],
                    "status": "unresolved",
                    "reason": "no signal traces",
                }
            )
            continue
        info = _coverage(
            board,
            selected,
            spec["reference"],
            spec.get("layers"),
            details=True,
            conductors=conductors[spec["reference"]],
        )
        for layer, row in info.items():
            references[spec["net"], layer].add(
                (row["reference_layer"], row["reference"])
            )
            rows.append(
                dict(
                    check="coverage",
                    layer=layer,
                    net=spec["net"],
                    status="review" if row["missing_area"] else "measured",
                    **{k: v for k, v in row.items() if k not in ("missing", "status")},
                )
            )
    declared = {spec["via"] for spec in transitions}
    signals_to_check = {spec["net"] for spec in signals}
    for name, via in sorted(conn.vias.items()):
        if name in declared or via.net not in signals_to_check:
            continue
        layers = [
            layer
            for layer, ids in conn.via_contacts(name).items()
            if any(conn.items[i][4] == "track" for i in ids)
        ]
        if len(layers) > 1:
            rows.append(
                {
                    "check": "transition",
                    "net": via.net,
                    "objects": [name],
                    "layers": sorted(layers),
                    "status": "unresolved",
                    "reason": "missing reference transition",
                }
            )
    for spec in transitions:
        signal = conn.vias.get(spec["via"])
        layers = spec["layers"]
        refs = spec["references"]
        base = {
            "check": "transition",
            "objects": [spec["via"]],
            "layers": layers,
            "references": refs,
        }
        if (
            not signal
            or len(set(layers)) != 2
            or len(layers) != 2
            or len(refs) != 2
            or set(layers) - set(board.layers)
        ):
            rows.append(
                dict(
                    base,
                    status="unresolved",
                    reason="missing signal via or reference layer",
                )
            )
            continue
        incident = defaultdict(list)
        for side, ids in conn.via_contacts(spec["via"]).items():
            for i in ids:
                if conn.items[i][4] == "track" and conn.items[i][0] == signal.net:
                    incident[side].append(conn.items[i][2])
        targets = {layer: references[signal.net, layer] for layer in incident}
        if signal.net not in signals_to_check and len(board.layers) == 2:
            targets = {
                3 - layer: {(layer, net)}
                for layer, net in zip(layers, refs, strict=True)
            }
        if len(incident) < 2:
            base["reason"] = "missing incident signal traces"
        elif signal.net in refs or (
            any(len(values) != 1 for values in targets.values())
            or set.union(*targets.values()) != set(zip(layers, refs, strict=True))
        ):
            base["reason"] = (
                "reference assignment does not match incident signal layers"
            )
        if refs[0] != refs[1]:
            transfer = spec.get("transfer")
            try:
                pads = [conn.pad(k) for k in transfer["pads"]] if transfer else []
            except (KeyError, ValueError):
                pads = []
            ok = (
                len(pads) == 2
                and transfer
                and transfer["ref"] in fitted
                and transfer.get("model")
                and all(
                    pad.ref == transfer["ref"] and pad.net == net
                    for pad, net in zip(pads, refs, strict=True)
                )
            )
            rows.append(
                dict(
                    base,
                    status="review" if ok and "reason" not in base else "unresolved",
                    transfer=transfer,
                )
            )
            continue
        if not spec.get("regions") or any(l not in spec["regions"] for l in layers):
            rows.append(
                dict(base, status="unresolved", reason="missing incident plane IDs")
            )
            continue
        anchors = spec.get("anchors")
        planes = {
            layer: [
                conn.items[j][2]
                for j in conn.by_id[spec["regions"][layer]]
                if conn.items[j][0] == refs[0]
                and conn.items[j][1] == layer
                and conn.items[j][4] == "pour"
                and (
                    not anchors
                    or layer in anchors
                    and conn.items[j][2].covers(Point(anchors[layer]))
                )
            ]
            for layer in layers
        }
        if any(len(values) != 1 for values in planes.values()):
            rows.append(
                dict(
                    base,
                    status="unresolved",
                    reason="missing or split reference region, supply incident anchors",
                )
            )
            continue
        if "reason" not in base:
            for side, matches in targets.items():
                ((layer, _),) = matches
                if not any(
                    planes[layer][0].intersects(trace) for trace in incident[side]
                ):
                    base["reason"] = "reference region misses incident trace"
                    break
        options, rejected = [], []
        for name, v, valid in _stitches(
            conn, refs[0], layers, spec["regions"], anchors
        ):
            gap = dist(signal.at, v.at)
            if valid:
                options.append((gap, name))
            else:
                rejected.append({"id": name, "reason": "unconnected reference region"})
        nearest = min(options, default=None)
        rows.append(
            dict(
                base,
                status="unresolved"
                if "reason" in base
                else "review"
                if not nearest or nearest[0] > dimension(spec["maximum"])
                else "measured",
                nearest=nearest,
                xy=signal.at,
                rejected=rejected,
            )
        )
    for spec in perimeters:
        line = spec["line"]
        if (
            not line.is_ring
            or len(set(spec["layers"])) < 2
            or set(spec["layers"]) - set(board.layers)
        ):
            raise ValueError(
                "Expected a closed perimeter and distinct reference layers"
            )
        band = dimension(spec["band"])
        positions = {
            name: line.project(Point(v.at))
            for name, v, valid in _stitches(
                conn, spec["net"], spec["layers"], spec.get("regions")
            )
            if valid and line.distance(Point(v.at)) <= band
        }
        exclusions = spec.get("exclude", ())
        intervals = _intervals(line.length, positions.values(), exclusions)
        excluded = {
            name: x
            for name, x in positions.items()
            if any((a <= x <= b if a < b else x >= a or x <= b) for a, b in exclusions)
        }
        positions = {name: x for name, x in positions.items() if name not in excluded}
        largest = max(intervals, default=None)
        status = (
            "unresolved"
            if not intervals
            else "review"
            if not positions
            or ("maximum" in spec and largest > dimension(spec["maximum"]))
            else "measured"
        )
        rows.append(
            {
                "check": "perimeter",
                "net": spec["net"],
                "positions": positions,
                "excluded": excluded,
                "intervals_mm": intervals,
                "maximum_mm": largest,
                "status": status,
            }
        )
    for state in loops:
        area = loop_area(state.get("points"))
        rows.append(
            {
                "check": "loop",
                "state": state.get("state"),
                "area_mm2": area,
                "status": "measured" if area and state.get("state") else "unresolved",
            }
        )
    for cable in cables:
        chain = cable["filters"]
        omitted = [v["ref"] for v in chain if v["ref"] not in fitted]
        try:
            missing = {
                conn.pad(cable[k]).ref for k in ("pin", "load", "return", "ground")
            } - set(fitted)
            previous = conn.component(cable["pin"])
            breaks = []
            bypass = []
            for part in chain:
                if part["ref"] in fitted:
                    conn.check_link(part["ref"], part["input"], part["output"])
                a, b = conn.component(part["input"]), conn.component(part["output"])
                if previous != a:
                    breaks.append(part["ref"])
                if a == b:
                    bypass.append(part["ref"])
                previous = b
            if previous != conn.component(cable["load"]):
                breaks.append(cable["load"])
            if conn.component(cable["return"]) != conn.component(cable["ground"]):
                breaks.append(cable["return"])
        except ValueError as error:
            rows.append(
                {
                    "check": "cable",
                    "objects": [cable["pin"]],
                    "status": "unresolved",
                    "reason": str(error),
                }
            )
            continue
        rows.append(
            {
                "check": "cable",
                "objects": [cable["pin"]],
                "omitted": omitted,
                "missing_endpoints": sorted(missing),
                "bypassed": bypass,
                "breaks": breaks,
                "configuration": cable.get("configuration"),
                "common_mode": cable.get("common_mode"),
                "status": "review"
                if breaks or bypass or omitted
                else "measured"
                if cable.get("configuration") and not missing
                else "unresolved",
            }
        )
    return assessment(
        board.evidence, [*signals, *transitions, *perimeters, *loops, *cables], rows
    )
