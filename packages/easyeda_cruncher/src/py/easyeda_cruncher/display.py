"""Validate the changed bytes twice in the desktop before publishing them."""

import shutil
import tempfile
from pathlib import Path

from easyeda_powertoys import Client, EasyEDAError, Project
from easyeda_powertoys.eprj3 import Document, Stream
from easyeda_powertoys.library import Relink
from easyeda_powertoys.linked import LinkedProperties
from easyeda_powertoys.native import compare_connections, examine
from easyeda_powertoys.pcb import AttributeEdit
from easyeda_powertoys.transaction import Edit, publish_copy

from .desktop import require_local
from .output import outside_project


def _check_attributes(saved, live, actions):
    for action in actions:
        uid = action["id"]
        expected = [a.body for a in saved.of("ATTR") if a.key[2] == uid]
        current = [a.body for a in live.of("ATTR") if a.key[2] == uid]
        if not expected and not current:
            old = action["expected"]
            if any(
                a.body["parentId"] == old["parentId"] and a.body["key"] == old["key"]
                for a in live.of("ATTR")
            ):
                raise ValueError(f"Deleted property reappeared {uid}")
            continue
        if len(expected) != 1 or len(current) != 1:
            raise ValueError(f"Changed attribute identity {uid}")
        for field in (
            "key",
            "parentId",
            "value",
            "valueVisible",
            "keyVisible",
            "layerId",
            "mirror",
            "x",
            "y",
            "angle",
            "locked",
            "fontFamily",
        ):
            before = expected[0].get(field)
            after = current[0].get(field)
            if (
                field in {"x", "y", "angle"}
                and before is not None
                and after is not None
                and abs(before - after) <= 0.0001
            ):
                continue
            if before != after:
                raise ValueError(f"Changed attribute {uid}.{field}")


def verify_display(
    client: Client, candidate: Project, *, actions=(), baseline=None, linked=None
) -> dict:
    """Read the same closed local copy in two independently owned sessions."""
    try:
        from easyeda_powertoys.copper import reopen_delta
        from easyeda_powertoys.design import Design
    except ModuleNotFoundError as exc:
        raise EasyEDAError("MISSING_EXTRA", "Install easyeda-powertoys[design].") from exc

    pcb = candidate.board().pcb
    design = Design(candidate.streams[pcb.atoms[0].path].documents())
    reports = []
    for _ in range(2):
        health = require_local(client)
        report = examine(client, candidate.manifest)
        if Project.read(candidate.manifest).digest != candidate.digest:
            raise ValueError("Pro changed the candidate during inspection")
        if report["pcb"] != pcb.uuid:
            raise ValueError("Pro opened a different PCB")
        if baseline is not None:
            if (
                baseline["pcb"] != report["pcb"]
                or baseline["board"] != report["board"]
                or baseline["version"] != report["version"]
                or baseline["session"] == report["session"]
            ):
                raise ValueError("Baseline and candidate identity or version mismatch")
            for field in ("totalCount", "state", "failedItems", "violations"):
                if baseline["drc"][field] != report["drc"][field]:
                    raise ValueError(
                        f"Unexpected DRC change in {field}: {baseline['drc'][field]} -> {report['drc'][field]}"
                    )
            if baseline["ruleSet"] != report["ruleSet"]:
                raise ValueError("Unexpected rule change")
        live = Document(Stream.parse(report["source"].encode()).active[pcb.uuid])
        _check_attributes(pcb, live, actions)
        for kind in ("NET", "PAD_NET"):
            saved = sorted((a.key[2], a.body) for a in pcb.of(kind))
            current = sorted((a.key[2], a.body) for a in live.of(kind))
            if saved != current:
                raise ValueError(f"Pro changed {kind} records")
        connections = compare_connections(report)
        if connections["differences"]:
            raise ValueError("Schematic and physical connections differ")
        if linked is not None:
            graph = linked.verify(candidate, report)
        reports.append(report)

    delta = reopen_delta(design, *reports)
    if delta["changed"] or any(f["delta_mm2"] for f in delta["fills"]):
        raise ValueError("The native readings disagree")
    return {
        "project_sha256": candidate.digest,
        "sessions": [r["session"] for r in reports],
        "client_version": health["client_version"],
        "editor_version": report["version"],
        "mode": health["mode"],
        "connections": connections,
        "drc_count": report["drc"]["totalCount"],
        "erc_by_page": {k: len(v["erc"]) for k, v in report["sheets"].items()},
        "reopen": delta,
        **({"linked": graph} if linked is not None else {}),
    }


def apply_display(
    source: Project,
    edit: Edit | AttributeEdit | LinkedProperties | Relink,
    destination: Path,
    executable: Path,
) -> dict:
    root = outside_project(destination.parent, source.manifest.parent)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(str(destination))
    client = Client(executable)
    require_local(client)
    workspace = Path(tempfile.mkdtemp(prefix="display-", dir=root))
    try:
        path = edit.write_copy(workspace / source.manifest.stem, client=client)
        candidate = Project.read(path)
        if isinstance(edit, (AttributeEdit, LinkedProperties, Relink)):
            folder = workspace / "baseline-copy"
            folder.mkdir()
            unchanged = publish_copy(
                source.manifest,
                folder / source.manifest.stem,
                source.digest,
                {},
                Project.read,
            )
            require_local(client)
            baseline = examine(client, unchanged)
            if Project.read(unchanged).digest != source.digest:
                raise ValueError("Pro changed the baseline copy")
            proof = verify_display(
                client,
                candidate,
                actions=() if isinstance(edit, Relink) else edit.preview()["actions"],
                baseline=baseline,
                linked=edit if isinstance(edit, (LinkedProperties, Relink)) else None,
            )
            proof["baseline_session"] = baseline["session"]
            proof["baseline_drc_count"] = baseline["drc"]["totalCount"]
        else:
            proof = verify_display(client, candidate)

        def validate(manifest):
            if Project.read(manifest).files != candidate.files:
                raise ValueError("Publication differs from the reopened project")

        result = publish_copy(
            source.manifest, destination, source.digest, edit.updates(), validate
        )
    except (EasyEDAError, OSError, ValueError, TypeError, LookupError) as error:
        code = error.code if isinstance(error, EasyEDAError) else "COPY_FAILED"
        raise EasyEDAError(
            code, f"{error} Workspace retained at {workspace}"
        ) from error
    shutil.rmtree(workspace)
    return {"manifest": str(result), "verification": proof}
