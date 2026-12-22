"""Second, independently audited loader option for the archived extractor."""

import ast
import difflib
import json
import shutil
import sys
from pathlib import Path

from easyeda_powertoys import EasyEDAPcb, Project

from tools.sdk_parity.replay import (
    ALIAS,
    IMPORT,
    audit,
    checked,
    digest,
    run_case,
    save,
)

HASH = "8eb6f099f54a7a473432c94da2ec93bf9fe59bb3347382bc800176d437a52bbb"
OLD = "b=KiCadPcb.from_file(path)"
NEW = 'b=KiCadPcb.from_file(path, net_names="kicad")'


def review(raw, updated, allow):
    if digest(raw) != HASH:
        raise ValueError("Expected the archived extractor")
    expected = raw.decode().splitlines(keepends=True)
    if not expected[3].endswith(";" + OLD + "\n"):
        raise ValueError("Unexpected loader statement")
    expected[0] = expected[0].replace(IMPORT, ALIAS)
    expected[3] = expected[3].replace(OLD, NEW)
    if "".join(expected).encode() != updated:
        raise ValueError("Unapproved script changes")
    original = ast.parse(raw)
    tree = ast.parse(updated)
    [index] = [
        i
        for i, node in enumerate(original.body)
        if node.lineno == 4 and ast.dump(node) == ast.dump(ast.parse(OLD).body[0])
    ]
    if ast.dump(tree.body[index]) != ast.dump(ast.parse(NEW).body[0]):
        raise ValueError("Loader expression drift")
    tree.body[index] = original.body[index]
    tree.body[0] = original.body[0]
    if ast.dump(tree) != ast.dump(original):
        raise ValueError("Extractor body drift")
    result = audit(raw, updated.replace(NEW.encode(), OLD.encode(), 1), allow)
    return {
        **result,
        "entry_edits": 2,
        "lines": [1, 4],
        "old": OLD,
        "new": NEW,
        "source": HASH,
        "candidate": digest(updated),
    }


def run(manifest, project, out):
    spec = json.loads(manifest.read_bytes())["scripts"]["K2"]
    raw = checked(manifest.parent, spec)
    candidate = raw.replace(IMPORT.encode(), ALIAS.encode(), 1).replace(
        OLD.encode(), NEW.encode(), 1
    )
    review_result = review(raw, candidate, spec["allow"])
    before = Project.read(project)
    if out.resolve().is_relative_to(before.manifest.parent):
        raise ValueError("Choose an independent output")
    out.mkdir(parents=True)
    save(out / "audit.json", review_result)
    (out / "entry.diff").write_text(
        "".join(
            difflib.unified_diff(
                raw.decode().splitlines(True),
                candidate.decode().splitlines(True),
                "K2.py",
                "script.py",
            )
        )
    )
    path = shutil.copytree(project.parent, out / "input") / project.name
    pcb = EasyEDAPcb.from_file(path, net_names="kicad")
    aliases = pcb.net_name_aliases()
    save(out / "aliases.json", aliases)
    result = run_case(Path(sys.prefix), candidate, path, out / "K2")
    save(out / "result.json", result)
    for source in (path, project):
        if Project.read(source).files != before.files:
            raise ValueError("Input changed")
    if result["exit_code"]:
        raise RuntimeError(result["error"])
    if pcb.design.updates() or pcb.design.fork().pcb.net_name_aliases() != aliases:
        raise ValueError("Reporting changed board data or failed to fork")
    return result


if __name__ == "__main__":
    print(run(*map(Path, sys.argv[1:])))
