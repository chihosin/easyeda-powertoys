"""Validate the board read and normalize geometry at the desktop boundary."""

from __future__ import annotations

import hashlib
import json
import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from ._desktop import EasyEDAError, object_value, string_value

_SECTIONS = ("components", "pads", "rules", "origin")
_NM_PER_MIL = 25400


def _number(value: Any, description: str) -> Decimal:
    if type(value) not in (int, float) or (
        isinstance(value, float) and not math.isfinite(value)
    ):
        raise EasyEDAError(
            "INVALID_RESPONSE", f"Expected a finite number for {description}."
        )
    return Decimal(str(value))


def _coordinates(row: dict[str, Any]) -> tuple[Decimal, Decimal]:
    return (
        _number(row.get("x"), "native X coordinate"),
        _number(row.get("y"), "native Y coordinate"),
    )


def _nm(value: Decimal) -> int:
    return int((value * _NM_PER_MIL).to_integral_value(rounding=ROUND_HALF_UP))


def _section(raw: Any, name: str) -> dict[str, Any]:
    section = object_value(raw, f"{name} section")
    status = section.get("status")
    if status in ("unsupported", "error"):
        return {"status": status, "message": string_value(section.get("message"), name)}
    if status not in ("read", "empty") or "data" not in section:
        raise EasyEDAError(
            "INVALID_RESPONSE", f"Invalid status or missing data for {name}."
        )
    return {"status": status, "data": section["data"]}


def _normalized_rows(
    section: dict[str, Any], name: str, origin: tuple[Decimal, Decimal] | None
) -> dict[str, Any]:
    if section["status"] in ("unsupported", "error"):
        return section

    data = section["data"]
    if not isinstance(data, list) or bool(data) != (section["status"] == "read"):
        raise EasyEDAError("INVALID_RESPONSE", f"Unexpected data for {name} section.")
    rows = []
    ids = set()
    for value in data:
        row = object_value(value, f"{name} row").copy()
        row_id = string_value(row.get("id"), f"{name} row ID")
        if row_id in ids:
            raise EasyEDAError("INVALID_RESPONSE", f"Duplicate {name} row ID {row_id}.")
        ids.add(row_id)
        if name == "pads" and not isinstance(row.get("net"), str):
            raise EasyEDAError(
                "INVALID_RESPONSE", f"Missing net assignment for pad {row_id}."
            )
        x, y = _coordinates(row)
        if origin is not None:
            row["x_nm"] = _nm(x - origin[0])
            row["y_nm"] = _nm(y - origin[1])
        rows.append(row)
    return {
        "status": section["status"],
        "data": sorted(rows, key=lambda row: row["id"]),
    }


def snapshot_result(
    value: dict[str, Any],
    *,
    target: dict[str, str],
    session: str,
    edition: str,
    cli_version: str,
) -> dict[str, Any]:
    before = object_value(value.get("identity_before"), "PCB identity before reading")
    after = object_value(value.get("identity_after"), "PCB identity after reading")
    if (
        value.get("target") != target
        or {key: before.get(key) for key in target} != target
        or before != after
    ):
        raise EasyEDAError(
            "TARGET_MISMATCH",
            "The active project, Board, PCB or tab changed during the read.",
        )
    string_value(before.get("tab"), "PCB tab ID")
    project = object_value(value.get("project"), "project")
    board = object_value(value.get("board"), "Board")
    if project.get("uuid") != target["project"] or board.get("name") != target["board"]:
        raise EasyEDAError(
            "TARGET_MISMATCH",
            "The returned project and Board do not match the requested target.",
        )

    raw_sections = object_value(value.get("sections"), "snapshot sections")
    sections = {name: _section(raw_sections.get(name), name) for name in _SECTIONS}
    origin_section = sections["origin"]
    origin = None
    if origin_section["status"] == "read":
        origin = _coordinates(object_value(origin_section["data"], "canvas origin"))
    elif origin_section["status"] == "empty":
        raise EasyEDAError(
            "INVALID_RESPONSE", "An empty canvas origin has no coordinates."
        )
    if sections["rules"]["status"] in ("read", "empty"):
        rules = object_value(sections["rules"]["data"], "PCB rules")
        if bool(rules) != (sections["rules"]["status"] == "read"):
            raise EasyEDAError("INVALID_RESPONSE", "Unexpected data for rules section.")

    for name in ("components", "pads"):
        sections[name] = _normalized_rows(sections[name], name, origin)
    complete = all(
        section["status"] in ("read", "empty") for section in sections.values()
    )
    canonical = {"schema_version": 1, "sections": sections}
    digest = None
    if complete:
        payload = json.dumps(
            canonical,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        digest = "sha256:" + hashlib.sha256(payload.encode()).hexdigest()
    return {
        **canonical,
        "status": "complete" if complete else "partial",
        "target": target,
        "project": project,
        "board": board,
        "source": {
            "session": session,
            "tab": before["tab"],
            "edition": edition,
            "client_version": string_value(
                value.get("client_version"), "editor runtime version"
            ),
            "cli_version": cli_version,
        },
        "coordinates": {
            "native": {
                "unit": "mil",
                "origin": "data",
                "x_axis": "right",
                "y_axis": "up",
            },
            "normalized": {
                "unit": "nm",
                "origin": "canvas",
                "x_axis": "right",
                "y_axis": "up",
            },
            "rotation": {"unit": "degree", "convention": "native"},
        },
        "digest": digest,
    }
