"""Verify a saved target in a private headless session."""

import shutil
import tempfile
from pathlib import Path

from easyeda_powertoys import Client, EasyEDAError, Project
from easyeda_powertoys.eprj3 import Board
from easyeda_powertoys.transaction import publish_copy

from .output import outside_project


def _check_tree(tree: dict, board: Board) -> None:
    try:
        matches = [
            b
            for b in tree["boards"]
            if b["name"] == board.title
            and b.get("uuid", board.uuid) == board.uuid
            and [pcb["uuid"] for pcb in b["pcbs"]] == [board.pcb.uuid]
        ]
        if len(matches) == 1:
            pages = [
                page["uuid"]
                for sch in matches[0]["schematics"]
                for page in sch["pages"]
            ]
            if sorted(pages) == sorted(doc.uuid for doc in board.sheets):
                return
    except (AttributeError, KeyError, TypeError) as error:
        raise EasyEDAError(
            "INVALID_RESPONSE", "Incomplete desktop project tree."
        ) from error
    raise EasyEDAError(
        "TARGET_MISMATCH", "Board, PCB or pages differ from the saved target."
    )


def check_session(
    client: Client, project: Project, board: Board, work_dir: Path
) -> dict:
    """Keep the private workspace if a desktop session might still be using it."""
    root = outside_project(work_dir, project.manifest.parent)
    pcb = board.pcb.uuid
    health = require_local(client)
    workspace = Path(tempfile.mkdtemp(prefix="easyeda-", dir=root))
    try:
        manifest = publish_copy(
            project.manifest,
            workspace / project.manifest.stem,
            project.digest,
            {},
            Project.read,
        )
        opened = client.open_project(manifest, require_half_offline=True)
        session = opened["session"]
        try:
            if client.owned_project_path(session) != manifest:
                raise EasyEDAError(
                    "TARGET_MISMATCH", "The session opened another path."
                )
            tree = client.inspect_project(session)
            _check_tree(tree, board)
        finally:
            closed = client.close_project(session)
            released = not any(
                row["path"] and Path(row["path"]).resolve() == manifest
                for row in client.list_sessions()["sessions"]
            )
        if not released:
            raise EasyEDAError("PROJECT_STILL_OPEN", "A session still holds the copy.")
        result = {
            **closed,
            "client_version": health["client_version"],
            "editor_version": tree["client_version"],
            "mode": health["mode"],
            "source_sha256": project.digest,
            "project": tree["project"]["uuid"],
            "board": board.uuid,
            "pcb": pcb,
            "sheets": sorted(doc.uuid for doc in board.sheets),
        }
    except (EasyEDAError, OSError, ValueError) as error:
        if isinstance(error, EasyEDAError):
            code = error.code
        elif isinstance(error, OSError):
            code = "FILESYSTEM_ERROR"
        else:
            code = "INVALID_PROJECT"
        raise EasyEDAError(
            code, f"{error} Workspace retained at {workspace}"
        ) from error
    shutil.rmtree(workspace)
    return result


def require_local(client: Client) -> dict:
    health = client.doctor(native_only=True)
    bridge = health["bridge"]
    if not bridge["connected"]:
        raise EasyEDAError("BRIDGE_DISCONNECTED", "Connect the selected Pro bridge.")
    if bridge.get("versionMatch") is not True:
        raise EasyEDAError("BRIDGE_VERSION_MISMATCH", "Bridge and Pro versions differ.")
    if health["mode"] != "HALF_OFFLINE":
        raise EasyEDAError("INVALID_MODE", "A HALF_OFFLINE session is required.")
    return health
