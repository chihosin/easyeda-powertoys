"""Resolve saved Pro selectors and compare planar track lengths. No DRC inference."""

from __future__ import annotations

from collections import defaultdict
from math import dist

from .eprj3 import decode
from .pcb import MIL


def _selector(atom):
    kind, scope = decode(atom.key[2])
    if kind != "RULE_SELECTOR":
        raise ValueError("Invalid rule selector identity")
    if isinstance(scope, str) and scope.startswith("["):
        scope = decode(scope)
    return scope


def _matches(scope, net, peer, regions, classes, settings):
    if not isinstance(scope, list) or len(scope) < 2:
        return None
    kind, *names = scope
    if not all(isinstance(n, str) for n in names):
        return None
    if kind in ("NET_TO_NET", "NET_BY_NET") and len(names) == 2:
        if net is not None and net not in names:
            return False
        return {net, peer} == set(names) if peer else None
    if len(names) != 1:
        return None
    (name,) = names
    if kind == "REGION":
        return name in regions
    if net is None:
        return None
    if kind == "NET":
        return net == name
    if kind == "NET_CLASS" and name in classes:
        return net in classes[name]
    if kind == "DIFF_PAIR":
        return settings.get("differentialName") == name
    if kind in ("EQLEN_GRP", "EQL_NET_GRP"):
        return settings.get("equalLengthGroupName") == name
    return None


def _limits(kind, context):
    """Convert lengths verified against Pro 4.1.128 readback. Keep raw values too."""
    limits = {}
    if kind == "SAFE":
        limits["spacing"] = [
            {
                "layer": row["layerId"],
                "table": [[x * MIL for x in items] for items in row["content"]],
            }
            for row in context["safeSpacing"]
        ]
    if kind == "RADIUS":
        for key in ("Radius", "Inner"):
            limits["diameter" if key == "Radius" else "drill"] = {
                label: context[prefix + key] * 2 * MIL
                for label, prefix in (
                    ("min", "min"),
                    ("default", "def"),
                    ("max", "max"),
                )
            }
    if kind in ("TRACK", "DIFFER_ENTAIL"):
        width = "track" if kind == "TRACK" else "stroWidth"
        limits["width"] = [
            {
                "layer": r["layerId"],
                "min": r["stroMin"] * MIL,
                "default": r["stroDef"] * MIL,
                "max": r["stroMax"] * MIL,
            }
            for r in context[width]["content"]
        ]
    if kind == "DIFFER_ENTAIL":
        limits["gap"] = [
            {
                "layer": r["layerId"],
                "min": r["spacMin"] * MIL,
                "default": r["spacDef"] * MIL,
            }
            for r in context["spacing"]["content"]
        ]
    if kind in ("DIFFER_ENTAIL", "NET_LENGTH", "NET_LENGTH_TOLERANCE"):
        if context.get("toleranceUnit", context.get("unit")) not in ("mm", "mil"):
            raise ValueError("Unresolved time or length unit")
        if kind == "NET_LENGTH":
            limits.update(
                min=context["netLenMin"] * MIL, max=context["netLenMax"] * MIL
            )
        else:
            field = (
                "differPairLenTolerMax"
                if kind == "DIFFER_ENTAIL"
                else "netLengthTolerance"
            )
            limits["tolerance"] = context[field] * MIL
    return limits


def _resolve(doc, settings, classes, net, peer, regions):
    rules = defaultdict(dict)
    selected = defaultdict(list)
    unresolved = []
    blocked = set()
    for atom in doc.of("RULE"):
        record, kind, name = decode(atom.key[2])
        if record != "RULE" or name in rules[kind]:
            raise ValueError(f"Invalid rule identity {atom.location()}")
        rules[kind][name] = atom
    if not rules:
        unresolved.append({"reason": "no saved rules"})
    for a in doc.of("RULE_SELECTOR"):
        scope = _selector(a)
        match = _matches(scope, net, peer, regions, classes, settings.get(net, {}))
        if match is False:
            continue
        order = a.body.get("ruleOrder")
        selector = {"source": a.location(), "scope": scope, "order": order}
        assignments = dict(a.body.get("ruleKeyValue") or {})
        for field in ("copperValue", "innerPlaneValue"):
            for k, v in (a.body.get(field) or {}).items():
                if v:
                    if k in assignments and assignments[k] != v:
                        blocked.add(k)
                        unresolved.append(
                            {
                                "type": k,
                                **selector,
                                "values": [assignments[k], v],
                                "reason": "conflicting assignments",
                            }
                        )
                    assignments[k] = v
        if not assignments:
            unresolved.append({**selector, "reason": "empty selector"})
        for kind, value in assignments.items():
            target = None
            if (
                kind == "NET_LENGTH_TOLERANCE"
                and isinstance(value, list)
                and len(value) == 2
            ):
                value, target = value
            if value in ("default", None, ""):
                continue
            candidate = {**selector, "rule": value, "target": target}
            if match is None:
                reason = "unknown selector scope"
            elif type(order) is not int or order < 0:
                reason = "unknown selector priority"
            elif not isinstance(value, str) or value not in rules[kind]:
                reason = "unknown rule"
            elif target is not None and (
                not isinstance(target, str) or target not in settings
            ):
                reason = "unknown target net"
            else:
                selected[kind].append(candidate)
                continue
            blocked.add(kind)
            unresolved.append({"type": kind, **candidate, "reason": reason})
    effective = {}
    for kind, entries in rules.items():
        if kind in blocked:
            continue
        candidates = selected[kind]
        if candidates:
            rank = min(c["order"] for c in candidates)
            winners = [c for c in candidates if c["order"] == rank]
            priority = "single" if len(candidates) == 1 else "agreed"
        else:
            rank = None
            priority = "default"
            candidates = winners = [
                {"rule": name, "target": None, "source": entry.location()}
                for name, entry in entries.items()
                if entry.body.get("ruleState") == "DEFAULT"
            ]
        if len({(c["rule"], c["target"]) for c in candidates}) != 1:
            ambiguous = len({(c["rule"], c["target"]) for c in winners}) != 1
            unresolved.append(
                {
                    "type": kind,
                    "reason": "missing default or conflicting priority"
                    if ambiguous
                    else "unverified precedence across selector priorities",
                    "sources": [c["source"] for c in candidates],
                    "candidates": candidates,
                }
            )
            if ambiguous:
                continue
            # Preserve the legacy minimum-order lookup for inspection only.
            priority = "unresolved"
        name, target = winners[0]["rule"], winners[0]["target"]
        a = entries[name]
        context = a.body["ruleContext"]
        try:
            limits = _limits(kind, context)
        except (TypeError, ValueError, KeyError) as exc:
            unresolved.append(
                {"type": kind, "source": a.location(), "reason": str(exc)}
            )
            continue
        effective[kind] = {
            "rule": name,
            "source": a.location(),
            "order": rank,
            "target": target,
            "priority_status": priority,
            "candidates": candidates,
            "selectors": [c["source"] for c in winners] if rank is not None else [],
            "display_unit": context.get("unit"),
            "limits_mm": {} if priority == "unresolved" else limits,
        }
    return effective, unresolved


def _tracks(doc, nets):
    result = {n: {"length_mm": 0.0, "vias": 0, "segments": []} for n in nets}
    for a in doc.atoms:
        kind, b = a.key[1], a.body
        if kind not in ("LINE", "ARC", "VIA") or b.get("netName") not in result:
            continue
        row = result[b["netName"]]
        if kind == "VIA":
            row["vias"] += 1
            continue
        if b["layerId"] not in (1, 2):
            continue
        start = [b["startX"] * MIL, -b["startY"] * MIL]
        end = [b["endX"] * MIL, -b["endY"] * MIL]
        if kind == "ARC":
            from .design import arc_length

            length = arc_length(b)
        else:
            length = dist(start, end)
        if length <= 0 or b["width"] <= 0:
            raise ValueError(f"Invalid track {a.location()}")
        row["length_mm"] += length
        row["segments"].append(
            {
                "source": a.location(),
                "length_mm": length,
                "layer": b["layerId"],
                "start_mm": start,
                "end_mm": end,
                "width_mm": b["width"] * MIL,
            }
        )
    return result


def _compare(tracks, names, limit, target=None):
    result = {
        "nets": list(names),
        "tolerance_mm": limit,
        "target": target,
        "status": "unresolved",
    }
    if len(names) < 2 or not all(tracks.get(n, {}).get("segments") for n in names):
        return result
    lengths = [tracks[n]["length_mm"] for n in names]
    if target:
        if target not in names:
            return result
        spread = max(abs(length - tracks[target]["length_mm"]) for length in lengths)
    else:
        spread = max(lengths) - min(lengths)
    result["difference_mm"] = spread
    if limit is not None and limit >= 0:
        result["status"] = "within" if spread <= limit else "outside"
    return result


def _pair(tracks, net, peer, rule, declared):
    from .copper import Trace
    from .geometry import parallel_sections

    def lines(name):
        return [
            Trace(
                name,
                s["layer"],
                s["width_mm"],
                tuple(s["start_mm"]),
                tuple(s["end_mm"]),
                s["source"]["id"],
            )
            for s in tracks[name]["segments"]
            if s["source"]["type"] == "LINE"
        ]

    limits = rule.get("limits_mm", {})
    comparison = _compare(
        tracks, [net, peer], limits.get("tolerance") if declared else None
    )
    gaps = {g["layer"]: g["min"] for g in limits.get("gap", [])}
    widths = {w["layer"]: w["default"] for w in limits.get("width", [])}
    defaults = {g["layer"]: g["default"] for g in limits.get("gap", [])}
    deviations = []
    for name in (net, peer):
        for segment in tracks[name]["segments"]:
            target = widths.get(segment["layer"])
            if target is not None and abs(segment["width_mm"] - target) > 1e-6:
                deviations.append({"net": name, **segment, "default_mm": target})
    sections = list(parallel_sections(lines(net), lines(peer)))
    for row in sections:
        minimum = gaps.get(row["layer"])
        target = defaults.get(row["layer"])
        row["default_mm"] = target
        row["delta_from_default_mm"] = None if target is None else row["gap"] - target
        row["minimum_mm"] = minimum if declared else None
        row["status"] = (
            "unresolved"
            if minimum is None or not declared
            else "below"
            if row["gap"] < minimum
            else "within"
        )
    return {
        "declared": declared,
        "length": comparison,
        "parallel_straights_mm": sections,
        "width_deviations": deviations if widths else None,
    }


def inspect_rules(doc, net, peer, regions):
    if peer is not None and (not net or peer == net):
        raise ValueError("Specify two distinct networks")
    for n in (net, peer):
        if n is not None:
            doc.net(n)
    settings = {decode(a.key[2])[1]: a.body for a in doc.of("NET")}
    pairs, groups = defaultdict(list), defaultdict(list)
    classes = {}
    for a in doc.of("NET_CLASS"):
        _, name = decode(a.key[2])
        classes[name] = a.body["nets"]
    for name, b in settings.items():
        if b.get("differentialName"):
            pairs[b["differentialName"]].append(name)
        if b.get("equalLengthGroupName"):
            groups[b["equalLengthGroupName"]].append(name)
    known = {v for a in doc.of("REGION") for v in (a.key[2], a.body.get("name")) if v}
    if set(regions) - known:
        raise ValueError("Unknown region")
    effective, unresolved = _resolve(doc, settings, classes, net, peer, regions)
    for a in doc.of("NET_CLASS"):
        if set(a.body["nets"]) - settings.keys():
            unresolved.append(
                {"source": a.location(), "reason": "unknown net class member"}
            )
    tracked = set(settings) - {""} if net is None else {net}
    if peer:
        tracked.add(peer)
    for names in [*pairs.values(), *groups.values()]:
        if net in names:
            tracked.update(names)
    tracks = _tracks(doc, sorted(tracked))
    pair_checks, length_checks = {}, {}
    for group, names in pairs.items():
        if net and net not in names:
            continue
        if (
            len(names) != 2
            or sum(settings[n].get("isPositiveNet") is True for n in names) != 1
            or any(type(settings[n].get("isPositiveNet")) is not bool for n in names)
        ):
            unresolved.append(
                {
                    "pair": group,
                    "reason": "expected one positive and one negative network",
                }
            )
            continue
        pos, neg = sorted(names, key=lambda n: not settings[n]["isPositiveNet"])
        first, _ = _resolve(doc, settings, classes, pos, neg, regions)
        second, _ = _resolve(doc, settings, classes, neg, pos, regions)
        rule = first.get("DIFFER_ENTAIL", {})
        other = second.get("DIFFER_ENTAIL", {})
        if (
            not rule
            or rule["rule"] != other.get("rule")
            or any(r.get("priority_status") == "unresolved" for r in (rule, other))
        ):
            unresolved.append(
                {"pair": group, "reason": "missing or conflicting pair rule"}
            )
            rule = {}
        pair_checks[group] = _pair(tracks, pos, neg, rule, True)
        pair_checks[group]["rule"] = rule
    for group, names in groups.items():
        if net and net not in names:
            continue
        entries = [
            _resolve(doc, settings, classes, n, None, regions)[0].get(
                "NET_LENGTH_TOLERANCE", {}
            )
            for n in names
        ]
        rule = entries[0]
        if (
            not rule
            or len({(r.get("rule"), r.get("target")) for r in entries}) != 1
            or any(r.get("priority_status") == "unresolved" for r in entries)
        ):
            unresolved.append(
                {"group": group, "reason": "missing or conflicting length rule"}
            )
            rule = {}
        length_checks[group] = _compare(
            tracks,
            names,
            rule.get("limits_mm", {}).get("tolerance"),
            rule.get("target"),
        )
        length_checks[group]["rule"] = rule
    comparison = None
    if peer:
        comparison = next(
            (
                r
                for r in pair_checks.values()
                if set(r["length"]["nets"]) == {net, peer}
            ),
            None,
        )
        if comparison is None:
            # A caller-specified pair has no native length or spacing verdict.
            # Only show defaults that both sides resolve unambiguously.
            reverse, _ = _resolve(doc, settings, classes, peer, net, regions)
            rule = effective.get("DIFFER_ENTAIL", {})
            other = reverse.get("DIFFER_ENTAIL", {})
            if rule.get("rule") != other.get("rule") or any(
                r.get("priority_status") == "unresolved" for r in (rule, other)
            ):
                rule = {}
            comparison = _pair(tracks, net, peer, rule, False)
    return {
        "net_settings": [
            {"name": decode(a.key[2])[1], "source": a.location(), "body": a.body}
            for a in doc.of("NET")
            if decode(a.key[2])[1] in tracked
        ],
        "net_count": len(settings),
        "zone_count": len(doc.of("POUR")),
        "net_classes": classes,
        "scope": {"net": net, "peer": peer, "regions": list(regions)},
        "definitions": [
            {"source": a.location(), "body": a.body}
            for a in doc.atoms
            if a.key[1]
            in ("RULE", "RULE_SELECTOR", "NET_CLASS", "EQLEN_GRP", "DIFF_PAIR")
        ],
        "effective": effective,
        "unresolved": unresolved,
        "status": "unresolved" if unresolved else "inspected",
        "measurement": "Planar sum of outer LINE and ARC centerlines, including branches. Excludes holes, pads, delay and pours.",
        "tracks": tracks,
        "pairs": pair_checks,
        "equal_length": length_checks,
        "comparison": comparison,
    }
