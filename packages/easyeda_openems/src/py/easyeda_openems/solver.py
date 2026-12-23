"""Launch the bundled worker, keeping solver bindings out of the SDK."""

import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from .artifacts import digest, encoded, manifest, seal, stage, verify
from .geometry import model
from .results import reduce_run


def worker(interpreter, folder, model_path, drive):
    with (folder / "solver.log").open("xb") as log:
        return subprocess.Popen(
            [
                interpreter,
                "-IB",
                Path(__file__).with_name("worker.py"),
                model_path,
                str(drive),
            ],
            cwd=folder,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def execute(interpreter, folder, drives, timeout, jobs):
    """Launch each drive once and reap the entire owned batch on failure."""
    active = {}
    pending = iter(drives)
    try:
        while True:
            while len(active) < jobs:
                drive = next(pending, None)
                if drive is None:
                    break
                dest = folder
                if drive >= 0:
                    dest = folder / f"drive-{drive + 1}"
                    dest.mkdir()
                proc = worker(interpreter, dest, folder / "model.json", drive)
                active[proc] = time.monotonic() + timeout
            if not active:
                return
            for child, deadline in list(active.items()):
                code = child.poll()
                if code is not None:
                    del active[child]
                    if code:
                        raise ValueError(f"Solver exited with status {code}")
                elif time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(child.args, timeout)
            if active:
                time.sleep(min(0.05, timeout / 10))
    finally:
        for child in active:
            if child.poll() is None:
                try:
                    if os.name == "posix":
                        os.killpg(child.pid, signal.SIGKILL)
                    else:
                        child.kill()
                except ProcessLookupError:
                    pass
                child.wait()


def resolve(case_path, geometry_only=False):
    case = verify(case_path, "case")
    if digest(case["settings"]) != case["settings_sha256"]:
        raise ValueError("Settings digest mismatch")
    return case, model(case, geometry_only)


def preflight(case_path, out):
    case, m = resolve(case_path)
    with stage(out, case_path.parent) as folder:
        return seal(
            folder / "preflight.json",
            "preflight",
            case_sha256=case["sha256"],
            grid_sha256=digest(m["grid"]),
            refinement=m.get("refinement"),
            dimensions=list(map(len, m["grid"])),
            ports=m["ports"],
            max_jobs=min(
                len(m["ports"]),
                int(m["settings"]["mesh"]["max_bytes"] // m["estimated_bytes"]),
            ),
            status="blocked" if m["drill_issues"] else "ready",
            **{
                k: m[k]
                for k in (
                    "cells",
                    "min_mm",
                    "growth",
                    "estimated_bytes",
                    "field_bytes",
                    "drill_issues",
                    "merged_slivers",
                    "loads",
                    "assumptions",
                )
            },
        )


def run(
    case_path,
    python,
    out,
    timeout=600,
    geometry_only=False,
    *,
    diagnostic=False,
    jobs=1,
):
    case, m = resolve(case_path, geometry_only)
    if m.get("drill_issues") and not diagnostic:
        raise ValueError(
            f"{len(m['drill_issues'])} unresolved drills. Use preflight and refine the grid."
        )
    if type(jobs) is not int or not 1 <= jobs <= len(m.get("ports", [None])):
        raise ValueError("Jobs must be between one and the number of drives")
    if (
        not geometry_only
        and jobs * m["estimated_bytes"] > m["settings"]["mesh"]["max_bytes"]
    ):
        raise ValueError("Concurrent excitations exceed the memory budget")
    interpreter = Path(python).absolute()
    if not interpreter.is_file() or not os.access(interpreter, os.X_OK):
        raise ValueError("Missing solver interpreter")
    if not 0 < timeout <= 86400:
        raise ValueError("Invalid timeout")
    with stage(out, case_path.parent) as folder:
        (folder / "case.json").write_bytes(encoded(case))
        (folder / "model.json").write_bytes(encoded(m))
        try:
            if geometry_only:
                execute(interpreter, folder, [-1], timeout, 1)
                if not (folder / "geometry.xml").stat().st_size:
                    raise ValueError("Empty XML")
                return seal(
                    folder / "geometry.json",
                    "geometry",
                    layers=m["layers"],
                    case_sha256=case["sha256"],
                    files=manifest(folder, "geometry.json"),
                )
            execute(interpreter, folder, range(len(m["ports"])), timeout, jobs)
            results = reduce_run(folder, m)
            return seal(
                folder / "run.json",
                "run",
                case_sha256=case["sha256"],
                results=results,
                interpreter=str(interpreter),
                jobs=jobs,
                exit_codes=[0] * len(m["ports"]),
                files=manifest(folder, "run.json"),
            )
        except BaseException as err:
            failed = Path(tempfile.mkdtemp(prefix="ems-failed-", dir=folder.parent))
            for i, log in enumerate(folder.rglob("solver.log")):
                (failed / f"{i}.log").write_bytes(log.read_bytes()[-65536:])
            (failed / "failure.txt").write_text(str(err))
            err.add_note(f"Worker diagnostics: {failed}")
            raise
