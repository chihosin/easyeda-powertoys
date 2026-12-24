"""Offline EasyEDA board extraction and optional openEMS analysis."""

import argparse
import json
import subprocess
from pathlib import Path

from .adapter import prepare
from .compare import compare
from .convergence import convergence
from .coupon import coupon
from .results import report
from .solver import preflight, run
from .viewer import view


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, items in {
        "coupon": [],
        "prepare": ["path", "board", "settings"],
        "preflight": ["case"],
        "geometry": ["case", "python"],
        "run": ["case", "python"],
        "report": ["run"],
        "view": ["run"],
        "convergence": [],
        "compare": ["left", "right", "rule"],
    }.items():
        cmd = commands.add_parser(name)
        for key in [*items, "out"]:
            if key == "python":
                cmd.add_argument(
                    "--python",
                    type=Path,
                    help="Trusted interpreter. Defaults to the solver registered by easyeda-powertoys install openems.",
                )
                continue
            cmd.add_argument(
                "--" + key, required=True, type=str if key == "board" else Path
            )
        if name == "prepare":
            cmd.add_argument("--check", type=Path)
        if name == "run":
            cmd.add_argument(
                "--jobs",
                type=int,
                default=1,
                help="Concurrent excitations within the total memory budget",
            )
            cmd.add_argument(
                "--diagnostic",
                action="store_true",
                help="Allow a diagnostic run with unresolved drills. Such runs are rejected.",
            )
        if name in ("run", "geometry"):
            cmd.add_argument("--timeout", type=int, default=600)
        if name == "coupon":
            cmd.add_argument("--pair", action="store_true")
            cmd.add_argument("--density", type=int, choices=(2, 3, 4, 5), default=2)
            cmd.add_argument("--width", type=float, default=2.2)
            cmd.add_argument("--spacing", type=float, default=5)
        if name == "convergence":
            cmd.add_argument(
                "--runs",
                nargs="+",
                required=True,
                type=Path,
                help="Run directories, coarse to fine",
            )
            cmd.add_argument(
                "--limit",
                required=True,
                type=float,
                help="Maximum absolute complex S difference",
            )
        if name == "compare":
            for side in ("left", "right"):
                cmd.add_argument("--" + side + "-study", type=Path, nargs=4)
        if name == "view":
            cmd.add_argument("--drive", type=int, default=1)
    a = parser.parse_args()
    summary = {"stage": a.command, "directory": str(a.out)}
    try:
        if a.command == "coupon":
            coupon(a.out, a.pair, a.width, a.spacing, a.density)
        elif a.command == "prepare":
            prepare(a.path, a.board, a.settings, a.out, a.check)
        elif a.command == "preflight":
            result = preflight(a.case, a.out)
            summary.update(
                status=result["status"],
                cells=result["cells"],
                estimated_bytes=result["estimated_bytes"],
                max_jobs=result["max_jobs"],
                unresolved_drills=len(result["drill_issues"]),
            )
        elif a.command in ("run", "geometry"):
            if a.python is None:
                root = Path.home() / ".local/share/easyeda-powertoys/managed"
                folder = root / "openems"
                record = folder / "python.json"
                if (
                    root.is_symlink()
                    or not (root / ".powertoys-v1").is_file()
                    or folder.is_symlink()
                    or not (folder / ".installed").is_file()
                    or record.is_symlink()
                    or any(
                        getattr(path, "is_junction", lambda: False)()
                        for path in (root, folder)
                    )
                    or not record.is_file()
                ):
                    parser.error(
                        "Pass --python or run easyeda-powertoys install openems"
                    )
                a.python = Path(json.loads(record.read_text()))
                if not a.python.is_absolute():
                    parser.error("Invalid registered solver path")
            run(
                a.case,
                a.python,
                a.out,
                a.timeout,
                a.command == "geometry",
                diagnostic=getattr(a, "diagnostic", False),
                jobs=getattr(a, "jobs", 1),
            )
        elif a.command == "report":
            result = report(a.run, a.out)
            summary.update(status=result["status"], failures=result["failures"])
        elif a.command == "convergence":
            result = convergence(a.runs, a.limit, a.out)
            summary.update(
                status=result["status"], peak=result["peak"], limit=result["limit"]
            )
        elif a.command == "view":
            view(a.run, a.out, a.drive)
        else:
            result = compare(
                a.left, a.right, a.rule, a.out, a.left_study, a.right_study
            )
            summary.update(decision=result["decision"], reasons=result["reasons"])
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        IndexError,
        ArithmeticError,
        subprocess.TimeoutExpired,
    ) as exc:
        parser.error(" ".join([str(exc), *getattr(exc, "__notes__", [])]))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
