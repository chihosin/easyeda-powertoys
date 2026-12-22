"""Scope all editor actions to sessions bound at launch."""

from pathlib import Path


def bind_parser(parser, *, client=True):
    parser.add_argument(
        "--live",
        action="store_true",
        help="Require the saved copy to match its managed PCB tab before reading.",
    )
    parser.add_argument("--session", help="Session from desktop launch.")
    if client:
        parser.add_argument("--client", type=Path)


def bound_board(args, project, *, client_for_copy=False):
    if not args.live:
        if args.session or (args.client and not client_for_copy):
            raise ValueError("Use --live with --session and --client")
        return None
    if not args.client or not args.session or project is None:
        raise ValueError("A live operation requires a project, --client and --session")
    from easyeda_powertoys import Client, EasyEDAError

    from .desktop import require_local

    pcb = project.board(getattr(args, "board", None)).pcb
    client = Client(args.client)
    require_local(client)
    live = client.live_pcb(args.session, path=project.manifest, pcb=pcb.uuid)
    if live["digest"] != project.digest:
        raise EasyEDAError("DESIGN_CHANGED", "The project changed since inspection.")
    return live


def register(commands):
    for name, actions in {
        "desktop": ("installs", "running", "launch", "stop", "prefs", "live"),
        "daemon": ("status",),
        "plugin": ("list-targets", "status", "install", "uninstall"),
    }.items():
        group = commands.add_parser(name).add_subparsers(
            dest="operation", required=True
        )
        for action in actions:
            cmd = group.add_parser(action, allow_abbrev=False)
            if action not in {
                "installs",
                "list-targets",
                "install",
                "uninstall",
                "prefs",
            }:
                cmd.add_argument("--client", type=Path, required=True)
            if action in {"launch", "stop", "live", "prefs"}:
                _target(cmd)
            if action in {"stop", "live"}:
                cmd.add_argument("--session", required=True)
            if name == "plugin" and action == "status":
                cmd.add_argument("--session")
                cmd.add_argument("--path", type=Path)
                cmd.add_argument("--board")
            if action == "launch":
                cmd.add_argument(
                    "--visible",
                    action="store_true",
                    help="Show the new copy. Stop releases the CLI binding and leaves the window open.",
                )
                cmd.add_argument(
                    "--copy",
                    type=Path,
                    required=True,
                    help="New independent project directory.",
                )


def _target(cmd):
    cmd.add_argument("--path", type=Path, required=True)
    cmd.add_argument("--board")


def register_focus(subs):
    cmd = subs.add_parser(
        "focus",
        allow_abbrev=False,
        help="Locate references or a net. Optionally zoom a managed copy.",
    )
    from argparse import SUPPRESS

    path = cmd.add_mutually_exclusive_group(required=True)
    path.add_argument("path", type=Path, nargs="?", default=SUPPRESS)
    path.add_argument("--path", type=Path)
    cmd.add_argument("--board")
    cmd.add_argument("--json", action="store_true", help="Emit JSON (default).")
    cmd.add_argument(
        "--live", action="store_true", help="Require a managed PCB session."
    )
    target = cmd.add_mutually_exclusive_group(required=True)
    target.add_argument("--refs", nargs="+")
    target.add_argument("--net", "--nets", action="append")
    cmd.add_argument("--client", type=Path)
    cmd.add_argument("--session")
    cmd.add_argument(
        "--clear",
        action="store_true",
        help="Clear only this exact selection after zoom.",
    )


def _focus(view, args):
    from easyeda_powertoys import Client

    from .desktop import require_local

    if bool(args.session) != bool(args.client) or (
        (args.clear or args.live) and not args.session
    ):
        raise ValueError("Live focus requires --session and --client")
    from .pcb import _csv

    refs, nets = _csv(args.refs), _csv(args.net)
    if not args.net and (not refs or not all(refs)):
        raise ValueError("Expected a reference or a nonempty net")
    data = view.inspect(refs=refs, nets=nets)
    parts = [
        {k: part[k] for k in ("reference", "uuid", "layer", "x_mm", "y_mm")}
        for part in data["footprints"]
    ]
    routes = [
        {
            "uuid": row["source"]["id"],
            "layers": row["layers"],
            "kind": row["source"]["type"],
        }
        for row in data["objects"]
        if args.net and row["source"]["type"] in ("LINE", "VIA", "ARC")
    ]
    ids = [part["uuid"] for part in parts + routes]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("No unambiguous components or routing primitives to select")
    result = {
        "components": parts,
        "routes": routes,
        "net": nets[0] if len(nets) == 1 else None,
        "nets": nets,
        "pcb": data["pcb"],
        "digest": data["sha256"],
        "live": bool(args.session),
    }
    if args.session:
        client = Client(args.client)
        require_local(client)
        result["editor"] = client.live_pcb(
            args.session,
            path=view.project.manifest,
            pcb=data["pcb"],
            ids=ids,
            clear=args.clear,
        )
    return result


def dispatch(args):
    from easyeda_powertoys import Client, EasyEDAError, Project
    from easyeda_powertoys.pcb import PCB

    from .desktop import _check_tree, require_local

    if args.command == "pcb":
        return _focus(PCB(Project.read(args.path), args.board), args)
    action = args.operation
    if action in ("install", "uninstall"):
        raise EasyEDAError(
            "UNSUPPORTED_METHOD", "No standalone editor extension is distributed."
        )
    if action in ("installs", "list-targets"):
        result = {"installations": Client.installations()}
        if action == "list-targets":
            result.update(extension_targets=[], standalone_extension=False)
        return result
    if action == "prefs":
        doc = Project.read(args.path).board(args.board).pcb
        return {
            "pcb": doc.uuid,
            "scope": "saved PCB",
            "canvas": [a.body for a in doc.of("CANVAS")],
            "preferences": [a.body for a in doc.of("PREFERENCE")],
            "user_preferences": None,
            "user_model_search_paths": None,
        }
    client = Client(args.client)
    if action == "status":
        extra = {}
        if args.command == "plugin" and any(
            value is not None for value in (args.session, args.path, args.board)
        ):
            if not args.session or not args.path:
                raise ValueError("Plugin inspection requires both --session and --path")
            health = require_local(client)
            project = Project.read(args.path)
            extra["registered_extensions"] = client.registered_extensions(
                args.session,
                path=project.manifest,
                pcb=project.board(args.board).pcb.uuid,
            )
        else:
            health = client.doctor(native_only=True)
        return {
            **extra,
            "bridge": health["bridge"],
            "status": health["status"],
            "mode": health["mode"],
            "standalone_daemon": False,
            "standalone_extension": False,
            "extension_enabled": None,
        }
    if action == "running":
        return client.list_sessions()
    require_local(client)
    project = Project.read(args.path)
    board = project.board(args.board)
    if action == "launch":
        opened = client.open_workstation_copy(
            project.manifest, args.copy, project.digest, visible=args.visible
        )
        session, manifest = opened["session"], opened["path"]
        try:
            tree = client.inspect_project(session)
            _check_tree(tree, board)
            binding = client.watch_pcb(
                session,
                project=tree["project"]["uuid"],
                pcb=board.pcb.uuid,
                digest=project.digest,
                headless=opened["headless"],
            )
            return {
                **binding,
                "editor_version": tree["client_version"],
                "render_id": opened["render_id"],
                "board": board.uuid,
            }
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            raise EasyEDAError(
                "BINDING_FAILED", f"Session {session} retained at {manifest}. {error}"
            ) from error
    result = client.live_pcb(
        args.session,
        path=project.manifest,
        pcb=board.pcb.uuid,
        release=action == "stop",
    )
    if (
        action == "stop"
        and result["headless"]
        and any(
            row["session"] == args.session for row in client.list_sessions()["sessions"]
        )
    ):
        raise EasyEDAError("PROJECT_STILL_OPEN", "The editor still lists this session.")
    return result
