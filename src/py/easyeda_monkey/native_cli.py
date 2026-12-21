"""Offline project operations shared by both command lines and user scripts."""

from __future__ import annotations

from .eprj3 import Project
from .transaction import Edit


def native_index(
    project: Project, *, board: str | None = None, net: str | None = None
) -> dict:
    """Read saved records even when full design validation is unavailable."""
    if net is not None:
        return project.board(board).pcb.connections(net)
    result = project.summary()
    if board is not None:
        result["selected"] = project.board(board).uuid
    return result


def native_display(project: Project, *, digest: str, net: str, expected: str) -> Edit:
    """Plan a display toggle with an explicit previous value, without opening Pro."""
    if expected not in ("on", "off"):
        raise ValueError("Expected on or off")
    edit = project.edit(expected_digest=digest)
    edit.set(
        project.board().pcb.net(net),
        "retLine",
        expected=expected == "on",
        value=expected == "off",
    )
    return edit
