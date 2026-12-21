"""Arguments for the public layout command group."""

import json
from pathlib import Path

from ._desktop import EasyEDAError
from .layout import _layout_digest, check_layout, layout_snapshot, place, render_layout


def register(commands) -> None:
    group = commands.add_parser(
        "layout", help="Preview, apply, check or render bounded PCB placement."
    )
    actions = group.add_subparsers(dest="action", required=True)
    for name in ("snapshot", "check", "render", "render-snapshot"):
        action = actions.add_parser(name)
        if name == "render-snapshot":
            action.add_argument("snapshot", type=Path, help="A saved layout snapshot.")
        else:
            for field in ("session", "project", "board", "pcb"):
                action.add_argument(f"--{field}", required=True)
        if name in ("snapshot", "check"):
            action.add_argument("--task", type=Path, required=name == "check")
        if name == "check":
            action.add_argument("--against", type=Path, required=True)
            action.add_argument("--reopen", action="store_true")
            action.add_argument("--render-top", type=Path)
        if name in ("render", "render-snapshot"):
            action.add_argument("--side", choices=("top", "bottom"), required=True)
            action.add_argument("--out", type=Path, required=True)
        if name == "render":
            action.add_argument(
                "--native-films",
                action="store_true",
                help="Render verified native Gerber and drill films (requires the films extra).",
            )
        if name == "snapshot":
            action.add_argument("--out", type=Path)
    action = actions.add_parser("place")
    action.add_argument("--against", type=Path, required=True)
    action.add_argument("--task", type=Path, required=True)
    action.add_argument("--changes", type=Path, required=True)
    execution = action.add_mutually_exclusive_group(required=True)
    execution.add_argument("--preview", action="store_true")
    execution.add_argument(
        "--apply", type=Path, metavar="OUTPUT",
        help="Output .eprj2 file for a packed project, or a new directory for a folder project.",
    )


def _read(path: Path) -> dict:
    def reject_constant(token: str) -> None:
        raise ValueError(f"Invalid JSON constant {token}.")

    try:
        data = json.loads(
            path.read_text(encoding="utf-8"), parse_constant=reject_constant
        )
    except ValueError as error:
        raise EasyEDAError("INVALID_JSON", f"Invalid JSON in {path}.") from error
    if not isinstance(data, dict):
        raise EasyEDAError("INVALID_JSON", f"Expected a JSON object in {path}.")
    return data


def dispatch(client, args, write_snapshot) -> tuple[dict, int]:
    if args.action == "render-snapshot":
        from .layout_render import render_snapshot

        if args.snapshot.resolve() == args.out.resolve():
            raise EasyEDAError(
                "OUTPUT_CONFLICT", "The SVG path would overwrite the input snapshot."
            )
        snapshot = _read(args.snapshot)
        if (
            snapshot.get("layout_schema_version") != 1
            or snapshot.get("status") != "complete"
        ):
            raise EasyEDAError(
                "INCOMPLETE_LAYOUT", "Expected a complete saved layout snapshot."
            )
        try:
            if _layout_digest(snapshot) != snapshot.get("digest"):
                raise EasyEDAError(
                    "BASELINE_CONFLICT", "The saved layout snapshot digest differs."
                )
            result = render_snapshot(snapshot, side=args.side, output=args.out)
        except (KeyError, TypeError, AttributeError, ValueError) as error:
            raise EasyEDAError(
                "INVALID_LAYOUT", f"Invalid layout snapshot: {error}"
            ) from error
        result["snapshot_digest"] = snapshot["digest"]
    elif args.action == "place":
        result = place(
            client,
            baseline=_read(args.against),
            task=_read(args.task),
            changes=_read(args.changes),
            output=args.apply,
        )
    else:
        target = {name: getattr(args, name) for name in ("project", "board", "pcb")}
        if args.action == "snapshot":
            result = layout_snapshot(
                client,
                args.session,
                **target,
                task=_read(args.task) if args.task else None,
            )
            if args.out is not None:
                result = write_snapshot(args.out, result)
        elif args.action == "check":
            result = check_layout(
                client,
                args.session,
                **target,
                baseline=_read(args.against),
                task=_read(args.task),
                reopen=args.reopen,
                render_top=args.render_top,
            )
        elif args.native_films:
            from .native_films import render_native_films

            result = render_native_films(
                client, args.session, **target, side=args.side, output=args.out
            )
        else:
            result = render_layout(
                client, args.session, **target, side=args.side, output=args.out
            )
    accepted = {"complete", "preview", "verified", "already_applied"}
    return result, 0 if result["status"] in accepted else 3
