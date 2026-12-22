"""Alternate two isolated Python installations. Workloads return materialized JSON."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import resource
import runpy
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

LIMITS = {"P1": (1.15, 1.20), "P2": (1.20, 1.25)}


def sample(work, path, side, repeats):
    run = runpy.run_path(work)["prepare"](Path(path), side)
    start = perf_counter_ns()
    digest = None
    for _ in range(int(repeats)):
        value = run()
        data = json.dumps(value, sort_keys=True, allow_nan=False).encode()
        current = hashlib.sha256(data).hexdigest()
        if digest is not None and current != digest:
            raise ValueError("unstable output within batch")
        digest = current
    ns = perf_counter_ns() - start
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    modules = {
        name: mod.__file__
        for name, mod in sys.modules.items()
        if name in ("easyeda_powertoys", "kicad_monkey", "shapely")
    }
    print(
        json.dumps(
            {
                "ns": ns,
                "repeats": int(repeats),
                "value": value,
                "digest": digest,
                "python": sys.executable,
                "version": sys.version,
                "modules": modules,
                "rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
                "load": os.getloadavg(),
            }
        )
    )


def invoke(env, work, path, side, repeats, output):
    cmd = [
        str(env / "bin/python"),
        "-IB",
        str(Path(__file__).resolve()),
        "sample",
        str(work),
        str(path),
        side,
        str(repeats),
    ]
    with (
        output.with_suffix(".log").open("x") as log,
        output.with_suffix(".json").open("x") as raw,
    ):
        print(json.dumps(cmd), file=log, flush=True)
        proc = subprocess.run(cmd, stdout=raw, stderr=log, check=False)
    if proc.returncode:
        raise RuntimeError(f"sample failed, see {output}.log")
    row = json.loads(output.with_suffix(".json").read_bytes())
    del row["value"]
    return row


def stats(values):
    return {"min": min(values), "median": median(values), "max": max(values)}


def assess(a, b, level):
    t, m = LIMITS[level]
    if len(a) != len(b) or len(a) < 7:
        return {"status": "incomplete"}
    times = [stats([row["ns"] for row in rows]) for rows in (a, b)]
    rss = [stats([row["rss_bytes"] for row in rows]) for rows in (a, b)]
    ratio = times[1]["median"] / times[0]["median"]
    memory = rss[1]["max"] / rss[0]["max"]
    failures = [
        (len({r["digest"] for r in a + b}) != 1, "different outputs"),
        (len({r["repeats"] for r in a + b}) != 1, "different batches"),
        (level == "P1" and min(r["ns"] for r in a + b) < 500_000_000, "short batch"),
        (
            times[0]["max"] / times[0]["min"] > t or rss[0]["max"] / rss[0]["min"] > m,
            "noisy control",
        ),
        (ratio > t, "time"),
        (memory > m, "memory"),
    ]
    return {
        "status": next((reason for failed, reason in failures if failed), "pass"),
        "ns": times,
        "rss_bytes": rss,
        "time_ratio": ratio,
        "peak_ratio": memory,
        "successes": [len(a), len(b)],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("baseline", "candidate", "workload", "input", "out"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--level", choices=LIMITS, required=True)
    parser.add_argument("--repeats", type=int, required=True)
    opts = parser.parse_args()
    if opts.repeats < 1:
        parser.error("positive repeat count required")
    opts.out.mkdir(parents=True, exist_ok=False)
    rows = {"A": [], "B": []}
    report = {
        "command": sys.argv,
        "machine": platform.platform(),
        "cores": os.cpu_count(),
        "level": opts.level,
        "workload_sha256": hashlib.sha256(opts.workload.read_bytes()).hexdigest(),
        "samples": rows,
        "status": "incomplete",
    }
    dest = opts.out / "perf.json"
    try:
        for i in range(8):
            for side, env in [("A", opts.baseline), ("B", opts.candidate)]:
                row = invoke(
                    env,
                    opts.workload,
                    opts.input,
                    side,
                    opts.repeats,
                    opts.out / f"{i}{side}",
                )
                if i:
                    rows[side].append(row)
        report.update(assess(rows["A"], rows["B"], opts.level))
    finally:
        dest.write_text(json.dumps(report, indent=2))
    print(report["status"], dest)
    return int(report["status"] != "pass")


if __name__ == "__main__":
    if sys.argv[1:2] == ["sample"]:
        sample(*sys.argv[2:])
    else:
        sys.exit(main())
