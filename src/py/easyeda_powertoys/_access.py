"""Physical probe and programming access for an explicitly assembled variant."""

from collections import defaultdict, deque

from shapely import Point, get_coordinates, get_parts, union_all
from shapely.ops import nearest_points

from ._assessment import _describe, assessment, digest, dimension, pad_id
from ._routes import Connections


def _candidates(conn, group, layer, net, mask, blocked, tip):
    for i in conn.by_group[group]:
        n, side, metal, name, kind = conn.items[i]
        if n != net or side != layer or kind not in ("via", "pad"):
            continue
        patch = metal.intersection(mask).buffer(-tip).difference(blocked)
        for region in get_parts(patch):
            if region.area:
                yield name, region


def _probe_positions(a, b, minimum, maximum):
    if minimum > maximum:
        return
    yield nearest_points(a, b)
    yield a.representative_point(), b.representative_point()
    # Probe centers can be too close while the outer portions remain usable.
    # Keep every witness inside both patches and check exact distance at the caller.
    for xy in get_coordinates(a.convex_hull):
        p = Point(xy)
        if p.distance(b) > maximum:
            continue
        yield nearest_points(p, b)
        band = b.intersection(p.buffer((minimum + maximum) / 2).boundary)
        if not band.is_empty:
            yield p, Point(get_coordinates(band)[0])


def _probe_identity(conn):
    return digest(
        {
            "project": conn.board._project_sha256,
            "fragments": _describe(conn.items),
            "groups": list(conn.group),
            "terminals": [(pad_id(p), p.center) for p in conn.board.pads],
        }
    )


def probe_access(
    board,
    targets,
    *,
    masks,
    tip,
    shank,
    tolerance,
    obstacles=(),
    enclosure=None,
    variant=None,
):
    """Tip and shank are diameters. Return feasible center pairs on one accessible face."""
    radius = dimension(tip, positive=True) / 2 + dimension(tolerance)
    shaft = dimension(shank, positive=True) / 2 + tolerance
    if shaft < radius:
        raise ValueError("Shank narrower than tip")
    conn = Connections(board)
    rows, unknown = [], []
    blocks = {}
    for layer in (1, 2):
        shapes = []
        for obj in obstacles:
            if obj["layer"] != layer or obj.get("fit") == "dnp":
                continue
            if obj.get("height") is None:
                unknown.append(
                    {
                        "layer": layer,
                        "objects": [obj["ref"]],
                        "reason": "missing obstacle height",
                    }
                )
            else:
                dimension(obj["height"])
            shapes.append(obj["shape"].buffer(shaft))
        blocks[layer] = union_all(shapes)
    for t in targets:
        limit = dimension(t["maximum"])
        row = {
            "check": "probe",
            "net": t["net"],
            "objects": [t["terminal"], t["return_terminal"]],
            "purpose": t["purpose"],
            "enclosure": enclosure,
            "reading": t.get("reading"),
            "pairs": [],
            "status": "unresolved",
        }
        rows.append(row)
        try:
            groups = [conn.component(k) for k in row["objects"]]
            if [conn.pad(k).net for k in row["objects"]] != [t["net"], t["ground"]]:
                raise ValueError("Terminal network mismatch")
        except ValueError as error:
            row["reason"] = str(error)
            continue
        missing = []
        for layer in t["layers"]:
            if layer not in blocks or masks.get(layer) is None:
                missing.append(layer)
                continue
            signal, ground = [
                list(
                    _candidates(
                        conn,
                        group,
                        layer,
                        net,
                        masks[layer],
                        blocks[layer],
                        max(
                            radius,
                            dimension(t.get("minimum_contact", 0)) / 2 + tolerance,
                        ),
                    )
                )
                for group, net in zip(groups, (t["net"], t["ground"]), strict=True)
            ]
            for key, a in signal:
                for ref, b in ground:
                    if a.distance(b) > limit:
                        continue
                    for p, q in _probe_positions(a, b, 2 * shaft, limit):
                        if 2 * shaft <= p.distance(q) <= limit:
                            row["pairs"].append(
                                {
                                    "signal": key,
                                    "ground": ref,
                                    "points": (p.coords[0], q.coords[0]),
                                    "layer": layer,
                                    "areas_mm2": [a.area, b.area],
                                    "distance_mm": p.distance(q),
                                }
                            )
                            break
                    else:
                        missing.append(layer)
        if row["pairs"]:
            row["pairs"].sort(
                key=lambda pair: (
                    pair["distance_mm"],
                    pair["layer"],
                    pair["signal"],
                    pair["ground"],
                )
            )
            row["status"] = "measured"
        elif missing or not t["layers"]:
            row["reason"] = "missing face or simultaneous shaft clearance unresolved"
        else:
            row.update(
                status="failed",
                reason="no exposed, connected contact pair",
            )
        if not row["pairs"]:
            row["obstacles"] = sorted(
                {
                    obj["ref"]
                    for obj in obstacles
                    if obj.get("fit") != "dnp"
                    and obj["layer"] in t["layers"]
                    and any(
                        conn.items[i][1] == obj["layer"]
                        and conn.items[i][4] in ("via", "pad")
                        and conn.items[i][2].distance(obj["shape"]) <= shaft
                        for group in groups
                        for i in conn.by_group[group]
                    )
                }
            )
        if t.get("reading") is None or enclosure is not True:
            unknown.append(
                {
                    "objects": row["objects"],
                    "reason": "reading or enclosure unconfirmed",
                }
            )
    result = assessment(board.evidence, targets, rows, unresolved=unknown)
    result["board_sha256"] = _probe_identity(conn)
    result["variant"] = variant
    return result


def _reachable(graph, start):
    paths = {start: []}
    todo = deque([start])
    while todo:
        here = todo.popleft()
        for there, link in graph[here]:
            if there not in paths:
                paths[there] = [*paths[here], link]
                todo.append(there)
    return paths


def programming_paths(
    board,
    requirements,
    *,
    fitted,
    links,
    variant,
    probes=None,
    options=(),
    assembly=None,
    connections=None,
):
    """Test separate mode and pin requirements through explicitly fitted links."""
    if not variant:
        raise ValueError("Missing population identity")
    fitted = set(fitted)
    conn = Connections(board)
    rows, unknown, excluded = [], [], []
    evidence = {"board": board.evidence, "variant": variant, "fitted": sorted(fitted)}
    if probes is not None and (
        probes.get("board_sha256") != _probe_identity(conn)
        or probes.get("variant") not in (None, variant)
    ):
        probes = None
    terminals = defaultdict(list)
    if connections is not None:
        for item in connections:
            terminal = item.terminal
            terminals[terminal.designator, terminal.pin].append(item)
    if assembly:
        from .assembly import apply_variant, bom_rows, placement_rows, read_assembly
        from .delivery import variant_review

        project, plan, films = assembly
        if (
            board._project_sha256 != project.digest
            or films.get("project_sha256") != project.digest
        ):
            raise ValueError("Board and assembly review must match the project")
        parts = apply_variant(read_assembly(project), plan)
        if plan["name"] != variant or fitted != {
            p.ref for p in parts if p.fit != "dnp"
        }:
            raise ValueError("Assembly and population differ")
        evidence.update(
            project_sha256=project.digest,
            plan_sha256=digest(plan),
            bom=bom_rows(parts),
            placements=placement_rows(parts),
            variant_review=variant_review(films, parts),
        )
    for req in requirements:
        mode = req["mode"]
        base = {"device": req["device"], "mode": mode, "instance": req.get("instance")}
        graph = defaultdict(list)
        if req.get("variant", variant) != variant:
            raise ValueError("Programming requirement belongs to another variant")
        for link in links:
            if link["ref"] not in fitted or mode not in link.get("modes", [mode]):
                excluded.append(
                    dict(
                        base,
                        objects=[link["ref"], link["a"], link["b"]],
                        reason="unfitted or open link",
                    )
                )
                continue
            try:
                conn.check_link(link["ref"], link["a"], link["b"])
                a, b = (conn.component(link[k]) for k in ("a", "b"))
            except ValueError as error:
                unknown.append(dict(base, objects=[link["ref"]], reason=str(error)))
                continue
            graph[a].append((b, link["ref"]))
            graph[b].append((a, link["ref"]))
        if (
            not req["roles"]
            or req.get("firmware") is not True
            or req.get("state") is not True
        ):
            unknown.append(
                dict(base, reason="missing roles, firmware or boot state evidence")
            )
        for role, entry in sorted(req["roles"].items()):
            row = dict(
                base,
                check="programming",
                role=role,
                objects=[entry["pin"]],
                status="unresolved",
                paths=[],
                blocked=[],
                firmware=req.get("firmware"),
                state=req.get("state"),
            )
            rows.append(row)
            try:
                pin = conn.pad(entry["pin"])
                if (
                    pin.ref != req["device"]
                    or pin.ref not in fitted
                    or pin.net != entry.get("net", pin.net)
                ):
                    row.update(status="failed", reason="device, pin or net mismatch")
                    continue
                if connections is not None:
                    matches = [
                        v
                        for v in terminals[pin.ref, pin.pin]
                        if (
                            not req.get("instance")
                            or req["instance"] == v.terminal.sheet_path
                        )
                        and any(p.local_id == pin.local_id for p in v.pads)
                    ]
                    if len(matches) != 1:
                        row["reason"] = "missing or ambiguous schematic occurrence"
                        continue
                    terminal = matches[0]
                    row["instance"] = terminal.terminal.sheet_path
                    row["local_id"] = pin.local_id
                    if terminal.pcb_net_name != pin.net or not pin.net:
                        row.update(
                            status="failed",
                            reason="schematic and terminal net mismatch",
                        )
                        continue
                paths = _reachable(graph, conn.component(entry["pin"]))
                pending = False
                for access in entry["access"]:
                    try:
                        end = conn.component(access["pad"])
                    except ValueError:
                        row["blocked"].append(access["pad"])
                        pending = True
                        continue
                    if "probe" in access:
                        matches = [
                            r
                            for r in (probes or {}).get("evaluated", ())
                            if r.get("purpose") == access["probe"]
                            and r["objects"][0] == access["pad"]
                        ]
                        clear = (
                            matches[0]["status"] == "measured"
                            if len(matches) == 1
                            and not probes.get("unresolved")
                            and matches[0]["status"] != "unresolved"
                            else None
                        )
                    else:
                        clear = (
                            access.get("clear")
                            if conn.pad(access["pad"]).ref in fitted
                            else False
                        )
                    if end in paths and clear is True:
                        row["paths"].append(
                            {"access": access["pad"], "links": paths[end]}
                        )
                    else:
                        pending |= clear is None
                        row["blocked"].append(access["pad"])
                if row["paths"]:
                    row["status"] = "measured"
                elif pending or not entry["access"]:
                    row["reason"] = "access evidence missing"
                else:
                    row.update(status="failed", reason="unreachable required role")
            except ValueError as error:
                row["reason"] = str(error)
    for option in options:
        active = [key for key in option["values"] if key in fitted]
        total = (
            sum(dimension(option["values"][k]) for k in active)
            if option.get("parallel")
            and all(option["values"][k] is not None for k in active)
            else None
        )
        rows.append(
            {
                "check": "population",
                "objects": sorted(active),
                "variant": variant,
                "purpose": option.get("purpose"),
                "source": option.get("source"),
                "initial": option.get("initial"),
                "total": total,
                "units": option["units"],
                "maximum": dimension(option["maximum"]),
                "status": "unresolved"
                if total is None
                else "failed"
                if total > option["maximum"]
                else "measured",
            }
        )
    return assessment(
        evidence, requirements, rows, unresolved=unknown, excluded=excluded
    )
