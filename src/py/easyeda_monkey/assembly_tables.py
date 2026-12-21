"""Compare the native BOM and placement export with a requested assembly variant."""

import csv
import io
import math
import re

from ._desktop import EasyEDAError


def invalid(message):
    return EasyEDAError("INVALID_ASSEMBLY", message)


def native_table(data, fields):
    try:
        text = data.decode(
            "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        )
        rows = csv.DictReader(
            io.StringIO(text, newline=""),
            delimiter="\t" if "\t" in text.partition("\n")[0] else ",",
            strict=True,
        )
        if not fields <= set(rows.fieldnames or []) or len(set(rows.fieldnames)) != len(
            rows.fieldnames
        ):
            raise invalid(
                f"Missing or repeated native columns. Expected {sorted(fields)}."
            )
        result = list(rows)
        if not result or any(None in row or None in row.values() for row in result):
            raise invalid("Incomplete native assembly table.")
        return result
    except (UnicodeError, csv.Error) as error:
        raise invalid(f"Invalid native assembly table: {error}") from error


def validate_variant(variant):
    if (
        not isinstance(variant, dict)
        or set(variant) != {"name", "parts"}
        or not isinstance(variant["name"], str)
        or not variant["name"].strip()
    ):
        raise invalid("A variant needs a name and an explicit parts map.")
    parts = variant["parts"]
    if not isinstance(parts, dict) or not parts:
        raise invalid("The assembly parts map is empty.")
    for ref, value in parts.items():
        if (
            not ref
            or not isinstance(value, dict)
            or set(value) != {"lcsc", "fit"}
            or not isinstance(value["lcsc"], str)
            or not re.fullmatch(r"C\d+", value["lcsc"])
            or value["fit"] not in ("manual", "smt", "dnp")
        ):
            raise invalid(f"{ref}: expected an LCSC ID and fit smt, manual or dnp.")
    return parts


def distance_mm(value):
    number = value.removesuffix("mm")
    if value == number:
        raise invalid(f"Expected native coordinates in mm, got {value!r}.")
    return finite(number)


def finite(number):
    try:
        value = float(number)
    except (TypeError, ValueError) as error:
        raise invalid(f"Invalid native numeric value {number!r}.") from error
    if not math.isfinite(value):
        raise invalid(f"Non-finite native value {number!r}.")
    return value


def assembly_tables(variant, native_bom, native_placements, components):
    from .assembly import cpl_row, reference_key

    parts = validate_variant(variant)
    if parts.keys() != components.keys():
        raise invalid("The variant must account for every PCB designator exactly once.")
    bom = native_table(
        native_bom, {"Designator", "Quantity", "Supplier Part", "Comment", "Footprint"}
    )
    procurement, seen = [], set()
    for row in bom:
        refs = [ref.strip() for ref in row["Designator"].split(",")]
        if (
            not re.fullmatch(r"[1-9][0-9]{0,8}", row["Quantity"])
            or len(refs) != int(row["Quantity"])
            or len(set(refs)) != len(refs)
            or set(refs) & seen
        ):
            raise invalid(f"Invalid BOM group {refs}.")
        if any(
            ref not in parts or parts[ref]["lcsc"] != row["Supplier Part"]
            for ref in refs
        ):
            raise invalid(f"BOM designator or LCSC differs for {refs}.")
        if any(
            components[ref]["footprint"]["name"] != row["Footprint"] for ref in refs
        ):
            raise invalid(f"Native BOM footprint differs for {refs}.")
        seen.update(refs)
        fitted = sorted(ref for ref in refs if parts[ref]["fit"] != "dnp")
        if fitted:
            procurement.append(
                {
                    "Designator": ",".join(fitted),
                    "Quantity": len(fitted),
                    "Comment": row["Comment"],
                    "Footprint": row["Footprint"],
                    "LCSC Part #": row["Supplier Part"],
                }
            )
    if seen != parts.keys():
        raise invalid(f"Native BOM missing {sorted(parts.keys() - seen)}.")

    seen.clear()
    placements = []
    for row in native_table(
        native_placements,
        {
            "Designator",
            "Mid X",
            "Mid Y",
            "Ref X",
            "Ref Y",
            "Layer",
            "Rotation",
            "Footprint",
            "Comment",
            "SMD",
        },
    ):
        ref = row["Designator"]
        if ref not in parts or ref in seen:
            raise invalid(f"Unexpected or duplicate native placement {ref}.")
        seen.add(ref)
        comp = components[ref]
        side = {"T": "top", "B": "bottom"}.get(row["Layer"])
        rotation = finite(row["Rotation"])
        if (
            side != comp["side"]
            or abs((rotation - comp["rotation"] + 180) % 360 - 180) > 0.011
            or row["Footprint"] != comp["footprint"]["name"]
        ):
            raise invalid(
                f"{ref}: side, rotation or footprint differs between native PnP and PCB pose."
            )
        for field, axis in (("Ref X", "x_nm"), ("Ref Y", "y_nm")):
            if abs(distance_mm(row[field]) - comp[axis] / 1e6) > 0.00055:
                raise invalid(
                    f"{ref}: {field} does not match the native PCB reference relative to the canvas origin."
                )
        x, y = distance_mm(row["Mid X"]), distance_mm(row["Mid Y"])
        if parts[ref]["fit"] == "smt":
            if row["SMD"] != "Yes":
                raise invalid(
                    f"{ref}: automated placement requested for a native non-SMD footprint."
                )
            placements.append(cpl_row(ref, side, x, y, rotation))
    if seen != parts.keys():
        raise invalid(f"Missing native placements {sorted(parts.keys() - seen)}.")
    placements.sort(
        key=lambda row: (row["Layer"] != "Top", reference_key(row["Designator"]))
    )
    return procurement, placements
