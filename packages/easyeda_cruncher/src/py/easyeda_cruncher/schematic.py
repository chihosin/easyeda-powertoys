"""Project creation, schematic inspection and copy-only property changes."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.schematic import Schematic
from easyeda_powertoys.schematic_graph import compare_netlist
from easyeda_powertoys.transaction import publish_copy

from .output import outside_project, publish


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"Specify {option_string} only once")
        setattr(namespace, self.dest, values)


def register(commands):
    projects = commands.add_parser(
        "project", help="Create a linked project or inspect sheet variables."
    )
    project = projects.add_subparsers(dest="operation", required=True)
    create = project.add_parser(
        "create",
        allow_abbrev=False,
        help="Create via Pro or copy a saved project template.",
    )
    mode = create.add_mutually_exclusive_group(required=True)
    mode.add_argument("--name", action=_Once, help="Local project name")
    mode.add_argument(
        "--config",
        action=_Once,
        type=Path,
        metavar="FILE",
        help="Read the name and saved-template metadata from JSONC",
    )
    mode.add_argument(
        "--emit-config",
        action=_Once,
        type=Path,
        metavar="FILE",
        help="Write a new commented JSONC template outside projects and exit",
    )
    create.add_argument(
        "--client",
        action=_Once,
        type=Path,
        help="Pro executable for a new blank local project.",
    )
    create.add_argument(
        "--template",
        action=_Once,
        type=Path,
        help="Saved .eprj3 template. Preserves document UUIDs.",
    )
    create.add_argument(
        "--dir",
        "--directory",
        action=_Once,
        type=Path,
        help="Existing parent directory for a template copy.",
    )
    create.add_argument("--digest", action=_Once, help="Template SHA-256.")
    create.add_argument("--text-var", action="append", default=[], metavar="KEY=VALUE")
    create.add_argument("--company", action=_Once)
    create.add_argument("--rev", "--revision", action=_Once)
    create.add_argument("--date", action=_Once)
    create.add_argument("--comment", action="append", default=[])
    variables = project.add_parser(
        "vars",
        allow_abbrev=False,
        help="Read or preview title block and text variables.",
    )
    variables.add_argument("--title", action="append", default=[], metavar="KEY=VALUE")

    sheets = commands.add_parser(
        "sch", help="Compile a saved schematic or edit instance properties."
    )
    sch = sheets.add_subparsers(dest="operation", required=True)
    graph = sch.add_parser(
        "graph",
        allow_abbrev=False,
        help="Compare independent pin groups with physical pads.",
    )
    graph.add_argument(
        "--schematic-only",
        action="store_true",
        help="Compile without mapping PCB pads.",
    )
    graph.add_argument(
        "--against", type=Path, help="Also compare a matching native-check JSON."
    )
    graph.add_argument(
        "--out", type=Path, help="New JSON report outside the input project."
    )
    props = sch.add_parser(
        "props", allow_abbrev=False, help="Preview component attribute changes."
    )
    props.add_argument(
        "--refs", required=True, action="append", help="Comma-separated designators."
    )
    props.add_argument("--expected", action="append", default=[], metavar="KEY=OLD")
    for opt in ("--show", "--hide"):
        props.add_argument(opt, action="append", default=[], metavar="KEY")
    for sub in (variables, props, graph):
        select = sub.add_mutually_exclusive_group(required=True)
        select.add_argument("file", nargs="?", type=Path)
        select.add_argument("--path", type=Path, help="Saved .eprj3 manifest.")
        sub.add_argument("--board", help="Board UUID.")
        sub.add_argument(
            "--json", action="store_true", help="JSON is the default output."
        )
    for sub in (variables, props):
        sub.add_argument("--instance", help="Exact SCH_$Sheet or nested instance path.")
        sub.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
        sub.add_argument("--delete", action="append", default=[], metavar="KEY")
        sub.add_argument(
            "--digest", help="Expected source SHA-256. Required for publication."
        )
        sub.add_argument("--client", type=Path, help="Pro executable for --apply.")
        mode = sub.add_mutually_exclusive_group()
        mode.add_argument(
            "--apply",
            type=Path,
            metavar="DIR",
            help="Verify and publish a new project copy.",
        )
        mode.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview changes without opening Pro (default).",
        )


def _pairs(items):
    result = {}
    for item in items:
        key, sep, val = item.partition("=")
        key = key.strip()
        if not key or not sep or key in result:
            raise ValueError(f"Expected unique KEY=VALUE, got {item}")
        result[key] = val
    return result


def _titles(items):
    fields = {
        "title": "Title",
        "company": "CompanyName",
        "rev": "Revision",
        "date": "Date",
        **{f"comment{i}": f"Comment{i}" for i in range(1, 5)},
    }
    return {fields.get(key.lower(), key): val for key, val in items.items()}


_STARTER = b"""{
  // Supply --template, --digest and --dir on the command line.
  "schema": "easyeda.project-create.v1",
  "name": "MyProject",
  // Uncomment title fields only if every page has a title block.
  // "company": "Example",
  // "revision": "A",
  // "date": "2026-12-15",
  "comments": [],
  "text_variables": {}
}
"""


def _external_dir(directory):
    parent = directory.resolve(strict=True)
    if any(any(root.glob("*.eprj3")) for root in (parent, *parent.parents)):
        raise ValueError("Choose a directory outside any project")
    return parent


def _emit_config(path):
    parent = _external_dir(path.parent)
    if not path.name:
        raise ValueError("Choose a new config file")
    with tempfile.TemporaryDirectory(dir=parent) as folder:
        stage = Path(folder) / "project-create.jsonc"
        stage.write_bytes(_STARTER)
        os.link(stage, parent / path.name)
    return {"config": str(path)}


def _read_config(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular project config file")
    text = path.read_text(encoding="utf-8-sig")
    string = r'"(?:[^"\\]|\\.)*"'
    clean = re.sub(
        string + r"|//[^\n]*|/\*.*?\*/",
        lambda m: m[0] if m[0].startswith('"') else " ",
        text,
        flags=re.DOTALL,
    )

    def comma(match):
        if match[0].startswith('"'):
            return match[0]
        if clean[: match.start()].rstrip().endswith(("[", "{", ",")):
            raise ValueError("Unexpected comma in project config")
        return ""

    cfg = decode(re.sub(string + r"|,\s*(?=[\]}])", comma, clean))
    schema = "easyeda.project-create.v1"
    if not isinstance(cfg, dict) or cfg.pop("schema", schema) != schema:
        raise ValueError("Invalid project config")
    unknown = cfg.keys() - {
        "name",
        "company",
        "revision",
        "date",
        "text_variables",
        "comments",
    }
    if unknown:
        raise ValueError(f"Unknown project config fields: {sorted(unknown)}")
    return cfg


def _metadata(cfg):
    name = cfg.get("name")
    if not isinstance(name, str) or not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]*", name):
        raise ValueError("Use a simple local project name")
    comments = cfg.get("comments", [])
    if not isinstance(comments, list) or len(comments) > 4:
        raise ValueError("Expected at most four comments")
    titles = {key: cfg[key] for key in ("company", "revision", "date") if key in cfg}
    if "revision" in titles:
        titles["rev"] = titles.pop("revision")
    titles.update({f"comment{i}": v for i, v in enumerate(comments, 1)})
    variables = cfg.get("text_variables", {})
    if not isinstance(variables, dict) or any(
        not isinstance(v, str) or "\x00" in v
        for v in (*titles.values(), *variables.values())
    ):
        raise ValueError("Title fields and text variables must be strings without NUL")
    values = {}
    for raw, value in variables.items():
        key = raw.removeprefix("@")
        if (
            not key
            or key != key.strip()
            or key.startswith("@")
            or "=" in key
            or not key.isprintable()
            or key in values
        ):
            raise ValueError(f"Invalid or duplicate text variable {raw!r}")
        values[key] = value
    return name, values, _titles(titles)


def _create(args, cli):
    fields = {
        k: v
        for k, v in {
            "company": args.company,
            "revision": args.rev,
            "date": args.date,
        }.items()
        if v is not None
    }
    if args.emit_config or args.config:
        if args.client or fields or args.comment or args.text_var:
            cli.error("Config mode cannot combine --client or metadata flags")
        if args.emit_config:
            if args.template or args.dir or args.digest is not None:
                cli.error("Use --emit-config on its own")
            return _emit_config(args.emit_config)
        if not args.template or not args.dir or not args.digest:
            cli.error("--config requires --template, --dir and --digest")
        _external_dir(args.dir)
        cfg = _read_config(args.config)
    else:
        cfg = {
            "name": args.name,
            **fields,
            "comments": args.comment,
            "text_variables": _pairs(args.text_var),
        }
    name, values, titles = _metadata(cfg)
    if not args.template:
        if not args.client or args.dir or args.digest or values or titles:
            cli.error(
                "Blank creation requires --client. Directory and title fields require --template."
            )
        from easyeda_powertoys import Client, EasyEDAError
        from easyeda_powertoys.circuit import create_circuit_project

        from .desktop import require_local

        client = Client(args.client)
        require_local(client)
        result = create_circuit_project(client, name)
        if result["status"] != "target":
            raise EasyEDAError("PROJECT_CREATE_FAILED", str(result))
        return result
    if not args.dir or not args.digest or args.client:
        cli.error("Template creation requires --dir and --digest and runs offline.")
    source = Project.read(args.template)
    if source.digest != args.digest:
        raise ValueError("Stale template")
    root = outside_project(args.dir, source.manifest.parent)
    updates = {}
    if values or titles:
        edit = Schematic(source).edit(expected_digest=args.digest)
        edit.variables(values=values, titles=titles)
        updates.update(edit.updates())
    manifest = decode(source.manifest.read_text(encoding="utf-8-sig"))
    manifest["name"] = name
    updates[source.manifest.name] = json.dumps(
        manifest, indent=2, ensure_ascii=False
    ).encode()
    target = publish_copy(
        source.manifest,
        root / name,
        source.digest,
        updates,
        Project.read,
        rename=name + ".eprj3",
    )
    return {
        "status": "template_copy",
        "path": str(target),
        "template_sha256": source.digest,
        "project_sha256": Project.read(target).digest,
        "native_reopen": False,
    }


def _apply(project, edit, args):
    from easyeda_powertoys import Client, EasyEDAError
    from easyeda_powertoys.native import compare_connections, examine

    from .desktop import require_local

    root = outside_project(args.apply.parent, project.manifest.parent)
    if args.apply.exists() or args.apply.is_symlink():
        raise FileExistsError(str(args.apply))
    if len(project.boards) != 1 or len(project.board().pcbs) != 1:
        raise ValueError("Desktop verification requires one board and one PCB")
    client = Client(args.client)
    require_local(client)
    workspace = Path(tempfile.mkdtemp(prefix="sch-", dir=root))
    try:
        baseline = workspace / "before"
        baseline.mkdir()
        original = publish_copy(
            project.manifest,
            baseline / project.manifest.stem,
            project.digest,
            {},
            Project.read,
        )
        require_local(client)
        previous = examine(client, original)
        if Project.read(original).digest != project.digest:
            raise ValueError("Baseline changed during inspection")
        if compare_netlist(Schematic(project).graph(), previous)["differences"]:
            raise ValueError("Desktop and saved baseline pin groups differ")
        manifest = edit.write_copy(workspace / project.manifest.stem, client=client)
        candidate = Project.read(manifest)
        graph = Schematic(candidate).graph()
        sessions = []
        for _ in range(2):
            require_local(client)
            report = examine(client, manifest)
            if Project.read(manifest).digest != candidate.digest:
                raise ValueError("Saved files changed during inspection")
            if report["drc"]["totalCount"] != previous["drc"]["totalCount"] or sorted(
                json.dumps(v, sort_keys=True) for v in report["drc"]["violations"]
            ) != sorted(
                json.dumps(v, sort_keys=True) for v in previous["drc"]["violations"]
            ):
                raise ValueError(
                    "PCB DRC changed. Check unsynchronised schematic attributes."
                )
            if compare_connections(report)["differences"]:
                raise ValueError("Desktop pad and pin groups differ")
            comparison = compare_netlist(graph, report)
            if comparison["differences"]:
                raise ValueError("Desktop and independently compiled pin groups differ")
            sessions.append(report["session"])

        def validate(path):
            if Project.read(path).files != candidate.files:
                raise ValueError("Publication differs from the reopened project")

        target = publish_copy(
            project.manifest, args.apply, project.digest, edit.updates(), validate
        )
    except (OSError, EasyEDAError, ValueError, TypeError, LookupError) as error:
        code = error.code if isinstance(error, EasyEDAError) else "COPY_FAILED"
        raise EasyEDAError(
            code, f"{error} Workspace retained at {workspace}"
        ) from error
    shutil.rmtree(workspace)
    return {
        "manifest": str(target),
        "sessions": sessions,
        "connections": comparison,
        "baseline_session": previous["session"],
        "drc_count": report["drc"]["totalCount"],
        "erc_by_page": {k: len(v["erc"]) for k, v in report["sheets"].items()},
        "project_sha256": candidate.digest,
    }


def dispatch(args, cli):
    if args.operation == "create":
        return _create(args, cli)
    project = Project.read(args.path or args.file)
    schematic = Schematic(project, args.board)
    if args.operation == "graph":
        result = schematic.graph(include_pcb=not args.schematic_only)
        if result["diagnostics"]:
            raise ValueError(f"Unresolved schematic: {result['diagnostics'][0]}")
        if args.against:
            report = decode(args.against.read_text(encoding="utf-8-sig"))["report"]
            if report["project_sha256"] != project.digest:
                raise ValueError("Native report is stale")
            result["native"] = compare_netlist(result, report)
            if result["native"]["differences"]:
                raise ValueError(
                    f"Native netlist differs: {result['native']['differences'][0]}"
                )
        if args.out:
            publish(
                args.out,
                (
                    json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n"
                ).encode(),
                project.manifest.parent,
            )
        return result
    if args.apply and (not args.client or not args.digest):
        cli.error("--apply requires --digest and --client")
    edit = schematic.edit(
        expected_digest=project.digest if args.digest is None else args.digest
    )
    if args.operation == "vars":
        result = schematic.variables(args.instance)
        if not (args.set or args.delete or args.title):
            if args.apply:
                cli.error("--apply requires a change")
            return result
        edit.variables(
            instance=args.instance,
            values=_pairs(args.set),
            delete=args.delete,
            titles=_titles(_pairs(args.title)),
        )
    else:
        if set(args.show) & set(args.hide):
            raise ValueError("Conflicting show/hide")
        refs = [ref.strip() for group in args.refs for ref in group.split(",")]
        edit.properties(
            refs,
            instance=args.instance,
            values=_pairs(args.set),
            visible={
                **dict.fromkeys(args.show, True),
                **dict.fromkeys(args.hide, False),
            },
            delete=args.delete,
            expected=_pairs(args.expected),
        )
    result = edit.preview()
    if args.apply and result["actions"]:
        result.update(_apply(project, edit, args))
    return result
