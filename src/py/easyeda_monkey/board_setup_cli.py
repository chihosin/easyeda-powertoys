"""Register and dispatch the board setup command."""

from __future__ import annotations

from pathlib import Path

from .board_setup import read_board_setup, setup_board


def register(actions) -> None:
    setup = actions.add_parser(
        "setup", help="Prepare a two-layer PCB on a new verified folder-project copy."
    )
    setup.add_argument(
        "--source",
        type=Path,
        required=True,
        help="Closed local .eprj3 circuit manifest.",
    )
    setup.add_argument("--board", required=True)
    setup.add_argument("--pcb", required=True)
    setup.add_argument(
        "--spec", type=Path, required=True, help="Board setup JSON in native mil."
    )
    setup.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output directory for the prepared project.",
    )


def dispatch(client, args) -> tuple[dict, int]:
    result = setup_board(
        client,
        source=args.source,
        board=args.board,
        pcb=args.pcb,
        spec=read_board_setup(args.spec),
        out=args.out,
    )
    return result, 0 if result["status"] in {"prepared", "already_prepared"} else 3
