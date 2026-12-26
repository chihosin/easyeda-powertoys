"""Shared validation, evidence and result conventions for optional SDK checks."""

import hashlib
import json
from math import isfinite


def digest(value):
    raw = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def dimension(value, *, positive=False):
    if (
        type(value) not in (int, float)
        or not isfinite(value)
        or value < 0
        or (positive and not value)
    ):
        raise ValueError(f"Invalid dimension {value}")
    return value


def witnesses(a, b):
    from shapely.ops import nearest_points

    return tuple(p.coords[0] for p in nearest_points(a, b))


def pad_id(pad):
    return f"{pad.ref}.{pad.pin}" + (f"#{pad.local_id}" if pad.local_id else "")


def assessment(evidence, requested, rows, *, unresolved=(), excluded=()):
    def ordered(items):
        return sorted(
            items,
            key=lambda x: (
                x.get("check", ""),
                str(x.get("layer", "")),
                str(x.get("objects", "")),
                str(x.get("points", "")),
            ),
        )

    rows = ordered(rows)
    missing = list(unresolved) + [r for r in rows if r["status"] == "unresolved"]
    if not requested or not (rows or missing or excluded):
        missing.append({"reason": "empty selection"})
    failed = [r for r in rows if r["status"] == "failed"]
    advisory = [r for r in rows if r["status"] == "review"]
    return {
        "evidence": evidence,
        "status": "failed"
        if failed
        else "incomplete"
        if missing
        else "review"
        if advisory
        else "measured",
        "requested": _describe(requested),
        "evaluated": rows,
        "failed": failed,
        "advisory": advisory,
        "unresolved": ordered(missing),
        "excluded": ordered(excluded),
        "coverage": {
            "requested": len(requested),
            "evaluated": len(rows),
            "excluded": len(excluded),
            "unresolved": len(missing),
        },
    }


def _describe(value):
    if hasattr(value, "wkb"):
        return {
            "geometry": value.geom_type,
            "bounds": value.bounds,
            "sha256": hashlib.sha256(value.wkb).hexdigest(),
        }
    if isinstance(value, dict):
        return {k: _describe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_describe(x) for x in value]
    return value
