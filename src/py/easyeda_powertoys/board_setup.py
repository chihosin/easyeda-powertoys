"""Prepare an independently verified PCB from a closed folder-project copy."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from ._desktop import EasyEDAError
from .circuit import _closed_project, _require_exclusive

if TYPE_CHECKING:
    from .client import Client


def _require(condition: object, message: str) -> None:
    if not condition:
        raise EasyEDAError("INVALID_BOARD_SETUP", message)


def _keys(value: object, *fields: str) -> bool:
    return isinstance(value, dict) and set(value) == set(fields)


def _coordinate(value: object) -> bool:
    return type(value) is int and abs(value) <= 100_000


def _point(value: object) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(map(_coordinate, value))


def _box(value: object) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 4
        and all(map(_coordinate, value))
        and value[0] < value[2]
        and value[1] < value[3]
    )


def _inside(point: list, bounds: list, margin: float = 0) -> bool:
    x, y = point
    left, bottom, right, top = bounds
    return left + margin < x < right - margin and bottom + margin < y < top - margin


def _label(value: object) -> bool:
    return isinstance(value, str) and bool(
        re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value)
    )


def _validate(spec: dict) -> None:
    _require(
        _keys(
            spec,
            "schema_version",
            "components",
            "outline",
            "mount_hole",
            "keepout",
            "pour",
            "protected",
        )
        and type(spec["schema_version"]) is int
        and spec["schema_version"] == 1,
        "Expected board setup schema 1.",
    )
    board = spec["outline"]
    _require(
        _box(board), "Expected an increasing four-coordinate board outline in mil."
    )
    components = spec["components"]
    _require(
        isinstance(components, list) and components, "Expected component placements."
    )
    references = {}
    nets = set()
    for part in components:
        _require(
            _keys(part, "ref", "lcsc", "center", "side", "rotation", "locked", "pins")
            and _label(part["ref"])
            and part["ref"] not in references
            and isinstance(part["lcsc"], str)
            and re.fullmatch(r"C[0-9]+", part["lcsc"])
            and _point(part["center"])
            and _inside(part["center"], board)
            and part["side"] in ("top", "bottom")
            and type(part["locked"]) is bool
            and type(part["rotation"]) is int
            and 0 <= part["rotation"] < 360
            and isinstance(part["pins"], dict)
            and part["pins"]
            and all(
                isinstance(n, str) and n and _label(net)
                for n, net in part["pins"].items()
            ),
            f"Invalid or repeated component placement {part!r}.",
        )
        references[part["ref"]] = part
        nets.update(part["pins"].values())
    _require(
        any(part["locked"] for part in components),
        "Supply at least one fixed component.",
    )

    hole = spec["mount_hole"]
    _require(
        _keys(hole, "center", "diameter")
        and _point(hole["center"])
        and _coordinate(hole["diameter"])
        and hole["diameter"] > 0
        and _inside(hole["center"], board, hole["diameter"] / 2),
        "Mounting hole must fit inside the board.",
    )
    for key, fields in (
        ("keepout", ("bounds",)),
        ("pour", ("name", "net", "side", "bounds")),
    ):
        item = spec[key]
        _require(
            _keys(item, *fields)
            and _box(item["bounds"])
            and _inside(item["bounds"][:2], board)
            and _inside(item["bounds"][2:], board),
            f"Invalid {key} rectangle.",
        )
    _require(_label(spec["pour"]["name"]), "Expected a native pour name.")
    _require(
        spec["pour"]["side"] in ("top", "bottom")
        and _label(spec["pour"]["net"])
        and spec["pour"]["net"] in nets,
        "Pour must name an existing net and a board side.",
    )

    route = spec["protected"]
    _require(
        _keys(route, "net", "from", "to", "via", "width", "from_points", "to_points")
        and _label(route["net"])
        and route["net"] in nets
        and _coordinate(route["width"])
        and route["width"] > 0,
        "Invalid protected route.",
    )
    ends = [route[k] for k in ("from", "to")]
    for end in ends:
        _require(
            _keys(end, "ref", "pin", "side")
            and _label(end["ref"])
            and end["ref"] in references
            and isinstance(end["pin"], str)
            and references[end["ref"]]["pins"].get(end["pin"]) == route["net"]
            and end["side"] in ("top", "bottom"),
            "Protected route endpoint must be on its declared net.",
        )
    _require(
        ends[0]["side"] != ends[1]["side"],
        "Protected route endpoints must use opposite sides.",
    )
    via = route["via"]
    _require(
        _keys(via, "center", "hole", "diameter")
        and _point(via["center"])
        and _coordinate(via["hole"])
        and _coordinate(via["diameter"])
        and 0 < via["hole"] < via["diameter"]
        and _inside(via["center"], board, via["diameter"] / 2),
        "Invalid plated through via for the protected route.",
    )
    for key in ("from_points", "to_points"):
        _require(
            isinstance(route[key], list)
            and all(
                _point(point) and _inside(point, board, route["width"] / 2)
                for point in route[key]
            ),
            f"Invalid board coordinates in {key}.",
        )


def read_board_setup(path: Path) -> dict:
    """Read and validate a versioned explicit board setup specification."""

    def unique(fields):
        result = {}
        for key, value in fields:
            _require(key not in result, f"Duplicate field {key!r}.")
            result[key] = value
        return result

    try:
        result = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except ValueError as error:
        raise EasyEDAError("INVALID_BOARD_SETUP", f"Invalid JSON in {path}.") from error
    _validate(result)
    return result


def _source_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise EasyEDAError(
                "INVALID_PROJECT_PATH", f"Project contains a symlink at {path}."
            )
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _observations(value):
    if isinstance(value, dict):
        return {key: _observations(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_observations(item) for item in value]
    if type(value) is float:
        # The editor can re-serialize one board-space coordinate at a slightly
        # different binary precision. Preserve changes down to a millionth of a mil.
        return round(value, 6)
    return value


def setup_board(
    client: Client,
    *,
    source: str | Path,
    board: str,
    pcb: str,
    spec: dict,
    out: str | Path,
) -> dict:
    """Apply one bounded setup to a dedicated copy and verify it in a fresh native session."""
    _validate(spec)
    source, out = (Path(value).expanduser().resolve() for value in (source, out))
    if (
        not source.is_file()
        or source.suffix.lower() != ".eprj3"
        or out.is_relative_to(source.parent)
    ):
        raise EasyEDAError(
            "INVALID_PROJECT_PATH",
            "Pass a closed .eprj3 outside the new output directory.",
        )
    if not all(isinstance(item, str) and item for item in (board, pcb)):
        raise EasyEDAError("INVALID_TARGET", "Pass explicit Board and PCB identities.")
    client._desktop.require_connection()
    _require_exclusive(client, source)
    digest = _source_digest(source.parent)
    fingerprint = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    copy = out / source.parent.name / source.name
    receipt = out / "setup.json"
    request_file = out / "request.json"
    applied_file = out / "applied.json"
    requested = {
        "source_sha256": digest,
        "spec_sha256": fingerprint,
        "board": board,
        "pcb": pcb,
    }
    repeated = out.exists()
    applied = None
    if repeated:
        metadata = receipt if receipt.is_file() else request_file
        if not metadata.is_file():
            raise EasyEDAError("OUTPUT_CONFLICT", f"No setup record at {out}.")
        previous = json.loads(metadata.read_text(encoding="utf-8"))
        if any(previous.get(key) != value for key, value in requested.items()):
            raise EasyEDAError(
                "OUTPUT_CONFLICT",
                "The prepared directory belongs to a different board setup.",
            )
        if metadata == request_file:
            if not applied_file.is_file():
                raise EasyEDAError(
                    "OUTPUT_CONFLICT", "The native writer has no completion record."
                )
            applied = json.loads(applied_file.read_text(encoding="utf-8"))
            if applied.get("status") != "applied":
                raise EasyEDAError(
                    "OUTPUT_CONFLICT", "The prior native write did not complete."
                )
    else:
        out.mkdir(parents=True)
        request_file.write_text(
            json.dumps(requested, indent=2) + "\n", encoding="utf-8"
        )
        shutil.copytree(source.parent, copy.parent)
        if (
            _source_digest(copy.parent) != digest
            or _source_digest(source.parent) != digest
        ):
            raise EasyEDAError(
                "SOURCE_CHANGED", "The source changed while making the working copy."
            )

    arguments = {"board": board, "pcb": pcb, "spec": spec}
    if not repeated:
        with _closed_project(client, copy) as writer:
            applied = client._invoke(
                writer, "board_setup.js", {**arguments, "operation": "apply"}
            )
        applied_file.write_text(json.dumps(applied, indent=2) + "\n", encoding="utf-8")
        if applied.get("status") != "applied":
            return {**applied, "path": copy.as_posix()}

    with _closed_project(client, copy) as reader:
        verified = client._invoke(
            reader, "board_setup.js", {**arguments, "operation": "verify"}
        )
    if verified.get("status") != "verified":
        return {**verified, "status": "verification_failed", "path": copy.as_posix()}
    persisted = _observations(verified.get("observed"))
    if applied is None and persisted != _observations(
        previous.get("verification", {}).get("observed")
    ):
        raise EasyEDAError(
            "OUTPUT_CONFLICT", "The prepared copy differs from the verified setup."
        )
    if applied is not None and (
        _observations(applied.get("observed")) != persisted
        or applied.get("target") != verified.get("target")
    ):
        return {
            "status": "verification_failed",
            "path": copy.as_posix(),
            "verification": verified,
            "error": {
                "code": "PERSISTENCE_MISMATCH",
                "message": "Reopened settings differ from the saved board.",
            },
        }
    result = {
        **requested,
        "status": "already_prepared" if repeated else "prepared",
        "path": copy.as_posix(),
        "target": verified["target"],
        "verification": {**verified, "session": reader},
        "write_calls": 0 if repeated else applied["write_calls"],
    }
    if not receipt.is_file():
        receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result
