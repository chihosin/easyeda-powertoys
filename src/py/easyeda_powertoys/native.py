"""Folder project record streams and isolated native acceptance (Pro 4.1)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

from .circuit import _closed_project
from .client import Client, EasyEDAError
from .eprj3 import Documents, Project, Stream, digest, inventory


def read_documents(path: Path) -> Documents:
    return Stream.parse(path.read_bytes(), str(path)).documents()


def parse_documents(text: str, path: str = "<source>") -> Documents:
    return Stream.parse(text.encode(), path).documents()


def encode_documents(docs: Documents) -> str:
    def encode(x):
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

    return "".join(
        encode(h) + "||" + encode(r) + "|\n" for doc in docs.values() for h, r in doc
    )


def design_digest(docs: Documents) -> str:
    return hashlib.sha256(encode_documents(docs).encode("utf-8")).hexdigest()


def check_local(health: dict) -> None:
    """Require a connected, matching Pro bridge in HALF_OFFLINE mode."""
    bridge = health["bridge"]
    if not bridge["connected"]:
        raise EasyEDAError("BRIDGE_DISCONNECTED", "Connect the selected Pro bridge.")
    if bridge.get("versionMatch") is not True:
        raise EasyEDAError("BRIDGE_VERSION_MISMATCH", "Bridge and Pro versions differ.")
    if health["mode"] != "HALF_OFFLINE":
        raise EasyEDAError("INVALID_MODE", "A HALF_OFFLINE session is required.")


def _require_edit_client(client: Client) -> None:
    health = client.doctor(native_only=True)
    try:
        check_local(health)
    except EasyEDAError as error:
        raise ValueError("A matching HALF_OFFLINE client is required") from error


def validate_source(client: Client, path: Path) -> dict:
    """Return Pro's inner format report, including warnings and problem details."""
    result = client._desktop.call(
        "format", "validate", "--file", str(path.resolve()), "--max-problems", "8"
    )
    report = result if isinstance(result, dict) else {}
    summary = report.get("summary")
    count = summary.get("error") if isinstance(summary, dict) else None
    if report.get("ok") is False or (type(count) is int and count > 0):
        code = "INVALID_SOURCE"
    elif report.get("ok") is True and type(count) is int and count == 0:
        return report
    else:
        code = "INVALID_RESPONSE"
    error = EasyEDAError(code, f"{path}: {result}")
    error.diagnostics = {"path": str(path), "result": result}
    raise error


def _validate_members(client: Client, root: Path, members: Iterable[str]) -> dict:
    return {name: validate_source(client, root / name) for name in members}


def validate_sources(client: Client, project: Project) -> dict[str, dict]:
    """Validate every project stream, including unchanged pages and configuration."""
    return _validate_members(client, project.manifest.parent, project.streams)


def examine(
    client: Client,
    manifest: Path,
    *,
    repour=False,
    schematic=True,
    footprint=None,
    expected_digest=None,
) -> dict:
    """Read a local project. Validate all streams before repouring a dedicated copy."""
    if repour:
        candidate = Project.read(manifest)
        if expected_digest is not None and candidate.digest != expected_digest:
            raise ValueError("Candidate digest mismatch")
        validate_sources(client, candidate)
        expected_digest = candidate.digest
    return _examine(
        client,
        manifest,
        repour=repour,
        schematic=schematic,
        footprint=footprint,
        expected_digest=expected_digest,
    )


def _examine(
    client: Client,
    manifest: Path,
    *,
    repour,
    expected_digest,
    schematic=True,
    footprint=None,
) -> dict:
    """Repour only bytes already validated by examine or the candidate transaction."""
    path = manifest.resolve(strict=True)
    if path.suffix != ".eprj3":
        raise ValueError("A local folder manifest is required")
    profile = json.loads(path.read_text())["profile"]
    if len(profile["boards"]) != 1 or len(profile["pcbs"]) != 1:
        raise ValueError("Expected one board and one PCB")
    (board,) = profile["boards"].values()
    (pcb,) = profile["pcbs"].values()
    if pcb["board"] != board["uuid"]:
        raise ValueError("Unlinked PCB")
    pages = sorted(profile["sheets"]) if schematic else []
    if schematic and (
        not pages
        or any(
            profile["schematics"][sheet["schematic_uuid"]]["board"] != board["uuid"]
            for sheet in profile["sheets"].values()
        )
    ):
        raise ValueError("Missing or unlinked schematic pages")
    layers = []
    if repour:
        (source,) = (path.parent / "pcb").glob("*.epcb2")
        docs = read_documents(source)
        from .stackup import copper_ids

        doc = docs[pcb["uuid"]]
        active = copper_ids(doc)
        pours = {r["layerId"] for h, r in doc if h["type"] == "POUR"}
        if not pours.issubset(active):
            raise ValueError(f"Disabled pour layers {sorted(pours.difference(active))}")
        layers = [layer for layer in active if layer in pours]
    if expected_digest is not None and project_digest(path) != expected_digest:
        raise ValueError("Candidate digest mismatch")
    with _closed_project(client, path, require_half_offline=True) as session:
        project = client.inspect_project(session)["project"]["uuid"]
        if expected_digest is not None and project_digest(path) != expected_digest:
            raise ValueError("Candidate digest changed before invoke")
        client._require_local_project(session, path)
        result = client._invoke(
            session,
            "native.js",
            {
                "project": project,
                "board": board["title"],
                "pcb": pcb["uuid"],
                "pages": pages,
                "repour": repour,
                "layers": layers,
                **({"footprint": footprint} if footprint else {}),
            },
        )
        client._require_local_project(session, path)
        result = json.loads(result["json"])
        if (
            result.get("project") != project
            or result.get("board") != board["title"]
            or result.get("pcb") != pcb["uuid"]
            or sorted(result["sheets"]) != pages
        ):
            raise ValueError("Native target or schematic page mismatch")
        result["session"] = session
        return result


def examine_unchanged(client: Client, project: Project) -> dict:
    """Read a saved project in a private session and verify its files after close."""
    report = examine(client, project.manifest)
    if inventory(project.manifest.parent) != project.files:
        raise ValueError("Project changed during inspection")
    return report


def groups(pin_nets: dict[tuple[str, str], str]) -> list:
    """Connection partitions. Unnamed NC pins are distinct singletons."""
    from collections import defaultdict

    by_net = defaultdict(list)
    for key, net in pin_nets.items():
        if not isinstance(net, str):
            raise TypeError(f"Unknown net for {key}")
        by_net[net or key].append(key)
    return sorted(sorted(pins) for pins in by_net.values())


def compare_connections(report: dict) -> dict:
    """Check each page's board-level JLCEDA netlist against physical numbered pads."""
    differences = []
    if not report["sheets"] or not report["components"]:
        raise ValueError("Missing schematic or board")
    physical = {}
    refs = {}
    for component in report["components"]:
        ref = component["Designator"]
        if not ref or ref in refs:
            raise ValueError("Ambiguous PCB designator")
        refs[ref] = component
        for pad in component["pads"]:
            key = ref, pad["PadNumber"]
            if not key[1]:
                if pad["Net"]:
                    raise ValueError("Unnamed connected pad")
                continue
            if key in physical and physical[key] != pad["Net"]:
                raise ValueError("Split pad number")
            physical[key] = pad["Net"]
    pcb = report["pcbNetlist"]["components"]
    mechanical = report.get("mechanical", [])
    if (
        not isinstance(mechanical, list)
        or not all(isinstance(ref, str) and ref in refs for ref in mechanical)
        or len(set(mechanical)) != len(mechanical)
    ):
        raise ValueError("Expected unique PCB mechanical designators")
    excluded = set()
    for ref in mechanical:
        component = refs[ref]
        key = component["UniqueId"]
        part = pcb.get(key)
        if (
            not key
            or not part
            or part["props"]["Designator"] != ref
            or part["props"]["Footprint"] != component["Footprint"]["uuid"]
            or not component["pads"]
            or any(p["PadNumber"] != "" or p["Net"] != "" for p in component["pads"])
            or any(pin or info["net"] != "" for pin, info in part["pinInfoMap"].items())
        ):
            raise ValueError(
                f"Expected unnumbered, unconnected mechanical pads on {ref}"
            )
        excluded.add(key)
    electrical_ids = {c["UniqueId"] for c in refs.values()} - excluded
    board_pins = {
        (part["props"]["Designator"], pin): info["net"]
        for part in pcb.values()
        for pin, info in part["pinInfoMap"].items()
        if pin or info["net"]
    }
    if board_pins != physical:
        differences.append(["pcb", "pin nets"])
    for page, reading in report["sheets"].items():
        schematic = reading["netlist"]["components"]
        expected = {}
        if (
            set(schematic) != pcb.keys() - excluded
            or set(schematic) != electrical_ids
            or len(schematic) + len(excluded) != len(refs)
        ):
            differences.append([page, "component identities"])
        for key, part in schematic.items():
            props = part["props"]
            ref = props["Designator"]
            observed = pcb.get(key, {})
            if (
                ref not in refs
                or refs[ref]["UniqueId"] != key
                or refs[ref]["Footprint"]["uuid"] != props.get("Footprint")
            ):
                differences.append([page, ref, "identity or footprint"])
            for name in (
                "Designator",
                "Footprint",
                "Device",
                "Add into BOM",
                "Convert to PCB",
            ):
                if name not in props or props[name] != observed.get("props", {}).get(
                    name
                ):
                    differences.append([page, ref, name])
            for pin, value in part["pinInfoMap"].items():
                if not pin or (ref, pin) in expected:
                    raise ValueError("Ambiguous schematic pin")
                expected[ref, pin] = value["net"]
        if not expected or {(k, not bool(n)) for k, n in expected.items()} != {
            (k, not bool(n)) for k, n in physical.items()
        }:
            differences.append([page, "missing pins or NC assignment"])
        if groups(expected) != groups(physical):
            differences.append([page, "pin groups"])
    return {
        **({"mechanical": sorted(mechanical)} if mechanical else {}),
        "numbered_pins": len(physical),
        "components": len(refs),
        "pages": len(report["sheets"]),
        "differences": differences,
    }


def _drc_clean(drc: dict) -> bool:
    return (
        drc["state"] == "passed"
        and drc["failedItems"] == drc["totalCount"] == 0
        and not drc["violations"]
        and all(g["count"] == 0 for g in drc["groups"])
    )


def drc_passed(drc: dict) -> bool:
    """Require a completed check with rule groups and zero violations."""
    return bool(drc["groups"]) and _drc_clean(drc)


def check_project(
    client: Client, path: Path, out: Path, *, mechanical=()
) -> tuple[dict, int]:
    """Return (summary, exit_code) and save the complete native-check at out.

    Read the sealed receipt with read_check(out, Project.read(path)). Its
    report field contains the session, ruleSet, DRC, sheets and copper.
    """
    return _write_project_check(
        client, path, out, published_at=out, mechanical=mechanical
    )


def _write_project_check(
    client: Client, path: Path, out: Path, *, published_at: Path, mechanical=()
) -> tuple[dict, int]:
    """Write the receipt with its final path, including when staging a bundle."""
    try:
        from .copper import CopperBoard, Design, copper_issues
    except ModuleNotFoundError as error:
        raise EasyEDAError(
            "MISSING_EXTRA", "Install easyeda-powertoys[design]."
        ) from error
    root = path.resolve().parent
    if out.resolve().is_relative_to(root) or out.exists():
        raise EasyEDAError(
            "OUTPUT_CONFLICT",
            "Choose an unused JSON file outside the project directory.",
        )
    try:
        project = Project.read(path)
        before = project.digest
        if isinstance(mechanical, (str, bytes)):
            raise TypeError("Supply a list of mechanical designators")
        report = examine_unchanged(client, project)
        if mechanical:
            report["mechanical"] = list(mechanical)
        report["project_sha256"] = before
        from .electrical import electrical

        selected = project.board()
        report["electrical"] = electrical(
            report, selected.pcb, [d.uuid for d in selected.sheets]
        )
        connection = report["electrical"]["connection"]
        sources = list((root / "pcb").glob("*.epcb2"))
        if len(sources) != 1:
            raise ValueError("Expected a single PCB file")
        design = Design(read_documents(sources[0]))
        report["design_sha256"] = design_digest(design.docs)
        if design.doc[0][1]["uuid"] != report["pcb"]:
            raise ValueError("Mismatched board file")
        from .measurements import manufacturing_gaps

        board = CopperBoard.from_report(design, report)
        geometry = board.audit()
        geometry["manufacturing_gaps"] = manufacturing_gaps(board)
        drc = report["drc"]
        erc = [e for s in report["sheets"].values() for e in s["erc"]]
        passed = (
            drc_passed(drc)
            and not connection["differences"]
            and all(e["type"] == "warn" for e in erc)
            and not any(copper_issues(geometry))
        )
    except (IndexError, KeyError, TypeError, ValueError) as error:
        raise EasyEDAError("INCOMPLETE_DESIGN", str(error)) from error
    summary = {
        "status": ("warnings" if erc else "passed") if passed else "failed",
        "connections": connection,
        "pcb_drc": drc["totalCount"],
        "erc_by_page": {page: len(s["erc"]) for page, s in report["sheets"].items()},
        "geometry": geometry,
        "out": str(published_at),
    }
    if (
        connection.get("mechanical")
        and not connection["differences"]
        and any(
            isinstance(v, dict) and v.get("ruleName") == "Import Changes"
            for v in drc.get("violations") or ()
        )
    ):
        summary["hint"] = (
            "Review Import Changes in Pro. --mechanical only affects SDK comparison. "
            "For PCB-only mounting holes with pinless symbols, preview native-pair-holes."
        )
    evidence = seal(
        {
            "schema": "native-check/2",
            "summary": summary,
            "report": report,
            "files": project.files,
        }
    )
    with out.open("x", encoding="utf-8") as f:
        json.dump(
            evidence,
            f,
            ensure_ascii=False,
            allow_nan=False,
        )
    return summary, 0 if passed else 3


def seal(obj):
    content = json.dumps(
        obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return {**obj, "sha256": hashlib.sha256(content).hexdigest()}


def verified(value, schema):
    payload = {k: v for k, v in value.items() if k != "sha256"}
    if value.get("schema") != schema or seal(payload) != value:
        raise ValueError("Expected passing, unmodified " + schema + " receipt")
    return value


def read_check(path: Path, project: Project) -> dict:
    """Load a native-check/2 receipt bound to a saved project, including failures.

    This checks integrity and identity, not approval. Inspect summary and report
    before using the result. Pass the complete receipt to CopperBoard and just
    its report field to pcb.verify_refill or compare_connections.
    """
    from .eprj3 import decode

    value = decode(path.read_bytes())
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("report"), dict)
        or not isinstance(value.get("summary"), dict)
    ):
        raise ValueError(  # noqa: TRY004 - invalid receipt shape
            "Expected the full native-check/2 receipt written by check_project"
        )
    proof = verified(value, "native-check/2")
    report = proof["report"]
    board = project.board()
    if (
        proof.get("files") != project.files
        or report.get("project_sha256") != project.digest
        or report.get("board") != board.title
        or report.get("pcb") != board.pcb.uuid
        or not isinstance(report.get("sheets"), dict)
        or {s.uuid for s in board.sheets} != report["sheets"].keys()
    ):
        raise ValueError("Native receipt does not match project, board, PCB or pages")
    return proof


def project_digest(manifest: Path):
    """Bind native evidence to the manifest, PCB, schematic pages and local definitions."""
    root = manifest.resolve(strict=True).parent
    return digest(inventory(root))


def require_copper(project, proof):
    """A sealed historical success cannot authorize release of a newly detected defect."""
    from .copper import CopperBoard

    if proof.get("files") != project.files:
        raise ValueError("Changed project files")
    _require_clean_copper(proof, CopperBoard.from_project(project, evidence=proof))


def _require_clean_copper(proof, board):
    from .copper import copper_issues

    for source, audit in (
        ("receipt", proof["summary"].get("geometry")),
        ("readback", board.audit()),
    ):
        failed, missing = copper_issues(audit)
        if failed or missing:
            raise ValueError(
                f"Invalid copper {source}, failed {failed}, missing {missing}. Repeat native-check."
            )


def export_native(
    client: Client, manifest: Path, against: Path, out: Path, *, ipc2581c=False
):
    """Capture raw Pro manufacturing outputs. This does not qualify the films."""
    from .manufacturing import decode_exports

    manifest = manifest.resolve(strict=True)
    if out.exists() or out.resolve().is_relative_to(manifest.parent):
        raise EasyEDAError(
            "OUTPUT_CONFLICT", "Use a new directory outside the project."
        )
    try:
        from .eprj3 import decode

        evidence = decode(against.read_bytes())
        verified(evidence, "native-check/2")
        report = evidence["report"]
        digest = project_digest(manifest)
        if (
            digest != report["project_sha256"]
            or report.get("design_sha256")
            != design_digest(
                read_documents(next((manifest.parent / "pcb").glob("*.epcb2")))
            )
            or evidence["summary"]["status"] not in ("passed", "warnings")
            or evidence["summary"]["pcb_drc"] != 0
            or compare_connections(report)["differences"]
        ):
            raise ValueError("Expected passing native-check for this saved project")
        profile = json.loads(manifest.read_text())["profile"]
        (board,) = profile["boards"].values()
        (pcb,) = profile["pcbs"].values()
        if (
            board["title"] != report["board"]
            or pcb["uuid"] != report["pcb"]
            or pcb["board"] != board["uuid"]
        ):
            raise EasyEDAError(
                "TARGET_MISMATCH", "Board or PCB differs from the checked project."
            )
        with _closed_project(client, manifest, require_half_offline=True) as session:
            target = {
                "project": client.inspect_project(session)["project"]["uuid"],
                "board": report["board"],
                "pcb": report["pcb"],
            }
            if not target["project"] or target["project"] != report["project"]:
                raise EasyEDAError(
                    "TARGET_MISMATCH", "Native check belongs to a different project."
                )
            project = Project.read(manifest)
            require_copper(project, evidence)
            if not drc_passed(report["drc"]) or any(
                e["type"] != "warn"
                for page in report["sheets"].values()
                for e in page["erc"]
            ):
                raise ValueError("Invalid DRC or ERC evidence")
            client._require_local_project(session, manifest)
            native = client._invoke(
                session,
                "native_films.js",
                dict(target, operation="manufacture", ipc2581c=ipc2581c),
            )
            client._require_local_project(session, manifest)
            if native.get("target") != target or native.get("status") != "exported":
                raise ValueError("Native export target mismatch")
        if project_digest(manifest) != digest:
            raise ValueError("Project changed during export")
        data = decode_exports(native)
        if ipc2581c:
            import base64

            from .fab.ipc2581 import read_ipc2581

            entry = native["files"]["ipc"]
            xml = base64.b64decode(entry["base64"], validate=True)
            if len(xml) != entry["byte_count"]:
                raise ValueError("Truncated IPC-2581C")
            read_ipc2581(xml, revision="C")
            data["ipc"] = xml
    except EasyEDAError as error:
        if str(error).startswith("MISSING_EXPORT:"):
            raise EasyEDAError("INCOMPLETE_EXPORT", str(error)) from error
        raise
    except (KeyError, ValueError, TypeError, IndexError) as error:
        raise EasyEDAError("INCOMPLETE_EXPORT", str(error)) from error
    out.mkdir(parents=True)
    files = {}
    for name, content in data.items():
        file = name + {"gerber": ".zip", "ipc": ".xml"}.get(name, ".csv")
        (out / file).write_bytes(content)
        files[file] = hashlib.sha256(content).hexdigest()
    result = {
        "status": "captured",
        "schema": "native-films/2",
        "check_sha256": evidence["sha256"],
        "project_sha256": digest,
        "target": target,
        "files": files,
    }
    result = seal(result)
    (out / "receipt.json").write_text(json.dumps(result, indent=2))
    return result


def _summary_matches(summary, stored):
    """Compare exact JSON values across the tuple-to-array serialization boundary."""
    return seal(summary)["sha256"] == seal(stored)["sha256"]


def check_refill_identity(project: Project, report: dict) -> None:
    """Match the saved target and require a positive rebuild count per pour layer."""
    selected = project.board()
    expected = {s.uuid for s in selected.sheets}
    if not expected or set(report["sheets"]) != expected:
        raise ValueError("Missing or unexpected schematic pages")
    if (
        not report["session"]
        or not report["project"]
        or report["board"] != selected.title
        or report["pcb"] != selected.pcb.uuid
    ):
        raise ValueError("Unexpected native refill target")
    layers = {str(a.body["layerId"]) for a in selected.pcb.of("POUR")}
    rebuilt = report["rebuilt"]
    if (
        not layers
        or not isinstance(rebuilt, dict)
        or rebuilt.keys() != layers
        or any(type(n) is not int or n <= 0 for n in rebuilt.values())
    ):
        raise ValueError("Missing rebuilt copper layers")


def verify_candidate(
    pcb, destination, *, client, expected_digest, allow_primitives, movable
):
    """Check a local candidate. Never publish a success receipt for a failed stage."""
    from .easyeda_design import StaleDesignError

    design = pcb.design
    design.assert_current()
    if expected_digest != design.version:
        raise StaleDesignError("Stale candidate digest")
    if not pcb.needs_repour or design.pcb is not pcb:
        raise ValueError("Expected a bound candidate requiring repour")

    def prepare(folder):
        return design.save_copy(
            folder,
            client=client,
            expected_digest=expected_digest,
            allow_primitives=allow_primitives,
            movable=movable,
        )

    return _verify_refill_copy(
        client,
        destination,
        design.project.source,
        design.board_uuid,
        pcb.uuid,
        design.preview(),
        prepare,
    )


def _verify_refill_copy(
    client, destination, source, board_uuid, pcb_uuid, preview, prepare
):
    from .candidate import preflight_geometry
    from .eprj3 import compact, decode
    from .pcb import verify_refill
    from .transaction import CopyReceipt, publish_copy

    expected_digest = source.digest
    out = Path(destination)
    if (
        ".." in out.parts
        or out.is_symlink()
        or out.parent.is_symlink()
        or out.resolve().is_relative_to(source.manifest.parent.resolve())
    ):
        raise ValueError("Choose a new directory outside the project")
    out = out.resolve()
    out.mkdir()

    def record(name, data):
        with (out / name).open("x", encoding="utf-8") as f:
            f.write(compact(data))

    stage = "prepare"
    try:
        record("preview.json", preview)
        seed = prepare(out / "input")
        before = Project.read(seed.path)
        if (
            seed.digest != before.digest
            or seed.path.parent != out / "input"
            or seed.baseline != expected_digest
            or seed.board != board_uuid
            or seed.pcb != pcb_uuid
        ):
            raise ValueError("Candidate copy receipt mismatch")
        stage = "preflight"
        record("preflight.json", preflight_geometry(before))
        path = publish_copy(
            before.manifest, out / "project", seed.digest, {}, Project.read
        )
        stage = "repour"
        saved = _examine(client, path, repour=True, expected_digest=seed.digest)
        record("saved.json", saved)
        check_refill_identity(before, saved)
        final = Project.read(path)
        stage = "reopen"
        check = out / "reopened.json"
        summary, status = check_project(client, path, check)
        evidence = verified(decode(check.read_bytes()), "native-check/2")
        reopened = evidence["report"]
        if (
            reopened["project_sha256"] != final.digest
            or evidence["files"] != final.files
            or not _summary_matches(summary, evidence["summary"])
            or project_digest(path) != final.digest
        ):
            raise ValueError("Reopened project receipt mismatch")
        stage = "compare"
        if project_digest(source.manifest) != expected_digest:
            raise ValueError("Original project changed")
        if project_digest(before.manifest) != seed.digest:
            raise ValueError("Candidate input changed")
        delta = verify_refill(before, final, saved, reopened)
        record("delta.json", delta)
        if status or summary["status"] not in {"passed", "warnings"}:
            raise ValueError("Native checks failed. Inspect reopened.json")
        sessions = (saved["session"], reopened["session"])
        violations = tuple(
            v for sheet in reopened["sheets"].values() for v in sheet["erc"]
        )
        result = CopyReceipt(
            path,
            expected_digest,
            final.digest,
            board_uuid,
            pcb_uuid,
            "repoured-reopened-" + summary["status"],
            sessions,
            violations,
        )
        receipt = seal(
            {
                "schema": "native-refill/1",
                "baseline": expected_digest,
                "candidate": seed.digest,
                "final": final.digest,
                "board": board_uuid,
                "pcb": pcb_uuid,
                "sessions": sessions,
                "version": saved["version"],
                "status": summary["status"],
                "artifacts": {
                    name: hashlib.sha256((out / name).read_bytes()).hexdigest()
                    for name in (
                        "preview.json",
                        "preflight.json",
                        "saved.json",
                        "reopened.json",
                        "delta.json",
                    )
                },
            }
        )
        record("receipt.json", receipt)
        return result
    except Exception as error:
        record(
            "failure.json",
            {
                "stage": stage,
                "status": "failed",
                "error": str(error),
                "type": type(error).__name__,
                "baseline": expected_digest,
            },
        )
        raise


def verify_refill_bundle(directory: Path, *, expected_digest: str) -> dict:
    """Revalidate closed candidate artifacts offline against a known baseline digest.

    The digests detect stale or damaged files. They do not authenticate their author.
    Never treat an interrupted or failed run as a verification receipt.
    """
    from .candidate import preflight_geometry
    from .eprj3 import decode
    from .pcb import verify_refill

    root = Path(directory)
    if root.is_symlink() or (root / "failure.json").exists():
        raise ValueError("Expected a completed verification directory")

    def read(name, expected=None):
        path = root / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing or unsafe artifact {name}")
        data = path.read_bytes()
        if expected is not None and hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Changed artifact {name}")
        return decode(data)

    receipt = verified(read("receipt.json"), "native-refill/1")
    names = (
        "preview.json",
        "preflight.json",
        "saved.json",
        "reopened.json",
        "delta.json",
    )
    if (
        receipt["baseline"] != expected_digest
        or set(receipt["artifacts"]) != set(names)
        or receipt["status"] not in {"passed", "warnings"}
    ):
        raise ValueError("Wrong baseline or incomplete verification receipt")
    preview, plan, saved, evidence, delta = (
        read(name, receipt["artifacts"][name]) for name in names
    )
    verified(evidence, "native-check/2")
    reopened = evidence["report"]
    projects = []
    for name, field in (("input", "candidate"), ("project", "final")):
        folder = root / name
        (path,) = folder.glob("*.eprj3")
        if path.is_symlink() or folder.is_symlink():
            raise ValueError("Unsafe verification project")
        project = Project.read(path)
        if project.digest != receipt[field]:
            raise ValueError(f"Stale {name} project")
        projects.append(project)
    before, final = projects
    check_refill_identity(before, saved)
    if (
        preview["baseline"] != expected_digest
        or preflight_geometry(before) != plan
        or [saved["session"], reopened["session"]] != receipt["sessions"]
        or receipt["version"] != reopened["version"]
        or receipt["board"] != final.board().uuid
        or receipt["pcb"] != final.board().pcb.uuid
        or reopened["project_sha256"] != final.digest
        or evidence["files"] != final.files
        or evidence["summary"]["status"] != receipt["status"]
        or evidence["summary"]["pcb_drc"]
        or not drc_passed(reopened["drc"])
        or compare_connections(reopened)["differences"]
    ):
        raise ValueError("Inconsistent refill binding")
    require_copper(final, evidence)
    if verify_refill(before, final, saved, reopened) != delta:
        raise ValueError("Inconsistent refill comparison")
    return receipt
