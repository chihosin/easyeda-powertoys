"""Offline tables and external fit decisions. The SDK owns saved component identity."""

import argparse
import csv
import io
import json
import re
import tempfile
from dataclasses import replace
from pathlib import Path

from easyeda_powertoys import Project
from easyeda_powertoys.assembly import (
    BOM_FIELDS,
    CPL_FIELDS,
    JLC_FIELDS,
    PNP_FIELDS,
    apply_variant,
    bom_rows,
    placement_rows,
    read_assembly,
)
from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.transaction import publish_directory

from .output import publish
from .workstation import bind_parser, bound_board

FORMATS = {
    "bom": (
        "csv",
        "xlsx",
        "json",
        "raw-json",
        "generic-json",
        "legacy-json",
        "grouped-json",
        "grouped-csv",
        "grouped-xlsx",
        "jlc-csv",
        "jlc-xlsx",
    ),
    "pnp": ("csv", "json", "xlsx", "jlc-cpl", "jlc-cpl-xlsx"),
    "jlc": ("csv", "xlsx"),
}
TEMPLATE = {
    "schema": "easyeda.assembly.v1",
    "bom": {
        "source_mode": "pcb",
        "outputs": ["raw-json", "grouped-xlsx"],
        "include_dnp": False,
    },
    "pnp": {"outputs": ["json", "csv"], "units": "mm", "exclude_no_bom": False},
    "output": {"name_template": "{SourceStem}_{VariantName}_{OutputKind}"},
}


def register(commands):
    root = commands.add_parser(
        "variant", help="Preview or save an external assembly plan."
    )
    edit = root.add_subparsers(dest="operation", required=True).add_parser(
        "edit", allow_abbrev=False
    )
    for option in ("dnp", "fit", "manual", "smt"):
        edit.add_argument("--" + option, action="append", default=[], metavar="REFS")
    edit.add_argument(
        "--native",
        action="store_true",
        help="Request native mutation (unavailable on this host).",
    )
    edit.add_argument("--json", action="store_true", help="Print JSON (default).")
    mode = edit.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview only (default).")
    mode.add_argument(
        "--apply", action="store_true", help="Write a new external JSON plan to --out."
    )
    for name in ("variant", *FORMATS):
        sub = (
            edit
            if name == "variant"
            else commands.add_parser(
                name,
                allow_abbrev=False,
                help=f"Export {name.upper()} from a saved project.",
            )
        )
        target = sub.add_mutually_exclusive_group()
        target.add_argument("path", type=Path, nargs="?", default=argparse.SUPPRESS)
        target.add_argument("--path", type=Path, help="Saved .eprj3 manifest.")
        bind_parser(sub)
        sub.add_argument("--board", help="Board UUID.")
        sub.add_argument("--variant", metavar="NAME")
        sub.add_argument(
            "--plan",
            action="append",
            default=[],
            type=Path,
            help="External variant JSON (repeatable).",
        )
        sub.add_argument("-o", "--output", "--out", type=Path)
        if name == "variant":
            continue
        if name == "jlc":
            sub.add_argument(
                "--gerbers",
                action="store_true",
                help="Include one set of Gerber X2 and Excellon files for the saved board.",
            )
        sub.add_argument("--all-variants", action="store_true")
        sub.add_argument("--format", choices=FORMATS[name])
        sub.add_argument("--config", type=Path)
        sub.add_argument(
            "--write-config", type=Path, nargs="?", const=Path("bom.config")
        )
        sub.add_argument("--no-color", action="store_true")
        if name == "bom":
            sub.add_argument("--source", choices=("pcb", "schematic"))
            sub.add_argument("--fields", help="Output columns, comma-separated.")
            sub.add_argument(
                "--group-by", help="Group by saved properties, comma-separated."
            )
            sub.add_argument("--include-dnp", action="store_true")
        else:
            sub.add_argument("--units", choices=("mm", "mils"))
            sub.add_argument("--position-mode", choices=("component-center",))
            sub.add_argument("--exclude-no-bom", action="store_true")


def _json(value):
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    ).encode()


def _config(args):
    path = args.config or Path("bom.config")
    if args.config is None and not path.exists():
        return {}
    content = path.read_text(encoding="utf-8-sig")
    # Skip comments only outside JSON strings, preserving URLs and escaped quotes.
    content = re.sub(
        r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*[\s\S]*?\*/',
        lambda m: m[0] if m[0].startswith('"') else " ",
        content,
    )
    cfg = decode(content)
    if (
        not isinstance(cfg, dict)
        or cfg.get("schema", TEMPLATE["schema"]) != TEMPLATE["schema"]
    ):
        raise ValueError("Expected easyeda.assembly.v1 config")
    for k in ("bom", "pnp", "output", "variants", "field_aliases"):
        if not isinstance(cfg.get(k, {}), dict):
            raise TypeError(f"Invalid {k} config")
    for k, key in (
        ("bom", "include_dnp"),
        ("pnp", "exclude_no_bom"),
        ("variants", "include_base"),
    ):
        if not isinstance(cfg.get(k, {}).get(key, False), bool):
            raise TypeError(f"Expected bool for {k}.{key}")
    return cfg


def _aliases(parts, aliases):
    if not aliases:
        return parts
    for target, names in aliases.items():
        if (
            target
            in {
                "Designator",
                "Quantity",
                "Fit",
                "Footprint",
                "LCSC Part #",
                "JLCPCB Part #",
            }
            or not isinstance(names, list)
            or not names
            or not all(isinstance(k, str) for k in names)
        ):
            raise ValueError(f"Invalid output alias {target}")
    result = []
    for part in parts:
        lookup = {k.casefold(): v for k, v in part.fields.items() if v}
        fields = {
            k: next(
                (
                    lookup[name.casefold()]
                    for name in names
                    if name.casefold() in lookup
                ),
                "",
            )
            for k, names in aliases.items()
        }
        result.append(replace(part, fields=part.fields | fields))
    return result


def _edit(args, project, parts):
    if args.native:
        raise ValueError("No verified native variant writer. Use an external --plan.")
    if len(args.plan) > 1:
        raise ValueError("Edit one plan at a time")
    prior = decode(args.plan[0].read_bytes()) if args.plan else None
    selected = apply_variant(parts, prior) if prior is not None else parts
    name = args.variant or (prior["name"] if prior else "external")
    choices = {p.ref: {"fit": p.fit, "lcsc": p.lcsc} for p in selected}
    seen = set()
    default = {p.ref: "smt" if p.placement.smd else "manual" for p in parts}
    for action in ("fit", "dnp", "smt", "manual"):
        for group in getattr(args, action):
            for ref in map(str.strip, group.split(",")):
                if ref in seen or ref not in choices:
                    raise ValueError(f"Unknown or repeated decision for {ref}")
                seen.add(ref)
                choices[ref]["fit"] = default[ref] if action == "fit" else action
    plan = {"name": name, "parts": choices}
    _safe_name(name)
    if name == "basis":
        raise ValueError("Reserved plan name basis")
    apply_variant(parts, plan)
    if args.apply:
        if args.output is None or args.output.suffix.lower() != ".json":
            raise ValueError("--apply needs --out FILE.json")
        publish(args.output, _json(plan), project.manifest.parent)
    return {
        "storage": "external",
        "applied": args.apply,
        "variant": plan,
        "sha256": project.digest,
    }


def _plans(args, parts, cfg):
    plans = {"basis": parts}
    for path in args.plan:
        plan = decode(path.read_bytes())
        selected = apply_variant(parts, plan)
        name = _safe_name(plan["name"])
        if name in plans:
            raise ValueError(f"Duplicate plan {name}")
        plans[name] = selected
    v = cfg.get("variants", {})
    if args.all_variants:
        return plans
    if args.variant:
        names = [args.variant]
    elif v:
        mode = v.get("mode", "base")
        if mode not in ("base", "all", "named"):
            raise ValueError("Invalid variants.mode")
        names = ["basis"] if mode == "base" or v.get("include_base", True) else []
        if mode == "all":
            names += list(plans)[1:]
        if mode == "named":
            names += v["names"]
    elif len(plans) > 2:
        raise ValueError("Select --variant or --all-variants")
    else:
        names = [next(reversed(plans))]
    if not names or len(names) != len(set(names)) or set(names) - plans.keys():
        raise ValueError(f"Invalid selection {names}")
    return {k: plans[k] for k in names}


def _safe_name(name):
    if (
        not isinstance(name, str)
        or not name.strip()
        or name in (".", "..")
        or re.search(r"[/\\:\x00-\x1f]", name)
    ):
        raise ValueError(f"Unsafe filename {name!r}")
    return name


def _encode(kind, rows, fields):
    if kind.endswith("json"):
        return _json(rows)
    if kind.endswith("xlsx"):
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill

        stream = io.BytesIO()
        book = Workbook()
        sheet = book.active
        sheet.title = "Assembly"
        sheet.freeze_panes = "A2"
        sheet.append(list(fields))
        for cell in sheet[1]:
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = PatternFill("solid", fgColor="154A68")
            cell.data_type = "s"
        for row in rows:
            sheet.append([row[k] for k in fields])
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    if len(cell.value) > 32767:
                        raise ValueError("Workbook cell exceeds Excel limit")
                    cell.data_type = "s"
        sheet.auto_filter.ref = sheet.dimensions
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width = min(
                70, max(len(str(c.value)) for c in col) + 4
            )
        book.save(stream)
        book.close()
        return stream.getvalue()
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fields)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def _publish(directory, files, root):
    if ".." in directory.parts or directory.resolve().is_relative_to(root):
        raise ValueError("Output must be outside the project")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory.parent) as folder:
        stage = Path(folder) / "tables"
        stage.mkdir()
        for name, data in files.items():
            (stage / name).parent.mkdir(exist_ok=True, parents=True)
            with (stage / name).open("xb") as stream:
                stream.write(data)
        publish_directory(stage, directory)


def _fields(raw, defaults):
    if raw is None:
        return defaults
    fields = [s.strip() for s in raw.split(",")] if isinstance(raw, str) else raw
    if (
        not isinstance(fields, list)
        or not fields
        or any(not isinstance(k, str) or not k for k in fields)
        or len(fields) != len(set(fields))
    ):
        raise ValueError("Expected distinct field names")
    return fields


def _table(args, cfg, parts, table, kind, name, source):
    jlc = kind.startswith("jlc-")
    if table == "bom":
        settings = cfg.get("bom", {})
        include = getattr(args, "include_dnp", False) or settings.get(
            "include_dnp", False
        )
        fitted = [p for p in parts if p.in_bom and (include or p.fit != "dnp")]
        if kind == "raw-json":
            return _json(
                [
                    {
                        "Designator": p.ref,
                        "Fit": p.fit,
                        "parameters": p.fields,
                        "source": p.source,
                    }
                    for p in fitted
                ]
            )
        parts = _aliases(parts, cfg.get("field_aliases", {}))
        columns = _fields(
            getattr(args, "fields", None) or settings.get("output_fields"), BOM_FIELDS
        )
        keys = _fields(
            getattr(args, "group_by", None)
            or (settings.get("group_fields") if kind.startswith("grouped") else None),
            None,
        )
        fields = JLC_FIELDS if jlc else columns
        if not jlc and "Designator" not in fields:
            raise ValueError("Include Designator in --fields")
        unknown = (
            set(fields).union(keys or [])
            - set(BOM_FIELDS)
            - {"JLCPCB Part #"}
            - set().union(*(p.fields.keys() for p in parts))
        )
        if unknown:
            raise ValueError(f"Unknown properties {sorted(unknown)}")
        rows = bom_rows(
            parts,
            grouped=kind.startswith("grouped"),
            group_by=keys,
            fields=fields,
            include_dnp=include,
            jlc=jlc,
        )
        if kind in ("legacy-json", "generic-json", "grouped-json"):
            payload = {
                "source": source,
                "variant": name,
                "component_count": len(fitted),
                "dnp_count": sum(p.fit == "dnp" for p in fitted),
                "columns": fields,
            }
            if kind == "grouped-json":
                return _json(
                    payload
                    | {
                        "schema": "easyeda.bom.grouped.v1",
                        "line_count": len(rows),
                        "lines": rows,
                    }
                )
            return _json(payload | {"schema": "easyeda.bom.v1", "components": rows})
    else:
        pnp = cfg.get("pnp", {})
        fields = CPL_FIELDS if jlc else PNP_FIELDS
        rows = placement_rows(
            parts,
            units=args.units or pnp.get("units", "mm"),
            exclude_no_bom=args.exclude_no_bom or pnp.get("exclude_no_bom", False),
            jlc=jlc,
        )
    return _encode(kind, rows, fields)


def dispatch(args, cli):
    writing = getattr(args, "write_config", None)
    if not args.path and not writing:
        manifests = list(Path.cwd().glob("*.eprj3"))
        if len(manifests) != 1:
            cli.error("Specify the saved project with --path")
        args.path = manifests[0]
    project = Project.read(args.path) if args.path else None
    bound_board(args, project)
    if writing:
        if project:
            publish(writing, _json(TEMPLATE), project.manifest.parent)
        else:
            with writing.open("xb") as stream:
                stream.write(_json(TEMPLATE))
            return {"config": str(writing)}
    if args.command == "variant":
        return _edit(args, project, read_assembly(project, args.board))
    cfg = _config(args)
    cmd = args.command
    source = (
        (args.source or cfg.get("bom", {}).get("source_mode", "pcb"))
        if cmd == "bom"
        else "pcb"
    )
    parts = read_assembly(project, args.board, source)
    plans = _plans(args, parts, cfg)
    out = args.output or Path("output") / cmd
    kinds = (
        [args.format]
        if args.format
        else cfg.get(cmd, {}).get(
            "outputs", TEMPLATE.get(cmd, {}).get("outputs", ["xlsx"])
        )
    )
    if not isinstance(kinds, list) or not kinds or not set(kinds) <= set(FORMATS[cmd]):
        raise ValueError(f"Invalid {cmd} formats")
    files = {}
    reports = {}
    stem = project.manifest.stem
    for name, parts in plans.items():
        reports[name] = {
            "missing_lcsc": [
                p.ref for p in parts if p.in_bom and p.fit != "dnp" and not p.lcsc
            ],
            "fit": {p.ref: p.fit for p in parts},
            "no_bom": [p.ref for p in parts if not p.in_bom],
        }
        for kind in kinds:
            pairs = (
                [(cmd, kind)]
                if cmd != "jlc"
                else [
                    ("bom", "jlc-" + kind),
                    ("cpl", "jlc-cpl" if kind == "csv" else "jlc-cpl-xlsx"),
                ]
            )
            for table, fmt in pairs:
                ext = "csv" if fmt == "jlc-cpl" else fmt.split("-")[-1]
                base = stem + ("_" + name if name != "basis" else "") + "_" + table
                folder = ""
                if not args.format:
                    folder = cfg.get("output", {}).get("dir_template", "")
                    base = cfg.get("output", {}).get(
                        "name_template", TEMPLATE["output"]["name_template"]
                    )
                    for key, value in {
                        "Command": cmd,
                        "SourceName": project.manifest.name,
                        "SourceStem": stem,
                        "VariantName": name,
                        "OutputKind": fmt,
                    }.items():
                        base = base.replace("{" + key + "}", value)
                        folder = folder.replace("{" + key + "}", value)
                    if "{" in base + folder or "}" in base + folder:
                        raise ValueError("Unknown template token")
                filename = _safe_name(base) + "." + ext
                if folder:
                    folder = "/".join(_safe_name(k) for k in folder.split("/"))
                    filename = folder + "/" + filename
                if filename in files:
                    raise ValueError(f"Output collision {filename}")
                files[filename] = _table(args, cfg, parts, table, fmt, name, source)
    if not args.format:
        files["bom.config.used.json"] = _json(cfg or TEMPLATE)
    if cmd == "jlc" and args.gerbers:
        from easyeda_powertoys.fab import FabView
        from easyeda_powertoys.fab.films import (
            artwork_layers,
            write_excellon,
            write_gerber,
        )
        from easyeda_powertoys.stackup import Stackup

        board = project.board(args.board)
        view = FabView.from_project(project, board.uuid)
        if view.diagnostics:
            raise ValueError(f"Unresolved artwork: {view.diagnostics[0]}")
        layers = Stackup.read([(a.header, a.body) for a in board.pcb.atoms]).layers
        base = "gerbers/" + _safe_name(stem)
        for layer in artwork_layers(view, layers):
            files[f"{base}.{layer.extension}"] = write_gerber(
                view,
                layer,
                x2=True,
                origin=view.origin,
                updated_ms=board.pcb.atoms[0].body.get("updateTime"),
            ).encode()
        for key, drill in write_excellon(view, origin=view.origin).items():
            files[f"{base}-{key}.drl"] = drill.encode()
        if Project.read(project.manifest).digest != project.digest:
            raise ValueError("Project changed during fabrication export")
    _publish(out, files, project.manifest.parent)
    return {
        "source": source,
        "sha256": project.digest,
        "board": project.board(args.board).uuid,
        "plans": reports,
        "files": [str(out / k) for k in files],
    }
