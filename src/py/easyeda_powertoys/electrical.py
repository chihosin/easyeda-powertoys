"""Terminal partitions and effective Pro rule evidence. Never infer selector precedence."""

from __future__ import annotations

import json

from .native import compare_connections


def resolve_rule(rule_set, category, name, net, *, regions=(), peer=None):
    """Resolve one rule for a net and already intersected regions."""
    choices = rule_set["configuration"]["config"][category][name]
    (default,) = [key for key, r in choices.items() if r["isSetDefault"]]
    selected = [("default", default)]
    for row in rule_set["net"]:
        if row["name"] == net and row.get(name) not in ("default", None):
            selected.append(("net:" + net, row[name]))
    for region in regions:
        if region not in rule_set["region"]:
            raise ValueError("Unknown region selector")
        if region.get(name) not in ("default", None):
            selected.append(("region:" + region["name"], region[name]))
    if peer and rule_set["net_by_net"].get(name):
        raise ValueError(f"Unresolved net-to-net {name} for {net}/{peer}")
    if len({key for _, key in selected[1:]}) > 1:
        raise ValueError(
            f"Unresolved {name} priority {selected} ({choices[default]['unit']})"
        )
    source, key = selected[-1]
    value = choices[key]
    return {"source": source, "rule": key, "unit": value["unit"], "definition": value}


def electrical(report, pcb, pages, *, dnp=(), expected_pairs=None):
    connection = compare_connections(report)
    errors = connection["differences"]
    if set(pages) != set(report["sheets"]):
        errors.append(
            ["sheets", "coverage", sorted(set(pages) ^ set(report["sheets"]))]
        )
    parts = {c["Designator"]: c for c in report["components"]}
    if set(dnp) - parts.keys():
        raise ValueError("Unknown DNP component")
    pins = {
        (ref, p["PadNumber"]): p["Net"]
        for ref, c in parts.items()
        for p in c["pads"]
        if p["PadNumber"]
    }
    source = {json.loads(a.key[2])[1]: a.body for a in pcb.of("NET")}
    terminals = []
    for name in source:
        for pin in pcb.connections(name)["pins"]:
            key = pin["ref"], pin["pin"]
            if key[1] and pins.get(key) != name:
                errors.append(["terminal", *key, name, pins.get(key)])
            terminals.append(
                {**pin, "net": name, "fit": "dnp" if key[0] in dnp else "unspecified"}
            )
    if {k for k, n in pins.items() if n} - {(p["ref"], p["pin"]) for p in terminals}:
        errors.append(["missing source terminals"])
    for pair, (positive, negative) in (expected_pairs or {}).items():
        for net, sign in ((positive, True), (negative, False)):
            if (
                source[net]["differentialName"] != pair
                or source[net]["isPositiveNet"] is not sign
            ):
                errors.append(["polarity", pair, net])
    mapping = report["pcbNetlist"]
    rule_set = report["ruleSet"]
    limits = {}
    for net in sorted(set(pins.values()) - {""}):
        limits[net] = {}
        for name in ("Track", "Via Size"):
            result = resolve_rule(rule_set, "Physics", name, net)
            limits[net][name] = {
                "source": result["source"],
                "rule": result["rule"],
                "unit": result["unit"],
                "limits": result["definition"]["form"],
            }
    return {
        "connection": connection,
        "terminals": terminals,
        "nc": sorted(k for k, v in pins.items() if not v),
        "network_settings": source,
        "groups": {
            k: mapping[k]
            for k in (
                "netClass",
                "equalLengthNetGroup",
                "differentialPair",
                "differentialPairGroups",
            )
        },
        "rules": limits,
        "region_count": len(rule_set["region"]),
        "pair_rules": rule_set["net_by_net"],
    }


def spacing_table(rule_set, net: str) -> dict:
    """Return a symmetric map in mm. Absent cells have no stated limit."""
    import math

    try:
        if not net or rule_set["region"] or rule_set["net_by_net"].get("Safe Spacing"):
            raise ValueError("Unresolved region or net pair")
        if any(row["type"] != "net" for row in rule_set["net"]):
            raise ValueError("Unresolved net class")
        (row,) = (r for r in rule_set["net"] if r["name"] == net)
        if row.get("Copper Safe Spacing") not in (None, "default"):
            raise ValueError("Separate copper spacing override")
        spacing = resolve_rule(rule_set, "Spacing", "Safe Spacing", net)
        if spacing["unit"] != "mm":
            raise ValueError("Expected mm rule output")
        safe = spacing["definition"]
        row_names = safe["row"]
        cols = safe["column"]
        if (
            len(set(row_names)) != len(row_names)
            or row_names[: len(cols)] != cols
            or not all(isinstance(x, str) and x for x in row_names)
            or safe["status"] != 0
            or set(safe["tables"]) != {"1"}
        ):
            raise ValueError("Unresolved spacing columns or layers")
        table = safe["tables"]["1"]
        if table["status"] != 1:
            raise ValueError("Disabled spacing table")
        distances = {name: {} for name in row_names}
        for i, (label, values) in enumerate(
            zip(row_names, table["content"], strict=True)
        ):
            if len(values) != min(i + (label != "Board Outline"), len(cols)) or any(
                type(x) not in (int, float) or not math.isfinite(x) or x < 0
                for x in values
            ):
                raise ValueError("Invalid triangular spacing table")
            for other, gap in zip(cols, values, strict=False):
                distances[label][other] = gap
                distances[other][label] = gap
    except (KeyError, TypeError, IndexError, AttributeError) as e:
        raise ValueError("Incomplete native spacing data") from e
    return {"mm": distances, "rule": spacing["rule"]}


def pour_rules(rule_set, net: str) -> dict:
    """Read net-wide 4.1 copper spacing and pad defaults, not individual pad overrides.

    Input is report["ruleSet"] from a native check. Only unambiguous, all-layer
    millimetre rules are supported. A zone border is not a clearance setting.
    """
    try:
        spacing = spacing_table(rule_set, net)
        distances = spacing["mm"]["Copper/Plane Zone"]
        if distances.keys() != spacing["mm"].keys():
            raise ValueError("Incomplete zone clearances")
        copper = resolve_rule(rule_set, "Plane", "Copper Zone", net)
        if copper["unit"] != "mm":
            raise ValueError("Expected mm rule output")
        pads = {}
        for kind in ("single", "multi"):
            plan = copper["definition"]["form"][kind + "LayerPadModel"]
            if plan["status"] != 1 or set(plan["data"]) != {"1"}:
                raise ValueError("Layer-specific pad defaults")
            mode = plan["data"]["1"]["connectMode"]
            if type(mode) is not int or mode not in (0, 1):
                raise ValueError("Unknown pad connection")
            pads[kind] = ("DIVERGENCE", "DIRECT")[mode]
    except (KeyError, TypeError, IndexError, AttributeError) as e:
        raise ValueError("Incomplete native pour rule data") from e
    return {
        "spacing_mm": distances,
        "pad_connection": pads,
        "spacing_rule": spacing["rule"],
        "copper_rule": copper["rule"],
    }


def route_sizes(rule_set, net: str) -> dict:
    """Return net-wide Pro track, via and drill limits in mm from report['ruleSet'].

    Diameters are already expressed in mm in this report. Raw PCB RULE
    records and layer-specific limits are not interchangeable with this input.
    """
    import math

    def bounds(values, keys, rule):
        low, default, high = (values[k] for k in keys)
        if (
            any(
                type(x) not in (float, int) or not math.isfinite(x)
                for x in (low, default, high)
            )
            or not 0 < low <= default <= high
        ):
            raise ValueError(f"Invalid dimensions in {rule}")
        return {"min": low, "default": default, "max": high, "rule": rule}

    try:
        if (
            not isinstance(net, str)
            or not net
            or rule_set["region"]
            or any(row["type"] != "net" for row in rule_set["net"])
            or any(rule_set["net_by_net"].get(k) for k in ("Track", "Via Size"))
        ):
            raise ValueError("Unresolved route size selectors")
        (selected,) = (row for row in rule_set["net"] if row["name"] == net)
        track = resolve_rule(rule_set, "Physics", "Track", selected["name"])
        via = resolve_rule(rule_set, "Physics", "Via Size", net)
        table = track["definition"]["form"]
        if (
            track["unit"] != "mm"
            or via["unit"] != "mm"
            or table["status"] != 1
            or set(table["data"]) != {"1"}
        ):
            raise ValueError("Expected all-layer mm rules")
        result = {
            "width_mm": bounds(
                table["data"]["1"],
                ("minValue", "defaultValue", "maxValue"),
                track["rule"],
            )
        }
        for label, prefix in (
            ("diameter_mm", "viaOuterdiameter"),
            ("drill_mm", "viaInnerdiameter"),
        ):
            result[label] = bounds(
                via["definition"]["form"],
                [prefix + x for x in ("Min", "Default", "Max")],
                via["rule"],
            )
        return result
    except (TypeError, AttributeError, KeyError, IndexError) as exc:
        raise ValueError("Incomplete native route size data") from exc


def thermal_defaults(rule_set, net, *, multi, pad=None, regions=()):
    """Read all-layer Pro copper settings in mm and an optional saved PAD override."""
    from ._assessment import dimension
    from .design import MIL

    try:
        rule = resolve_rule(rule_set, "Plane", "Copper Zone", net, regions=regions)
        key = "multiLayerPadModel" if multi else "singleLayerPadModel"
        plan = rule["definition"]["form"][key]
        if rule["unit"] != "mm" or plan["status"] != 1 or set(plan["data"]) != {"1"}:
            raise ValueError("Unsupported units or layer-specific copper defaults")
        model = plan["data"]["1"]
        mode = model["connectMode"]
        if type(mode) is not int or mode not in (0, 1):
            raise ValueError("Unknown copper connection mode")
        zone = {
            "scope": "zone",
            "rule": rule["rule"],
            "attachment": ("relieved", "solid")[mode],
            "gap": dimension(model["lineClearance"], positive=True),
        }
        if mode == 0:
            zone["width"] = dimension(model["lineWidth"], positive=True)
        override = (pad or {}).get("connectMode")
        if override is None:
            return [zone]
        local = {
            "scope": "pad",
            "attachment": {
                "DIRECT": "solid",
                "DIVERGENCE": "relieved",
                "NON_CONNECT": "isolated",
            }[override],
        }
        if override == "DIVERGENCE":
            local["gap"] = dimension(pad["spokeSpace"], positive=True) * MIL
            local["width"] = dimension(pad["spokeWidth"], positive=True) * MIL
        return [zone, local]
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Incomplete thermal controls") from error
