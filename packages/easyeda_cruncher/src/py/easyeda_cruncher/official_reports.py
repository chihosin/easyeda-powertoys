"""Check the pinned EasyEDA Skill's JSON and exit status before using its findings."""

from collections import Counter


def _count(value):
    if type(value) is not int or value < 0:
        raise ValueError("Expected a nonnegative integer")
    return value


def _rows(data, key, fields=()):
    rows = data[key]
    if not isinstance(rows, list):
        raise TypeError(f"Expected a list of {key}")
    for row in rows:
        if fields:
            if not isinstance(row, dict) or not all(
                isinstance(row.get(k), str) and row[k] for k in fields
            ):
                raise ValueError(f"Incomplete {key} entry")
        elif not isinstance(row, str) or not row:
            raise ValueError(f"Expected a message in {key}")
    return rows


def _coverage(data, key, expected, field):
    rows = data[key]
    if not isinstance(rows, list) or not expected or len(rows) != expected:
        raise ValueError(f"Incomplete {key} coverage")
    for item in rows:
        _count(item[field])


def _findings(command, data, sheets):
    if not isinstance(data, dict) or any(
        data.get(k) for k in ("truncated", "partial", "skipped")
    ):
        raise ValueError(f"Incomplete {command} report")
    if command == "netcheck":
        errors = _rows(data, "issues", ("code", "msg"))
        if data["match"] is not (not errors):
            raise ValueError("Contradictory netcheck result")
        _count(data["summary"]["schematic"]["pins"])
        _coverage(data["summary"], "pcb", 1, "pads")
        return len(errors), 0
    if command in ("drc", "lint-layout"):
        rows = _rows(data, "findings", ("code", "level", "msg"))
        errors = _count(data["errors"])
        warnings = _count(data["warnings"])
        if _count(data["score"]) > 100 or Counter(r["level"] for r in rows) != Counter(
            error=errors, warn=warnings
        ):
            raise ValueError("Inconsistent score or finding counts")
        if command == "drc":
            if data["mode"] != "routed" or data["skipped"] != []:
                raise ValueError("Routing checks were skipped")
            for row in rows:
                if row["code"] == "D004" and (
                    not isinstance(row.get("net"), str) or not row["net"]
                ):
                    raise ValueError("Missing net in D004 finding")
            for field in ("pads", "tracks", "vias", "pours"):
                _count(data["counts"][field])
        else:
            _coverage(data, "sheets", sheets, "score")
            if rows != [r for sheet in data["sheets"] for r in sheet["findings"]]:
                raise ValueError("Inconsistent layout findings")
        return errors, warnings
    fields = {"validate": (), "erc": ("id", "msg"), "padcheck": ("kind", "msg")}
    errors = _rows(data, "errors", fields[command])
    warnings = _rows(data, "warnings", fields[command])
    if command == "erc":
        _coverage(data["stats"], "sheets", sheets, "pins")
        _coverage(data["stats"], "pcbs", 1, "pads")
    if command == "padcheck":
        for field in ("pads", "holes", "vias", "components", "bodies"):
            _count(data["counts"][field])
        for key, rows in (("summary", errors), ("warningSummary", warnings)):
            if data[key] != dict(Counter(r["kind"] for r in rows)):
                raise ValueError(f"Inconsistent {key}")
    return len(errors), len(warnings)


def summarize(command, data, code, sheets, *, pad_mappings=0):
    if command == "build":
        if not isinstance(data, dict) or any(
            data.get(k) for k in ("partial", "truncated", "skipped")
        ):
            raise ValueError("Incomplete build report")
        if (
            data["pcb"]["source"] != "record-emitter"
            or data["pcb"]["mode"] != "routed"
            or data["pcb"]["layout"] != "ai-authored"
            or data["schematic"]["wiring"] != "ai-authored"
            or data["audit"]["specAvailable"] is not True
            or type(data["audit"]["ok"]) is not bool
        ):
            raise ValueError("Expected an offline design audit")
        checks = [
            _findings(key, data["lint" if key == "lint-layout" else key], sheets)
            for key in ("validate", "erc", "netcheck", "lint-layout", "drc")
        ]
        errors = sum(x for x, _ in checks) + int(not data["audit"]["ok"])
        warnings = sum(y for _, y in checks) + len(_rows(data, "issues"))
        if "intent" in data:
            errors += len(_rows(data["intent"], "errors", ("id", "msg")))
            warnings += len(_rows(data["intent"], "warnings", ("id", "msg")))
    else:
        errors, warnings = _findings(command, data, sheets)
    if code != int(errors > 0):
        raise ValueError(f"Exit {code} disagrees with {errors} errors")
    result = {"errors": errors, "warnings": warnings}
    if command in ("lint-layout", "drc"):
        result["score"] = data["score"]
    if command in ("drc", "padcheck"):
        result["counts"] = data["counts"]
        pads = data["counts"]["pads"]
        if pads < pad_mappings:
            raise ValueError(
                f"Only {pads} pads inspected for {pad_mappings} saved PAD_NET records"
            )
    if command == "drc":
        result["disconnected"] = sorted(
            {r["net"] for r in data["findings"] if r["code"] == "D004"}
        )
    return result


def discrepancies(records, copper, formats):
    """Compare overlapping claims only. Keep raw rule and object details in each report."""
    result = []
    valid = records["validate"].get("errors")
    if (
        valid is not None
        and formats["status"] in ("valid", "invalid")
        and ((valid == 0) != (formats["status"] == "valid"))
    ):
        result.append(
            {"check": "validate", "errors": valid, "pro_format": formats["status"]}
        )
    if "disconnected" in records["drc"]:
        upstream = records["drc"]["disconnected"]
        if "audit" in copper:
            local = sorted(copper["audit"]["disconnected"])
            if upstream != local:
                result.append({"check": "D004", "official": upstream, "sdk": local})
        else:
            result.append(
                {"check": "D004", "official": upstream, "sdk": copper["status"]}
            )
    return result
