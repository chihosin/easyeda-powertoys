"""Map the SDK's physical copper model into KiTherm board millimeters."""

from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from easyeda_powertoys import Project
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.design import MIL, Design, records
from easyeda_powertoys.eprj3 import inventory
from easyeda_powertoys.native import read_check
from shapely import Polygon, get_parts, hausdorff_distance, remove_repeated_points
from shapely.affinity import rotate, translate
from shapely.geometry.polygon import orient

from ._vendor.kitherm import kicad as K


@dataclass
class _Input:
    project: Project
    uuid: str
    pcb_uuid: str
    check_sha256: str | None
    copper: str
    board: K.Board
    masks: list[K.Poly]
    dnp: set[str]

    def check_source(self):
        if inventory(self.project.manifest.parent) != self.project.files:
            raise ValueError("Source project changed during thermal conversion")


def _stack(stack):
    if stack is None:
        raise ValueError("Thermal analysis requires a dimensioned layer stack")
    mapping = {1: "F.Cu", 2: "B.Cu"}
    mapping.update({n: f"In{i}.Cu" for i, n in enumerate(stack.layers[1:-1], 1)})
    layers = []
    for i, n in enumerate(stack.layers):
        if i:
            layers.append(
                K.Layer(f"dielectric {i}", "dielectric", stack.dielectric_mm[i - 1])
            )
        layers.append(K.Layer(mapping[n], "copper", stack.copper_mm[i]))
    return mapping, layers


def _loop(ring):
    return list(ring.coords)[:-1]


def _fracture(poly):
    # KiTherm stores a pour as one walk. Each bridge is traversed twice.
    poly = orient(poly)
    outer = _loop(poly.exterior)
    points = [outer[0]]
    for hole in poly.interiors:
        points.extend(hole.coords)
        points.append(outer[0])
    points.extend(outer[1:])
    return points


def _zone_points(poly):
    points = _fracture(poly)
    if Polygon(*K.unfracture(points)).equals(poly):
        return points
    # Adjacent vertices can differ by a few ulps after unit conversion.
    # KiTherm collapses them. Never accept a missing hole or a changed contour.
    clean = remove_repeated_points(poly, 1e-12)
    if (
        clean.is_empty
        or not clean.is_valid
        or len(clean.interiors) != len(poly.interiors)
        or not poly.symmetric_difference(clean).area < 1e-10
        or not hausdorff_distance(poly.boundary, clean.boundary) < 1e-11
    ):
        raise ValueError("Thermal contour cleanup would change copper geometry")
    points = _fracture(clean)
    if not Polygon(*K.unfracture(points)).equals(clean):
        raise ValueError("KiTherm could not recover a copper island or opening")
    return points


def _pad(p, fp, row, names, approximate_slots, warnings):
    ref = f"{p.ref}.{p.pin}"
    if not p.layers or any(not p.land(n).equals(p.copper) for n in p.layers):
        raise ValueError(f"Unsupported layer-specific pad geometry at {ref}")
    drill = 0.0
    if not p.hole.is_empty:
        hole = row["hole"]
        if row["padOffsetX"] or row["padOffsetY"]:
            raise ValueError(f"Unsupported offset drill at {ref}")
        drill = hole["width"] * MIL
        if hole["holeType"] == "SLOT":
            if not approximate_slots or not p.plated:
                raise ValueError(
                    f"Unsupported slot at {ref}. Use approximate_slots only for plated slots."
                )
            major, drill = sorted((drill, hole["height"] * MIL), reverse=True)
            warnings.append(
                f"{ref}: approximated {major:g} x {drill:g} mm plated slot as a {drill:g} mm round drill."
            )
        if drill <= 0 or not isfinite(drill):
            raise ValueError(f"Invalid drill at {ref}")
    kind = ("thru_hole" if p.plated else "np_thru_hole") if drill else "smd"
    x, y = p.center
    lx, ly = K.rot(x - fp.x, y - fp.y, -fp.angle)
    angle = fp.angle + row["padAngle"] * (-1 if fp.side == "bottom" else 1)
    spec = row["defaultPad"]
    shape = spec["padType"]
    w, h = spec.get("width", 0) * MIL, spec.get("height", 0) * MIL
    primitives = []
    if shape == "RECT" and not spec.get("radius"):
        shape = "rect"
    elif shape in {"ROUND", "ELLIPSE", "OVAL"} and w == h:
        shape = "circle"
    elif shape == "OVAL":
        shape = "oval"
    else:
        # A zero-size anchor lets KiTherm use just the actual land polygon.
        if (
            p.copper.geom_type != "Polygon"
            or p.copper.interiors
            or (not p.plated and drill)
        ):
            raise ValueError(f"Unsupported custom pad at {ref}")
        local = rotate(translate(p.copper, -x, -y), angle, origin=(0, 0))
        primitives = [_loop(local.exterior)]
        shape, w, h = "custom", 0.0, 0.0
    return K.Pad(
        str(p.pin),
        kind,
        shape,
        x,
        y,
        w,
        h,
        angle,
        [names[n] for n in p.layers],
        p.net or "",
        drill,
        lx,
        ly,
        primitives,
    )


def _convert(design, copper, path, approximate_slots):
    names, stack = _stack(copper.stackup)
    edge = copper.edge
    footprints, pads, dnp = {}, {}, set()
    for ref, (owner, placement, lib) in design.parts.items():
        attrs = {k: r["value"] for k, r in design.attrs[owner].items()}
        flag = str(attrs.get("DNP", "no")).strip().lower()
        if flag not in {"true", "yes", "1", "false", "no", "0"}:
            raise ValueError(f"Invalid DNP flag at {ref}")
        if flag in {"true", "yes", "1"}:
            dnp.add(ref)
        footprints[ref] = K.Footprint(
            attrs["Footprint"],
            ref,
            str(attrs.get("Value") or attrs.get("Name") or ""),
            names[placement["layerId"]],
            *design.pose(ref),
        )
        pads[ref] = {head["id"]: row for head, row in records(lib, "PAD")}
    warnings = []
    masks = []
    bounds = {}
    for p in copper.pads:
        if not p.plated and not p.hole.is_empty:
            # KiTherm cuts the dielectric from Edge.Cuts and plated barrels only.
            if not p.copper.is_empty and not p.hole.buffer(1e-8).covers(p.copper):
                raise ValueError(
                    f"Unsupported copper around unplated hole {p.ref}.{p.pin}"
                )
            edge = edge.difference(p.hole)
        if not p.ref:
            if p.plated or p.hole.is_empty:
                raise ValueError("Unsupported standalone copper pad")
            continue
        fp = footprints[p.ref]
        pad = _pad(p, fp, pads[p.ref][p.local_id], names, approximate_slots, warnings)
        fp.pads.append(pad)
        if pad.type != "np_thru_hole" and fp.layer in pad.layers:
            local = rotate(translate(p.copper, -fp.x, -fp.y), fp.angle, origin=(0, 0))
            bounds.setdefault(p.ref, []).append(local.bounds)
        for n in (1, 2):
            if n in p.layers:
                for opening in get_parts(p.opening_on(n)):
                    if opening.is_empty:
                        continue
                    if opening.geom_type != "Polygon" or opening.interiors:
                        raise ValueError(f"Unsupported mask opening at {p.ref}.{p.pin}")
                    masks.append(
                        K.Poly(names[n][0] + ".Mask", "", _loop(opening.exterior))
                    )
    for ref, boxes in bounds.items():
        left, top, right, bottom = zip(*boxes)
        footprints[ref].courtyard = (min(left), min(top), max(right), max(bottom))
    if edge.geom_type != "Polygon" or edge.is_empty or not edge.is_valid:
        raise ValueError("Expected one continuous board outline")
    outline = [
        _loop(edge.exterior),
        *sorted(
            (_loop(r) for r in edge.interiors), key=lambda loop: -abs(K.poly_area(loop))
        ),
    ]
    tracks = [(names[t.layer], t.net or "", *t.a, *t.b, t.width) for t in copper.traces]
    if any(not all(map(isfinite, t[2:])) or t[-1] <= 0 for t in tracks):
        raise ValueError("Invalid trace geometry")
    vias = []
    for v in copper.vias:
        if v.unused or not 0 < v.drill < v.diameter:
            raise ValueError(f"Unsupported via stack or diameter at {v.primitive_id}")
        vias.append(K.Via(*v.at, v.diameter, v.drill, v.net or ""))
    zones = []
    for net, n, geometry in copper.zones:
        if geometry.is_empty or not geometry.is_valid:
            raise ValueError(f"Invalid copper on {names[n]}")
        for poly in get_parts(geometry):
            if poly.geom_type != "Polygon":
                raise ValueError(f"Non-polygon copper on {names[n]}")
            zones.append(K.Poly(names[n], net or "", _zone_points(poly)))
    warnings += [
        "Component bounds use pad envelopes. Review bodies, materials and cooling.",
        "Mask includes pad openings only. Assumes tented vias and no extra windows.",
    ]
    if copper.evidence == "saved":
        warnings.append(
            "Saved fills may be stale. Confirm with an independent native check."
        )
    if not tracks and not zones:
        warnings.append(
            "No traces or poured copper. Review routing before drawing thermal conclusions."
        )
    if dnp:
        warnings.append("DNP copper retained: " + ", ".join(sorted(dnp)))
    board = K.Board(
        path,
        outline,
        stack,
        list(footprints.values()),
        vias,
        zones,
        [],
        tracks,
        warnings,
    )
    return board, masks, dnp


def _read(manifest, board, check, approximate_slots):
    if type(approximate_slots) is not bool:
        raise ValueError("approximate_slots must be a boolean")
    project = Project.read(manifest)
    selected = project.board(board)
    receipt = read_check(Path(check), project) if check is not None else None
    if receipt and receipt["summary"].get("status") not in {"passed", "warnings"}:
        raise ValueError("Native check failed")
    copper = CopperBoard.from_project(project, selected.uuid, evidence=receipt)
    docs = project.streams[selected.pcb.atoms[0].path].documents()
    design = Design(docs, stackup=receipt["report"]["stackup"] if receipt else None)
    model, masks, dnp = _convert(
        design, copper, Path("board.kicad_pcb"), approximate_slots
    )
    if receipt and receipt["summary"]["status"] == "warnings":
        model.warnings.append("Native check has warnings. Review the original receipt.")
    result = _Input(
        project,
        selected.uuid,
        selected.pcb.uuid,
        receipt["sha256"] if receipt else None,
        copper.evidence,
        model,
        masks,
        dnp,
    )
    result.check_source()
    return result


def load_board(manifest, *, board=None, check=None, approximate_slots=False) -> K.Board:
    """Return an in-memory KiTherm Board. No editor or filesystem output is needed."""
    return _read(manifest, board, check, approximate_slots).board
