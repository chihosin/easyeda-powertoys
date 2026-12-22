"""Compare one embedded device without equating Standard and Pro library UUIDs."""

from collections import Counter
from math import isfinite

from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.library import Library
from easyeda_powertoys.schematic import attributes, value


def _number(n):
    if type(n) not in (int, float):
        raise ValueError("Expected a numeric pad measurement")
    # Remove floating point noise from unit conversion, without applying a fab tolerance.
    if not isfinite(n):
        raise ValueError("Non-finite pad measurement")
    return round(n, 6)


def _pad(number, shape, x, y, width, height):
    return {
        "number": number,
        "shape": shape,
        "x": _number(x),
        "y": _number(y),
        "width": _number(width),
        "height": _number(height),
    }


def _provider(raw, part, missing):
    head = raw["packageDetail"]["dataStr"]["head"]
    scale = part["mil_per_unit"]
    if scale != 10 or not isinstance(head, dict):
        raise ValueError(
            "Expected Wavenumber PCB coordinates in 10 mil units with an origin"
        )
    x, y = _number(head["x"]), _number(head["y"])
    pads = []
    for p in part["pads"]:
        if (
            p["layer_id"] != "1"
            or p["rotation"]
            or p["hole_radius"]
            or p["hole_length"]
        ):
            missing.append("provider_pad_geometry")
        pads.append(
            _pad(
                p["number"],
                p["shape"],
                (p["x"] - x) * scale,
                (y - p["y"]) * scale,
                p["width"] * scale,
                p["height"] * scale,
            )
        )
    return {"pins": part["pins"], "pads": pads}


def _embedded(project, device, result):
    library = Library(project)
    health = library.health()
    assets = {item["uuid"]: item for item in health["assets"]}

    def document(uid, kind):
        if uid not in assets or assets[uid]["kind"] != kind:
            raise ValueError(f"Expected an embedded {kind} with UUID {uid}")
        return library.docs[uid]

    doc = document(device, "DEVICE")
    (meta,) = doc.of("META")
    props = meta.body["attributes"]
    symbol = document(props["Symbol"], "SYMBOL")
    footprint = document(props["Footprint"], "FOOTPRINT")
    selected = {"device": device, "symbol": symbol.uuid, "footprint": footprint.uuid}
    result["assets"] = {key: assets[uid] for key, uid in selected.items()}
    for issue in health["issues"]:
        if issue["uuid"] in selected.values():
            target = (
                "conflicts"
                if issue["code"]
                in ("INSTANCE_OVERRIDE", "DUPLICATE_RECORD", "WRONG_BINDING")
                else "incomplete"
            )
            result[target].append(issue["code"])
    fields = attributes(symbol)
    symbol_pins = symbol.of("PIN")
    if len({p.body.get("partId") for p in symbol_pins}) > 1:
        result["incomplete"].append("multi_unit_symbol")
    pins = []
    for pin in symbol_pins:
        attrs = fields.get(pin.key[2], {})
        pins.append(
            {"number": value(attrs, "Pin Number"), "name": value(attrs, "Pin Name")}
        )
    pads = []
    for atom in footprint.of("PAD"):
        p = atom.body
        land = p["defaultPad"]
        if (
            p["layerId"] != 1
            or p.get("padAngle", 0)
            or p.get("specialPad")
            or (p.get("hole") or {}).get("width")
            or land.get("radius")
        ):
            result["incomplete"].append("embedded_pad_geometry")
        pads.append(
            _pad(
                p.get("num"),
                land["padType"],
                p["centerX"],
                p["centerY"],
                land["width"],
                land["height"],
            )
        )
    result["embedded_model"] = next(
        m for m in health["models"] if m["device"] == device
    )
    return {
        "lcsc": props.get("Supplier Part"),
        "variant": props.get("Manufacturer Part"),
        "pins": pins,
        "pads": pads,
    }


def _pro(evidence, identity, result):
    if evidence is None:
        result["incomplete"].append("missing_pro_inspection")
        return None
    if evidence.get("status") != "inspected":
        result["incomplete"].append("failed_pro_inspection")
        return None
    if evidence.get("lcsc") != identity["lcsc"]:
        result["conflicts"].append("pro_inspection")
        return None
    matches = evidence["matches"]
    if not isinstance(matches, list) or len(matches) != 1:
        result["incomplete"].append("ambiguous_pro_device")
        return None
    row = matches[0]
    for kind, asset in result["assets"].items():
        uid, _, library = asset["identity"].partition("|")
        if not library and uid == asset["uuid"] and uid != row[kind]:
            # The SDK falls back to a local document UUID when source is missing.
            result["incomplete"].append("missing_" + kind + "_source")
        elif row[kind] != uid or (library and library != row["library"]):
            result["conflicts"].append("pro_" + kind + "_identity")
    if (
        not row["library"]
        or row["footprintGeometry"]["uuid"] != row["footprint"]
        or row["footprintGeometry"]["pads"] != row["pads"]
    ):
        result["conflicts"].append("pro_footprint_geometry")
    pins = [{"number": p["pinNumber"], "name": p["pinName"]} for p in row["pins"]]
    pads = []
    for p in row["pads"]:
        if p["layerIds"] != [1] or p["rotation"] or p["type"] != "NORMAL":
            result["incomplete"].append("pro_pad_geometry")
        pads.append(
            _pad(p["padNumber"], p["shape"], p["x"], p["y"], p["width"], p["height"])
        )
    return {
        "lcsc": row["lcsc"],
        "variant": row["name"],
        "pins": pins,
        "pads": pads,
        **{key: row[key] for key in ("device", "library", "symbol", "footprint")},
    }


def _mapping(data, source, missing):
    for key in ("pins", "pads"):
        rows = data[key]
        numbers = [p["number"] for p in rows]
        if (
            not rows
            or not all(isinstance(n, str) and n.strip() for n in numbers)
            or len(set(numbers)) != len(rows)
        ):
            missing.append(f"{source}_ambiguous_{key}")
        rows.sort(key=lambda p: str(p["number"]))
    if not all(isinstance(p["name"], str) and p["name"] for p in data["pins"]):
        missing.append(source + "_pin_names")
    if any(
        p["shape"] not in ("RECT", "ELLIPSE", "OVAL")
        or min(p["width"], p["height"]) <= 0
        for p in data["pads"]
    ):
        missing.append(source + "_pad_geometry")
    if Counter(p["number"] for p in data["pins"]) != Counter(
        p["number"] for p in data["pads"]
    ):
        missing.append(source + "_pin_pad_mapping")


def _model(receipt, raw, part, reference, result):
    """Keep both native transforms. Compare only to an independently measured pair."""
    embedded = result["embedded_model"]
    missing = result["incomplete"]
    models = part["models"]
    if len(models) != 1:
        missing.append("missing_or_ambiguous_provider_model")
        return
    model = models[0]
    uid = model["uuid"]
    # This revision's parser defaults a two-coordinate c_origin to zero.
    # Preserve the original transform fields alongside its reported values.
    nodes = [
        decode(row.split("~", 1)[1])["attrs"]
        for row in raw["packageDetail"]["dataStr"]["shape"]
        if row.startswith("SVGNODE~")
    ]
    attrs = [a for a in nodes if a.get("uuid") == uid]
    if len(attrs) != 1:
        missing.append("missing_or_ambiguous_provider_transform")
        return
    pose = {k: attrs[0].get(k) for k in ("c_origin", "c_rotation", "z", "transform")}
    for field, lengths in (("c_origin", (2, 3)), ("c_rotation", (3,))):
        values = (pose[field] or "").split(",")
        if len(values) not in lengths or not all(isfinite(float(v)) for v in values):
            missing.append("incomplete_provider_transform")
    hashes = {
        ext: receipt["files"][f"models/{uid}.{ext}"]
        for ext in ("step", "obj")
        if f"models/{uid}.{ext}" in receipt["files"]
    }
    if not hashes:
        missing.append("missing_model_files")
    if "values" not in embedded or not embedded["model"]:
        missing.append("missing_embedded_transform")
    if embedded.get("sha256") and hashes and embedded["sha256"] not in hashes.values():
        result["conflicts"].append("model_content")
    pair = {
        "lcsc": receipt["identity"]["lcsc"],
        "variant": receipt["identity"]["variant"],
        "footprint": receipt["identity"]["footprint"],
        "provider_uuid": uid,
        "provider_transform": pose,
        "hashes": hashes,
        "embedded_model": embedded["model"],
        "embedded_transform": embedded["transform"],
    }
    result["model_pair"] = pair
    if not reference:
        missing.append("unverified_model_transform")
    elif reference != pair:
        result["conflicts"].append("model_reference")


def compare(project, device, receipt, raw, part, pro, reference):
    result = {"conflicts": [], "incomplete": [], "pad_units": "mil"}
    missing = result["incomplete"]
    identity = receipt["identity"]
    provider = result["supplier"] = {**identity, **_provider(raw, part, missing)}
    embedded = result["embedded"] = _embedded(project, device, result)
    inspected = result["pro"] = _pro(pro, identity, result)
    _mapping(provider, "supplier", missing)
    for name, source in (("embedded", embedded), ("pro", inspected)):
        if source is None:
            continue
        _mapping(source, name, missing)
        for key in ("lcsc", "variant", "pins", "pads"):
            if not source[key]:
                missing.append(name + "_" + key)
            elif provider[key] != source[key]:
                result["conflicts"].append(name + "_" + key)
    _model(receipt, raw, part, reference, result)
    result["conflicts"] = sorted(set(result["conflicts"]))
    result["incomplete"] = sorted(set(missing))
    return result
