"""Execute the trusted frozen K1/K2 scripts on a saved EasyEDA project copy."""

import argparse
import difflib
import json
import shutil
import sys
from pathlib import Path

from easyeda_powertoys import Project

from tools.sdk_parity.replay import ALIAS, IMPORT, audit, checked, probe, run_case, save


def run(manifest: Path, project: Path, out: Path):
    frozen = json.loads(manifest.read_bytes())
    before = Project.read(project)
    if out.resolve().is_relative_to(before.manifest.parent):
        raise ValueError("Output must be outside the project")
    out.mkdir(parents=True, exist_ok=False)
    folder = out / "input"
    shutil.copytree(before.manifest.parent, folder)
    path = folder / before.manifest.name
    if Project.read(path).files != before.files:
        raise ValueError("Input copy differs")
    environment = Path(sys.prefix)
    results = {
        "project": before.digest,
        "runtime": probe(environment, ["easyeda_powertoys", "shapely"]),
    }
    for name in ("K1", "K2"):
        spec = frozen["scripts"][name]
        original = checked(manifest.parent, spec)
        candidate = original.replace(IMPORT.encode(), ALIAS.encode(), 1)
        report = audit(original, candidate, spec["allow"])
        if (
            report["entry_edits"] != 1
            or report["body_edits"]
            or report["private_imports"]
        ):
            raise ValueError("Unapproved script changes")
        save(out / (name + ".json"), report)
        (out / (name + ".diff")).write_text(
            "".join(
                difflib.unified_diff(
                    original.decode().splitlines(True),
                    candidate.decode().splitlines(True),
                    name + ".py",
                    "script.py",
                )
            )
        )
        results[name] = run_case(environment, candidate, path, out / name)
    for root in (path, before.manifest):
        if Project.read(root).files != before.files:
            raise ValueError("Project changed during replay")
    save(out / "results.json", results)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = run(args.manifest, args.project, args.output)
    sys.exit(max(report[name]["exit_code"] for name in ("K1", "K2")))
