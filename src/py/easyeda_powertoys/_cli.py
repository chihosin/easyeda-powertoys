"""Console entry point for the public API."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from . import (
    Client,
    EasyEDAError,
    _feedback,
    _manage,
    board_setup_cli,
    circuit_cli,
    export_cli,
    layout_cli,
)
from ._version import __version__
from .routing_cli import add_pcb_commands, dispatch_pcb


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="easyeda-powertoys",
        description="Inspect, design and verify local EasyEDA Pro boards.",
    )
    parser.add_argument(
        "--client",
        type=Path,
        metavar="EXECUTABLE",
        help="Path to the Pro desktop executable.",
    )
    info = _manage.installation_info()
    suffix = (
        f" (main, {info['commit'][:12]}, build {info['build']}.{info['attempt']})"
        if info["channel"] == "main"
        else ""
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}{suffix}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    index = commands.add_parser(
        "native-index",
        help="List saved folder documents or inspect a PCB network without Pro.",
    )
    index.add_argument("--path", type=Path, required=True)
    index.add_argument("--board")
    index.add_argument("--net")
    display = commands.add_parser(
        "native-display",
        help="Preview NET.retLine or validate and publish a fresh copy.",
    )
    display.add_argument("--path", type=Path, required=True)
    display.add_argument("--net", required=True)
    display.add_argument("--digest", required=True)
    display.add_argument("--expected", choices=("on", "off"), required=True)
    display.add_argument("--apply", type=Path)
    pair = commands.add_parser(
        "native-pair-holes",
        help="Add matching pinless mounting holes on a schematic in a fresh copy.",
    )
    pair.add_argument("--path", type=Path, required=True)
    pair.add_argument("--digest", required=True)
    pair.add_argument("--sheet", required=True, help="Top-level schematic page UUID.")
    pair.add_argument(
        "--hole",
        action="append",
        nargs=3,
        required=True,
        metavar=("REF", "X", "Y"),
        help="PCB designator and schematic anchor in 0.01 inch units, Y up. Repeat for each hole.",
    )
    pair.add_argument(
        "--apply",
        type=Path,
        metavar="DIR",
        help="Write a new project and run native-check in HALF_OFFLINE mode. Default is offline preview.",
    )
    doctor = commands.add_parser(
        "doctor",
        help="Report desktop detection, connection, mode, and API capabilities.",
    )

    probes = doctor.add_mutually_exclusive_group()
    probes.add_argument(
        "--native-only", action="store_true", help="Skip all optional engine probes."
    )
    probes.add_argument(
        "--freerouting", type=Path, help="Path to the local Freerouting executable."
    )
    audit = commands.add_parser(
        "native-check",
        help="Inspect a closed single-board folder project, including all schematic pages.",
    )
    audit.add_argument("--path", type=Path, required=True)
    audit.add_argument("--out", type=Path, required=True)
    audit.add_argument(
        "--mechanical",
        action="append",
        default=[],
        metavar="REF",
        help="Check a PCB-only part with unnumbered, unconnected pads separately. Omit paired parts. Pro DRC still applies.",
    )
    films = commands.add_parser(
        "native-films",
        help="Capture raw Gerber, drill and assembly outputs after native-check.",
    )
    for flag in ("--path", "--against", "--out"):
        films.add_argument(flag, type=Path, required=True)
    project = commands.add_parser(
        "project", help="Open, inspect or close a project session."
    )
    actions = project.add_subparsers(dest="action", required=True)
    actions.add_parser(
        "sessions", help="List open desktop sessions, including user windows."
    )
    opened = actions.add_parser(
        "open", help="Open a local project in a headless session."
    )
    opened.add_argument("path", metavar="PROJECT_PATH", type=Path)
    inspected = actions.add_parser(
        "inspect", help="Read the project tree and document identities."
    )
    inspected.add_argument("--session", required=True)
    closed = actions.add_parser(
        "close", help="Close a headless session opened by this tool."
    )
    closed.add_argument("--session", required=True)

    snapshot = commands.add_parser(
        "snapshot", help="Read components, pads, rules, and origin of a selected PCB."
    )
    snapshot.add_argument("--session", required=True)
    snapshot.add_argument("--project", required=True, metavar="PROJECT_UUID")
    snapshot.add_argument("--board", required=True, metavar="BOARD_NAME")
    snapshot.add_argument("--pcb", required=True, metavar="PCB_UUID")
    snapshot.add_argument(
        "--out", type=Path, metavar="JSON_FILE", help="Write the snapshot to a file."
    )

    feedback = commands.add_parser(
        "feedback", help="Print a local GitHub issue draft without sending it."
    )
    feedback.add_argument("kind", choices=_feedback.KINDS)
    _manage.register(commands, probes)
    export_cli.register(commands)
    layout_cli.register(commands)
    board_setup_cli.register(add_pcb_commands(commands))
    circuit_cli.register(commands)
    return parser


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def _write_snapshot(path: Path, snapshot: dict[str, Any]) -> dict[str, Any]:
    path = path.expanduser().absolute()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary = Path(file.name)
            file.write(_json(snapshot))
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {key: snapshot[key] for key in ("status", "target", "digest")} | {
        "path": str(path)
    }


def _dispatch(args: argparse.Namespace, stack: ExitStack) -> tuple[dict[str, Any], int]:
    def task_client():
        return stack.enter_context(Client(args.client).task())

    if args.command == "feedback":
        return _feedback.draft(args.kind), 0
    if args.command in ("native-index", "native-display", "native-pair-holes"):
        from .eprj3 import Project
        from .native_cli import native_display, native_index

        try:
            if args.command == "native-pair-holes":
                from .mounting import pair_mounting_holes

                placements = {}
                for ref, x, y in args.hole:
                    if ref in placements:
                        raise ValueError(f"Duplicate mounting hole {ref}")
                    placements[ref] = (float(x), float(y))
                result = pair_mounting_holes(
                    args.path,
                    expected_digest=args.digest,
                    sheet=args.sheet,
                    placements=placements,
                    destination=args.apply,
                    client=task_client() if args.apply else None,
                )
                return result, 3 if result["status"] == "failed" else 0
            project = Project.read(args.path)
            if args.command == "native-display":
                edit = native_display(
                    project, digest=args.digest, net=args.net, expected=args.expected
                )
                result = edit.preview()
                if args.apply:
                    result["manifest"] = str(
                        edit.write_copy(args.apply, client=task_client())
                    )
                return result, 0
            return native_index(project, board=args.board, net=args.net), 0
        except (TypeError, KeyError, ValueError) as exc:
            raise EasyEDAError("INVALID_PROJECT", str(exc)) from exc
    if args.command in {
        "status",
        "skill",
        "install",
        "upgrade",
        "rollback",
        "uninstall",
    } or (args.command == "doctor" and (args.install or args.all)):
        try:
            return _manage.dispatch(args)
        except (ValueError, subprocess.CalledProcessError) as exc:
            raise EasyEDAError("INSTALLATION_ERROR", str(exc)) from exc

    if args.command == "export":
        return export_cli.dispatch(None if args.verify else task_client(), args)
    if args.command == "pcb":
        if args.action == "setup":
            return board_setup_cli.dispatch(task_client(), args)
        return dispatch_pcb(args)
    if args.command == "layout":
        offline = args.action == "render-snapshot" or (
            args.action == "place" and args.preview
        )
        client = None if offline else task_client()
        return layout_cli.dispatch(client, args, _write_snapshot)
    client = (
        task_client()
        if args.command in {"circuit", "native-check", "native-films"}
        else Client(args.client)
    )
    if args.command in {"lib", "circuit"}:
        return circuit_cli.dispatch(client, args)
    if args.command == "native-films":
        from .native import export_native

        return export_native(client, args.path, args.against, args.out), 0
    if args.command == "native-check":
        from .native import check_project

        return check_project(client, args.path, args.out, mechanical=args.mechanical)
    if args.command == "doctor":
        result = client.doctor(
            freerouting=args.freerouting, native_only=args.native_only
        )
        return result, 0 if result["status"] == "ready" else 1
    if args.command == "project":
        if args.action == "sessions":
            return client.list_sessions(), 0
        if args.action == "open":
            return client.open_project(args.path), 0
        if args.action == "inspect":
            return client.inspect_project(args.session), 0
        return client.close_project(args.session), 0

    result = client.snapshot(
        args.session, project=args.project, board=args.board, pcb=args.pcb
    )
    if args.out is not None:
        result = _write_snapshot(args.out, result)
    return result, 0 if result["status"] == "complete" else 3


def _terminate(signum, frame):
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    """Run the public console command and return its exit status."""
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["python"] and argv[1:] not in (["--help"], ["-h"]):
        return subprocess.call([sys.executable, *argv[1:]])
    args = _parser().parse_args(argv)
    try:
        with ExitStack() as stack:
            if (
                threading.current_thread() is threading.main_thread()
                and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
            ):
                previous = signal.signal(signal.SIGTERM, _terminate)
                stack.callback(signal.signal, signal.SIGTERM, previous)
            result, status = _dispatch(args, stack)
        sys.stdout.write(_json(result))
        return status
    except (EasyEDAError, OSError) as error:
        code = error.code if isinstance(error, EasyEDAError) else "FILESYSTEM_ERROR"
        sys.stdout.write(_json({"error": {"code": code, "message": str(error)}}))
        return 1
