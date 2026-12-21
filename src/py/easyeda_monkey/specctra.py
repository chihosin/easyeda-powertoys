"""Validate the native DSN and select authorized nets from a Freerouting session."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise

from ._desktop import EasyEDAError
from .layout import _native_path
from .route_checks import _obstacles, _pad_layers

_TOKEN = re.compile(rb'\s+|[()]|"(?:[^"\\]|\\.)*"|[^()\s"]+')
_INT = re.compile(rb"-?[0-9]+\Z")


@dataclass(frozen=True, slots=True)
class _Scope:
    name: bytes
    items: tuple[bytes | _Scope, ...]
    start: int
    end: int

    def children(self, name: bytes) -> list[_Scope]:
        return [
            item
            for item in self.items
            if isinstance(item, _Scope) and item.name == name
        ]

    def child(self, name: bytes) -> _Scope:
        children = self.children(name)
        if len(children) != 1:
            raise ValueError(f"Expected one {name.decode()} scope.")
        return children[0]

    def atom(self, index: int) -> bytes:
        if index >= len(self.items) or not isinstance(item := self.items[index], bytes):
            raise ValueError(f"Missing value in {self.name.decode(errors='replace')}.")
        if item.startswith(b'"'):
            return re.sub(rb'\\(["\\])', rb"\1", item[1:-1])
        return item


def _read(data: bytes, root_name: bytes) -> _Scope:
    # Track byte ranges so filtering never serializes or normalizes the SES.
    root = None
    stack: list[tuple[int, list[bytes | _Scope]]] = []
    offset = 0
    while offset < len(data):
        token = _TOKEN.match(data, offset)
        if token is None:
            raise ValueError(f"Invalid token at byte {offset}.")
        value = token[0]
        if value == b"(":
            if root is not None:
                raise ValueError(f"Unexpected second root at byte {offset}.")
            stack.append((offset, []))
        elif value == b")":
            if not stack:
                raise ValueError(f"Unexpected closing bracket at byte {offset}.")
            start, items = stack.pop()
            if not items or not isinstance(items[0], bytes):
                raise ValueError(f"Missing scope name at byte {start}.")
            scope = _Scope(items[0].lower(), tuple(items[1:]), start, token.end())
            if stack:
                stack[-1][1].append(scope)
            else:
                root = scope
        elif not value.isspace():
            if not stack:
                raise ValueError(f"Unexpected value at byte {offset}.")
            stack[-1][1].append(value)
        offset = token.end()
    if stack or root is None or root.name != root_name:
        raise ValueError(f"Missing complete {root_name.decode()} root.")
    return root


def _names(scopes: list[_Scope]) -> dict[bytes, _Scope]:
    by_name = {}
    for scope in scopes:
        name = scope.atom(0)
        if not name or name in by_name:
            raise ValueError(f"Missing or duplicate {scope.name.decode()} name.")
        by_name[name] = scope
    return by_name


def _resolution(scope: _Scope) -> tuple[bytes, int]:
    resolution = scope.child(b"resolution")
    unit, amount = resolution.atom(0), resolution.atom(1)
    if unit not in (b"mil", b"inch", b"mm", b"um", b"cm") or not _INT.fullmatch(amount):
        raise ValueError("Invalid routing resolution.")
    if len(resolution.items) != 2 or int(amount) < 1:
        raise ValueError("Invalid routing resolution.")
    return unit, int(amount)


@dataclass(frozen=True, slots=True)
class Design:
    layers: frozenset[bytes]
    nets: frozenset[bytes]
    resolution: tuple[bytes, int]
    audit: dict | None = None


def _numbers(scope: _Scope, start: int) -> tuple[float, ...]:
    values = tuple(float(scope.atom(index)) for index in range(start, len(scope.items)))
    if not all(map(math.isfinite, values)):
        raise ValueError(f"Non-finite {scope.name.decode()} coordinates.")
    return values


def _points(scope: _Scope, start: int) -> list[tuple[float, float]]:
    values = _numbers(scope, start)
    return list(zip(values[::2], values[1::2], strict=True))


def _ring_edges(points: list) -> Counter:
    if len(points) < 2:
        raise ValueError("Insufficient polygon points in the native DSN.")
    closed = points if points[0] == points[-1] else [*points, points[0]]
    return Counter(tuple(sorted((a, b))) for a, b in pairwise(closed) if a != b)


_DSN_LAYER = {1: b"TopLayer", 2: b"BottomLayer"}


def _audit_dsn(root: _Scope, observation: dict, names: tuple[str, ...]) -> dict:
    if _resolution(root)[0] != b"mil" or observation["origin"] != {
        "offsetX": 0,
        "offsetY": 0,
    }:
        raise ValueError("Expected native zero-origin mil coordinates in the DSN.")
    structure = root.child(b"structure")
    boundary = structure.child(b"boundary").child(b"path")
    native = observation["outline"]
    if (
        len(native) != 1
        or (outline := _native_path(native[0]["path"])) == []
        or (_ring_edges(_points(boundary, 2)) != _ring_edges(outline))
    ):
        raise ValueError("The DSN outline does not match the native board edge.")

    # This client exports one flattened image at the native origin.
    library = root.child(b"library")
    image = library.child(b"image")
    positioned = root.child(b"placement").child(b"component")
    place = positioned.child(b"place")
    if positioned.atom(0) != image.atom(0) or [place.atom(i) for i in range(1, 5)] != [
        b"0",
        b"0",
        b"front",
        b"0",
    ]:
        raise ValueError(
            "Cannot uniquely map the DSN image to board-space native pins."
        )
    stacks = _names(library.children(b"padstack"))
    pins = {}
    for pin in image.children(b"pin"):
        key = place.atom(0) + b"-" + pin.atom(1)
        if key in pins:
            raise ValueError("Duplicate placed pin in the native DSN.")
        shapes = stacks[pin.atom(0)].children(b"shape")
        shape = [
            item for scope in shapes for item in scope.items if isinstance(item, _Scope)
        ]
        pins[key] = (_numbers(pin, 2), shape)

    def circle(shape: list[_Scope], spans: frozenset[int], diameter: float) -> bool:
        seen = {
            item.atom(0)
            for item in shape
            if item.name == b"circle" and abs(float(item.atom(1)) - diameter) <= 0.011
        }
        return seen == {_DSN_LAYER[layer] for layer in spans}

    network = root.child(b"network")
    dsn_nets = _names(network.children(b"net"))
    native_nets = {row["Net"] for row in observation["pads"] if row["Net"]}
    if set(dsn_nets) != {name.encode() for name in native_nets}:
        raise ValueError("The DSN net names differ from the active PCB.")
    assigned = set()
    for name in sorted(native_nets):
        scope = dsn_nets[name.encode()].child(b"pins")
        keys = [scope.atom(i) for i in range(len(scope.items))]
        assigned.update(keys)
        found = [pins[key] for key in keys]
        expected = [row for row in observation["pads"] if row["Net"] == name]
        for row in expected:
            layers = {_DSN_LAYER[layer] for layer in _pad_layers(row)}
            hits = [
                i
                for i, (xy, shapes) in enumerate(found)
                if math.dist(xy, (row["X"], row["Y"])) <= 0.15
                and {shape.atom(0) for shape in shapes} == layers
            ]
            if len(hits) != 1:
                raise ValueError(
                    f"DSN pin does not match native pad {row['PrimitiveId']} on {name!r}."
                )
            found.pop(hits[0])
        if found:
            raise ValueError(f"Unexpected DSN pins on {name!r}.")

    keepouts = structure.children(b"keepout")
    obstacle_ids = []
    for obstacle in _obstacles(observation):
        if obstacle.shape[0] == "CIRCLE":
            _, x, y, radius = obstacle.shape
            covered = any(
                math.dist(xy, (x, y)) <= 0.011
                and circle(shape, obstacle.layers, 2 * radius)
                for key, (xy, shape) in pins.items()
                if key not in assigned
            )
        else:
            covered = all(
                any(
                    polygon.atom(0) == _DSN_LAYER[layer]
                    and _ring_edges(_points(polygon, 2))
                    == _ring_edges(list(obstacle.shape))
                    for keepout in keepouts
                    for polygon in keepout.children(b"polygon")
                )
                for layer in obstacle.layers
            )
        if not covered:
            raise ValueError(
                f"The native DSN omitted or changed obstacle {obstacle.id}."
            )
        obstacle_ids.append(obstacle.id)

    wiring = root.child(b"wiring")
    wires = wiring.children(b"wire")
    for row in observation["lines"]:
        points = [(row["StartX"], row["StartY"]), (row["EndX"], row["EndY"])]
        verified = False
        for wire in wires:
            if wire.child(b"net").atom(0) != row["Net"].encode():
                continue
            path = wire.child(b"path")
            if (
                path.atom(0) == _DSN_LAYER[row["Layer"]]
                and abs(float(path.atom(1)) - row["LineWidth"]) <= 0.011
                and _ring_edges(_points(path, 2)) == _ring_edges(points)
                and wire.child(b"type").atom(0) == b"protect"
            ):
                verified = True
                break
        if not verified:
            raise ValueError(
                f"The DSN does not protect native trace {row['PrimitiveId']}."
            )
    for row in observation["vias"]:
        covered = False
        for via in wiring.children(b"via"):
            if (
                via.child(b"net").atom(0) != row["Net"].encode()
                or via.child(b"type").atom(0) != b"protect"
            ):
                continue
            stack_shapes = [
                shape
                for scope in stacks[via.atom(0)].children(b"shape")
                for shape in scope.children(b"circle")
            ]
            covered |= (
                row["ViaType"] == 0
                and circle(stack_shapes, frozenset((1, 2)), row["Diameter"])
                and math.dist(
                    (float(via.atom(1)), float(via.atom(2))), (row["X"], row["Y"])
                )
                <= 0.011
            )
        if not covered:
            raise ValueError(
                f"The DSN does not protect native via {row['PrimitiveId']}."
            )

    classes = {}
    for name in names:
        assigned = [
            scope
            for scope in network.children(b"class")
            if any(
                isinstance(item, bytes) and scope.atom(index) == name.encode()
                for index, item in enumerate(scope.items)
                if index > 0
            )
        ]
        if len(assigned) != 1:
            raise ValueError(f"No unique DSN routing class for {name!r}.")
        scope = assigned[0]
        rule = scope.child(b"rule")
        width = float(rule.child(b"width").atom(0))
        clearance = float(rule.child(b"clearance").atom(0))
        via_type = scope.child(b"circuit").child(b"use_via").atom(0)
        if (
            not math.isfinite(width)
            or not math.isfinite(clearance)
            or width <= 0
            or clearance < 0
            or via_type not in stacks
        ):
            raise ValueError(f"Invalid DSN class rule for {name!r}.")
        classes[name] = {
            "name": scope.atom(0).decode(),
            "width_mil": width,
            "clearance_mil": clearance,
            "via_type": via_type.decode(),
        }
    return {
        "units": "mil",
        "obstacle_ids": sorted(set(obstacle_ids)),
        "net_classes": classes,
        "protected_lines": len(observation["lines"]),
        "protected_vias": len(observation["vias"]),
        "mapped_pads": sum(
            len(scope.child(b"pins").items) for scope in dsn_nets.values()
        ),
    }


def inspect_dsn(
    dsn: bytes, net: str | tuple[str, ...], *, observation: dict | None = None
) -> Design:
    if not dsn.strip():
        raise EasyEDAError("EMPTY_DSN", "EasyEDA returned an empty DSN.")
    try:
        root = _read(dsn, b"pcb")
        structure = root.child(b"structure")
        structure.child(b"boundary")
        layers = _names(structure.children(b"layer"))
        nets = _names(root.child(b"network").children(b"net"))
        names = (net,) if isinstance(net, str) else net
        for name in names:
            if name.encode() not in nets:
                raise ValueError(f"The native DSN has no net named {name!r}.")
            pins = nets[name.encode()].child(b"pins")
            unique = {pins.atom(index) for index in range(len(pins.items))}
            if len(unique) < 2 or len(unique) != len(pins.items):
                raise ValueError(
                    f"The native DSN must list distinct pins for {name!r}."
                )
        if set(layers) != {b"TopLayer", b"BottomLayer"}:
            raise ValueError(
                "Routing requires TopLayer and BottomLayer in the native DSN."
            )
        audit = (
            _audit_dsn(root, observation, names) if observation is not None else None
        )
        return Design(frozenset(layers), frozenset(nets), _resolution(root), audit)
    except (ValueError, KeyError, TypeError) as error:
        raise EasyEDAError("INVALID_DSN", str(error)) from error


def _validate_routing(net: _Scope, layers: frozenset[bytes], library: _Scope) -> bool:
    has_wire = False
    for item in net.items[1:]:
        if not isinstance(item, _Scope):
            raise TypeError("Unexpected atom in the selected net.")
        if item.name == b"wire":
            path = item.child(b"path")
            width = path.atom(1)
            points = [path.atom(index) for index in range(2, len(path.items))]
            if (
                path.atom(0) not in layers
                or not _INT.fullmatch(width)
                or int(width) <= 0
                or len(points) < 4
                or len(points) % 2
                or not all(_INT.fullmatch(coordinate) for coordinate in points)
                or len(set(zip(points[::2], points[1::2], strict=True))) < 2
            ):
                raise ValueError("Malformed wire path in the selected net.")
            has_wire = True
        elif item.name == b"via":
            padstacks = _names(library.children(b"padstack"))
            if item.atom(0) not in padstacks or not all(
                _INT.fullmatch(item.atom(index)) for index in (1, 2)
            ):
                raise ValueError("Malformed via in the selected net.")
        else:
            raise ValueError("Unsupported routing object in the selected net.")
    return has_wire


def filter_ses(
    ses: bytes, *, design: Design, stem: str, net: str | tuple[str, ...]
) -> bytes:
    try:
        root = _read(ses, b"session")
        routes = root.child(b"routes")
        network = routes.child(b"network_out")
        library = routes.child(b"library_out")
        ses_nets = _names(network.children(b"net"))
        if len(ses_nets) != len(network.items):
            raise ValueError("Unexpected members in SES network_out.")
        resolution = _resolution(routes)
        base_design = root.child(b"base_design").atom(0)
        session_name = root.atom(0)
        if (
            base_design != stem.encode()
            or session_name != base_design
            or resolution != design.resolution
            or not ses_nets.keys() <= design.nets
        ):
            raise EasyEDAError(
                "STALE_SES",
                "The SES design, units, or net names do not match this DSN.",
            )
        authorized = {
            name.encode() for name in ((net,) if isinstance(net, str) else net)
        }
        for name in sorted(authorized):
            selected = ses_nets.get(name)
            if selected is None or not _validate_routing(
                selected, design.layers, library
            ):
                raise EasyEDAError(
                    "NET_NOT_ROUTED",
                    f"Freerouting produced no wire for {name.decode()!r}.",
                )

        # The native importer also reapplies protected nets supplied by the SES.
        # Keep the full design in the solve and omit other nets only at import.
        result = []
        start = 0
        for name, scope in ses_nets.items():
            if name not in authorized:
                result.append(ses[start : scope.start])
                start = scope.end
        result.append(ses[start:])
        return b"".join(result)
    except (TypeError, ValueError) as error:
        raise EasyEDAError("INVALID_SES", str(error)) from error
