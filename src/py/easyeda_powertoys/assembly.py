"""Saved EasyEDA assembly rows. Coordinates are canvas-relative mm, Y up."""

import math
import re
from dataclasses import dataclass, replace

from .eprj3 import Project
from .pcb import MIL, PCB


def reference_key(ref):
    return tuple(
        int(s) if i % 2 else s.casefold()
        for i, s in enumerate(re.split(r"([0-9]+)", ref))
    )


def cpl_row(ref, side, x_mm, y_mm, angle):
    def number(value, precision):
        text = f"{value:.{precision}f}".rstrip("0").rstrip(".")
        return "0" if text == "-0" else text

    return {
        "Designator": ref,
        "Layer": side.title(),
        "Mid X": number(x_mm, 4),
        "Mid Y": number(y_mm, 4),
        "Rotation": number(angle, 2),
    }


@dataclass(frozen=True)
class Placement:
    x_mm: float
    y_mm: float
    ref_x_mm: float
    ref_y_mm: float
    side: str
    angle: float
    smd: bool


@dataclass(frozen=True)
class Part:
    ref: str
    fields: dict[str, str]
    lcsc: str
    fit: str
    smd: bool
    in_bom: bool
    placement: Placement | None
    source: dict


def _number(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError(f"Invalid component coordinate {value!r}")
    return value


def _is_smd(pads):
    for pad in pads:
        p = pad.body
        if p["layerId"] not in (1, 2, 12):
            raise ValueError(f"Unsupported pad layer at {pad.location()}")
        hole = p.get("hole") or {}
        if p["layerId"] == 12 or hole.get("width") or hole.get("height"):
            return False
    return bool(pads)


def _placement(body, pads, origin, smd):
    if not pads or body["layerId"] not in (1, 2):
        raise ValueError("Expected a physical footprint on an outer layer")
    bottom = body["layerId"] == 2
    angle = _number(body["angle"]) % 360
    rad = math.radians(angle)
    cos, sin = math.cos(rad), math.sin(rad)
    x = _number(body["x"]) - origin[0]
    y = _number(body["y"]) - origin[1]
    # Pro's Mid point is the center of the envelope of pad centers, not copper.
    centers = []
    for pad in pads:
        p = pad.body
        u, v = _number(p["centerX"]), _number(p["centerY"])
        if bottom:
            v = -v
        centers.append((u * cos - v * sin, u * sin + v * cos))
    dx, dy = ((min(values) + max(values)) / 2 for values in zip(*centers))
    points = tuple(_number(v * MIL) for v in (x + dx, y + dy, x, y))
    return Placement(*points, "bottom" if bottom else "top", angle, smd)


def _part(project, atom, attrs, origin=None, ref=None, instance=None):
    values = {
        k: v.body.get("value")
        for k, v in attrs.items()
        if v.body.get("value") is not None
    }
    fields = {}
    if device := values.get("Device"):
        (meta,) = project.documents[device][0].of("META")
        fields.update(meta.body.get("attributes", {}))
    fields.update(atom.body.get("attrs", {}))
    fields.update(values)
    fields = {k: v for k, v in fields.items() if isinstance(v, str)}
    ref = ref or values["Designator"]
    if not ref.strip() or any(c in ref for c in ",\r\n"):
        raise ValueError(f"Invalid designator at {atom.location()}")
    fp = fields.get("Footprint")
    placement = None
    pads = []
    if fp:
        doc = project.documents[fp][0]
        (meta,) = doc.of("META")
        fields["Footprint"] = meta.body["title"]
        pads = doc.of("PAD")
    smd = _is_smd(pads)
    if origin is not None:
        if not fp:
            raise ValueError(f"Missing footprint for {ref}")
        placement = _placement(atom.body, pads, origin, smd)
    name = fields.get("Name") or fields.get("Value", "")
    fields["Comment"] = (
        re.sub(r"\{([^{}]+)\}", lambda m: fields[m[1]], name[1:])
        if name.startswith("={")
        else name
    )
    lcsc = {
        fields[k]
        for k in ("LCSC", "LCSC Part #", "JLCPCB Part #", "Supplier Part")
        if re.fullmatch(r"C[0-9]+", fields.get(k, ""))
    }
    if len(lcsc) > 1:
        raise ValueError(f"Conflicting LCSC fields for {ref}")
    flag = fields.get("Add into BOM", "yes").lower()
    if flag not in {"yes", "no"}:
        raise ValueError(f"Invalid BOM flag for {ref}")
    fit = "smt" if smd else "manual"
    if fields.get("DNP", "").lower() in {"true", "yes", "1"}:
        fit = "dnp"
    source = atom.location()
    if instance:
        source["instance"] = instance
    return Part(
        ref, fields, next(iter(lcsc), ""), fit, smd, flag == "yes", placement, source
    )


def _schematic(project, board):
    from .schematic import Schematic, SymbolKind

    sch = Schematic(project, board)
    seen = {}
    for page in sch.pages.values():
        for component in page.components.values():
            if component.kind != SymbolKind.PART:
                continue
            uid, ref = component.uid, component.ref
            if not uid or not ref:
                raise ValueError(f"Missing identity at {component.record.location()}")
            if page.parent and not page.overlay:
                uid = f"{page.path}/{uid}"
                ancestor = page
                while ancestor.parent:
                    parent, block = ancestor.parent
                    ancestor = sch.pages[parent]
                    suffix = ancestor.components[block].ref
                    if not suffix:
                        raise ValueError(
                            f"Missing block designator at {parent}/{block}"
                        )
                    ref += f"${suffix}"
            part = _part(
                project, component.record, component.attrs, ref=ref, instance=page.path
            )
            prior, units = seen.setdefault(uid, (part, set()))
            if (part.ref, part.fields) != (
                prior.ref,
                prior.fields,
            ) or component.part in units:
                raise ValueError(f"Ambiguous symbol {uid}")
            units.add(component.part)
    return [part for part, _ in seen.values()]


def read_assembly(project: Project, board=None, source="pcb") -> tuple[Part, ...]:
    """Read saved BOM attributes or PCB poses without applying any external plan."""
    if source == "schematic":
        parts = _schematic(project, board)
    elif source == "pcb":
        pcb = PCB(project, board)
        (canvas,) = pcb.doc.of("CANVAS")
        origin = tuple(_number(canvas.body["origin" + k]) for k in "XY")
        parts = [
            _part(project, a, pcb.attrs[a.key[2]], origin) for a in pcb.parts.values()
        ]
    else:
        raise ValueError(f"Unknown assembly source {source}")
    if not parts or len({p.ref.upper() for p in parts}) != len(parts):
        raise ValueError("Empty assembly or duplicate designators")
    return tuple(sorted(parts, key=lambda p: reference_key(p.ref)))


def apply_variant(parts, variant) -> tuple[Part, ...]:
    """Require an explicit decision for each reference. Never mutate saved parts."""
    if (
        not isinstance(variant, dict)
        or set(variant) != {"name", "parts"}
        or not isinstance(variant["name"], str)
        or not variant["name"].strip()
    ):
        raise ValueError("Expected an external assembly plan with name and parts")
    decisions = variant["parts"]
    if not isinstance(decisions, dict) or decisions.keys() != {p.ref for p in parts}:
        raise ValueError("Plan must cover every designator exactly once")
    result = []
    for p in parts:
        choice = decisions[p.ref]
        if (
            not isinstance(choice, dict)
            or choice.keys() not in ({"fit"}, {"fit", "lcsc"})
            or choice.get("fit") not in ("smt", "manual", "dnp")
        ):
            raise ValueError(f"{p.ref}: invalid fit decision")
        if choice.get("lcsc", p.lcsc) != p.lcsc:
            raise ValueError(f"{p.ref}: stale LCSC decision")
        if choice["fit"] == "smt" and not p.smd:
            raise ValueError(f"{p.ref}: non-SMD footprint")
        result.append(replace(p, fit=choice["fit"]))
    return tuple(result)


BOM_FIELDS = (
    "Designator",
    "Quantity",
    "Comment",
    "Footprint",
    "Value",
    "Manufacturer Part",
    "Manufacturer",
    "Supplier Part",
    "Supplier",
    "LCSC Part #",
    "Fit",
)
JLC_FIELDS = ("Comment", "Designator", "Footprint", "JLCPCB Part #")
PNP_FIELDS = (
    "Designator",
    "Comment",
    "Footprint",
    "Layer",
    "Mid X",
    "Mid Y",
    "Ref X",
    "Ref Y",
    "Rotation",
    "Units",
    "Fit",
    "SMD",
)
CPL_FIELDS = ("Designator", "Layer", "Mid X", "Mid Y", "Rotation")


def bom_rows(
    parts, *, grouped=False, group_by=None, fields=None, include_dnp=False, jlc=False
):
    """Group fitted quantities after applying the plan. Never merge different fit states."""
    fields = JLC_FIELDS if jlc else fields or BOM_FIELDS
    keys = JLC_FIELDS if jlc else group_by or fields
    buckets = {}
    for part in parts:
        if not part.in_bom or (part.fit == "dnp" and (not include_dnp or jlc)):
            continue
        data = part.fields | {
            "Fit": part.fit,
            "LCSC Part #": part.lcsc,
            "JLCPCB Part #": part.lcsc,
        }
        key = tuple(
            data.get(k, "") for k in keys if k not in ("Designator", "Quantity")
        )
        if not any(key):
            key = tuple(
                data.get(k, "")
                for k in ("Value", "Footprint", "Description", "Comment")
            )
        group = (part.fit, key) if grouped or group_by or jlc else part.ref
        buckets.setdefault(group, []).append((part.ref, data))
    rows = []
    for values in buckets.values():
        data = {
            k: ", ".join(dict.fromkeys(v.get(k, "") for _, v in values)) for k in fields
        }
        data.update(Designator=",".join(ref for ref, _ in values), Quantity=len(values))
        rows.append({k: data[k] for k in fields})
    return rows


def placement_rows(parts, *, units="mm", exclude_no_bom=False, jlc=False):
    """Include manual placements for review, SMT only for machine placement."""
    if units not in ("mm", "mils") or (jlc and units != "mm"):
        raise ValueError("Use mm for JLC or mm/mils for review")
    scale = MIL if units == "mils" else 1.0
    rows = []
    for part in parts:
        if part.fit == "dnp" or (exclude_no_bom and not part.in_bom):
            continue
        p = part.placement
        if not p:
            raise ValueError(f"{part.ref}: PCB required for placement")
        if jlc:
            if part.fit == "smt":
                rows.append(cpl_row(part.ref, p.side, p.x_mm, p.y_mm, p.angle))
            continue
        x, y, rx, ry = (
            round(v / scale, 6) for v in (p.x_mm, p.y_mm, p.ref_x_mm, p.ref_y_mm)
        )
        rows.append(
            {
                "Designator": part.ref,
                "Comment": part.fields["Comment"],
                "Footprint": part.fields["Footprint"],
                "Layer": p.side.title(),
                "Mid X": x,
                "Mid Y": y,
                "Ref X": rx,
                "Ref Y": ry,
                "Rotation": p.angle,
                "Units": units,
                "Fit": part.fit,
                "SMD": "Yes" if p.smd else "No",
            }
        )
    return sorted(
        rows, key=lambda row: (row["Layer"] != "Top", reference_key(row["Designator"]))
    )
