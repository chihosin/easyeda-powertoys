"""Offline commands and explicit desktop operations."""

import argparse
import json
import logging
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from easyeda_powertoys import Project, installation_info
from easyeda_powertoys.native_cli import native_display, native_index

from . import pcb
from .output import publish


def build_info():
    optional = {}
    for name in ("shapely", "gerbonara"):
        try:
            optional[name] = version(name)
        except PackageNotFoundError:
            optional[name] = None
    return {
        "easyeda-cruncher": version("easyeda-cruncher"),
        "easyeda-powertoys": version("easyeda-powertoys"),
        "python": sys.version.split()[0],
        "native-index": "EPRJ3 folder, index v1 (.epcb2, .esch2, .ecfg, .eins)",
        "optional": optional,
        **installation_info(),
    }


def report(as_json=False):
    info = build_info()
    if as_json:
        print(json.dumps(info, allow_nan=False))
    else:
        optional = info.pop("optional")
        for key, value in (info | optional).items():
            print(key, value or "not installed")


class VersionAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        report(as_json=option_string == "--build-info")
        parser.exit()


def parser():
    root = argparse.ArgumentParser(
        prog="easyeda-cruncher",
        description=f"easyeda-cruncher {version('easyeda-cruncher')}  Inspect saved EasyEDA Pro projects or check a managed copy.",
        allow_abbrev=False,
    )
    root.add_argument(
        "-V", "--version", nargs=0, action=VersionAction, help="Show versions."
    )
    root.add_argument(
        "--build-info", nargs=0, action=VersionAction, help="Show versions as JSON."
    )
    levels = root.add_mutually_exclusive_group()
    levels.add_argument(
        "--quiet", dest="verbosity", action="store_const", const="warning"
    )
    levels.add_argument(
        "--verbose", dest="verbosity", action="store_const", const="debug"
    )
    levels.add_argument(
        "--log-level",
        dest="verbosity",
        choices=("debug", "info", "warning", "error", "critical"),
    )
    root.add_argument(
        "--no-color", action="store_true", help="Use plain console output."
    )
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("version", help="Show versions and offline format support.")
    index = commands.add_parser(
        "native-index", help="Read saved files without Pro.", allow_abbrev=False
    )
    index.add_argument(
        "--net", help="Return terminals and matching records for a network."
    )
    index.add_argument(
        "--out", type=Path, help="Also write a new JSON file outside the project."
    )
    session = commands.add_parser(
        "session-check",
        help="Open, inspect and close a private HALF_OFFLINE copy.",
        allow_abbrev=False,
    )
    session.add_argument("--client", required=True, type=Path, help="Pro executable.")
    session.add_argument(
        "--work-dir", required=True, type=Path, help="Existing local workspace."
    )
    for sub in (index, session):
        sub.add_argument(
            "--path", required=True, type=Path, help="Saved .eprj3 manifest."
        )
        sub.add_argument(
            "--board", help="Board UUID. Required to select among multiple boards."
        )
    display = commands.add_parser(
        "native-display",
        help="Preview a net display change or verify a fresh copy.",
        allow_abbrev=False,
    )
    display.add_argument("--path", required=True, type=Path)
    display.add_argument("--net", required=True)
    display.add_argument("--digest", required=True, help="Original folder SHA-256.")
    display.add_argument("--expected", choices=("on", "off"), required=True)
    display.add_argument("--apply", type=Path, help="New project directory.")
    display.add_argument("--client", type=Path, help="Pro executable for --apply.")
    from . import assembly, pcb_svg, workstation
    from .schematic import register

    register(commands)
    assembly.register(commands)
    pcb_svg.register(commands)
    from . import solid

    solid.register(commands)
    from . import fab, production

    fab.register(commands)
    production.register(commands)
    from . import design, official, parts

    design.register(commands)
    official.register(commands)
    parts.register(commands)
    workstation.register(commands)
    pcb.add_parser(commands)
    return root


def failure(code, error):
    print(json.dumps({"error": {"code": code, "message": str(error) or code}}))
    return 1


def main(argv=None):
    cli = parser()
    tokens = sys.argv[1:] if argv is None else argv
    if "--no-color" in tokens:
        cli.color = False
    args = cli.parse_args(tokens)
    logging.basicConfig(level=(args.verbosity or "info").upper())
    logging.getLogger(__name__).debug("Executing %s", args.command)
    if getattr(args, "apply", None) and args.command != "variant" and not args.client:
        cli.error("--apply requires --client")
    if getattr(args, "pcb_action", None) == "props" and not (
        args.refs or args.selection
    ):
        cli.error("pcb props requires --refs or --live --selection")
    if args.command == "version":
        report()
        return 0

    try:
        if args.command == "parts":
            from .parts import dispatch

            result = dispatch(args)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0 if args.operation == "fetch" or result["status"] == "matched" else 3
        if args.command == "official":
            from .official import dispatch

            result = dispatch(args)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0 if result["status"] == "complete" else 3
        if args.command == "vdoc" or getattr(args, "pcb_action", None) == "clean":
            from easyeda_powertoys import EasyEDAError

            from .vdoc import dispatch

            try:
                result = dispatch(args)
            except EasyEDAError as error:
                return failure(error.code, error)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0
        if (
            args.command in {"desktop", "daemon", "plugin"}
            or getattr(args, "pcb_action", None) == "focus"
        ):
            from easyeda_powertoys import EasyEDAError

            from .workstation import dispatch

            try:
                result = dispatch(args)
            except EasyEDAError as error:
                return failure(error.code, error)
            except ModuleNotFoundError as error:
                if error.name != "shapely":
                    raise
                return failure("MISSING_EXTRA", "Install easyeda-powertoys[design].")
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0
        if args.command in {"project", "sch"}:
            from easyeda_powertoys import EasyEDAError

            from .schematic import dispatch

            try:
                result = dispatch(args, cli)
            except EasyEDAError as error:
                return failure(error.code, error)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0
        if args.command in {"bom", "pnp", "jlc", "variant"}:
            from .assembly import dispatch

            print(json.dumps(dispatch(args, cli), ensure_ascii=False, allow_nan=False))
            return 0
        if args.command in {"step", "glb", "pcb-layer-step"}:
            from .solid import dispatch

            try:
                from shapely.errors import GEOSException

                print(json.dumps(dispatch(args), ensure_ascii=False, allow_nan=False))
            except (ModuleNotFoundError, ImportError) as error:
                return failure(
                    "MISSING_EXTRA", f"Install easyeda-powertoys[solid]. {error}"
                )
            except (GEOSException, ArithmeticError) as error:
                return failure("INVALID_PROJECT", error)
            return 0
        if args.command in {"fab", "ipc2581", "gerbz"}:
            from .fab import dispatch

            print(json.dumps(dispatch(args), ensure_ascii=False, allow_nan=False))
            return 0
        if args.command in {"native-fab", "export"}:
            from easyeda_powertoys import EasyEDAError

            from .production import dispatch

            try:
                result = dispatch(args)
            except EasyEDAError as error:
                return failure(error.code, error)
            except ModuleNotFoundError as error:
                if error.name not in ("shapely", "gerbonara"):
                    raise
                return failure("MISSING_EXTRA", "Install easyeda-powertoys[design,films].")
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return 0
        if args.command in {"design", "dr", "design-review", "megamaid"}:
            from .design import dispatch

            print(json.dumps(dispatch(args), ensure_ascii=False, allow_nan=False))
            return 0
        if args.command in {"pcb-svg", "toon"}:
            from .pcb_svg import dispatch as render_board

            print(json.dumps(render_board(args), ensure_ascii=False, allow_nan=False))
            return 0
        project = Project.read(args.path)
        if (
            args.command in {"lib-extract", "health", "project-lib"}
            or getattr(args, "pcb_action", None) == "embed-models"
        ):
            from easyeda_powertoys import EasyEDAError

            from .library import dispatch

            try:
                result, status = dispatch(project, args, cli)
            except EasyEDAError as error:
                return failure(error.code, error)
            print(json.dumps(result, ensure_ascii=False, allow_nan=False))
            return status
        if args.command == "pcb":
            try:
                result = pcb.dispatch(args, project)
            except ModuleNotFoundError as error:
                if error.name != "shapely":
                    raise
                return failure("MISSING_EXTRA", "Install easyeda-powertoys[design].")
            except RuntimeError as error:
                from easyeda_powertoys import EasyEDAError

                if isinstance(error, EasyEDAError):
                    return failure(error.code, error)
                raise
        elif args.command == "native-display":
            edit = native_display(
                project, digest=args.digest, net=args.net, expected=args.expected
            )
            result = edit.preview()
            if args.apply:
                from easyeda_powertoys import EasyEDAError

                from .display import apply_display

                try:
                    result.update(apply_display(project, edit, args.apply, args.client))
                except EasyEDAError as error:
                    return failure(error.code, error)
        elif args.command == "session-check":
            from easyeda_powertoys import Client, EasyEDAError

            from .desktop import check_session

            board = project.board(args.board)
            try:
                result = check_session(
                    Client(args.client), project, board, args.work_dir
                )
            except EasyEDAError as error:
                return failure(error.code, error)
        else:
            result = native_index(project, board=args.board, net=args.net)
        data = (json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n").encode()
        if args.command == "native-index" and args.out is not None:
            publish(args.out, data, project.manifest.parent)
        sys.stdout.buffer.write(data)
        return 0
    except RuntimeError as error:
        from easyeda_powertoys import EasyEDAError

        if isinstance(error, EasyEDAError):
            return failure(error.code, error)
        raise
    except OSError as error:
        return failure("FILESYSTEM_ERROR", error)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        return failure("INVALID_PROJECT", error)
