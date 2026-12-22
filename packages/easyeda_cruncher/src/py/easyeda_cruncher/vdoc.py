"""Export virtual artwork and qualify opt-in copy-only assembly graphics."""

import argparse
import json
import os
import re
from fnmatch import fnmatchcase
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.fab.bake import bake, clean, verify_drawing
from easyeda_powertoys.fab.svg import write_svg_board
from easyeda_powertoys.fab.virtual import KEYS, virtual_view
from easyeda_powertoys.transaction import publish_directory

from .output import outside_project, publish
from .workstation import bind_parser, bound_board


def register(commands, subs):
    draw = commands.add_parser(
        "vdoc",
        aliases=["virtual-doc"],
        allow_abbrev=False,
        help="Export 17 virtual layers or a named subset.",
    )
    draw.set_defaults(command="vdoc")
    source = draw.add_mutually_exclusive_group()
    source.add_argument("file", nargs="?", type=Path)
    source.add_argument("--path", type=Path)
    board = draw.add_mutually_exclusive_group()
    board.add_argument("--board")
    board.add_argument("--doc", help="PCB filename or stem.")
    draw.add_argument("--plan", type=Path, action="append", default=[])
    draw.add_argument("--variant", help="External plan name or basis.")
    draw.add_argument("--config", type=Path)
    draw.add_argument(
        "--init-config", action="store_true", help="Create an external JSONC template."
    )
    draw.add_argument(
        "--dry-run", action="store_true", help="Preview without writing files."
    )
    draw.add_argument(
        "--json", action="store_true", help="Include source IDs for each layer."
    )
    draw.add_argument("--no-color", action="store_true")
    draw.add_argument("--filter", help="Match embedded footprint titles with * and ?.")
    draw.add_argument(
        "--ref", help="Classification override for one filtered instance."
    )
    draw.add_argument("--pin1-pad")
    draw.add_argument("--cathode-pad")
    draw.add_argument("--anode-pad")
    draw.add_argument("--positive-pad")
    draw.add_argument("--negative-pad")
    draw.add_argument(
        "--polarity",
        type=Path,
        help="JSON map from reference to cathode or positive pad.",
    )
    layers = draw.add_mutually_exclusive_group()
    layers.add_argument(
        "--layers", action="append", help="Comma-separated keys or all."
    )
    layers.add_argument("--outlines-only", "--fab-only", action="store_true")
    draw.add_argument("-o", "--output", "--out", type=Path)
    target = draw.add_mutually_exclusive_group()
    target.add_argument("--write-board", action="store_true")
    target.add_argument(
        "--footprint", help="One unique footprint instance, by designator."
    )
    draw.add_argument(
        "--library",
        action="store_true",
        help="Extract the updated project-local library.",
    )
    remove = subs.add_parser(
        "clean", allow_abbrev=False, help="Preview receipt-bound artwork removal."
    )
    remove.add_argument("--receipt", type=Path, required=True)
    remove.add_argument("--layers", default="all")
    action = remove.add_mutually_exclusive_group()
    action.add_argument(
        "--dry-run", action="store_true", help="Preview only (default)."
    )
    action.add_argument(
        "--apply", type=Path, help="New project directory. Omit for preview."
    )
    source = remove.add_mutually_exclusive_group(required=True)
    source.add_argument("path", nargs="?", type=Path, default=argparse.SUPPRESS)
    source.add_argument("--path", type=Path)
    bind_parser(draw, client=False)
    for cmd in (draw, remove):
        cmd.add_argument("--digest")
        cmd.add_argument("--client", type=Path)


def _read(path):
    return decode(path.read_text(encoding="utf-8")) if path else None


def _copy(project, edit, dest, args, workspace=None):
    from easyeda_powertoys import Client, EasyEDAError

    from .desktop import require_local

    if not args.client or args.digest != project.digest:
        raise ValueError("Supply --client and current --digest for a private copy")
    client = Client(args.client)
    require_local(client)
    parent = outside_project(dest.parent, project.manifest.parent)
    temp = Path(mkdtemp(dir=workspace or parent, prefix="vdoc-"))
    try:
        path = edit.write_copy(temp / "copy", client=client)
        candidate = Project.read(path)
        proof = verify_drawing(edit, path, client)
        if (
            Project.read(project.manifest).digest != project.digest
            or Project.read(path).digest != candidate.digest
        ):
            raise ValueError("Project changed during validation")
        publish_directory(path.parent, dest)
    except (OSError, ValueError, EasyEDAError, KeyError) as exc:
        raise EasyEDAError(
            "DRAWING_NOT_VERIFIED", f"{exc}. Check workspace {temp}"
        ) from exc
    temp.rmdir()
    return {**edit.preview(), "result": candidate.digest, "native": proof}


TEMPLATE = {"schema": "easyeda.vdoc.v1", "layers": list(KEYS), "polarity": {}}


def _config(file, path):
    if path is None:
        path = next(
            (
                p
                for p in (file.with_suffix(".vdoc.jsonc"), file.with_name("vdoc.jsonc"))
                if p.exists()
            ),
            None,
        )
    if not path:
        return TEMPLATE
    text = path.read_text(encoding="utf-8-sig")
    cfg = decode(
        re.sub(
            r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/',
            lambda m: m[0] if m[0].startswith('"') else " ",
            text,
            flags=re.DOTALL,
        )
    )
    if (
        not isinstance(cfg, dict)
        or cfg.keys() - TEMPLATE.keys()
        or cfg.get("schema", TEMPLATE["schema"]) != TEMPLATE["schema"]
    ):
        raise ValueError("Invalid vdoc configuration")
    settings = TEMPLATE | cfg
    _keys(settings["layers"])
    if not isinstance(settings["polarity"], dict):
        raise TypeError("Expected polarity map")
    return settings


def _keys(keys):
    if keys == ["all"]:
        return list(KEYS)
    if (
        not isinstance(keys, list)
        or not keys
        or any(k not in KEYS for k in keys)
        or len(keys) != len(set(keys))
    ):
        raise ValueError("Select distinct virtual layers")
    return keys


def _selection(project, args, polarity):
    from easyeda_powertoys.pcb import PCB

    refs = None
    if args.filter is not None:
        if not args.filter or "[" in args.filter:
            raise ValueError("Use * and ? in footprint filters")
        pcb = PCB(project, args.board)
        refs = set()
        for ref, atom in pcb.parts.items():
            uid = pcb.attrs[atom.key[2]]["Footprint"].body["value"]
            (meta,) = project.documents[uid][0].of("META")
            if fnmatchcase(meta.body["title"], args.filter):
                refs.add(ref)
    pairs = (
        ("D", args.cathode_pad, args.anode_pad),
        ("C", args.positive_pad, args.negative_pad),
    )
    for family, first, other in pairs:
        if first is None and other is None:
            continue
        if not refs or len(refs) != 1:
            raise ValueError("Select one footprint for pad overrides")
        (ref,) = refs
        if (args.ref or ref).rstrip("0123456789") != family or ref in polarity:
            raise ValueError("Conflicting polarity override")
        uid = pcb.attrs[pcb.parts[ref].key[2]]["Footprint"].body["value"]
        pins = [
            str(p.body["num"])
            for p in project.documents[uid][0].of("PAD")
            if p.body["num"]
        ]
        if (
            len(pins) != 2
            or len(set(pins)) != 2
            or (other is not None and other not in pins)
            or first == other
        ):
            raise ValueError("Expected distinct terminals")
        polarity[ref] = (
            first if first is not None else next(i for i in pins if i != other)
        )
    if args.ref is not None and not re.fullmatch("[A-Za-z]+[0-9]+", args.ref):
        raise ValueError("Invalid classification reference")
    return refs


def dispatch(args):
    if args.command == "pcb":
        project = Project.read(args.path)
        edit = clean(project, _read(args.receipt), layers=_keys(args.layers.split(",")))
        if args.apply:
            return _copy(project, edit, args.apply, args)
        return edit.preview()
    file = args.path or args.file
    if file is None:
        files = list(Path.cwd().glob("*.eprj3"))
        if len(files) != 1:
            raise ValueError("Select one .eprj3")
        file = files[0]
    project = Project.read(file)
    if args.init_config:
        bound_board(args, None)
        if (
            args.dry_run
            or args.output
            or args.write_board
            or args.footprint
            or args.library
        ):
            raise ValueError("Initialize config separately")
        path = args.config or Path("vdoc.jsonc")
        publish(
            path,
            (
                "// Select virtual layers and verified polarity pads.\n"
                + json.dumps(TEMPLATE, indent=2)
                + "\n"
            ).encode(),
            project.manifest.parent,
        )
        return {"config": str(path)}
    if args.doc is not None:
        boards = [
            board.uuid
            for board in project.boards.values()
            for d in board.pcbs
            if args.doc in (Path(d.atoms[0].path).name, Path(d.atoms[0].path).stem)
        ]
        if len(boards) != 1:
            raise ValueError("Select one PCB")
        args.board = boards[0]
    bound_board(args, project, client_for_copy=True)
    if args.library and not args.footprint:
        raise ValueError("Choose --footprint REF with --library")
    if (args.footprint or args.write_board) and args.filter is not None:
        raise ValueError("Filtered views only support external output")
    cfg = _config(file, args.config)
    keys = _keys(
        [k.strip() for group in args.layers for k in group.split(",")]
        if args.layers
        else cfg["layers"]
    )
    if args.outlines_only:
        keys = ["ASSEMBLY_OUTLINES_TOP", "ASSEMBLY_OUTLINES_BOTTOM"]
    plans = {"basis": None}
    for path in args.plan:
        plan = _read(path)
        if (
            not isinstance(plan, dict)
            or set(plan) != {"name", "parts"}
            or not isinstance(plan["name"], str)
            or not plan["name"].strip()
            or not isinstance(plan["parts"], dict)
        ):
            raise ValueError("Invalid variant")
        if plan["name"] in plans:
            raise ValueError("Duplicate variant")
        plans[plan["name"]] = plan
    if len(plans) > 2 and not args.variant:
        raise ValueError("Select --variant")
    plan = plans[args.variant if args.variant is not None else next(reversed(plans))]
    polarity = _read(args.polarity) if args.polarity else dict(cfg["polarity"])
    if not isinstance(polarity, dict):
        raise TypeError("Expected polarity map")
    refs = _selection(project, args, polarity)
    view = virtual_view(
        project,
        args.board,
        plan=plan,
        polarity=polarity,
        references=refs,
        classification=args.ref,
        pin1_pad=args.pin1_pad,
    )
    result = {
        "schema": "easyeda-vdoc/1",
        "source": project.digest,
        "diagnostics": view.diagnostics,
        "layers": {key: len(view.layers[key]) for key in keys},
        "variant": plan["name"] if plan else None,
    }
    if args.json:
        result["sources"] = {k: [item.source for item in view.layers[k]] for k in keys}
    edit = None
    if args.write_board or args.footprint:
        selected = [
            key
            for key in keys
            if not (key == "CUTOUTS" and args.footprint and len(keys) == len(KEYS))
        ]
        edit = bake(project, args.board, view, selected, footprint=args.footprint)
    if args.dry_run:
        if edit:
            result.update(edit.preview())
        return {**result, "dry_run": True}
    dest = args.output
    if not dest or os.path.lexists(dest) or ".." in dest.parts:
        raise ValueError("Choose a new output directory")
    parent = outside_project(dest.parent, project.manifest.parent)
    with TemporaryDirectory(dir=parent) as temp:
        stage = Path(temp) / "output"
        (stage / "layers").mkdir(parents=True)
        for key in keys:
            svg = write_svg_board(
                view, [key], clip_to_outline=False, clip_holes_from_copper=False
            )
            (stage / "layers" / (key + ".svg")).write_text(
                svg, encoding="utf-8", newline=""
            )
        if edit:
            result.update(_copy(project, edit, stage / "project", args, parent))
            if args.library:
                from easyeda_powertoys.library import Library, load_bundle

                candidate = Project.read(stage / "project" / project.manifest.name)
                Library(candidate).extract(stage / "library")
                report = load_bundle(stage / "library")
                if report["project_sha256"] != candidate.digest:
                    raise ValueError("Stale extracted footprint")
                result["library"] = "library/library.json"
        (stage / "vdoc.json").write_text(
            json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        if Project.read(project.manifest).digest != project.digest:
            raise ValueError("Source changed during drawing")
        publish_directory(stage, dest)
    return result
