"""Verify a fresh copy after a native zone refill or board check."""

import shutil
import tempfile
from pathlib import Path

from easyeda_powertoys import Client, EasyEDAError, Project
from easyeda_powertoys.native import (
    check_refill_identity,
    compare_connections,
    drc_passed,
    examine,
    examine_unchanged,
    validate_sources,
)
from easyeda_powertoys.pcb import verify_refill
from easyeda_powertoys.transaction import publish_copy

from .desktop import require_local
from .output import outside_project


def check_copy(project: Project, destination: Path, executable: Path, *, refill: bool):
    pcb = project.board().pcb
    if refill and not pcb.of("POUR"):
        raise ValueError("No zones to refill")
    root = outside_project(destination.parent, project.manifest.parent)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(str(destination))
    client = Client(executable)
    require_local(client)
    workspace = Path(tempfile.mkdtemp(prefix="check-", dir=root))
    try:
        path = publish_copy(
            project.manifest,
            workspace / project.manifest.stem,
            project.digest,
            {},
            Project.read,
        )
        require_local(client)
        if refill:
            saved = examine(client, path, repour=True, expected_digest=project.digest)
            check_refill_identity(project, saved)
        else:
            saved = examine(client, path, repour=False)
        final = Project.read(path)
        if not refill and final.digest != project.digest:
            raise ValueError("A read-only check changed the project")
        if not refill or final.digest != project.digest:
            validate_sources(client, final)
        health = require_local(client)
        reopened = examine_unchanged(client, final)
        delta = verify_refill(project, final, saved, reopened)
        connections = compare_connections(reopened)
        drc = reopened["drc"]
        if connections["differences"] or not drc_passed(drc):
            raise ValueError(
                f"Reopened PCB rejected: {connections['differences']}, {drc['violations']}"
            )

        def validate(manifest):
            if Project.read(manifest).files != final.files:
                raise ValueError("Publication differs from verified files")

        updates = {
            k: (path.parent / k).read_bytes()
            for k in final.files
            if final.files[k] != project.files[k]
        }
        result = publish_copy(
            project.manifest, destination, project.digest, updates, validate
        )
    except (EasyEDAError, OSError, ValueError, TypeError, LookupError) as error:
        code = error.code if isinstance(error, EasyEDAError) else "COPY_FAILED"
        failure = EasyEDAError(code, f"{error} Workspace retained at {workspace}")
        if isinstance(error, EasyEDAError):
            failure.diagnostics = error.diagnostics
        raise failure from error
    shutil.rmtree(workspace)
    return {
        "manifest": str(result),
        "verification": {
            "project_sha256": final.digest,
            "sessions": [saved["session"], reopened["session"]],
            "client_version": health["client_version"],
            "editor_version": reopened["version"],
            "mode": health["mode"],
            "rebuilt": saved["rebuilt"],
            "drc": drc,
            "connections": connections,
            "reopen": delta,
        },
    }
