"""Illustrated assembly views and the shared numeric projection cache."""

import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.fab import illustration as art
from easyeda_powertoys.fab.svg import write_svg_board
from easyeda_powertoys.fab.virtual import KEYS

from .output import publish


def register(commands, pcb):
    toon = commands.add_parser(
        "toon",
        allow_abbrev=False,
        help="Draw shaded PCB illustrations of saved assemblies.",
    )
    from .workstation import bind_parser

    bind_parser(toon)
    source = toon.add_mutually_exclusive_group()
    source.add_argument("file", type=Path, nargs="?")
    source.add_argument("--path", type=Path)
    toon.add_argument("--board", "--doc", "--pcbdoc", help="Board UUID")
    toon.add_argument("-o", "--output", "--out", type=Path, default=Path("output/toon"))
    toon.add_argument("--config", type=Path)
    toon.add_argument(
        "--write-config", type=Path, help="Write a new template and exit."
    )
    toon.add_argument("--side", choices=["top", "bottom", "both"])
    toon.add_argument("--footprint", metavar="REF")
    toon.add_argument("--no-color", action="store_true", help="Output is always JSON")
    toon.set_defaults(views=None, layers=None, scale=None, size_unit=None)
    pcb.set_defaults(write_config=None, footprint=None, side=None)
    pcb.add_argument(
        "--clean-output",
        action="store_true",
        help="Require a fresh destination, as by default.",
    )
    for parser in (toon, pcb):
        parser.add_argument(
            "--assembly", action="store_true", help="Overlay fitted designators."
        )
        theme = parser.add_mutually_exclusive_group()
        theme.add_argument("--theme", choices=list(art.THEMES))
        theme.add_argument("--soldermask-color", metavar="auto|#RRGGBB")
        variant = parser.add_mutually_exclusive_group()
        variant.add_argument(
            "--variant", "--plan", help="External assembly plan JSON or configured name"
        )
        variant.add_argument(
            "--all-variants",
            action="store_true",
            help="Render every named plan from config.variants",
        )
        parser.add_argument(
            "--models", type=Path, help="Revision and SHA-256 bound OBJ map"
        )
        parser.add_argument(
            "--embedded-only", action="store_true", help="Disable external OBJ assets"
        )
        parser.add_argument("--require-models", action="store_true")
        parser.add_argument(
            "--workers", type=int, choices=range(1, 65), default=4, metavar="1..64"
        )
        cache = parser.add_mutually_exclusive_group()
        cache.add_argument("--cache-dir", type=Path)
        cache.add_argument("--no-cache", action="store_true")
        parser.add_argument("--timings", type=Path)
        parser.add_argument("--font", choices=("Newstroke", "Newstroke Mono"))


def requested(a, config):
    return (
        a.command == "toon"
        or any(
            (
                a.theme,
                a.soldermask_color is not None,
                a.models,
                a.require_models,
                a.variant is not None,
                a.all_variants,
                a.assembly,
                a.timings,
                a.font,
                a.cache_dir,
                a.embedded_only,
            )
        )
        or any(
            k in art.PROJECTIONS or k in KEYS or k == "VIRTUAL_CUTOUTS"
            for layer_list in [[s.strip() for s in (a.layers or "").split(",")]]
            + [v["layers"] for v in config.get("views", [])]
            for k in layer_list
        )
    )


def _json(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _styles(table, *, local):
    for key, indexes in (
        ("soldermask_film", ("SOLDERMASK_FILM_TOP", "SOLDERMASK_FILM_BOTTOM")),
        (
            "assembly_designators",
            ("ASSEMBLY_DESIGNATORS_TOP", "ASSEMBLY_DESIGNATORS_BOTTOM"),
        ),
    ):
        if key not in table:
            continue
        style = dict(table.pop(key))
        if key == "assembly_designators" and not local and "font_family" in style:
            table[key] = {"font_family": style.pop("font_family")}
        if style.keys() - {"color", "opacity"}:
            raise ValueError(f"Unsupported {key} style")
        if style:
            for k in indexes:
                table[k] = style | table.get(k, {})
    for k in ("assembly_hlr", "illustration"):
        if k in table:
            style = dict(table[k])
            opacity = style.pop("opacity", 1)
            if type(opacity) not in (float, int) or not 0 <= opacity <= 1:
                raise ValueError(f"Invalid opacity for {k}")
            art.Style(**style)


def _theme(args, config, saved):
    g = config.setdefault("global", {})
    styles = g.setdefault("styles", {})
    _styles(styles, local=False)
    for v in config.get("views", []):
        _styles(v.setdefault("styles", {}), local=True)
    if args.command == "toon":
        for k, c in {
            "BOARD_SUBSTRATE": "#B6A26B",
            "BOARD_OUTLINE": "#000000",
            "TOP": "#DFC951",
            "BOTTOM": "#DFC951",
        }.items():
            styles.setdefault(k, {"color": c})
        g.setdefault("clip_to_outline", False)
    for side, prefix in (("TOP", "TOP"), ("BOTTOM", "BOT")):
        m, s = "SOLDERMASK_FILM_" + side, prefix + "_SILK"
        override = args.theme or args.soldermask_color is not None
        for table in [
            styles,
            *[v["styles"] for v in config.get("views", []) if "styles" in v],
        ]:
            if table is not styles and m not in table and not override:
                continue
            color = (
                args.soldermask_color
                if args.soldermask_color is not None
                else table.get(m, {}).get("color", "auto")
            )
            mask, silk = art.palette(color, args.theme, saved)
            table.setdefault(m, {})["color"] = mask
            if override or table.get(s, {}).get("color", "contrast") == "contrast":
                table.setdefault(s, {})["color"] = silk
        styles.setdefault("ASSEMBLY_DESIGNATORS_" + side, {"color": "#FF3333"})


def _preset(args, config, saved=None):
    config.setdefault("schema", "easyeda.pcb-svg.v1")
    mirror = config.get("global", {}).get("mirror_bottom_view", True)
    config.setdefault(
        "views",
        [
            {
                "name": side.lower(),
                "mirror": side == "BOTTOM" and mirror,
                "layers": [
                    "BOARD_SUBSTRATE",
                    side,
                    "SOLDERMASK_FILM_" + side,
                    prefix + "_SILK",
                    "BOARD_CUTOUTS",
                    "BOARD_OUTLINE",
                    "DRILLS",
                    "SLOTS",
                    "ILLUSTRATION_" + side,
                ],
            }
            for side, prefix in (("TOP", "TOP"), ("BOTTOM", "BOT"))
        ],
    )
    _theme(args, config, saved)
    return config


def template(a):
    from .pcb_svg import _config

    config = _preset(a, _config(a.config, a.config) if a.config else {})
    path = a.write_config
    if (a.path or a.file) and path.resolve().is_relative_to(
        (a.path or a.file).resolve().parent
    ):
        raise ValueError("Write config outside the project")
    with TemporaryDirectory(dir=path.parent) as folder:
        staged = Path(folder) / "template"
        staged.write_text(
            json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf8",
        )
        os.link(staged, path)
    return config


def _plans(args, config):
    plans = config.get("variants", {})
    if not isinstance(plans, dict) or any(
        p.get("name") != name for name, p in plans.items()
    ):
        raise ValueError("Invalid named variant")
    if args.all_variants:
        if not plans:
            raise ValueError("No configured assembly variants")
        return [plans[name] for name in sorted(plans)]
    if args.variant is None:
        return [None]
    if args.variant in plans:
        return [plans[args.variant]]
    p = decode(Path(args.variant).read_text("utf8"))
    if not isinstance(p, dict) or not p:
        raise TypeError("Invalid assembly plan")
    return [p]


def _root(a, project):
    root = project.manifest.parent.resolve()
    dest = a.output.resolve()
    cache = None if a.no_cache else (a.cache_dir or dest.parent / ".ecr-cache")
    paths = [a.output] + ([cache] if cache else []) + ([a.timings] if a.timings else [])
    for n, path in enumerate(paths):
        if not path.name or ".." in path.parts or path.is_symlink():
            raise ValueError("Unsafe output or cache")
        p = path.resolve()
        for q in [root, *[x.resolve() for x in paths[:n]]]:
            if p.is_relative_to(q) or q.is_relative_to(p):
                raise ValueError("Separate project, output, timings and cache paths")
        if path != cache and os.path.lexists(path):
            raise FileExistsError(str(path))
    if cache and cache.exists() and not cache.is_dir():
        raise ValueError("Expected cache directory")
    if a.timings and not a.timings.parent.is_dir():
        raise ValueError("Timing report requires an existing parent")
    return cache


def _projection(cache, identity, side, groups, height):
    key = _sha(_json([*identity, side]))
    path = cache / (key + ".faces") if cache else None
    report = {"side": side, "key": key, "status": "miss" if cache else "disabled"}
    if path and os.path.lexists(path):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected a regular projection cache entry")
        raw = path.read_bytes()
        sig, _, data = raw.partition(b"\n")
        if sig == _sha(key.encode() + data).encode():
            try:
                faces = art.validate_faces(
                    decode(data.decode()), {g[0] for g in groups}
                )
                return faces, report | {"status": "hit"}
            except (ValueError, TypeError, KeyError, IndexError):
                pass
        report["status"] = "corrupt"
    faces = art.validate_faces(
        art.project_faces(groups, side, height), {g[0] for g in groups}
    )
    if path and report["status"] == "miss":
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = _json(faces)
        with TemporaryDirectory(dir=cache) as tmp:
            out = Path(tmp) / "projection"
            out.write_bytes(_sha(key.encode() + data).encode() + b"\n" + data)
            try:
                os.link(out, path)
            except FileExistsError:
                pass
    return faces, report


def _select(args, config, rows):
    if args.command != "toon":
        return
    wanted = {"TOP", "BOTTOM"} if args.side in (None, "both") else {args.side.upper()}
    if args.footprint is not None:
        if not args.footprint:
            raise ValueError("Expected footprint reference")
        side = rows[0]["side"].upper()
        if side not in wanted:
            raise ValueError("Footprint is outside requested --side")
        wanted = {side}
    selected = {}
    for v in config["views"]:
        if type(v.get("enabled", True)) != bool:
            raise ValueError("Expected boolean enabled")
        if not v.get("enabled", True):
            continue
        sides = {
            s
            for s in ("TOP", "BOTTOM")
            if v["name"].lower().replace("-", "_") in {s.lower(), "toon_" + s.lower()}
            or any(k.endswith("_" + s) for k in v["layers"])
        }
        if len(sides) != 1:
            raise ValueError("Expected exactly one side per toon view")
        side = sides.pop()
        if side in wanted:
            if side in selected:
                raise ValueError("Duplicate side in toon views")
            selected[side] = v["name"]
    if not selected or (args.side and set(selected) != wanted):
        raise ValueError("No enabled view for requested side")
    args.views = ",".join(selected.values())


def _render(args, project, config, plan, cache):
    from .pcb_svg import _jobs

    name = plan["name"] if plan else None
    if plan is not None and not re.fullmatch("[a-zA-Z0-9_-]+", name):
        raise ValueError("Invalid variant directory")
    embedded = args.embedded_only or os.getenv("ECR_EMBEDDED_MODELS_ONLY") == "1"
    models = None if embedded else args.models
    if models and models.suffix.lower() in (".stp", ".step"):
        raise ValueError(
            "Direct STEP projection is unavailable. Supply a SHA-256 bound OBJ map via --models."
        )
    model_hash = _sha(models.read_bytes()) if models else ""
    try:
        view, rows, groups, h = art.scene(
            project,
            args.board,
            plan=plan,
            models=models,
            embedded_only=embedded,
            require_models=args.require_models,
            footprint=args.footprint,
        )
    except ModuleNotFoundError as exc:
        raise ValueError("Install easyeda-powertoys[solid] for mesh projection") from exc
    if models and _sha(models.read_bytes()) != model_hash:
        raise ValueError("Model bindings changed during rendering")
    _select(args, config, rows)
    font = args.font or config.get("global", {}).get("styles", {}).get(
        "assembly_designators", {}
    ).get("font_family", "Newstroke")
    if font not in ("default", "Newstroke", "Newstroke Mono"):
        raise ValueError(f"Missing font {font}")
    for side in ("TOP", "BOTTOM"):
        art.fit_labels(view, side, font)
    frame = art.isolate(view, args.footprint) if args.footprint else None
    view.layers["VIRTUAL_CUTOUTS"] = view.layers["CUTOUTS"]
    jobs = []
    sides = set()
    for key, source, opts in _jobs(args, view, config):
        layers = list(source)
        if (
            args.command == "pcb-svg"
            and not config.get("views")
            and args.models
            and key.startswith("views/")
        ):
            layers.append("ASSEMBLY_HLR_" + ("TOP" if "TOP" in layers else "BOTTOM"))
        if args.footprint:
            layers = [
                k for k in layers if not k.startswith(("BOARD_", "SOLDERMASK_FILM_"))
            ]
            opts.update(
                frame_mm=frame, clip_to_outline=False, margin_mm=3, isolated=True
            )
        for side in ("TOP", "BOTTOM"):
            if (
                args.assembly
                and key.startswith("views/")
                and (side in layers or "ILLUSTRATION_" + side in layers)
            ):
                tag = "ASSEMBLY_DESIGNATORS_" + side
                if tag not in layers:
                    i = (
                        layers.index("ILLUSTRATION_" + side) + 1
                        if "ILLUSTRATION_" + side in layers
                        else len(layers)
                    )
                    layers.insert(i, tag)
        sides.update(art.PROJECTIONS[k][0] for k in layers if k in art.PROJECTIONS)
        if not re.fullmatch("(views|layers)/[a-zA-Z0-9_-]+", key):
            raise ValueError("Invalid image name")
        jobs.append((key, layers, opts))
    identity = [
        "easyeda.faces.v1",
        project.digest,
        project.board(args.board).uuid,
        font,
        _sha(Path(art.__file__).with_name("newstroke.json").read_bytes()),
        model_hash,
        name,
        args.footprint,
        sorted(
            [
                [r["designator"], r["status"], r.get("binding", {}).get("sha256", "")]
                for r in rows
            ]
        ),
    ]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = {
            s: pool.submit(_projection, cache, identity, s, groups, h)
            for s in sorted(sides)
        }
        faces = {s: f.result()[0] for s, f in results.items()}
    images = {}
    for key, layers, opts in jobs:
        styles = opts.get("styles", {})
        projections = {}
        for layer in layers:
            if layer in art.PROJECTIONS:
                side, mode = art.PROJECTIONS[layer]
                style = dict(
                    styles.get(
                        "illustration" if mode == "shaded" else "assembly_hlr", {}
                    )
                )
                if "opacity" in style:
                    styles[layer] = {"opacity": style.pop("opacity")}
                projections[layer] = (faces[side], art.Style(**style))
        filename = (name + "/" if name else "") + key + ".svg"
        images[filename] = write_svg_board(
            view, layers, projections=projections, **opts
        )
    return images, {
        "variant": name,
        "components": rows,
        "diagnostics": view.diagnostics,
        "cache": [f.result()[1] for f in results.values()],
        "files": sorted(images),
    }


def dispatch(args, project, config):
    start = time.perf_counter()
    cache = _root(args, project)
    records = project.board(args.board).pcb.of("D3_ATTRIBUTE")
    if len(records) > 1:
        raise ValueError("Ambiguous saved board colors")
    native_mask = records[0].body.get("boardColor") if records else None
    saved = native_mask or "green"
    if args.command == "toon":
        _preset(args, config, saved)
    else:
        _theme(args, config, saved)
    images = {}
    runs = []
    for plan in _plans(args, config):
        files, report = _render(args, project, config, plan, cache)
        images.update(files)
        runs.append(report)
    result = {
        "schema": "easyeda.illustration.v1",
        "sha256": project.digest,
        "board": project.board(args.board).uuid,
        "saved_mask": native_mask,
        "runs": runs,
        "files": sorted(images),
    }
    if not images:
        if args.views == "none":
            return result
        raise ValueError("No images selected")
    from .pcb_svg import publish_images

    images["manifest.json"] = _json(result).decode() + "\n"
    publish_images(args, project, images)
    if args.timings:
        data = _json(
            {
                "render_publish_ms": (time.perf_counter() - start) * 1000,
                "workers": args.workers,
                "cache": [c for run in runs for c in run["cache"]],
            }
        )
        publish(args.timings, data, project.manifest.parent)
    return result
