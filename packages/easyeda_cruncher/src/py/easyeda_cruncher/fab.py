"""Generate independent files from a saved revision. Never authorize production here."""

import hashlib
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys import Project
from easyeda_powertoys.assembly import (
    BOM_FIELDS,
    PNP_FIELDS,
    bom_rows,
    placement_rows,
    read_assembly,
)
from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.fab import FabView
from easyeda_powertoys.fab.films import (
    Layer,
    artwork_layers,
    write_excellon,
    write_gerber,
)
from easyeda_powertoys.fab.ipc2581 import write_ipc2581
from easyeda_powertoys.fab.svg import write_svg_board
from easyeda_powertoys.fab.virtual import KEYS, virtual_view
from easyeda_powertoys.stackup import Stackup

from .assembly import _encode, _json, _plans, _publish, _safe_name
from .pcb_svg import _names
from .workstation import bind_parser, bound_board

DEFAULTS = {
    "gerbers": {
        "enabled": True,
        "x2_attributes": True,
        "datum": "user",
        "profile": True,
        "virtual_layers": [],
    },
    "nc_drill": {"enabled": True, "datum": "user"},
    "ipc2581": {"enabled": False, "virtual_layers": []},
    "micro_step": {
        "enabled": False,
        "layers": ["TOP"],
        "include_board_outline": True,
        "include_cutouts": True,
        "include_drills": True,
    },
    "pnp": {"enabled": False, "units": "mm"},
    "bom": {"enabled": False},
}


def register(commands):
    cli = commands.add_parser(
        "fab",
        aliases=["gerbz", "ipc2581"],
        help="Independent Gerber, Excellon and IPC-2581B.",
        allow_abbrev=False,
    )
    source = cli.add_mutually_exclusive_group()
    source.add_argument("file", nargs="?", type=Path)
    source.add_argument("--path", type=Path)
    bind_parser(cli)
    cli.add_argument("--board", "--doc", "--pcbdoc")
    cli.add_argument("-o", "--output", "--out", type=Path, default=Path("output/fab"))
    cli.add_argument("--stem")
    cli.add_argument("--layers", help="Comma-separated Gerber layer keys")
    cli.add_argument("--config", type=Path)
    cli.add_argument(
        "--init-config",
        action="store_true",
        help="Create a new fab.jsonc or --config file and exit",
    )
    cli.add_argument(
        "--examples", type=int, help="Limit stdout diagnostic examples per message"
    )
    cli.add_argument(
        "--micro-step",
        action="store_true",
        help="Export a single copper layer STEP fixture",
    )
    virtual = cli.add_mutually_exclusive_group()
    virtual.add_argument(
        "--virtual-layers",
        help="Comma-separated virtual keys or all, for Gerber and IPC",
    )
    virtual.add_argument(
        "--no-virtual-layers",
        action="store_true",
        help="Suppress configured virtual layers",
    )
    cli.add_argument("--plan", type=Path, action="append", default=[])
    cli.add_argument("--variant")
    cli.set_defaults(all_variants=False)
    cli.add_argument(
        "--readback", type=Path, help="Pro report with PCB identity and stackup"
    )
    cli.add_argument("--gerbers", action="store_true")
    cli.add_argument(
        "--no-gerbers",
        action="store_true",
        help="Disable Gerber and implied drill files, including when --gerbers is set.",
    )
    switch = cli.add_mutually_exclusive_group()
    switch.add_argument("--drill", action="store_true")
    switch.add_argument("--no-drill", action="store_true")
    for key in (
        "all",
        "x1",
        "ipc2581",
        "bom",
        "pnp",
        "svg",
        "layer-svgs",
        "no-silk",
        "aux-origin",
        "dry-run",
        "no-color",
    ):
        cli.add_argument("--" + key, action="store_true")
    cli.add_argument(
        "--verify",
        action="store_true",
        help="Compare all generated files in an existing output",
    )
    cli.add_argument(
        "--diagnostic",
        action="store_true",
        help="Allow incomplete artwork for diagnosis only",
    )


def _config(file, path):
    custom = {}
    if path or (file.parent / "fab.jsonc").exists():
        text = (path or file.parent / "fab.jsonc").read_text(encoding="utf-8-sig")
        clean = re.sub(
            r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/',
            lambda m: m[0] if m[0].startswith('"') else " ",
            text,
            flags=re.DOTALL,
        )
        custom = decode(clean)
    if (
        not isinstance(custom, dict)
        or custom.pop("schema", "easyeda.fab.v1") != "easyeda.fab.v1"
        or custom.keys() - DEFAULTS.keys()
    ):
        raise ValueError("Invalid fab configuration")
    cfg = {}
    for key, values in DEFAULTS.items():
        overrides = custom.get(key, {})
        if not isinstance(overrides, dict) or any(
            k not in values or type(v) != type(values[k]) for k, v in overrides.items()
        ):
            raise ValueError(f"Invalid fab setting {key}")
        cfg[key] = values | overrides
    if any(
        cfg[k]["datum"] not in ("user", "absolute") for k in ("gerbers", "nc_drill")
    ) or cfg["pnp"]["units"] not in ("mm", "mils"):
        raise ValueError("Invalid datum or units")
    for section in ("gerbers", "ipc2581"):
        _virtual_keys(cfg[section]["virtual_layers"])
    layers = cfg["micro_step"]["layers"]
    if len(layers) != 1 or not isinstance(layers[0], str) or not layers[0].strip():
        raise ValueError("Select one Micro-STEP copper layer")
    return cfg


def _virtual_keys(keys):
    if any(k not in KEYS for k in keys) or len(keys) != len(set(keys)):
        raise ValueError("Expected distinct virtual layer keys")
    return keys


def _init_config(args, file):
    if args.dry_run or args.verify:
        raise ValueError("Choose --init-config separately")
    path = args.config or Path("fab.jsonc")
    parent = path.parent.resolve(strict=True)
    if (file and parent.is_relative_to(file.resolve(strict=True).parent)) or any(
        any(root.glob("*.eprj3")) for root in (parent, *parent.parents)
    ):
        raise ValueError("Choose a config outside the project")
    cfg = {"schema": "easyeda.fab.v1", **DEFAULTS}
    with TemporaryDirectory(dir=parent) as folder:
        stage = Path(folder) / "fab.jsonc"
        stage.write_bytes(_json(cfg))
        os.link(stage, parent / path.name)
    return cfg


def _examples(report, limit):
    if limit is None:
        return report
    counts = {}
    examples = []
    for diagnostic in report["diagnostics"]:
        message = diagnostic.split(": ", 1)[-1]
        counts[message] = counts.get(message, 0) + 1
        if counts[message] <= limit:
            examples.append(diagnostic)
    return {**report, "diagnostics": examples, "diagnostic_counts": counts}


def dispatch(args):
    file = args.path or args.file
    if args.examples is not None and args.examples < 0:
        raise ValueError("Expected a nonnegative example count")
    if args.init_config:
        bound_board(args, None)
        return _init_config(args, file)
    if file is None:
        (file,) = Path.cwd().glob("*.eprj3")
    cfg = _config(file, args.config)
    project = Project.read(file)
    bound_board(args, project)
    board = project.board(args.board)
    view = FabView.from_project(project, board.uuid, diagnostic=args.diagnostic)
    micro = cfg["micro_step"]
    want_micro = (
        args.micro_step or micro["enabled"] or (args.all and not args.diagnostic)
    )
    if view.diagnostics and (not args.diagnostic or want_micro):
        raise ValueError("Unresolved artwork: " + view.diagnostics[0])
    readback = decode(args.readback.read_bytes()) if args.readback else None
    if readback is not None and (
        readback["pcb"] != board.pcb.uuid or readback["board"] != board.title
    ):
        raise ValueError("Stackup readback target mismatch")
    stack = Stackup.read(
        [(a.header, a.body) for a in board.pcb.atoms],
        readback["stackup"] if readback else None,
    )
    layers = artwork_layers(view, stack.layers)
    parts = read_assembly(project, board.uuid)
    ((variant, parts),) = _plans(args, parts, {}).items()
    stem = _safe_name(args.stem if args.stem is not None else file.stem)
    files = {}
    gerbers = cfg["gerbers"]
    drill = cfg["nc_drill"]

    def origin(section):
        return view.origin if args.aux_origin or section["datum"] == "user" else (0, 0)

    def enabled(section):
        if args.all or args.gerbers or args.command == "gerbz":
            return True
        return args.command != "ipc2581" and section["enabled"]

    selected = _names(args.layers) if args.layers is not None else None
    want_gerber = not args.no_gerbers and enabled(gerbers)
    want_ipc = (
        args.ipc2581
        or args.all
        or args.command == "ipc2581"
        or cfg["ipc2581"]["enabled"]
    )
    if args.virtual_layers is not None and not (want_gerber or want_ipc):
        raise ValueError("Virtual layers require Gerber or IPC output")

    def drawings(section, active):
        if not active or args.no_virtual_layers:
            return []
        if args.virtual_layers is None:
            return cfg[section]["virtual_layers"]
        if args.virtual_layers == "all":
            return KEYS
        return _virtual_keys(_names(args.virtual_layers))

    gerber_keys = drawings("gerbers", want_gerber)
    ipc_keys = drawings("ipc2581", want_ipc)
    virtual_counts = {}
    if gerber_keys or ipc_keys:
        plan = (
            None
            if variant == "basis"
            else {"name": variant, "parts": {p.ref: {"fit": p.fit} for p in parts}}
        )
        drawing = virtual_view(project, board.uuid, plan=plan)
        view.diagnostics.extend(
            d for d in drawing.diagnostics if d not in view.diagnostics
        )
        for key in KEYS:
            if key not in gerber_keys and key not in ipc_keys:
                continue
            items = drawing.layers[key]
            virtual_counts[key] = len(items)
            if not items:
                continue
            if key in gerber_keys:
                layer = Layer(key, "gbr", "Other," + key, "DOCUMENT", "ALL")
                files[f"gerbers/{stem}__{key}.gbr"] = write_gerber(
                    drawing,
                    layer,
                    x2=not args.x1 and gerbers["x2_attributes"],
                    origin=origin(gerbers),
                    updated_ms=board.pcb.atoms[0].body.get("updateTime"),
                ).encode()
            if key in ipc_keys:
                view.layers[key] = items
    if want_gerber:
        targets = [
            l
            for l in layers
            if (not args.no_silk or l.role != "SILKSCREEN")
            and (gerbers["profile"] or l.key != "BOARD_OUTLINE")
        ]
        if selected and set(selected) - {l.key for l in targets}:
            raise ValueError("Unknown or disabled Gerber layer")
        for layer in targets:
            if selected and layer.key not in selected:
                continue
            data = write_gerber(
                view,
                layer,
                x2=not args.x1 and gerbers["x2_attributes"],
                origin=origin(gerbers),
                updated_ms=board.pcb.atoms[0].body.get("updateTime"),
            )
            files[f"gerbers/{stem}.{layer.extension}"] = data.encode()
    elif selected:
        raise ValueError("Layer selection needs Gerber output")
    if args.drill or (not args.no_drill and not args.no_gerbers and enabled(drill)):
        for kind, data in write_excellon(view, origin=origin(drill)).items():
            files[f"gerbers/{stem}-{kind}.drl"] = data.encode()
    if want_micro:
        from easyeda_powertoys.fab.solid import Options, export_model
        from shapely.errors import GEOSException

        options = Options(
            layer=micro["layers"][0],
            include_board_outline=micro["include_board_outline"],
            include_board_cutouts=micro["include_cutouts"],
            drill_hole_mode="overlay" if micro["include_drills"] else "none",
        )
        try:
            data, model = export_model(
                project, "pcb-layer-step", board=board.uuid, options=options
            )
        except (GEOSException, ArithmeticError) as error:
            raise ValueError(f"Invalid Micro-STEP geometry: {error}") from error
        files[f"step/{stem}__micro.step"] = data
    if want_ipc:
        updated = board.pcb.atoms[0].body["updateTime"]
        files[f"ipc2581/{stem}.cvg"] = write_ipc2581(
            view, stack, parts, updated, origin=origin(gerbers)
        )
    if args.pnp or args.all or cfg["pnp"]["enabled"]:
        files[f"assembly/{stem}_pnp.csv"] = _encode(
            "csv", placement_rows(parts, units=cfg["pnp"]["units"]), PNP_FIELDS
        )
    if args.bom or args.all or cfg["bom"]["enabled"]:
        files[f"assembly/{stem}_bom.csv"] = _encode(
            "csv", bom_rows(parts, grouped=True), BOM_FIELDS
        )
    keys = [l.key for l in layers if not args.no_silk or l.role != "SILKSCREEN"]
    if args.svg or args.all:
        files[f"svg/{stem}.svg"] = write_svg_board(view, keys).encode()
    if args.layer_svgs or args.all:
        for key in keys:
            files[f"svg/{stem}_{key}.svg"] = write_svg_board(view, [key]).encode()
    if not files:
        raise ValueError("No fabrication output selected")
    report = {
        "schema": "easyeda.fab.v1",
        "status": "diagnostic" if args.diagnostic else "generated",
        "sha256": project.digest,
        "board": board.uuid,
        "variant": variant,
        "fit": {p.ref: p.fit for p in parts},
        "stack": list(stack.layers),
        "diagnostics": view.diagnostics,
        "items": {k: len(v) for k, v in view.layers.items()},
        "files": {k: hashlib.sha256(v).hexdigest() for k, v in sorted(files.items())},
    }
    if virtual_counts:
        report["virtual_layers"] = virtual_counts
    if want_micro:
        report["micro_step"] = {
            key: model[key] for key in ("layer", "holes", "slots", "step_schema")
        }
    files[f"{stem}.fab-report.json"] = _json(report)
    if args.verify:
        if args.dry_run:
            raise ValueError("Choose verification or dry run")
        paths = list(args.output.rglob("*"))
        if (
            args.output.is_symlink()
            or any(p.is_symlink() for p in paths)
            or {p.relative_to(args.output).as_posix() for p in paths if not p.is_dir()}
            != files.keys()
            or any((args.output / k).read_bytes() != data for k, data in files.items())
        ):
            raise ValueError("Fabrication output differs")
    elif not args.dry_run:
        _publish(args.output, files, project.manifest.parent)
    return _examples(report, args.examples)
