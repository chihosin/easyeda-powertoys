"""CLI for the manufacturing ZIP and its assembly variant."""

import json
from pathlib import Path

from ._desktop import EasyEDAError
from .manufacturing import export_package


def register(commands) -> None:
    command = commands.add_parser(
        "export",
        help="Publish the validated production ZIP for an exact routed delivery.",
    )
    command.add_argument(
        "--candidate", type=Path, required=True, help="Verified routing job."
    )
    command.add_argument(
        "--project", type=Path, required=True, help="Closed delivered .eprj3 manifest."
    )
    command.add_argument(
        "--variant",
        type=Path,
        required=True,
        help="JSON assembly name and all part fit decisions.",
    )
    command.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Manufacturing ZIP outside the project and job.",
    )
    command.add_argument(
        "--verify",
        action="store_true",
        help="Check an existing package without a native export.",
    )


def dispatch(client, args):
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("A variant cannot repeat a field or designator.")
        return result

    try:
        variant = json.loads(
            args.variant.read_text(encoding="utf-8"), object_pairs_hook=unique
        )
    except (UnicodeError, ValueError) as error:
        raise EasyEDAError("INVALID_ASSEMBLY", f"Invalid variant: {error}") from error
    result = export_package(
        client,
        candidate=args.candidate,
        project=args.project,
        out=args.out,
        variant=variant,
        verify_only=args.verify,
    )
    return result, 0
