"""Workflow for STEP fixture, board and binary glTF exports."""

import base64
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.transaction import publish_directory


def register(commands):
    for name, help_text in [
        ("step", "Export a faceted STEP board assembly."),
        ("glb", "Export a binary glTF board with textures or layer geometry."),
        ("pcb-layer-step", "Export a single copper layer fixture as STEP."),
    ]:
        parser = commands.add_parser(name, help=help_text, allow_abbrev=False)
        source = parser.add_mutually_exclusive_group()
        source.add_argument("file", type=Path, nargs="?")
        source.add_argument("--path", type=Path)
        parser.add_argument(
            "-o", "--output", "--out", type=Path, default=Path("output") / name
        )
        parser.add_argument("--board", "--doc", "--pcbdoc", help="Board UUID")
        parser.add_argument("--config", type=Path)
        parser.add_argument(
            "--no-color", action="store_true", help="JSON output is always plain text"
        )
        parser.add_argument(
            "--arc-segments", type=int, help="Segments per full circle, 8 to 512"
        )

        def off(flag, key, parser=parser):
            parser.add_argument(
                "--" + flag, dest=key, action="store_false", default=None
            )

        def switch(key, parser=parser):
            group = parser.add_mutually_exclusive_group()
            flag = key.replace("_", "-")
            group.add_argument("--" + flag, dest=key, action="store_true", default=None)
            group.add_argument(
                "--no-" + flag, dest=key, action="store_false", default=None
            )

        if name == "pcb-layer-step":
            parser.add_argument("--init-config", action="store_true")
            parser.add_argument("--force-config", action="store_true")
            parser.add_argument(
                "--layer", help="TOP, BOTTOM, F.Cu, B.Cu or native copper layer ID"
            )
            for key in (
                "thickness-mm",
                "z-mm",
                "outline-width-mm",
                "drill-overlay-thickness-mm",
                "drill-minimum-diameter-mm",
                "drill-ring-width-mm",
            ):
                parser.add_argument("--" + key, type=float)
            for key in (
                "copper",
                "outline",
                "board-cutout",
                "drill-hole",
                "drill-plated-hole",
                "drill-non-plated-hole",
            ):
                parser.add_argument("--" + key + "-color", metavar="#RRGGBB")
            off("outline-only", "include_copper")
            off("no-board-outline", "include_board_outline")
            off("no-board-cutouts", "include_board_cutouts")
            off("no-fuse", "fuse_copper")
            off("exclude-poured-polygons", "copper_polygons")
            group = parser.add_mutually_exclusive_group()
            group.add_argument(
                "--no-hole-cuts",
                dest="drill_hole_mode",
                action="store_const",
                const="none",
            )
            group.add_argument(
                "--drill-hole-mode", choices=["auto", "cut", "none", "overlay"]
            )
            parser.add_argument("--max-boolean-drill-cuts", type=int)
            parser.add_argument("--drill-hole-shape", choices=["solid", "ring"])
            parser.add_argument("--drill-plated-ring-shape", choices=["annulus", "pad"])
            continue
        parser.add_argument("--write-config", type=Path)
        parser.add_argument("--variant", type=Path, help="External assembly plan JSON")
        parser.add_argument(
            "--models", type=Path, help="Revision and SHA-256 bound OBJ map"
        )
        parser.add_argument("--require-models", action="store_true", default=None)
        parser.add_argument("--embedded-only", action="store_true", default=None)
        parser.add_argument(
            "--exclude-component-model",
            dest="exclude_component_models",
            action="append",
        )
        parser.add_argument("--drills", choices=["cut", "none"])
        parser.add_argument("--mask-color", metavar="#RRGGBB")
        parser.add_argument("--mask-opacity", type=float)
        for key in ["via_barrels", "designators", "inner_copper"]:
            switch(key)
        for key in [
            "outer_copper",
            "component_copper",
            "board_copper",
            "copper_polygons",
            "silkscreen",
            "footprint_graphics",
            "board_graphics",
            "component_models",
        ]:
            off("no-" + key.replace("_", "-"), key)
        if name == "step":
            parser.add_argument("--step-schema", choices=["ap214", "ap242"])
        else:
            switch("html")
            parser.add_argument(
                "--compression",
                choices=["plain", "draco"],
                help="Draco requests return a diagnostic",
            )
            parser.add_argument("--surface-mode", choices=["texture", "geometry"])
            group = parser.add_mutually_exclusive_group()
            group.add_argument("--texture-ppm", type=float)
            group.add_argument("--texture-ppi", type=float)
            parser.add_argument("--texture-max-size", type=int)
            parser.add_argument("--metadata", choices=["minimal", "component"])


def _read(p):
    raw = re.sub(
        r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/',
        lambda m: m[0] if m[0].startswith('"') else " ",
        p.read_text(encoding="utf8"),
        flags=re.DOTALL,
    )
    data = decode(raw)
    if (
        not isinstance(data, dict)
        or data.pop("schema", "easyeda.solid.v1") != "easyeda.solid.v1"
    ):
        raise ValueError("Invalid model configuration")
    return data


def dispatch(args):
    from dataclasses import fields

    from easyeda_powertoys.fab.solid import Options, export_model

    kind = args.command
    fixture = kind == "pcb-layer-step"
    name = "pcb-layer-step.jsonc" if fixture else "board-3d.jsonc"
    template = getattr(args, "write_config", None)
    if getattr(args, "init_config", False):
        template = args.config or Path(name)
    if getattr(args, "force_config", False) and not getattr(args, "init_config", False):
        raise ValueError("Use --force-config with --init-config")
    if template:
        data = {"schema": "easyeda.solid.v1"}
        if fixture:
            data.update(
                layer="BOTTOM", thickness_mm=0.035, z_mm=0.0, drill_hole_mode="cut"
            )
        else:
            data.update(
                drills="cut",
                surface_mode="texture",
                texture_ppm=40,
                mask_opacity=0.85,
                component_models=True,
            )
        if template.is_symlink() or (
            getattr(args, "force_config", False) and template.suffix != ".jsonc"
        ):
            raise ValueError("Invalid config destination")
        if getattr(args, "force_config", False) and template.exists():
            _read(template)
            if decode(template.read_text())["schema"] != "easyeda.solid.v1":
                raise ValueError("Not an exported template")
            with TemporaryDirectory(dir=template.parent) as d:
                f = Path(d) / name
                f.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
                os.replace(f, template)
        else:
            with template.open("x", encoding="utf8") as stream:
                json.dump(data, stream, indent=2)
        return data
    path = args.path or args.file
    if not path:
        (path,) = Path().glob("*.eprj3")
    project = Project.read(path)
    config = args.config or path.with_name(name)
    opts = _read(config) if args.config or config.exists() else {}
    opts.setdefault("designators", kind == "glb")
    for field in fields(Options):
        val = getattr(args, field.name, None)
        if val is not None:
            opts[field.name] = val
    if getattr(args, "html", None) is not None:
        opts["html_viewer"] = args.html
    if getattr(args, "texture_ppi", None) is not None:
        if not 25 <= args.texture_ppi <= 12700:
            raise ValueError("Invalid texture density")
        opts["texture_ppm"] = args.texture_ppi / 25.4
    if getattr(args, "texture_ppm", None) is not None and args.texture_ppm < 1:
        raise ValueError("Invalid texture density")
    variant = (
        decode(args.variant.read_text(encoding="utf8"))
        if getattr(args, "variant", None)
        else None
    )
    if getattr(args, "variant", None) and variant is None:
        raise ValueError("Invalid assembly plan")
    options = Options(**opts)
    dest = args.output.absolute()
    if (
        ".." in args.output.parts
        or not args.output.name
        or dest.resolve().is_relative_to(project.manifest.parent.resolve())
    ):
        raise ValueError("Choose a new output directory outside the project")
    if os.path.lexists(dest):
        raise FileExistsError(str(dest))
    data, manifest = export_model(
        project,
        kind,
        board=args.board,
        models=getattr(args, "models", None),
        variant=variant,
        options=options,
    )
    base = path.stem + ("-" + manifest["layer"] if fixture else "")
    files = {base + (".glb" if kind == "glb" else ".step"): data}
    if kind == "glb" and options.html_viewer:
        from easyeda_powertoys.fab import solid

        viewer = Path(solid.__file__).with_name("viewer.html").read_bytes()
        files[base + ".html"] = viewer.replace(b"__GLB__", base64.b64encode(data))
    fname = base + ".json"
    manifest["files"] = sorted([*files, fname])
    files[fname] = (
        json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    ).encode()
    dest.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=dest.parent) as folder:
        stage = Path(folder) / "solid"
        stage.mkdir()
        for name, content in files.items():
            with (stage / name).open("xb") as stream:
                stream.write(content)
        publish_directory(stage, dest)
    return manifest
