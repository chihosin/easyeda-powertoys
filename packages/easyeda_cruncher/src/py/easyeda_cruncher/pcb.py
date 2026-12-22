"""Saved PCB workflows. A preview never opens a session."""

import argparse
from pathlib import Path

from easyeda_powertoys.pcb import PCB

from .workstation import bind_parser, bound_board


def add_parser(commands):
    pcb = commands.add_parser(
        "pcb", help="Read saved boards and plan scoped attribute changes."
    )
    subs = pcb.add_subparsers(dest="pcb_action", required=True)
    from .library import register
    from .vdoc import register as register_vdoc
    from .workstation import register_focus

    register(commands, subs)
    register_focus(subs)
    register_vdoc(commands, subs)
    for name, help_text in (
        ("inspect", "Inspect instances, physical pads, networks and layers."),
        ("rules", "Show saved rules, selectors and routed length evidence."),
        ("props", "Edit saved component attributes on a verified copy."),
        ("place-silk", "Move visible Designators by a relative offset in mm."),
    ):
        sub = subs.add_parser(name, help=help_text, allow_abbrev=False)
        target = sub.add_mutually_exclusive_group(required=True)
        target.add_argument(
            "path",
            type=Path,
            nargs="?",
            default=argparse.SUPPRESS,
            help="Saved .eprj3 manifest.",
        )
        target.add_argument("--path", type=Path, help="Saved .eprj3 manifest.")
        sub.add_argument("--board", help="Board UUID. Editing requires a single board.")
        sub.add_argument("--json", action="store_true", help="Emit JSON (default).")
        bind_parser(sub, client=False)
        if name in ("inspect", "props"):
            sub.add_argument(
                "--selection",
                action="store_true",
                help="Limit --live to editor-selected items.",
            )
        if name != "rules":
            sub.add_argument(
                "--refs",
                action="append",
                required=name == "place-silk",
                help="Case-insensitive designators, repeatable or comma-separated.",
            )
        if name == "inspect":
            sub.add_argument("--client", type=Path)
            sub.add_argument(
                "--nets",
                action="append",
                help="Exact networks, comma-separated or repeatable.",
            )
            sub.add_argument(
                "--layers",
                action="append",
                help="Layer IDs, comma-separated or repeatable.",
            )
        elif name == "rules":
            sub.add_argument(
                "--run-drc",
                action="store_true",
                help="Check a new HALF_OFFLINE copy and verify on reopen.",
            )
            sub.add_argument(
                "--refill-zones",
                action="store_true",
                help="Refill zones on a new copy, save, reopen and check it.",
            )
            sub.add_argument("--digest", help="Starting SHA-256 for native operations.")
            sub.add_argument(
                "--apply",
                metavar="DIR",
                type=Path,
                help="Publish a verified copy into a new directory.",
            )
            sub.add_argument("--client", type=Path, help="Pro executable for --apply.")
            sub.add_argument("--net", help="Resolve selectors for one net.")
            sub.add_argument(
                "--peer", help="Second network for a spacing and length comparison."
            )
            sub.add_argument(
                "--region",
                action="append",
                help="Region containing the query point. Repeatable.",
            )
        else:
            sub.add_argument("--digest", required=True, help="Starting folder SHA-256.")
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument(
                "--dry-run",
                action="store_true",
                help="Only print the preview (default).",
            )
            mode.add_argument(
                "--apply",
                metavar="DIR",
                type=Path,
                help="Publish into a new directory after two HALF_OFFLINE readings.",
            )
            sub.add_argument("--client", type=Path, help="Pro executable for --apply.")
            if name == "props":
                sub.add_argument(
                    "--sync-schematic",
                    action="store_true",
                    help="Change matching schematic values in the same verified copy.",
                )
                for flag in ("set", "expected"):
                    sub.add_argument("--" + flag, action="append", metavar="KEY=VALUE")
                for flag in ("delete", "show", "hide"):
                    sub.add_argument(
                        "--" + flag, action="append", default=[], metavar="KEY"
                    )
            else:
                sub.add_argument(
                    "--offset-mm",
                    default="0,0",
                    metavar="DX,DY",
                    help="X right, Y down.",
                )
                sub.add_argument(
                    "--angle", type=float, help="Absolute CCW angle in degrees."
                )


def _csv(rows):
    values = [v.strip() for line in rows or () for v in line.split(",")]
    if "" in values:
        raise ValueError("Empty selection")
    return values


def _pairs(rows):
    result = {}
    for row in rows or ():
        key, sep, value = row.partition("=")
        key = key.strip()
        if not sep or not key or key in result:
            raise ValueError("Expected unique KEY=VALUE pairs")
        result[key] = value
    return result


def dispatch(args, project):
    view = PCB(project, args.board)
    refs = _csv(getattr(args, "refs", None))
    live = bound_board(args, project, client_for_copy=args.pcb_action != "inspect")
    if getattr(args, "selection", False) and not live:
        raise ValueError("--selection requires --live with --session and --client")
    if args.pcb_action == "inspect":
        result = view.inspect(
            refs=refs,
            nets=_csv(args.nets),
            layers=[int(n) for n in _csv(args.layers)],
        )
        if live:
            result["editor"] = live
            if args.selection:
                selected = set(live["selection"])
                parts = [p for p in result["footprints"] if p["uuid"] in selected]
                result["selection_refs"] = [p["reference"] for p in parts]
                result["footprints"] = parts
                result["footprint_count"] = len(parts)
                result["objects"] = [
                    o for o in result["objects"] if o["source"]["id"] in selected
                ]
        return result
    if args.pcb_action == "rules":
        result = view.rules(net=args.net, peer=args.peer, regions=args.region or ())
        if args.run_drc or args.refill_zones:
            if not args.apply or args.digest != project.digest:
                raise ValueError(
                    "Native checks require --apply DIR, --client and the starting --digest"
                )
            from .pcb_check import check_copy

            result.update(
                check_copy(project, args.apply, args.client, refill=args.refill_zones)
            )
        elif args.apply or (args.client and not live) or args.digest:
            raise ValueError("Choose --run-drc or --refill-zones for a managed copy")
        return result
    if args.pcb_action == "props" and args.selection:
        from easyeda_powertoys import EasyEDAError

        refs = [
            part["reference"]
            for part in view.inspect(refs=refs)["footprints"]
            if part["uuid"] in live["selection"]
        ]
        if not refs:
            raise EasyEDAError("EMPTY_SELECTION", "No matching footprint selected.")
    if not refs:
        raise ValueError(
            "Specify --refs or select matching components with --live --selection"
        )
    if args.pcb_action == "props" and args.sync_schematic:
        from easyeda_powertoys import EasyEDADesign, EasyEDAProject

        if args.hide or args.show:
            raise ValueError("Visibility changes are local to one document")
        design = EasyEDADesign(EasyEDAProject(project), board=args.board)
        edit = design.linked_properties(
            refs,
            expected_digest=args.digest,
            set_props=_pairs(args.set),
            delete=args.delete,
            expected=_pairs(args.expected),
        )
    elif args.pcb_action == "props":
        edit = view.props(
            refs,
            expected_digest=args.digest,
            set_props=_pairs(args.set),
            delete=args.delete,
            show=args.show,
            hide=args.hide,
            expected=_pairs(args.expected),
        )
    else:
        edit = view.place_silk(
            refs,
            expected_digest=args.digest,
            offset_mm=tuple(map(float, args.offset_mm.split(","))),
            angle=args.angle,
        )
    preview = edit.preview()
    if args.apply and (preview["actions"] or preview.get("schematic_actions")):
        from .display import apply_display

        if (
            live
            and getattr(args, "selection", False)
            and set(bound_board(args, project)["selection"]) != set(live["selection"])
        ):
            from easyeda_powertoys import EasyEDAError

            raise EasyEDAError(
                "SELECTION_CHANGED", "The selection changed before publication."
            )
        preview.update(apply_display(project, edit, args.apply, args.client))
        preview["status"] = "applied"
    return preview
