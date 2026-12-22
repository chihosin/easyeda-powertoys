"""Opt-in offline drafts and advisory checks from the pinned EasyEDA eprj3 Skill."""

import hashlib
import json
import math
import shutil
import subprocess
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import decode, digest, inventory
from easyeda_powertoys.transaction import publish_copy

from .official_reports import discrepancies, summarize
from .output import outside_project

REVISION = "93c2598e19ca433f833a32ad727aaaf3543c37ac"
RUNTIME_SHA256 = "b6c98a7a1d0490fb83c17623c4310a7ce2582734802a89f32717ed37b5e8a19f"
CHECKS = ("validate", "netcheck", "erc", "drc", "padcheck", "lint-layout")
RULES = ("clearance", "trackWidth", "edgeClearance")


def register(commands):
    group = commands.add_parser(
        "official", help="Run the pinned offline EasyEDA Skill on isolated copies."
    )
    actions = group.add_subparsers(dest="operation", required=True)
    for action, option, help_text in (
        ("draft", "--design", "Build a new draft from offline design JSON."),
        ("diagnose", "--path", "Inspect a copy of a saved .eprj3 folder."),
    ):
        cmd = actions.add_parser(action, help=help_text, allow_abbrev=False)
        cmd.add_argument(option, type=Path, required=True)
        cmd.add_argument(
            "--skill-root", type=Path, required=True, help=f"Checkout at {REVISION}"
        )
        cmd.add_argument(
            "--out", type=Path, required=True, help="New directory for evidence."
        )
        cmd.add_argument("--units", choices=["mil"], required=True)
        cmd.add_argument(
            "--rules",
            nargs=3,
            type=float,
            required=True,
            metavar=("CLEARANCE", "MIN_TRACK", "EDGE"),
            help="Explicit upstream DRC thresholds in mil.",
        )
        cmd.add_argument("--pour-net", default="GND")
        cmd.add_argument(
            "--timeout",
            type=int,
            default=30,
            help="Seconds per Node command (1 to 120).",
        )
        cmd.add_argument(
            "--client",
            type=Path,
            help="Also run Pro format validation without opening a project.",
        )


def _runtime(root, dest):
    try:
        rev = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Timed out reading the official Skill revision") from exc
    if rev.returncode or rev.stdout.strip() != REVISION.encode():
        raise ValueError(f"Use the official Skill at {REVISION}")
    dest.mkdir()
    for directory in ("scripts", "templates"):
        shutil.copytree(root / directory, dest / directory, symlinks=True)
    shutil.copyfile(root / "package.json", dest / "package.json", follow_symlinks=False)
    if digest(inventory(dest)) != RUNTIME_SHA256:
        raise ValueError("The official Skill runtime differs from the pinned files")
    node = shutil.which("node")
    if not node:
        raise FileNotFoundError("Install Node to run official diagnostics")
    return [node, "--permission", "--max-old-space-size=512", f"--allow-fs-read={dest}"]


def _design(data, rules):
    spec = decode(data)
    board, pcb = spec["board"], spec["pcb"]
    if (
        not isinstance(pcb, dict)
        or board.get("layers", 2) != 2
        or not pcb.get("place")
        or not spec["sch"].get("place")
    ):
        raise ValueError("Provide explicit schematic and two-layer PCB placements")
    for key in ("width", "height"):
        n = board[key]
        if type(n) not in (int, float) or n <= 0:
            raise ValueError("Expected positive board dimensions in mil")
    if type(spec.get("sheets", 1)) is not int or spec.get("sheets", 1) < 1:
        raise ValueError("Expected a positive sheet count")
    for pose in pcb["place"].values():
        if (
            not isinstance(pose, list)
            or len(pose) != 3
            or any(type(v) not in (float, int) for v in pose)
        ):
            raise ValueError("Expected top-side [x, y, angle] placements")
    for item in (*pcb.get("tracks", []), *pcb.get("pours", [])):
        if item.get("layer", 1) not in (1, 2):
            raise ValueError("Expected top or bottom copper")
    if not spec.get("parts") or not isinstance(spec["parts"], list):
        raise ValueError("Expected a list of parts")
    for obj in (spec, board, pcb):
        if any(obj.get(key, "mil") != "mil" for key in ("unit", "units")):
            raise ValueError("Expected mil coordinates")
    for part in spec["parts"]:
        if (
            part.get("side", "top") != "top"
            or part.get("layer", 1) != 1
            or part.get("mirror")
        ):
            raise ValueError("Expected top-side draft footprints")
        if any(key in part for key in ("ic", "libraryRef", "libraryEntry")):
            raise ValueError(
                "Client library operations are outside offline draft generation"
            )
    for name, value in rules.items():
        declared = pcb.get("rules", {}).get(name, value)
        if type(declared) not in (int, float) or declared != value:
            raise ValueError(f"Explicit rules disagree with pcb.rules.{name}")
    if rules != {"clearance": 10, "trackWidth": 8, "edgeClearance": 12}:
        pcb.setdefault("rules", {}).update(rules)
        return json.dumps(spec, ensure_ascii=False, allow_nan=False).encode()
    return data


def _run(node, runtime, out, args, spec, project, command, sheets, *, pad_mappings=0):
    build = command == "build"
    stdout = out / (command + (".stdout" if build else ".json"))
    stderr = out / (command + ".stderr")
    report = out / "build.json" if build else stdout
    flags = [*node, f"--allow-fs-read={project}"]
    if spec and command in ("build", "drc"):
        flags.append(f"--allow-fs-read={spec}")
    if build:
        flags += [f"--allow-fs-write={project}", f"--allow-fs-write={report}"]
        options = ["--design", str(spec), "--report", str(report)]
    else:
        options = ["--json"]
        if command == "drc":
            options += ["--routed", "--pour-net", args.pour_net]
            if spec:
                options.extend(("--design", str(spec)))
            for option, value in zip(
                ("--clearance", "--min-track", "--edge"), args.rules, strict=True
            ):
                options.extend((option, str(value)))
    argv = [
        *flags,
        str(runtime / "scripts" / (command + ".js")),
        "--dir",
        str(project),
        *options,
    ]
    record = {
        "argv": argv,
        "stdout": stdout.name,
        "stderr": stderr.name,
        "exit_code": None,
    }
    try:
        with stdout.open("xb") as output, stderr.open("xb") as errors:
            result = subprocess.run(
                argv,
                cwd=runtime,
                env={"PATH": ""},
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=errors,
                timeout=args.timeout,
                check=False,
            )
        record["exit_code"] = result.returncode
        if report.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("Report exceeds 32 MiB")
        data = report.read_bytes()
        record.update(report=report.name, sha256=hashlib.sha256(data).hexdigest())
        parsed = decode(data)
        record.update(
            summarize(
                command, parsed, result.returncode, sheets, pad_mappings=pad_mappings
            )
        )
    except (
        subprocess.TimeoutExpired,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
    ) as error:
        record["incomplete"] = str(error)
    return record


def _formats(executable, project):
    if not executable:
        return {"status": "not_checked"}
    from easyeda_powertoys import Client, EasyEDAError, native

    client = Client(executable)
    reports = {}
    status = "valid"
    for member in project.streams:
        try:
            reports[member] = native.validate_source(
                client, project.manifest.parent / member
            )
        except EasyEDAError as error:
            if error.code not in {"INVALID_SOURCE", "INVALID_RESPONSE"}:
                raise
            if error.code == "INVALID_RESPONSE":
                status = "incomplete"
            elif status == "valid":
                status = "invalid"
            reports[member] = error.diagnostics["result"]
    return {"status": status, "client": str(executable), "streams": reports}


def _local(project):
    from easyeda_powertoys.copper import CopperBoard, CopperEvidenceError
    from shapely.errors import GEOSException

    try:
        audit = CopperBoard.from_project(project).audit()
    except CopperEvidenceError as error:
        return {"status": error.code, "message": str(error)}
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        NotImplementedError,
        GEOSException,
    ) as error:
        return {"status": "unverified", "message": str(error)}
    issues = (
        "shorts",
        "open_ends",
        "disconnected",
        "isolated_fills",
        "point_contacts",
        "inside_drill",
    )
    return {
        "status": "findings" if any(audit[k] for k in issues) else "clear",
        "audit": audit,
    }


def _limits(project):
    from easyeda_powertoys.stackup import copper_ids

    pcb = project.board().pcb
    layers = copper_ids([(a.header, a.body) for a in pcb.atoms])
    if layers != (1, 2):
        yield {"rule": "layer_stack", "layers": list(layers)}
    outline = [a for a in pcb.of("POLY") if a.body.get("layerId") == 11]
    if len(outline) != 1 or outline[0].body.get("polyType") != "BOARD_OUTLINE":
        yield {
            "rule": "D005",
            "reason": "unsupported_outline",
            "layer": 11,
            "objects": [a.key[2] for a in outline],
        }
    for atom in pcb.of("COMPONENT"):
        layer = atom.body.get("layerId")
        if layer not in (1, 2):
            yield {
                "rule": "pad_transform",
                "reason": "unknown_layer",
                "layer": layer,
                **atom.location(),
            }
        if layer == 2:
            yield {
                "rule": "pad_transform",
                "reason": "mirrored_footprint",
                "layer": layer,
                **atom.location(),
            }
        if atom.body.get("angle", 0) % 180:
            yield {
                "rule": "pad_transform",
                "reason": "rotated_footprint",
                "layer": layer,
                **atom.location(),
            }
    for documents in project.documents.values():
        doc = documents[0]
        if doc.kind == "INSTANCE":
            yield {
                "rule": "netcheck",
                "reason": "sheet_instance",
                **doc.atoms[0].location(),
            }
        for atom in doc.of("PAD"):
            pad = atom.body
            hole = pad.get("hole") or {}
            for reason, applies in (
                ("npth", not pad.get("plated", True) and hole.get("width", 0) > 0),
                ("slot", hole.get("holeType") == "SLOT"),
                ("rotated_pad", pad.get("padAngle", 0) % 180),
            ):
                if applies:
                    yield {
                        "rule": "padcheck",
                        "reason": reason,
                        "layer": pad.get("layerId"),
                        **atom.location(),
                    }
    for atom in pcb.of("POUR"):
        yield {
            "rule": "D004",
            "reason": "declared_pour",
            "layer": atom.body["layerId"],
            "net": atom.body.get("netName"),
            **atom.location(),
        }


def _inspect(project, run, result, client):
    board = project.board()
    folder = project.manifest.parent
    result.update(project_sha256=project.digest, board=board.uuid, pcb=board.pcb.uuid)
    result["limitations"] = list(_limits(project))
    if len(project.profile["pcbs"]) != 1:
        raise ValueError("Official diagnostics require exactly one PCB")
    records = result["commands"]
    mappings = len(board.pcb.of("PAD_NET"))
    for command in CHECKS:
        records[command] = run(
            folder, command, len(board.sheets), pad_mappings=mappings
        )
    counts = records["padcheck"].get("counts")
    if counts and counts["bodies"] < counts["components"]:
        result["limitations"].append(
            {
                "rule": "padcheck",
                "reason": "missing_component_bodies",
                "components": counts["components"],
                "bodies": counts["bodies"],
            }
        )
    if inventory(folder) != project.files:
        raise ValueError("Project changed during inspection")
    copper = result["copper"] = _local(project)
    formats = result["format"] = _formats(client, project)
    result["discrepancies"] = discrepancies(records, copper, formats)
    if (
        any("incomplete" in r for r in records.values())
        or formats["status"] == "incomplete"
        or copper["status"] == "unverified"
    ):
        return
    result["status"] = "complete"
    result["review_required"] = bool(
        result["limitations"]
        or copper["status"] != "clear"
        or formats["status"] != "valid"
        or any(r["summary"].get("warning") for r in formats["streams"].values())
        or result["discrepancies"]
        or any(r["errors"] or r["warnings"] for r in records.values())
    )


def dispatch(args):
    if not 1 <= args.timeout <= 120 or not all(
        math.isfinite(n) and n > 0 for n in args.rules
    ):
        raise ValueError(
            "Expected positive finite rules and a timeout of 1 to 120 seconds"
        )
    if not args.pour_net.strip() or args.pour_net.startswith("-"):
        raise ValueError("Expected a pour net name")
    rules = dict(zip(RULES, args.rules, strict=True))
    draft = args.operation == "draft"
    if draft:
        data = args.design.read_bytes()
        original = hashlib.sha256(data).hexdigest()
        design = _design(data, rules)
    else:
        source = Project.read(args.path)
        original = source.digest
        outside_project(args.out.parent, source.manifest.parent)
    root = args.skill_root.resolve(strict=True)
    out = outside_project(args.out.parent, root) / args.out.name
    if any(next(parent.glob("*.eprj3"), None) for parent in out.parents):
        raise ValueError("Output must be outside existing projects")
    result = {
        "revision": REVISION,
        "runtime_sha256": RUNTIME_SHA256,
        "input_sha256": original,
        "units": args.units,
        "rules": rules,
        "pour_net": args.pour_net,
        "timeout_s": args.timeout,
        "commands": {},
        "status": "incomplete",
        "use": "inspection_only",
        "review_required": True,
    }
    with TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp)
        runtime = work / "skill"
        node = _runtime(root, runtime)
        out.mkdir()
        spec = out / "design.json" if draft else None
        run = partial(_run, node, runtime, out, args, spec)
        try:
            if draft:
                spec.write_bytes(design)
                result["design_sha256"] = hashlib.sha256(design).hexdigest()
                folder = out / "draft"
                folder.mkdir()
                result["commands"]["build"] = run(
                    folder, "build", decode(design).get("sheets", 1)
                )
                manifests = list(folder.glob("*.eprj3"))
                if len(manifests) != 1:
                    raise ValueError("Expected one generated project manifest")
                manifest = manifests[0]
            else:
                manifest = publish_copy(
                    source.manifest, work / "copy", original, {}, Project.read
                )
            result["manifest"] = str(manifest if draft else source.manifest)
            project = Project.read(manifest)
            _inspect(project, run, result, args.client)
            if inventory(project.manifest.parent) != project.files:
                raise ValueError("Project changed during inspection")
            if draft:
                if args.design.read_bytes() != data or spec.read_bytes() != design:
                    raise ValueError("Design changed during generation")
            elif inventory(source.manifest.parent) != source.files:
                raise ValueError("Source changed during inspection")
        except (
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
        ) as error:
            result.update(
                status="incomplete", review_required=True, incomplete=str(error)
            )
    with (out / "report.json").open("x", encoding="utf-8") as report:
        json.dump(result, report, ensure_ascii=False, allow_nan=False, indent=2)
    return result
