"""Offline PCB drawing and publication outside the saved project."""

import math
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.fab import FabView
from easyeda_powertoys.fab.svg import write_svg_board
from easyeda_powertoys.transaction import publish_directory

from .workstation import bind_parser, bound_board


def register(commands):
    cli = commands.add_parser(
        "pcb-svg",
        help="Draw saved manufacturing layers and composed board views.",
        allow_abbrev=False,
    )
    from . import toon

    bind_parser(cli)
    toon.register(commands, cli)
    source = cli.add_mutually_exclusive_group()
    source.add_argument("file", nargs="?", type=Path)
    source.add_argument("--path", type=Path)
    cli.add_argument("--board", "--doc", "--pcbdoc", help="Board UUID")
    cli.add_argument(
        "-o",
        "--output",
        "--out",
        type=Path,
        default=Path("output/pcb-svg"),
        help="New output directory outside the project",
    )
    cli.add_argument(
        "--views", "--pcb-views", help="Comma-separated names, layers, all or none"
    )
    cli.add_argument("--layers", "--pcb-layers", help="Comma-separated layer keys")
    cli.add_argument("--scale", "--pcb-svg-scale", type=float)
    cli.add_argument(
        "--size-unit", "--pcb-svg-size-unit", choices=["", "mm", "px", "mil", "in"]
    )
    cli.add_argument("--config", type=Path, help="Explicit JSON or JSONC view config")
    cli.add_argument("--no-color", action="store_true", help="Output is always JSON")


def _config(path, explicit):
    for p in (
        [explicit]
        if explicit
        else [path.with_suffix(".pcb.svg.config"), path.parent / "pcb.svg.config"]
    ):
        if explicit or p.exists():
            text = p.read_text(encoding="utf8")
            text = re.sub(
                r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/',
                lambda m: m[0] if m[0].startswith('"') else " ",
                text,
                flags=re.DOTALL,
            )
            config = decode(text)
            if (
                not isinstance(config, dict)
                or config.keys() - {"global", "views", "schema", "variants"}
                or config.get("schema", "easyeda.pcb-svg.v1") != "easyeda.pcb-svg.v1"
            ):
                raise ValueError("Invalid pcb-svg configuration")
            return config
    return {}


def _names(raw):
    names = [n.strip() for n in raw.split(",")]
    if len(set(names)) != len(names) or "" in names:
        raise ValueError("Expected distinct names")
    return names


def _jobs(args, view, config):
    options = dict(config.get("global", {}))
    mirror = options.pop("mirror_bottom_view", True)
    canvas = options.pop("canvas", {})
    opts = {
        "scale": options.pop("svg_scale", 10),
        "size_unit": options.pop("svg_size_unit", ""),
        "margin_mm": canvas.get("margin_mm", 1),
        **options,
    }
    if args.scale is not None:
        opts["scale"] = args.scale
    if args.size_unit is not None:
        opts["size_unit"] = args.size_unit
    if (
        not math.isfinite(opts["scale"])
        or not isinstance(mirror, bool)
        or canvas.keys() - {"margin_mm"}
    ):
        raise ValueError("Invalid global settings")
    defaults = [
        {
            "name": f"{s}_assy_view",
            "layers": [
                "BOARD_SUBSTRATE",
                s.upper(),
                "SOLDERMASK_FILM_" + s.upper(),
                prefix + "_SILK",
                prefix + "_ASSEMBLY",
                "DRILLS",
                "SLOTS",
                "BOARD_OUTLINE",
            ],
            "mirror": s == "bottom" and mirror,
        }
        for s, prefix in (("top", "TOP"), ("bottom", "BOT"))
    ]
    views = config.get("views", defaults)
    names = (
        _names(args.views)
        if args.views is not None
        else (["layers"] if args.layers is not None else [v["name"] for v in views])
    )
    used = set()
    for v in views:
        name = v["name"]
        if (
            not re.fullmatch("[a-zA-Z0-9_-]+", name)
            or name in used
            or name in ("all", "layers", "none")
            or v.keys() - {"name", "layers", "mirror", "enabled", "styles"}
            or type(v.get("enabled", True)) != bool
            or not isinstance(v.get("styles", {}), dict)
            or not isinstance(v["layers"], list)
            or not isinstance(v.get("mirror", False), bool)
        ):
            raise ValueError(f"Invalid view {name}")
        used.add(name)
        if v.get("enabled", True) and ("all" in names or name in names):
            yield (
                "views/" + name,
                v["layers"],
                opts
                | {
                    "mirror": v.get("mirror", False),
                    "styles": opts.get("styles", {}) | v.get("styles", {}),
                },
            )
    if set(names) - used - {"all", "layers", "none"} or (
        "none" in names and len(names) != 1
    ):
        raise ValueError("Unknown or conflicting view selection")
    if "all" in names or "layers" in names:
        for key in (
            _names(args.layers)
            if args.layers is not None
            else sorted(k for k, v in view.layers.items() if v)
        ):
            yield "layers/" + key, [key], opts


def dispatch(args):
    from . import toon

    if args.write_config:
        bound_board(args, None)
        return toon.template(args)
    path = args.path or args.file
    if not path:
        (path,) = Path().glob("*.eprj3")
    project = Project.read(path)
    bound_board(args, project)
    if args.command == "toon":
        preset = args.config or path.with_name("toon.config")
        config = _config(path, preset) if args.config or preset.exists() else {}
    else:
        config = _config(path, args.config)
    if toon.requested(args, config):
        return toon.dispatch(args, project, config)
    view = FabView.from_project(project, args.board)
    images = {}
    for name, layers, options in _jobs(args, view, config):
        if not re.fullmatch("(views|layers)/[a-zA-Z0-9_-]+", name):
            raise ValueError("Invalid image name")
        images[name + ".svg"] = write_svg_board(view, layers, **options)
    result = {
        "sha256": project.digest,
        "layers": {k: len(v) for k, v in view.layers.items()},
        "diagnostics": view.diagnostics,
        "files": sorted(images),
    }
    if not images:
        if args.views != "none":
            raise ValueError("No images selected")
        return result
    publish_images(args, project, images)
    return result


def publish_images(args, project, images):
    if ".." in args.output.parts or not args.output.name:
        raise ValueError("Unsafe output directory")
    dest = args.output.absolute()
    if dest.resolve().is_relative_to(project.manifest.parent.resolve()):
        raise ValueError("Choose output outside the project")
    dest.parent.mkdir(exist_ok=True, parents=True)
    if os.path.lexists(dest):
        raise FileExistsError(str(dest))
    with TemporaryDirectory(dir=dest.parent) as directory:
        stage = Path(directory) / "images"
        for name, svg in images.items():
            out = stage / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("x", encoding="utf8") as stream:
                stream.write(svg)
        publish_directory(stage, dest)
