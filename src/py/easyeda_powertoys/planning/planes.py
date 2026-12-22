"""Prospective return reservations, supply zones and local return stitching."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import sqrt

from shapely import LineString, union_all

from ..copper import CopperBoard
from ..design import Design, records
from ..geometry import _primitives, envelope
from ._space import (
    XY,
    Space,
    ViaSpec,
    check_layer,
    check_net,
    count,
    keepouts,
    length,
    pad,
    region,
    reservations,
)


def return_corridors(design: Design, signals, *, reference_layers, margin: float):
    """Snapshot full-width tracks, including branches, on their reference layers.

    Recompute after edits. Map every occupied layer explicitly. The result does
    not assert actual return coverage, plane connectivity or via transitions.
    """
    if isinstance(signals, str) or not (names := set(signals)):
        raise ValueError("Supply signal names")
    for layer, target in reference_layers.items():
        if check_layer(design, layer) == check_layer(design, target):
            raise ValueError("Reference must be on a different layer")
    traces = [t for t in CopperBoard.plan_geometry(design).traces if t.net in names]
    if names != {t.net for t in traces} or not all(
        isinstance(n, str) and n.strip() for n in names
    ):
        raise ValueError("Every signal must have named tracks")
    result = defaultdict(list)
    for layer, area in envelope(traces, margin=length(margin)).items():
        if layer not in reference_layers:
            raise ValueError(f"Missing reference for layer {layer}")
        result[reference_layers[layer]].append(area)
    return {layer: union_all(areas) for layer, areas in result.items()}


@dataclass(frozen=True)
class PowerZone:
    design: Design
    primitive_id: str
    boundary_mm2: float
    clipped_mm2: float


def power_pour(
    design: Design,
    net: str,
    layer: int,
    trunks,
    *,
    name: str,
    order: int,
    fineness: float,
    edge: float,
    reserved=None,
) -> PowerZone:
    """Union (width, waypoints) trunks and clip to outline, prohibitions and reservations.

    Require one simple boundary with a positive-area same-net anchor. Other nets
    are cleared by native refill. The boundary area is not the resulting copper.
    """
    check_net(design, net)
    check_layer(design, layer)
    count(order)
    length(fineness, positive=True)
    if (
        not isinstance(name, str)
        or not name.strip()
        or any(r.get("name") == name for _, r in records(design.doc, "POUR"))
    ):
        raise ValueError("Expected a unique pour name")
    strips = []
    for width, points in trunks:
        path = design.resolve_trace(net, layer, length(width, positive=True), points)
        strips.append(
            LineString(path).buffer(width / 2, cap_style="square", join_style="mitre")
        )
    if not strips:
        raise ValueError("Supply at least one trunk")
    raw = union_all(strips)
    blockers = [
        g
        for _, side, kinds, g in keepouts(design)
        if side == layer and kinds & {"COPPER", "FILL", "PLANE"}
    ]
    blockers.extend(g for side, g in reservations(design, reserved) if side == layer)
    plan = CopperBoard.plan_geometry(design)
    allowed = region(plan.edge).buffer(-length(edge))
    zone = raw.intersection(allowed).difference(union_all(blockers))
    if (
        zone.geom_type != "Polygon"
        or zone.is_empty
        or zone.interiors
        or not zone.is_valid
    ):
        raise ValueError("Power boundary split, empty or contains holes")
    if not all(strip.intersection(zone).area > 0 for strip in strips):
        raise ValueError("Entire trunk removed by clipping")
    if not any(
        f.kind in ("track", "pad", "via")
        and f.net == net
        and layer in f.layers
        and zone.intersection(f.geometry).area > 0
        for f in _primitives(plan, design.layers)
    ):
        raise ValueError("No same-net anchor in power boundary")
    result = design.fork()
    rid = result.pour(
        net, layer, list(zone.exterior.coords)[:-1], name, order, fineness
    )
    return PowerZone(result, rid, zone.area, max(0.0, raw.area - zone.area))


@dataclass(frozen=True)
class Stitch:
    design: Design
    at: XY
    via_id: str
    track_ids: tuple[str, ...]


def stitch_return(
    design: Design,
    source: str,
    *,
    reference: str,
    layer: int,
    via: ViaSpec,
    width: float,
    clearance: float,
    edge: float,
    step: float,
    steps: int,
    reserved=None,
) -> Stitch:
    """Find the nearest available site on eight rays and add a pad stub plus via."""
    contact = pad(design, source)
    if contact.net != reference or check_layer(design, layer) not in contact.layers:
        raise ValueError("Expected a reference pad on the requested layer")
    length(step, positive=True)
    length(width, positive=True)
    space = Space(design, reference, clearance, edge, reserved)
    x, y = contact.center
    for i in range(1, count(steps) + 1):
        for dx, dy in (
            (0, -1),
            (1, 0),
            (0, 1),
            (-1, 0),
            (1, 1),
            (-1, 1),
            (1, -1),
            (-1, -1),
        ):
            scale = i * step / sqrt(dx * dx + dy * dy)
            pt = x + dx * scale, y + dy * scale
            if space.via(pt, via) and space.track(layer, [contact.center, pt], width):
                result = design.fork()
                ids = result.trace(reference, layer, width, [source, pt])
                rid = result.via(reference, *pt, via.diameter, via.drill)
                return Stitch(result, pt, rid, tuple(ids))
    raise ValueError(f"No legal return via within {steps * step:g} mm")
