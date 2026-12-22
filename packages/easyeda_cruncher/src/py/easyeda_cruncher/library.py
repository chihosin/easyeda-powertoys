"""Offline library extraction and explicit relinking of equivalent revisions."""

import argparse
from pathlib import Path

from easyeda_powertoys.eprj3 import compact
from easyeda_powertoys.library import Library, relink

from .output import publish
from .workstation import bind_parser, bound_board


def register(commands, pcb):
    for name, summary in (
        ("health", "Audit saved library bindings and model portability."),
        ("lib-extract", "Extract unique documents into a verified library directory."),
        (
            "project-lib",
            "Build a project library or preview relinking to equivalent revisions.",
        ),
        (
            "embed-models",
            "Inspect project-local model files and export a sidecar library.",
        ),
    ):
        group = pcb if name == "embed-models" else commands
        aliases = {
            "lib-extract": ["library-extract"],
            "project-lib": ["project-library", "project-local-lib", "local-library"],
        }
        sub = group.add_parser(
            name, aliases=aliases.get(name, []), help=summary, allow_abbrev=False
        )
        if name in aliases:
            sub.set_defaults(command=name)
        source = sub.add_mutually_exclusive_group(required=True)
        source.add_argument("path", nargs="?", type=Path, default=argparse.SUPPRESS)
        source.add_argument("--path", "--file", type=Path)
        sub.add_argument("--json", action="store_true", help="Emit JSON (default).")
        sub.add_argument(
            "-o",
            "--out",
            "--output",
            dest="library_out",
            type=Path,
            required=name == "lib-extract",
        )
        if name == "health":
            bind_parser(sub)
            sub.add_argument("--board", help="Board UUID for the live PCB check.")
            sub.add_argument(
                "--no-color", action="store_true", help="JSON is always plain text."
            )
            sub.add_argument("--fail-on-issues", action="store_true")
            sub.add_argument("--require-embedded", action="store_true")
        elif name == "embed-models":
            sub.add_argument("--dry-run", action="store_true")
            sub.add_argument("--require-embedded", action="store_true")
        else:
            sub.add_argument(
                "--include-models",
                action="store_true",
                help="Include verified project-local sidecars.",
            )
        if name == "project-lib":
            sub.add_argument(
                "--library", type=Path, help="Extracted library to replay."
            )
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--relink-dry-run", action="store_true")
            mode.add_argument("--relink-sources", action="store_true")
            sub.add_argument("--digest")
            sub.add_argument("--apply", type=Path, metavar="DIR")
            sub.add_argument("--client", type=Path)


def dispatch(project, args, cli):
    library = Library(project)
    if args.command == "health":
        bound_board(args, project)
        result = library.health(require_embedded=args.require_embedded)
        if args.library_out:
            publish(
                args.library_out,
                (compact(result) + "\n").encode(),
                project.manifest.parent,
            )
        return result, int(bool(result["issues"] and args.fail_on_issues))
    if args.command == "pcb":
        if args.require_embedded:
            raise ValueError(
                "Native model embedding has not been verified. No project was written."
            )
        if args.dry_run or not args.library_out:
            health = library.health()
            return {
                "models": health["models"],
                "native_embedding": False,
                "status": "preview",
            }, 0
        return library.extract(args.library_out, include_models=True), 0
    if args.command == "project-lib":
        if args.library:
            if args.library_out or args.include_models:
                cli.error("Choose extraction or --library for replay")
            if bool(args.apply) != args.relink_sources or (
                args.apply and not args.digest
            ):
                cli.error(
                    "Writing requires --relink-sources, --digest, --apply and --client"
                )
            plan = relink(
                project, args.library, expected_digest=args.digest or project.digest
            )
            result = plan.preview()
            if args.apply and result["actions"]:
                from .display import apply_display

                result.update(apply_display(project, plan, args.apply, args.client))
            return result, 0
        if (
            not args.library_out
            or args.apply
            or args.relink_dry_run
            or args.relink_sources
            or args.client
            or args.digest
        ):
            cli.error("Specify --out for extraction or --library for replay")
    return library.extract(args.library_out, include_models=args.include_models), 0
