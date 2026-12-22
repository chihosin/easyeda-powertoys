"""IPC-2581 manufacturing data. Never treat Pro Rev C as a Rev B export."""

from datetime import UTC
from xml.etree import ElementTree as ET

NS = "http://webstds.ipc.org/2581"


def read_ipc2581(raw: bytes, *, revision="B"):
    """Check revision, units and layer coverage before returning XML to a caller."""
    if revision not in ("B", "C") or len(raw.strip()) <= 2 or b"<!DOCTYPE" in raw:
        raise ValueError("Invalid or empty IPC-2581")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError("Malformed IPC-2581") from exc
    q = {"": NS}
    if root.tag != "{" + NS + "}IPC-2581" or root.get("revision") != revision:
        raise ValueError(f"Expected IPC-2581{revision}")
    header = root.find("Ecad/CadHeader", q)
    layers = [e.get("name") for e in root.findall("Ecad/CadData/Layer", q)]
    refs = [e.get("name") for e in root.findall("Content/LayerRef", q)]
    features = root.findall("Ecad/CadData/Step/LayerFeature", q)
    if (
        header is None
        or header.get("units") != "MILLIMETER"
        or not features
        or not all(layers)
        or len(set(layers)) != len(layers)
        or sorted(refs) != sorted(layers)
        or any(e.get("layerRef") not in layers or not len(e) for e in features)
    ):
        raise ValueError("Invalid IPC-2581 units or layers")
    return root


def _id(value):
    # Reserve Z_ for UTF-8 hex identifiers to keep this mapping injective.
    return (
        "Z_" + value.encode().hex()
        if value.startswith("Z_")
        or any(not (c.isascii() and (c.isalnum() or c in "._+-")) for c in value)
        else value
    )


def _n(value):
    import math

    if not math.isfinite(value):
        raise ValueError("Non-finite IPC-2581 dimension")
    return f"{value:.9f}".rstrip("0").rstrip(".") if abs(value) >= 5e-10 else "0"


def _segments(element, path, origin):
    from itertools import pairwise

    def xy(v):
        return {"x": _n(v.x - origin[0]), "y": _n(origin[1] - v.y)}

    ET.SubElement(element, "PolyBegin", **xy(path[0]))
    for a, b in pairwise(path):
        if b.angle:
            x, y, _ = b.arc(a)
            ET.SubElement(
                element,
                "PolyStepCurve",
                **xy(b),
                centerX=_n(x - origin[0]),
                centerY=_n(origin[1] - y),
                clockwise=str(b.angle < 0).lower(),
            )
        else:
            ET.SubElement(element, "PolyStepSegment", **xy(b))


def _contour(parent, paths, origin):
    for j, path in enumerate(paths):
        _segments(ET.SubElement(parent, "Cutout" if j else "Polygon"), path, origin)


def _stroke(parent, path, width, origin):
    if len(path) > 2:
        shape = ET.SubElement(parent, "Polyline")
        _segments(shape, path, origin)
    else:
        a, b = path
        values = {
            "startX": _n(a.x - origin[0]),
            "startY": _n(origin[1] - a.y),
            "endX": _n(b.x - origin[0]),
            "endY": _n(origin[1] - b.y),
        }
        if b.angle:
            x, y, _ = b.arc(a)
            values.update(
                centerX=_n(x - origin[0]),
                centerY=_n(origin[1] - y),
                clockwise=str(b.angle < 0).lower(),
            )
        shape = ET.SubElement(parent, "Arc" if b.angle else "Line", **values)
    ET.SubElement(shape, "LineDesc", lineEnd="ROUND", lineWidth=_n(width))


def _components(step, view, parts, origin):
    import math
    from collections import defaultdict

    from .paths import Vertex, aperture, bounds

    sub = ET.SubElement
    pads = defaultdict(dict)
    nets = defaultdict(set)
    holes = {i.source for k in ("DRILLS", "SLOTS") for i in view.layers[k]}
    for layer in ("TOP", "BOTTOM"):
        for i in view.layers[layer]:
            if i.kind == "pad_land" and "/" in i.source:
                ref = i.source.split("/", 1)[0]
                pads[ref].setdefault(i.source, i)
                if i.net and i.pin:
                    nets[i.net].add((ref, i.pin))
    for p in parts:
        pose = p.placement
        sign = -1 if pose.side == "bottom" else 1
        c, s = math.cos(math.radians(pose.angle)), math.sin(math.radians(pose.angle))

        def local(v, pose=pose, c=c, s=s, sign=sign):
            x, y = (
                v.x - view.origin[0] - pose.ref_x_mm,
                view.origin[1] - v.y - pose.ref_y_mm,
            )
            return Vertex(x * c + y * s, (x * s - y * c) * sign, v.angle * sign)

        lands = [(i, tuple(map(local, i.paths[0]))) for i in pads[p.ref].values()]
        x, y, u, v = bounds([path for _, path in lands])
        pack = sub(
            step,
            "Package",
            name="PKG_" + _id(p.ref),
            type="OTHER",
            pinOneOrientation="OTHER",
            comment="Pad envelope of " + p.fields["Footprint"],
        )
        outline = sub(pack, "Outline")
        _contour(
            outline,
            [aperture((x + u) / 2, (y + v) / 2, u - x, v - y, 0, "RECT")],
            (0, 0),
        )
        sub(outline, "LineDesc", lineEnd="ROUND", lineWidth="0")
        for item, path in lands:
            if item.pin:
                pin = sub(
                    pack,
                    "Pin",
                    number=_id(item.pin),
                    type="THRU" if item.source in holes else "SURFACE",
                )
                _contour(sub(pin, "Contour"), [path], (0, 0))
    for p in parts:
        pose = p.placement
        comp = sub(
            step,
            "Component",
            refDes=_id(p.ref),
            packageRef="PKG_" + _id(p.ref),
            part=p.fields["Comment"],
            layerRef=pose.side.upper(),
            mountType="SMT" if pose.smd else "THMT",
        )
        sub(
            comp,
            "Xform",
            rotation=_n(pose.angle),
            mirror=str(pose.side == "bottom").lower(),
        )
        sub(
            comp,
            "Location",
            x=_n(pose.ref_x_mm + view.origin[0] - origin[0]),
            y=_n(pose.ref_y_mm - view.origin[1] + origin[1]),
        )
    for net, pins in sorted(nets.items()):
        logical = sub(step, "LogicalNet", name=_id(net))
        for ref, pin in sorted(pins):
            sub(logical, "PinRef", componentRef=_id(ref), pin=_id(pin))


def write_ipc2581(view, stack, parts, updated_ms, *, origin=(0, 0)):
    """Produce a Rev B fabrication XML archive from the saved PCB revision."""
    from datetime import datetime

    from .films import artwork_layers, drill
    from .virtual import KEYS

    sub = ET.SubElement
    layers = artwork_layers(view, stack.layers)
    names = [(l.key, l.role, l.side) for l in layers]
    for name, role in [("DRILLS", "DRILL"), ("SLOTS", "ROUT")]:
        if view.layers[name]:
            names.append((name, role, "ALL"))
    for key in KEYS:
        if view.layers.get(key):
            side = "ALL" if key == "CUTOUTS" else key.rsplit("_", 1)[1]
            names.append((key, "DOCUMENT", side))
    physical = []
    for i, t in enumerate(stack.copper_mm):
        physical.append((layers[i].key, t))
        if i < len(stack.dielectric_mm):
            name = f"DIEL_{i + 1}"
            names.append((name, "DIELBASE", "INTERNAL"))
            physical.append((name, stack.dielectric_mm[i]))
    root = ET.Element("IPC-2581", revision="B", xmlns=NS)
    content = sub(root, "Content", roleRef="Owner")
    sub(content, "FunctionMode", mode="FABRICATION", level="1")
    sub(content, "StepRef", name="Board")
    for key, _, _ in names:
        sub(content, "LayerRef", name=key)
    bom_parts = [p for p in parts if p.in_bom]
    if bom_parts:
        sub(content, "BomRef", name="BOM")
    header = sub(root, "LogisticHeader")
    sub(header, "Role", id="Owner", roleFunction="DESIGNER")
    sub(header, "Enterprise", id="SDK", code="EDA")
    sub(header, "Person", name="easyeda-powertoys", enterpriseRef="SDK", roleRef="Owner")
    when = datetime.fromtimestamp(updated_ms // 1000, UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    history = sub(
        root,
        "HistoryRecord",
        number="1",
        origination=when,
        lastChange=when,
        software="easyeda-powertoys",
    )
    rev = sub(
        history, "FileRevision", fileRevisionId="1", comment="Saved board revision"
    )
    sw = sub(rev, "SoftwarePackage", name="easyeda-powertoys", vendor="SDK", revision="1")
    sub(sw, "Certification", certificationStatus="BETA")
    if bom_parts:
        bom = sub(root, "Bom", name="BOM")
        sub(bom, "BomHeader", assembly="Board", revision="1")
        for p in bom_parts:
            fitted = p.fit != "dnp"
            item = sub(
                bom,
                "BomItem",
                OEMDesignNumberRef=_id(p.ref),
                quantity="1" if fitted else "0",
                category="ELECTRICAL",
                description=p.fields["Comment"],
                internalPartNumber=p.lcsc,
            )
            sub(item, "RefDes", name=_id(p.ref), populate=str(fitted).lower())
            sub(item, "Characteristics", category="ELECTRICAL")
    ecad = sub(root, "Ecad", name="ECAD")
    sub(ecad, "CadHeader", units="MILLIMETER")
    data = sub(ecad, "CadData")
    for key, role, side in names:
        l = sub(
            data, "Layer", name=key, layerFunction=role, side=side, polarity="POSITIVE"
        )
        if role in ("DRILL", "ROUT"):
            sub(l, "Span", fromLayer="TOP", toLayer="BOTTOM")
    total = _n(sum(t for _, t in physical))
    stackup = sub(
        data,
        "Stackup",
        name="PCB",
        overallThickness=total,
        tolPlus="0",
        tolMinus="0",
        whereMeasured="METAL",
    )
    group = sub(
        stackup,
        "StackupGroup",
        name="Board",
        thickness=total,
        tolPlus="0",
        tolMinus="0",
    )
    for j, (key, t) in enumerate(physical, 1):
        sub(
            group,
            "StackupLayer",
            layerOrGroupRef=key,
            thickness=_n(t),
            tolPlus="0",
            tolMinus="0",
            sequence=str(j),
        )
    step = sub(data, "Step", name="Board")
    sub(step, "Datum", x="0", y="0")
    _contour(
        sub(step, "Profile"), [i.paths[0] for i in view.layers["BOARD_OUTLINE"]], origin
    )
    _components(step, view, parts, origin)
    for key, role, _ in names:
        if role == "DIELBASE":
            continue
        layer = sub(step, "LayerFeature", layerRef=key)
        for i, item in enumerate(view.layers[key], 1):
            group = sub(layer, "Set", **({"net": _id(item.net)} if item.net else {}))
            if role in ("DRILL", "ROUT"):
                diameter, ends = drill(item)
                values = {
                    "name": f"{key}_{i}",
                    "platingStatus": "VIA"
                    if item.kind == "via"
                    else "PLATED"
                    if item.plated
                    else "NONPLATED",
                    "plusTol": "0",
                    "minusTol": "0",
                }
                if len(ends) == 1:
                    x, y = ends[0]
                    sub(
                        group,
                        "Hole",
                        **values,
                        x=_n(x - origin[0]),
                        y=_n(origin[1] - y),
                        diameter=_n(diameter),
                    )
                else:
                    _stroke(
                        sub(group, "SlotCavity", **values), item.paths[0], 0, origin
                    )
            else:
                if item.fill:
                    _contour(sub(sub(group, "Features"), "Contour"), item.paths, origin)
                if item.width:
                    for path in item.paths:
                        _stroke(sub(group, "Features"), path, item.width, origin)
    if bom_parts:
        sub(content, "AvlRef", name="Parts")
        avl = sub(root, "Avl", name="Parts")
        sub(
            avl,
            "AvlHeader",
            title="Part identities",
            source="PCB",
            author="easyeda-powertoys",
            datetime=when,
            version="1",
        )
        for p in bom_parts:
            sub(avl, "AvlItem", OEMDesignNumber=_id(p.ref))
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    read_ipc2581(xml)
    return xml
