"""Route one open net on a private local project copy."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._desktop import EasyEDAError, object_value, string_value
from .dangling import _TOLERANCE_MIL, scan_dangling
from .layout import _copy_saved, _folder_files
from .route_checks import check_baseline, verify_route
from .specctra import filter_ses, inspect_dsn

if TYPE_CHECKING:
    from .client import Client

_BANNER = re.compile(r"\bFreerouting CLI v(\d+\.\d+\.\d+[^\s]*)")


def _json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False
    ).encode()


def _sha(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _private_file(path: Path) -> None:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise EasyEDAError(
            "INVALID_ARTIFACT", f"Expected a private regular job file at {path}."
        )


def _project_sha(path: Path) -> str:
    _private_file(path)
    if path.suffix.lower() == ".eprj3":
        return hashlib.sha256(_json(_folder_files(path.parent))).hexdigest()
    return _sha(path)


class _Job:
    def __init__(
        self, out: Path, source: Path, board: str, pcb: str, nets: tuple[str, ...]
    ) -> None:
        try:
            out.mkdir(mode=0o700, parents=True)
        except FileExistsError as error:
            raise EasyEDAError(
                "OUTPUT_EXISTS", f"Choose a new job directory. {out} exists."
            ) from error
        self.root = out.resolve()
        self.copy = (
            self.root / source.stem / source.name
            if source.suffix.lower() == ".eprj3"
            else self.root / "candidate.eprj2"
        )
        self.record = {
            "schema": 1,
            "job": uuid.uuid4().hex,
            "out": str(self.root),
            "working_copy": str(self.copy),
            "source": {"path": str(source)},
            "target": {"board": board, "pcb": pcb, **_net_record(nets)},
            "artifacts": {},
            "sessions": [],
        }
        self.update("copy", status="running")

    def update(self, stage: str, **fields: Any) -> None:
        self.record.update(stage=stage, **fields)
        temporary = self.root / ".status.json.tmp"
        temporary.write_bytes(_json(self.record) + b"\n")
        temporary.replace(self.root / "status.json")

    def seal(self, name: str, path: Path, *, read_only: bool = True) -> str:
        _private_file(path)
        if read_only:
            path.chmod(0o400)
        digest = _sha(path)
        self.record["artifacts"][name] = {"file": path.name, "sha256": digest}
        return digest

    def write(self, name: str, filename: str, data: bytes) -> Path:
        path = self.root / filename
        with path.open("xb") as file:
            file.write(data)
        self.seal(name, path)
        return path

    def read(self, name: str) -> bytes:
        artifact = self.record["artifacts"][name]
        path = self.root / artifact["file"]
        _private_file(path)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != artifact["sha256"]:
            raise EasyEDAError("STALE_ARTIFACT", f"Job file {path.name} changed.")
        return data


def _copy_source(client: Client, source: Path, copy: Path) -> str:
    if client._desktop.require_connection(allow_disconnected=True)["connected"]:
        for session in client._sessions().values():
            path = session.get("path")
            if not path:
                continue
            try:
                is_source = source.samefile(path)
            except FileNotFoundError:
                continue
            if is_source:
                raise EasyEDAError(
                    "SOURCE_OPEN", f"Close the source project first. {source}"
                )

    digest = _project_sha(source)
    if source.suffix.lower() == ".eprj3":
        _copy_saved(source, copy)
    else:
        with source.open("rb") as original, copy.open("xb") as destination:
            shutil.copyfileobj(original, destination)
    if _project_sha(copy) != digest or _project_sha(source) != digest:
        raise EasyEDAError(
            "STALE_SOURCE", "The source changed while the project copy was made."
        )
    return digest


@contextmanager
def _project_session(client: Client, job: _Job) -> Iterator[str]:
    _private_file(job.copy)
    opened = client.open_project(job.copy)
    session = opened["session"]
    entry = {"id": session, "closed": False, "stage": job.record["stage"]}
    job.record["sessions"].append(entry)
    failure = None
    try:
        job.update(job.record["stage"])
        yield session
    except BaseException as error:
        failure = error
        raise
    finally:
        try:
            client.close_project(session)
            entry["closed"] = True
        except (EasyEDAError, OSError) as error:
            if failure is None:
                raise
            failure.add_note(f"Closing the owned session {session} failed. {error}")


@contextmanager
def _native_response(description: str) -> Iterator[None]:
    try:
        yield
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise EasyEDAError(
            "INVALID_RESPONSE", f"Invalid native {description}. {error}"
        ) from error


def _identity(
    client: Client, session: str, board: str, pcb: str
) -> tuple[dict[str, str], str]:
    tree = client.inspect_project(session)
    with _native_response("project tree"):
        matches = [
            document
            for item in tree["boards"]
            if item["name"] == board
            for document in item["pcbs"]
            if document["uuid"] == pcb
        ]
        project = tree["project"]["uuid"]
        version = tree["client_version"]
    if len(matches) != 1:
        raise EasyEDAError(
            "INVALID_TARGET",
            f"Expected one PCB {pcb!r} owned by Board {board!r} in the copy.",
        )
    return {"project": project, "board": board, "pcb": pcb}, version


def _observe(client: Client, session: str, target: dict[str, str]) -> dict[str, Any]:
    result = client._invoke(session, "route.js", {"operation": "observe", **target})
    with _native_response("routing observation"):
        return (
            object_value(json.loads(result["payload"]), "routing observation")
            if "payload" in result
            else result
        )


def check_pcb_dangling(
    client: Client, *, session: str, project: str, board: str, pcb: str
) -> dict[str, Any]:
    """Read all copper on a selected PCB without changing the project."""
    target, version = _identity(client, session, board, pcb)
    if target["project"] != project:
        raise EasyEDAError(
            "INVALID_TARGET", "The session belongs to a different project."
        )
    native = _observe(client, session, target)
    with _native_response("dangling track observation"):
        return {"target": target, "client_version": version, **scan_dangling(native)}


def _check_dangling_result(before: dict, after: dict, nets: tuple[str, ...]) -> None:
    if after["status"] != "complete":
        raise EasyEDAError(
            "INCOMPLETE_DANGLING_CHECK",
            "Cannot verify dangling tracks on the reopened PCB.",
        )
    baseline = {}
    for issue in before["issues"]:
        baseline.setdefault((issue["net"], issue["layer"]), []).extend(
            issue["open_ends_mil"]
        )
    blocking = []
    for issue in after["issues"]:
        net, layer = issue["net"], issue["layer"]
        if net in nets or any(
            not any(
                math.dist(point, old) <= _TOLERANCE_MIL
                for old in baseline.get((net, layer), [])
            )
            for point in issue["open_ends_mil"]
        ):
            blocking.append(issue)
    if blocking:
        raise EasyEDAError(
            "DANGLING_TRACKS",
            f"{len(blocking)} dangling track(s) on routed nets or newly exposed elsewhere. "
            "See dangling-after.json for the nets and open endpoints.",
        )


def _native_digest(observation: dict[str, Any]) -> str:
    # The DRC timestamp and generated ratline IDs belong to the observation run.
    drc = {
        key: value for key, value in observation["drc"].items() if key != "checkedAt"
    }
    ratlines = [
        {key: value for key, value in row.items() if key != "primitiveId"}
        for row in observation["ratlines"]
    ]
    normalized = {**observation, "drc": drc, "ratlines": ratlines}
    for section in (
        "pads",
        "lines",
        "vias",
        "components",
        "ratlines",
        "outline",
        "holes",
        "regions",
        "pours",
        "poured",
    ):
        if section not in normalized:
            continue
        normalized[section] = sorted(normalized[section], key=_json)
    return hashlib.sha256(_json(normalized)).hexdigest()


def _engine_path(path: Path | str | None) -> Path:
    executable = (
        Path(path).expanduser() if path is not None else shutil.which("freerouting")
    )
    if executable is None:
        raise EasyEDAError(
            "ENGINE_NOT_FOUND",
            "Install the local Freerouting CLI or pass --freerouting.",
        )
    result = Path(executable).resolve()
    if not result.is_file() or not os.access(result, os.X_OK):
        raise EasyEDAError(
            "ENGINE_NOT_FOUND", f"Freerouting executable unavailable at {result}."
        )
    return result


def freerouting_info(path: Path | str | None = None) -> dict[str, Any]:
    """Identify the optional local Freerouting executable without starting a solve."""
    location = {}
    try:
        executable = _engine_path(path)
        location["path"] = str(executable)
        try:
            help_result = subprocess.run(
                [str(executable), "--help"],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise EasyEDAError(
                "ENGINE_PROBE_FAILED", f"Could not read Freerouting help. {error}"
            ) from error
        if help_result.returncode or not (
            banner := _BANNER.search(help_result.stdout + help_result.stderr)
        ):
            raise EasyEDAError(
                "UNKNOWN_ENGINE_VERSION",
                "Freerouting help did not report its CLI version.",
            )
    except EasyEDAError as error:
        return {
            "status": "unavailable",
            **location,
            "error": {"code": error.code, "message": str(error)},
        }
    return {"status": "ready", **location, "version": banner[1]}


def _stop_engine(process: subprocess.Popen) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:
        process.kill()
    process.wait()


def _solve(job: _Job, executable: Path, design: Path, timeout: float) -> None:
    log = job.root / "freerouting.log"
    candidate = job.root / "candidate.ses"
    command = [
        str(executable),
        "-de",
        design.name,
        "-do",
        candidate.name,
        "--router.autorouter.max_passes=3",
        "--router.max_threads=1",
        "--usage_and_diagnostic_data.disable_analytics=true",
        "--logging.file.enabled=false",
        "--api_server.enabled=false",
        "--gui.enabled=false",
        "--user_data_path=freerouting-data",
    ]
    engine = {
        "name": "freerouting",
        "command": command,
        "launches": 0,
        "timeout_seconds": timeout,
    }
    job.update("solve", engine=engine)
    try:
        with log.open("xb") as output:
            # Keep each candidate independent of the user's Freerouting preferences.
            environment = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().startswith("FREEROUTING__")
            }
            with subprocess.Popen(
                command,
                cwd=job.root,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=os.name == "posix",
            ) as process:
                try:
                    engine["launches"] = 1
                    job.update("solve")
                    process.wait(timeout=timeout)
                except BaseException:
                    _stop_engine(process)
                    raise
                finally:
                    engine["exit_code"] = process.returncode
        if process.returncode != 0:
            raise EasyEDAError(
                "ENGINE_FAILED", f"Freerouting exited with code {process.returncode}."
            )
    except subprocess.TimeoutExpired as error:
        raise EasyEDAError(
            "ROUTE_TIMEOUT", f"Freerouting exceeded {timeout:g} seconds."
        ) from error
    finally:
        if log.is_file():
            job.seal("log", log)
            if banner := _BANNER.search(
                log.read_text(encoding="utf-8", errors="replace")
            ):
                engine["version"] = banner[1]
        if candidate.is_file() or candidate.is_symlink():
            job.seal("original_ses", candidate)

    if "version" not in engine:
        raise EasyEDAError(
            "UNKNOWN_ENGINE_VERSION", "Freerouting did not report its CLI version."
        )
    if "original_ses" not in job.record["artifacts"]:
        raise EasyEDAError(
            "MISSING_SES", "Freerouting did not produce a candidate SES."
        )


def _reopen(client: Client, job: _Job, target: dict[str, str]) -> dict[str, Any]:
    with _project_session(client, job) as session:
        reopened, _ = _identity(client, session, target["board"], target["pcb"])
        job.record["reopened_target"] = reopened
        after = _observe(client, session, reopened)
        with _native_response("reopened observation"):
            job.write("after", "after.json", _json(after) + b"\n")
    return after


def _net_record(nets: tuple[str, ...]) -> dict[str, Any]:
    return {"nets": list(nets)} | ({"net": nets[0]} if len(nets) == 1 else {})


def _candidate_id(record: dict[str, Any]) -> str:
    keys = ("binding", "source", "artifacts", "reopened_target", "proof")
    return hashlib.sha256(_json({key: record[key] for key in keys})).hexdigest()


def _route(
    client: Client,
    job: _Job,
    source: Path,
    *,
    board: str,
    pcb: str,
    nets: tuple[str, ...],
    freerouting: Path | str | None,
    timeout: float,
) -> None:
    source_sha = _copy_source(client, source, job.copy)
    job.record["source"]["sha256"] = source_sha
    job.update("baseline")
    target = None
    try:
        with _project_session(client, job) as session:
            target, version = _identity(client, session, board, pcb)
            job.update(
                "baseline",
                target={**target, **_net_record(nets)},
                client_version=version,
            )
            before = _observe(client, session, target)
            with _native_response("baseline observation"):
                job.write("baseline", "baseline.json", _json(before) + b"\n")
                check_baseline(before, nets)
                dangling_before = scan_dangling(before)
                job.write(
                    "dangling_before",
                    "dangling-before.json",
                    _json(dangling_before) + b"\n",
                )
                if dangling_before["status"] != "complete":
                    raise EasyEDAError(
                        "INCOMPLETE_DANGLING_CHECK",
                        "Cannot check baseline copper. See dangling-before.json.",
                    )
                baseline_sha = _native_digest(before)
            job.update("baseline")

            exported = client._invoke(
                session, "route.js", {"operation": "export", **target}
            )
            try:
                dsn = base64.b64decode(exported["dsn_base64"], validate=True)
            except (KeyError, TypeError, ValueError) as error:
                raise EasyEDAError(
                    "INVALID_DSN", "EasyEDA did not return valid DSN bytes."
                ) from error
        copy_sha = _project_sha(job.copy)
        binding = {
            "job": job.record["job"],
            "source_sha256": source_sha,
            "target": job.record["target"],
            "copy_sha256": copy_sha,
            "baseline_sha256": baseline_sha,
            "dsn_sha256": hashlib.sha256(dsn).hexdigest(),
        }
        # Freerouting uses the input basename in both SES identity fields.
        stem = "board-" + hashlib.sha256(_json(binding)).hexdigest()[:32]
        filename = f"{stem}.dsn"
        dsn_path = job.write("dsn", filename, dsn)
        job.update("export", binding={**binding, "design": stem})
        observation = before if source.suffix.lower() == ".eprj3" else None
        design = inspect_dsn(dsn, nets, observation=observation)
        if design.audit is not None:
            job.write("dsn_audit", "dsn-audit.json", _json(design.audit) + b"\n")
        _solve(job, _engine_path(freerouting), dsn_path, timeout)

        job.update("validate")
        job.read("dsn")
        selected = filter_ses(
            job.read("original_ses"), design=design, stem=stem, net=nets
        )
        job.write("import_ses", "import.ses", selected)

        job.update("import")
        _private_file(job.copy)
        if _project_sha(source) != source_sha or _project_sha(job.copy) != copy_sha:
            raise EasyEDAError(
                "STALE_SOURCE",
                "The source or closed project copy changed during the solve.",
            )
        with _project_session(client, job) as session:
            current_target, _ = _identity(client, session, board, pcb)
            if current_target != target:
                raise EasyEDAError(
                    "STALE_BASELINE", "The native import target identity changed."
                )
            current = _observe(client, session, target)
            with _native_response("pre-import observation"):
                job.write("pre_import", "pre-import.json", _json(current) + b"\n")
                current_sha = _native_digest(current)
            job.update("import")
            if current_sha != baseline_sha or _project_sha(source) != source_sha:
                raise EasyEDAError(
                    "STALE_BASELINE",
                    "The native import target no longer matches the baseline.",
                )
            # Import the exact approved bytes even if a file is touched after validation.
            if job.read("import_ses") != selected:
                raise EasyEDAError(
                    "STALE_SES",
                    "The approved SES no longer matches the validated session.",
                )
            job.read("original_ses")
            job.read("dsn")
            job.update("import", native_import={"status": "attempted"})
            imported = client._invoke(
                session,
                "route.js",
                {
                    "operation": "import",
                    **target,
                    "ses_base64": base64.b64encode(selected).decode("ascii"),
                },
            )
            if (
                imported.get("imported") is not True
                or imported.get("saved") is not True
            ):
                raise EasyEDAError(
                    "IMPORT_FAILED", "EasyEDA did not confirm SES import and save."
                )
            job.update(
                "import",
                native_import={
                    "status": "saved",
                    "repoured_layers": imported.get("repoured_layers", []),
                },
            )

        job.update("reopen")
        after = _reopen(client, job, target)
        with _native_response("reopened observation"):
            dangling_after = scan_dangling(after)
            job.write(
                "dangling_after", "dangling-after.json", _json(dangling_after) + b"\n"
            )
            _check_dangling_result(dangling_before, dangling_after, nets)
            proof = verify_route(before, after, nets)
            proof["dangling_tracks"] = {
                "before": dangling_before["issue_count"],
                "after": dangling_after["issue_count"],
                "blocking": 0,
            }
        final_source_sha = _project_sha(source)
        job.record["source"].update(
            final_sha256=final_source_sha, unchanged=final_source_sha == source_sha
        )
        if final_source_sha != source_sha:
            raise EasyEDAError(
                "STALE_SOURCE", "The source changed before verification finished."
            )
        job.record["artifacts"]["project"] = {
            "file": job.copy.relative_to(job.root).as_posix(),
            "sha256": _project_sha(job.copy),
        }
        job.record["proof"] = proof
        job.update(
            "complete", status="verified", candidate_id=_candidate_id(job.record)
        )
    except (EasyEDAError, OSError, KeyboardInterrupt) as error:
        if (
            isinstance(error, EasyEDAError)
            and error.code in {"REQUEST_TIMEOUT", "CLIENT_TIMEOUT"}
            and job.record.get("native_import", {}).get("status") == "attempted"
        ):
            job.record["native_import"] = {"status": "unconfirmed"}
        if target is not None and "after" not in job.record["artifacts"]:
            try:
                _reopen(client, job, target)
            except (EasyEDAError, OSError) as capture_error:
                error.add_note(f"Could not capture the reopened copy. {capture_error}")
        raise


def route_pcb(
    client: Client,
    *,
    source: str | Path,
    board: str,
    pcb: str,
    net: str | list[str] | tuple[str, ...],
    out: str | Path,
    freerouting: str | Path | None = None,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Route selected open nets in a fresh copy of a closed local project."""
    source_path = Path(source).expanduser().resolve()
    if (
        source_path.suffix.lower() not in {".eprj2", ".eprj3"}
        or not source_path.is_file()
    ):
        raise EasyEDAError(
            "INVALID_PROJECT_PATH",
            "Pass a closed local .eprj2 file or .eprj3 manifest.",
        )
    nets = (net,) if isinstance(net, str) else tuple(net)
    if (
        any(
            not isinstance(value, str) or not value.strip()
            for value in (board, pcb, *nets)
        )
        or not nets
        or len(set(nets)) != len(nets)
    ):
        raise EasyEDAError(
            "INVALID_TARGET", "Pass the Board name, PCB UUID, and selected net."
        )
    if not math.isfinite(timeout) or timeout <= 0:
        raise EasyEDAError(
            "INVALID_TIMEOUT", "Set a positive finite Freerouting timeout in seconds."
        )

    output = Path(out).expanduser().absolute()
    if source_path.suffix.lower() == ".eprj3" and output.resolve().is_relative_to(
        source_path.parent
    ):
        raise EasyEDAError(
            "OUTPUT_CONFLICT",
            "Choose a job directory outside the source project folder.",
        )
    job = _Job(output, source_path, board, pcb, nets)
    try:
        _route(
            client,
            job,
            source_path,
            board=board,
            pcb=pcb,
            nets=nets,
            freerouting=freerouting,
            timeout=timeout,
        )
    except (EasyEDAError, OSError, KeyboardInterrupt) as error:
        if isinstance(error, KeyboardInterrupt):
            problem = EasyEDAError("ROUTE_CANCELLED", "Routing was interrupted.")
        elif isinstance(error, OSError):
            problem = EasyEDAError("FILESYSTEM_ERROR", str(error))
        else:
            problem = error
        status = {"ROUTE_CANCELLED": "cancelled", "ROUTE_TIMEOUT": "timed_out"}.get(
            problem.code, "failed"
        )
        detail = {"code": problem.code, "message": str(problem)}
        source_receipt = job.record["source"]
        if source_digest := source_receipt.get("sha256"):
            try:
                final_digest = _project_sha(source_path)
                source_receipt.update(
                    final_sha256=final_digest, unchanged=final_digest == source_digest
                )
            except OSError as read_error:
                error.add_note(
                    f"Could not check the original project digest. {read_error}"
                )
        if notes := getattr(error, "__notes__", []):
            detail["notes"] = notes
        job.update(job.record["stage"], status=status, error=detail)
        raise EasyEDAError(
            problem.code, f"{problem} Job status at {job.root / 'status.json'}."
        ) from error
    return job.record


def route_status(out: str | Path) -> dict[str, Any]:
    """Read the persisted routing job without the desktop or solver."""
    path = Path(out).expanduser().resolve() / "status.json"
    try:
        result = object_value(json.loads(path.read_bytes()), "routing status")
    except (OSError, ValueError) as error:
        raise EasyEDAError(
            "INVALID_JOB", f"Cannot read job status at {path}."
        ) from error
    if result.get("schema") != 1 or result.get("out") != str(path.parent):
        raise EasyEDAError("INVALID_JOB", f"Unrecognized routing status at {path}.")
    return result


def _verified_candidate(
    job: Path, *, check_source: bool = True
) -> tuple[dict[str, Any], Path]:
    status = route_status(job)
    if status.get("status") != "verified":
        raise EasyEDAError(
            "CANDIDATE_NOT_VERIFIED", "Only a verified routing job can be applied."
        )
    try:
        if status.get("candidate_id") != _candidate_id(status):
            raise EasyEDAError("STALE_ARTIFACT", "The candidate receipt changed.")
        target = status["binding"]["target"]
        if status["target"] != target or any(
            status["reopened_target"][key] != target[key] for key in ("board", "pcb")
        ):
            raise EasyEDAError(
                "STALE_ARTIFACT",
                "The candidate target no longer agrees with its binding.",
            )
        references = status["artifacts"]
        required = {
            "baseline",
            "dsn",
            "original_ses",
            "import_ses",
            "after",
            "project",
        }
        if not required <= references.keys():
            raise ValueError("Missing routing evidence.")
        for name, ref in references.items():
            relative = Path(ref["file"])
            artifact = job / relative
            if (
                relative.is_absolute()
                or ".." in relative.parts
                or artifact.resolve() != artifact
            ):
                raise EasyEDAError(
                    "STALE_ARTIFACT", f"Unsafe path for candidate artifact {name}."
                )
            digest = _project_sha(artifact) if name == "project" else _sha(artifact)
            if digest != ref["sha256"]:
                raise EasyEDAError(
                    "STALE_ARTIFACT",
                    f"Candidate artifact {name} changed at {artifact}.",
                )
        project = job / references["project"]["file"]
        source = Path(status["source"]["path"])
        if check_source and (
            not source.is_file()
            or _project_sha(source) != status["binding"]["source_sha256"]
        ):
            raise EasyEDAError("STALE_SOURCE", f"The saved source changed at {source}.")
    except (OSError, TypeError, KeyError, ValueError) as error:
        raise EasyEDAError(
            "STALE_ARTIFACT", f"The verified job is incomplete. {error}"
        ) from error
    return status, project


def verify_route_delivery(
    *, candidate: str | Path, project: str | Path
) -> dict[str, Any]:
    """Bind a closed delivery manifest to its verified routing candidate."""
    job = Path(candidate).expanduser().resolve()
    status, _ = _verified_candidate(job, check_source=False)
    path = Path(project).expanduser().absolute()
    expected = status["artifacts"]["project"]["sha256"]
    if path.resolve() != path or not path.is_file() or _project_sha(path) != expected:
        raise EasyEDAError(
            "STALE_ARTIFACT",
            f"The delivery differs from the verified candidate at {path}.",
        )
    target = status["target"]
    proof = status["proof"]
    if (
        proof.get("drc") != "passed"
        or proof.get("violations") != 0
        or proof.get("ratlines") != 0
        or set(target["nets"]) != proof["nets"].keys()
    ):
        raise EasyEDAError(
            "CANDIDATE_NOT_VERIFIED",
            "The candidate has no complete DRC and assigned-net proof.",
        )
    return {
        "candidate_id": status["candidate_id"],
        "target": target,
        "proof": proof,
        "project_sha256": expected,
    }


def route_apply(*, candidate: str | Path, out: str | Path) -> dict[str, Any]:
    """Publish the exact verified candidate in a new independent result directory."""
    job = Path(candidate).expanduser().resolve()
    status, preview = _verified_candidate(job)
    output = Path(out).expanduser().absolute()
    source = Path(status["source"]["path"])
    if (
        output.is_symlink()
        or output.resolve().is_relative_to(job)
        or (
            source.suffix.lower() == ".eprj3"
            and output.resolve().is_relative_to(source.parent)
        )
    ):
        raise EasyEDAError("OUTPUT_CONFLICT", "Choose a separate delivery directory.")

    folder = preview.suffix.lower() == ".eprj3"
    relative = Path(preview.parent.name, preview.name) if folder else Path(preview.name)
    published = output / relative
    digest = status["artifacts"]["project"]["sha256"]
    result = {
        "candidate_id": status["candidate_id"],
        "project": str(published),
        "project_sha256": digest,
        "engine_launches": 0,
        "write_calls": 0,
    }

    def already_applied() -> dict[str, Any]:
        if (
            published.is_file()
            and not published.is_symlink()
            and (not folder or not published.parent.is_symlink())
            and _project_sha(published) == digest
        ):
            return {**result, "status": "already_applied"}
        raise EasyEDAError(
            "OUTPUT_CONFLICT", f"A different delivery directory exists at {output}."
        )

    if output.exists():
        return already_applied()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".easyeda-route-", dir=output.parent
    ) as directory:
        staged = Path(directory) / relative
        if folder:
            _copy_saved(preview, staged)
        else:
            shutil.copyfile(preview, staged)
        if _project_sha(staged) != digest or _project_sha(preview) != digest:
            raise EasyEDAError(
                "STALE_ARTIFACT", "The verified project changed during publication."
            )
        if _project_sha(source) != status["binding"]["source_sha256"]:
            raise EasyEDAError("STALE_SOURCE", f"The saved source changed at {source}.")
        try:
            output.mkdir(mode=0o700)
        except FileExistsError:
            return already_applied()
        if folder:
            staged.parent.rename(published.parent)
        else:
            staged.rename(published)
    return {**result, "status": "applied"}


def route_log(out: str | Path) -> str:
    """Read the current or completed Freerouting log without rerunning the job."""
    status = route_status(out)
    path = Path(string_value(status.get("out"), "job directory")) / "freerouting.log"
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError as error:
        raise EasyEDAError(
            "LOG_UNAVAILABLE", f"The job has no Freerouting log at {path}."
        ) from error
