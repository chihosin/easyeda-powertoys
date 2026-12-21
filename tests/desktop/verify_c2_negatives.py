"""Replay C2 rejection checks on copies of a genuine sealed native routing job."""

from __future__ import annotations

import argparse
import json
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from verify_c2 import _dump, _fingerprint, _native, _read, _require, edit_probe


def _copy_job(job: Path, shadow: Path) -> Path:
    shutil.copytree(job, shadow)
    receipt = _read(shadow / "status.json")
    _require(
        receipt["status"] == "verified" and Path(receipt["out"]) == job,
        "The input must be a genuine verified candidate in its recorded job directory.",
    )
    # The directory locator is not part of the sealed candidate ID. Keep
    # every bound observation and artifact intact on the oracle's shadow job.
    receipt["out"] = str(shadow)
    ledger = shadow / "status.json"
    ledger.unlink()
    _dump(ledger, receipt)
    return shadow


def _apply(cli: Path, job: Path, output: Path) -> tuple[int, dict]:
    result = subprocess.run(
        [str(cli), "pcb", "route-apply", "--candidate", str(job), "--out", str(output)],
        capture_output=True,
        check=False,
        timeout=60,
    )
    return result.returncode, json.loads(result.stdout)


def _reject(cli: Path, job: Path, out: Path, expected: str) -> dict:
    code, result = _apply(cli, job, out)
    detail = result.get("error", {})
    _require(
        code != 0 and detail.get("code") == expected and not out.exists(),
        f"Expected {expected} with no published project, got {result}.",
    )
    return {
        "status": "rejected",
        "exit_code": code,
        "error": detail,
        "published": False,
    }


def _experiment_edit(
    args: argparse.Namespace, project: Path, label: str, track: dict
) -> Path:
    target = args.receipt["target"]
    out = args.out / label
    edit_probe(
        argparse.Namespace(
            client=args.client,
            source=project,
            board=target["board"],
            pcb=target["pcb"],
            out=out,
            track=track["id"],
            net=track["net"],
            expected_width=track["width"],
            width=track["width"] + 0.5,
            allow_locked=True,
        )
    )
    return Path(_read(out / "editable.json")["copy"])


def _source_rejection(
    args: argparse.Namespace, shadow: Path, source: Path, edited: Path
) -> dict:
    _require(
        source.suffix == ".eprj3" and source.is_relative_to(args.allowed_source_root),
        "The source must be a disposable native folder input under the approved experiment root.",
    )
    sessions = _native(args.client, "session", "list")
    rows = sessions.get("sessions") if isinstance(sessions, dict) else sessions
    _require(isinstance(rows, list), "Native session list is unavailable.")
    matching = [row for row in rows if Path(row.get("path") or ".").resolve() == source]
    # The installed native CLI retains closed session entries. A checked
    # closed entry returns SESSION_CLOSED even to a read-only native invoke.
    _dump(args.out / "source-session-status.json", {"sessions": matching})
    _require(
        all(row.get("status") == "closed" for row in matching),
        "The disposable source is open in an editor session.",
    )
    initial = _fingerprint(source)
    _require(
        _fingerprint(edited) != initial, "The native source mutation was not persisted."
    )
    # Test the actual bound source path. The original closed directory is
    # parked by rename, never edited or regenerated, and restored in finally.
    # Do not let a temporary-directory finalizer delete the parked original
    # if a platform error interrupts restoration.
    scratch = Path(
        tempfile.mkdtemp(prefix=".c2-source-oracle-", dir=source.parent.parent)
    )
    substitute = scratch / "substitute"
    shutil.copytree(edited.parent, substitute)
    saved = scratch / "retained-original"
    source.parent.rename(saved)
    try:
        substitute.rename(source.parent)
        result = _reject(args.cli, shadow, args.out / "rejected-source", "STALE_SOURCE")
    finally:
        if source.parent.exists():
            source.parent.rename(substitute)
        saved.rename(source.parent)
    shutil.rmtree(scratch)
    _require(
        _fingerprint(source) == initial,
        "Native source bytes did not match after restoration.",
    )
    return result | {"original_restored": True, "original_files": initial}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--locked-track", type=Path, required=True)
    parser.add_argument("--allowed-source-root", type=Path, required=True)
    args = parser.parse_args()
    args.candidate = args.candidate.resolve()
    args.out = args.out.resolve()
    args.allowed_source_root = args.allowed_source_root.resolve()
    args.out.mkdir(parents=True)
    args.receipt = _read(args.candidate / "status.json")
    original_candidate = _fingerprint(args.candidate / "status.json")
    source = Path(args.receipt["source"]["path"]).resolve()
    track = _read(args.locked_track)["locked_vcc"]["tracks"][0]
    statuses = {}

    ses_job = _copy_job(args.candidate, args.out / "changed-ses")
    ses = ses_job / args.receipt["artifacts"]["original_ses"]["file"]
    ses.chmod(ses.stat().st_mode | stat.S_IWUSR)
    with ses.open("ab") as file:
        file.write(b"\n(c2-invalid-ses")
    statuses["tampered_ses"] = _reject(
        args.cli, ses_job, args.out / "rejected-ses", "STALE_ARTIFACT"
    )

    copper_job = _copy_job(args.candidate, args.out / "changed-copper")
    candidate_project = copper_job / args.receipt["artifacts"]["project"]["file"]
    edited_copper = _experiment_edit(
        args, candidate_project, "native-protected-edit", track
    )
    shutil.copytree(edited_copper.parent, candidate_project.parent, dirs_exist_ok=True)
    statuses["altered_protected_copper"] = _reject(
        args.cli, copper_job, args.out / "rejected-copper", "STALE_ARTIFACT"
    )

    source_job = _copy_job(args.candidate, args.out / "changed-source")
    edited_source = _experiment_edit(args, source, "native-source-edit", track)
    statuses["changed_source"] = _source_rejection(
        args, source_job, source, edited_source
    )
    code, recovered = _apply(args.cli, source_job, args.out / "recovered")
    _require(
        code == 0
        and recovered.get("status") == "applied"
        and recovered.get("engine_launches") == 0
        and recovered.get("write_calls") == 0,
        f"The genuine sealed job did not apply after source restoration: {recovered}.",
    )
    _require(
        _fingerprint(args.candidate / "status.json") == original_candidate,
        "The genuine job directory changed during the independent negatives.",
    )
    _dump(
        args.out / "rejections.json",
        {
            "status": "verified",
            "candidate": args.receipt["candidate_id"],
            "negative_cases": statuses,
            "recovered_from_same_candidate": recovered,
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
