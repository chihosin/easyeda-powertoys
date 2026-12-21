"""Independent native C2 acceptance oracle for the prepared B circuit."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import combinations, pairwise
from pathlib import Path

from verify_native_placement import _outline_segments

_SCRIPT = Path(__file__).with_name("verify_c2_native.js")
_MIL_MM = 0.0254
_PAD_NATIVE_ROUNDING = 0.2
_REQUIRED = {
    ("J1", "1"): "VCC",
    ("J1", "2"): "GND",
    ("J1", "3"): "LED_A",
    ("R1", "1"): "VCC",
    ("R1", "2"): "LED_A",
    ("D1", "1"): "LED_A",
    ("D1", "2"): "GND",
}
_KEEPOUT = (440, 480, 620, 640)
_POSES = {"J1": (260, 300, 90, 1), "R1": (760, 250, 0, 1), "D1": (880, 580, 0, 2)}


def _require(test: bool, message: str) -> None:
    if not test:
        raise ValueError(message)


def _read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def _dump(path: Path, content: dict) -> None:
    with path.open("x", encoding="utf-8") as file:
        json.dump(content, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")


def _native(client: Path, *args: str) -> dict:
    result = subprocess.run(
        [str(client), *args], capture_output=True, check=False, timeout=85
    )
    envelope = json.loads(result.stdout)
    if result.returncode or envelope.get("ok") is not True or "value" not in envelope:
        raise ValueError(f"Native {args[0]} failed. {envelope.get('error')}")
    return envelope["value"]


@contextmanager
def _reopen(client: Path, project: Path, evidence: Path, label: str) -> Iterator[str]:
    sessions = [
        row
        for row in _native(client, "session", "list")
        if row.get("status") != "closed"
    ]
    _require(
        all(
            Path(row.get("path") or ".").resolve() != project.resolve()
            for row in sessions
        ),
        "Close the requested project before the independent reopen.",
    )
    opened = _native(
        client, "open", "--path", str(project.resolve()), "--headless", "true"
    )
    session = opened["sessionId"]
    _require(
        session not in {row["sessionId"] for row in sessions}
        and opened["headless"] is True
        and Path(opened["path"]).resolve() == project.resolve(),
        "The native editor did not create a fresh session on the requested project.",
    )
    _dump(evidence / f"{label}-open.json", opened)
    try:
        yield session
    finally:
        closed = _native(
            client, "session", "close", "--session", session, "--destroy", "true"
        )
        _dump(evidence / f"{label}-close.json", closed)


def _observe(
    args: argparse.Namespace, session: str, project: Path, **parameters
) -> dict:
    native = _native(
        args.client,
        "invoke",
        "--session",
        session,
        "--args",
        json.dumps(
            {"path": str(project), "board": args.board, "pcb": args.pcb, **parameters}
        ),
        "--code-file",
        str(_SCRIPT),
    )
    return json.loads(native["payload"])


def _fingerprint(project: Path) -> dict[str, str]:
    paths = (
        [project]
        if project.suffix == ".eprj2"
        else sorted(path for path in project.parent.rglob("*") if path.is_file())
    )
    return {
        path.relative_to(project.parent).as_posix(): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in paths
    }


def _copy_project(project: Path, root: Path) -> Path:
    project = project.resolve()
    _require(
        project.is_file(), f"Expected a native project manifest or package: {project}."
    )
    if project.suffix == ".eprj3":
        destination = root / project.parent.name
        _require(
            not root.resolve().is_relative_to(project.parent),
            f"Cannot put oracle evidence inside project folder {project.parent}.",
        )
        _require(
            not any(path.is_symlink() for path in project.parent.rglob("*")),
            f"Cannot copy project with symlinks {project.parent}.",
        )
        shutil.copytree(project.parent, destination)
        return destination / project.name
    if project.suffix == ".eprj2":
        return Path(shutil.copy2(project, root / project.name))
    raise ValueError(f"Unsupported project extension: {project.suffix}.")


def capture(args: argparse.Namespace) -> None:
    args.out.mkdir(parents=True)
    original = _fingerprint(args.source.resolve())
    project = (
        args.source.resolve() if args.exact else _copy_project(args.source, args.out)
    )
    with _reopen(args.client, project, args.out, "capture") as session:
        observed = _observe(args, session, project, operation="capture")
    _dump(args.out / "native.json", observed)
    current = _fingerprint(args.source.resolve())
    _dump(
        args.out / "origin.json",
        {
            "source": str(args.source.resolve()),
            "opened": str(project),
            "copy": None if args.exact else str(project),
            "exact": args.exact,
            "files": original,
            "unchanged": current == original,
        },
    )
    _require(
        current == original, "The source project changed during independent capture."
    )


def _point(row: dict) -> tuple[float, float]:
    return row["X"], row["Y"]


def _segment(row: dict) -> tuple[tuple[float, float], tuple[float, float]]:
    return (row["StartX"], row["StartY"]), (row["EndX"], row["EndY"])


def _segment_nearest(point: tuple, start: tuple, end: tuple) -> float:
    x, y = point
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = dx * dx + dy * dy
    if not length:
        return math.dist(point, start)
    t = min(1, max(0, ((x - start[0]) * dx + (y - start[1]) * dy) / length))
    return math.dist(point, (start[0] + t * dx, start[1] + t * dy))


def _cross(a: tuple, b: tuple, c: tuple) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _distance_segments(a: tuple, b: tuple, c: tuple, d: tuple) -> float:
    if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
        return 0
    return min(
        _segment_nearest(p, u, v)
        for p, u, v in ((a, c, d), (b, c, d), (c, a, b), (d, a, b))
    )


def _rect_positively_outside(point: tuple, rectangle: tuple) -> float:
    x, y = point
    left, bottom, right, top = rectangle
    return math.hypot(max(left - x, 0, x - right), max(bottom - y, 0, y - top))


def _track_keepout_gap(row: dict, rectangle: tuple) -> float:
    start, end = _segment(row)
    if not _rect_positively_outside(start, rectangle) or not _rect_positively_outside(
        end, rectangle
    ):
        return -row["LineWidth"] / 2
    left, bottom, right, top = rectangle
    ring = [(left, bottom), (right, bottom), (right, top), (left, top), (left, bottom)]
    return (
        min(_distance_segments(start, end, a, b) for a, b in pairwise(ring))
        - row["LineWidth"] / 2
    )


def _same_layer(pad: dict, track: dict) -> bool:
    return pad["Layer"] in (track["Layer"], 12)


def _connectivity(capture: dict, net: str) -> list[list[str]]:
    """Connect terminal centers, native segments, and ordinary through-vias."""
    pads = [row for row in capture["pads"] if row["Net"] == net]
    lines = [row for row in capture["lines"] if row["Net"] == net]
    vias = [row for row in capture["vias"] if row["Net"] == net]
    items = {row["PrimitiveId"]: row["PrimitiveId"] for row in pads + lines + vias}

    def representative(identity: str) -> str:
        while identity != items[identity]:
            identity = items[identity]
        return identity

    def join(left: dict, right: dict) -> None:
        a, b = (representative(row["PrimitiveId"]) for row in (left, right))
        if a != b:
            items[a] = b

    for left, right in combinations(lines, 2):
        if (
            left["Layer"] == right["Layer"]
            and _distance_segments(*_segment(left), *_segment(right))
            <= (left["LineWidth"] + right["LineWidth"]) / 2 + _PAD_NATIVE_ROUNDING
        ):
            join(left, right)
    for line in lines:
        for pad in pads:
            if (
                _same_layer(pad, line)
                and _segment_nearest(_point(pad), *_segment(line))
                <= _PAD_NATIVE_ROUNDING
            ):
                join(line, pad)
        for via in vias:
            if (
                via["ViaType"] == 0
                and _segment_nearest(_point(via), *_segment(line))
                <= _PAD_NATIVE_ROUNDING
            ):
                join(line, via)
    result: dict[str, list[str]] = {}
    for pad in pads:
        key = representative(pad["PrimitiveId"])
        result.setdefault(key, []).append(f"{pad['ref']}.{pad['PadNumber']}")
    return sorted(sorted(group) for group in result.values())


def _stats(capture: dict, nets: set[str]) -> dict:
    result = {}
    for net in sorted(nets):
        lines = [row for row in capture["lines"] if row["Net"] == net]
        result[net] = {
            "ratlines": sum(row["net"] == net for row in capture["ratlines"]["lines"]),
            "lines": len(lines),
            "length_mm": round(
                sum(math.dist(*_segment(row)) for row in lines) * _MIL_MM, 6
            ),
            "vias": sum(row["Net"] == net for row in capture["vias"]),
            "physical_pin_groups": _connectivity(capture, net),
        }
    return result


def _component_geometry(rows: list) -> dict:
    return {
        row["Designator"]: {
            key: value
            if key != "Footprint" or not value
            else {k: v for k, v in value.items() if k != "libraryUuid"}
            for key, value in row.items()
        }
        for row in rows
    }


def _indexed(rows: list) -> dict:
    return {row["PrimitiveId"]: row for row in rows}


def _normalize_track(row: dict) -> dict:
    return {
        "id": row["PrimitiveId"],
        "net": row["Net"],
        "layer": row["Layer"],
        "width": row["LineWidth"],
        "locked": row["PrimitiveLock"],
        "ends": sorted(_segment(row)),
    }


def _mount(capture: dict) -> list:
    return [path for row in capture["nonPlated"] for path in row["geometry"]]


def _corners(path: list) -> tuple:
    if len(path) == 1 and isinstance(path[0], list):
        path = path[0]
    if len(path) == 7 and path[0] == "R" and path[5:] == [0, 0]:
        _, x, y, w, h, _, _ = path
        return (min(x, x + w), min(y, y - h), max(x, x + w), max(y, y - h))
    coordinates = [value for value in path if value != "L"]
    points = list(zip(coordinates[::2], coordinates[1::2], strict=True))
    _require(
        len(points) >= 4 and points[0] == points[-1],
        f"Not a closed straight profile: {path}.",
    )
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _open_pair(stats: dict, net: str, ends: tuple) -> bool:
    groups = stats[net]["physical_pin_groups"]
    return all(any(end in group for group in groups) for end in ends) and not any(
        all(end in group for end in ends) for group in groups
    )


def _fill_right(path: list) -> float:
    if path[0] == "CIRCLE":
        return path[1] + path[3]
    right = -math.inf
    for start, end, turn in _outline_segments([{"kind": "polyline", "Path": path}]):
        right = max(right, start[0], end[0])
        if not turn:
            continue
        sweep = math.radians(turn)
        dx, dy = end[0] - start[0], end[1] - start[1]
        offset = 0.5 / math.tan(sweep / 2)
        cx = (start[0] + end[0]) / 2 - dy * offset
        cy = (start[1] + end[1]) / 2 + dx * offset
        angle = math.atan2(start[1] - cy, start[0] - cx)
        if (-angle * math.copysign(1, sweep)) % math.tau <= abs(sweep):
            right = max(right, cx + math.hypot(start[0] - cx, start[1] - cy))
    _require(math.isfinite(right), "Native fill contains no drawn segments.")
    return right


def _poured_keepout_gap(capture: dict) -> float:
    source = capture["pours"][0]
    (fill,) = capture["filled"]
    _require(
        fill["parent"] == source["PrimitiveId"] and fill["layer"] == 1,
        "Native copper pour fill and source boundary disagree.",
    )
    extends = [
        max(_fill_right(path) for path in shape["geometry"]) + shape["width"] / 2
        for shape in fill["shapes"]
    ]
    highest = max(extends)
    candidates = [scale for scale in (1, 10) if 390 <= highest * scale <= 411]
    _require(
        len(candidates) == 1, "Native cached pour units could not be corroborated."
    )
    return _KEEPOUT[0] - highest * candidates[0]


def _compare(before: dict, after: dict) -> dict:
    for capture in (before, after):
        pad_net = {
            (row["ref"], row["PadNumber"]): row["Net"] for row in capture["pads"]
        }
        _require(
            pad_net == _REQUIRED and len(capture["pads"]) == 7,
            "Native pin-to-net contract changed.",
        )
        copper_layers = [
            layer["layerId"]
            for layer in capture["layerStack"]["layers"]
            if layer["kind"] == "copper"
        ]
        _require(
            copper_layers == [1, 2], f"Unexpected native copper stack {copper_layers}."
        )
        _require(
            not any(capture["copperExtra"].values()),
            "Unexpected unmeasured native copper primitives.",
        )
        _require(
            len(capture["outline"]) == 1
            and _corners(capture["outline"][0]["geometry"]) == (0, 0, 1300, 900),
            "Native board profile does not match the prescribed frame.",
        )
        mount = _mount(capture)
        _require(
            len(mount) == 1
            and mount[0][:3] == ["CIRCLE", 1100, 170]
            and abs(mount[0][3] - 59) <= 0.01,
            f"Native NPTH geometry is unexpected: {mount}.",
        )
        _require(
            len(capture["regions"]) == 1
            and capture["regions"][0]["Layer"] == 12
            and set(capture["regions"][0]["RuleType"]) == {5, 6, 7}
            and capture["regions"][0]["PrimitiveLock"] is True
            and _corners(capture["regions"][0]["geometry"]) == _KEEPOUT,
            "Expected one native both-layer keepout at its original bounds.",
        )
        for row in capture["components"]:
            pose = row["X"], row["Y"], row["Rotation"], row["Layer"]
            _require(
                all(
                    abs(a - b) < 0.001
                    for a, b in zip(pose, _POSES[row["Designator"]], strict=True)
                )
                and row["PrimitiveLock"] is (row["Designator"] == "J1"),
                f"Unexpected fixed pose {row['Designator']}: {pose}.",
            )
        _require(
            all(
                (
                    row["Hole"] == ["ROUND", 43.308]
                    and row["Metallization"] is True
                    and row["Layer"] == 12
                )
                if row["ref"] == "J1"
                else row["Hole"] is None
                for row in capture["pads"]
            ),
            "Native connector holes or SMD no-drill pads differ from the fixture.",
        )
        minimum = min(
            *(_track_keepout_gap(line, _KEEPOUT) for line in capture["lines"]),
            *(
                _rect_positively_outside(_point(via), _KEEPOUT) - via["Diameter"] / 2
                for via in capture["vias"]
            ),
        )
        _require(
            minimum > 0,
            f"Copper enters the native keepout, minimum signed gap {minimum} mil.",
        )
        _require(
            len(capture["pours"]) == 1
            and capture["pours"][0]["Net"] == "GND"
            and capture["pours"][0]["Layer"] == 1
            and bool(capture["filled"]),
            "Expected a rebuilt native top GND pour.",
        )
        left, bottom, right, top = _corners(capture["pours"][0]["geometry"])
        _require(
            (left, bottom, right, top) == (120, 235, 410, 375),
            "The native GND pour contour changed.",
        )
        _require(
            _poured_keepout_gap(capture) > 0,
            "The native filled copper reaches the keepout.",
        )
    _require(
        _component_geometry(before["components"])
        == _component_geometry(after["components"])
        and _indexed(before["pads"]) == _indexed(after["pads"]),
        "Fixed component or pad data changed after routing.",
    )
    for key in ("outline", "nonPlated", "regions", "pours", "origin"):
        _require(before[key] == after[key], f"Native {key} changed after routing.")
    protected_before = [
        _normalize_track(row) for row in before["lines"] if row["Net"] == "VCC"
    ]
    protected_after = [
        _normalize_track(row) for row in after["lines"] if row["Net"] == "VCC"
    ]
    via_before = [row for row in before["vias"] if row["Net"] == "VCC"]
    via_after = [row for row in after["vias"] if row["Net"] == "VCC"]
    _require(
        sorted(protected_before, key=lambda row: row["id"])
        == sorted(protected_after, key=lambda row: row["id"]),
        "Locked VCC copper changed on reopen.",
    )
    _require(
        via_before == via_after and len(via_before) == 1, "Locked VCC via changed."
    )
    _require(
        {row["layer"] for row in protected_after} == {1, 2}
        and all(row["locked"] is True and row["width"] == 12 for row in protected_after)
        and via_after[0]["PrimitiveLock"] is True
        and _point(via_after[0]) == (560, 200)
        and (via_after[0]["HoleDiameter"], via_after[0]["Diameter"]) == (16, 32),
        "Preserved VCC chain does not match its expected cross-layer geometry.",
    )
    nets = set(_REQUIRED.values())
    baseline, routed = (_stats(capture, nets) for capture in (before, after))
    _require(
        not after["ratlines"]["lines"], "The reopened PCB still has native airwires."
    )
    _require(
        after["drc"]["state"] == "passed" and after["drc"]["totalCount"] == 0,
        "The reopened PCB failed complete native DRC.",
    )
    for net in nets:
        _require(
            len(routed[net]["physical_pin_groups"]) == 1,
            f"Native track/via graph did not connect all pad centers for {net}.",
        )
    proved = []
    for net, pair in (("GND", ("J1.2", "D1.2")), ("LED_A", ("R1.2", "D1.1"))):
        if _open_pair(baseline, net, pair) and baseline[net]["ratlines"] > 0:
            proved.append(
                {
                    "net": net,
                    "pins": list(pair),
                    "new_lines": routed[net]["lines"] - baseline[net]["lines"],
                }
            )
    _require(
        bool(proved) and all(row["new_lines"] > 0 for row in proved),
        "Neither required formerly open pad pair acquired native copper.",
    )
    seen = {row["PrimitiveId"] for row in before["lines"]}
    adjustable = [
        _normalize_track(row)
        for row in after["lines"]
        if row["PrimitiveId"] not in seen
        and row["Net"] in {case["net"] for case in proved}
        and row["PrimitiveLock"] is False
    ]
    _require(bool(adjustable), "No newly editable native track was captured.")
    return {
        "status": "verified",
        "native_before": before["target"],
        "native_after": after["target"],
        "net_before": baseline,
        "net_after": routed,
        "wired_pairs": proved,
        "locked_vcc": {"tracks": protected_after, "via": via_after[0]},
        "keepout": {
            "native": after["regions"][0],
            "minimum_filled_copper_x_gap_mil": _poured_keepout_gap(after),
            "minimum_track_or_via_gap_mil": min(
                *(_track_keepout_gap(line, _KEEPOUT) for line in after["lines"]),
                *(
                    _rect_positively_outside(_point(via), _KEEPOUT)
                    - via["Diameter"] / 2
                    for via in after["vias"]
                ),
            ),
        },
        "outline_mil": [0, 0, 1300, 900],
        "npth_mil": _mount(after),
        "plated_pad_drills_mil": [
            {
                "pin": f"{row['ref']}.{row['PadNumber']}",
                "xy": _point(row),
                "diameter": row["Hole"][1],
            }
            for row in after["pads"]
            if row["Hole"] is not None
        ],
        "via_drills_mil": after["vias"],
        "full_drc_after": after["drc"],
        "editable_native_tracks": adjustable,
    }


def compare(args: argparse.Namespace) -> None:
    result = _compare(_read(args.before), _read(args.after))
    _dump(args.out, result)


def edit_probe(args: argparse.Namespace) -> None:
    args.out.mkdir(parents=True)
    original = _fingerprint(args.source.resolve())
    project = _copy_project(args.source, args.out)
    with _reopen(args.client, project, args.out, "edit") as session:
        before = _observe(args, session, project, operation="capture")
        action = _observe(
            args,
            session,
            project,
            operation="edit_width",
            track=args.track,
            net=args.net,
            expected_width=args.expected_width,
            width=args.width,
            allow_locked=args.allow_locked,
        )
    _dump(args.out / "native-before.json", before)
    _dump(args.out / "native-edit.json", action)
    with _reopen(args.client, project, args.out, "reopen") as session:
        after = _observe(args, session, project, operation="capture")
    _dump(args.out / "native-reopened.json", after)

    old, new = (
        {row["PrimitiveId"]: _normalize_track(row) for row in capture["lines"]}
        for capture in (before, after)
    )
    expected = old[args.track] | {"width": args.width}
    observed = new[args.track]
    _require(
        expected == observed, "Reopened native track does not match the width edit."
    )
    _require(
        old | {args.track: expected} == new,
        "The experimental native edit changed other tracks.",
    )
    unchanged = _fingerprint(args.source.resolve()) == original
    _require(unchanged, "The original route artifact changed during the edit probe.")
    _dump(
        args.out / "editable.json",
        {
            "status": "verified",
            "copy": str(project),
            "original_unchanged": unchanged,
            "old": old[args.track],
            "saved_and_reopened": observed,
            "native_drc_after": after["drc"],
        },
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="command", required=True)
    command = subcommands.add_parser("compare")
    command.add_argument("--before", type=Path, required=True)
    command.add_argument("--after", type=Path, required=True)
    command.add_argument("--out", type=Path, required=True)
    command.set_defaults(run=compare)
    for name, fn in (("capture", capture), ("edit-probe", edit_probe)):
        command = subcommands.add_parser(name)
        command.add_argument("--client", type=Path, required=True)
        command.add_argument("--source", type=Path, required=True)
        command.add_argument("--board", required=True)
        command.add_argument("--pcb", required=True)
        command.add_argument("--out", type=Path, required=True)
        command.set_defaults(run=fn)
        if name == "capture":
            command.add_argument(
                "--exact",
                action="store_true",
                help="Open the closed delivery read-only.",
            )
        else:
            command.add_argument("--track", required=True)
            command.add_argument("--net", required=True)
            command.add_argument("--expected-width", type=float, required=True)
            command.add_argument("--width", type=float, required=True)
            command.add_argument("--allow-locked", action="store_true")
    args = parser.parse_args()
    try:
        args.run(args)
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        sys.stderr.write(
            json.dumps({"status": "failed", "error": str(error)}, ensure_ascii=False)
            + "\n"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
