"""Replay trusted, externally frozen K1/K2 manifests in fresh working directories."""

import argparse
import ast
import difflib
import hashlib
import json
import re
import subprocess
from pathlib import Path

IMPORT = "from kicad_monkey import KiCadPcb"
ALIAS = "from easyeda_powertoys import EasyEDAPcb as KiCadPcb"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def audit(original: bytes, candidate: bytes, allow: list[int]) -> dict:
    """Authorize a single whole import node. Board and output paths use argv and cwd."""
    before = original.decode("utf-8").splitlines(keepends=True)
    expected = before.copy()
    edits = []
    if candidate != original:
        for node in ast.parse(original).body:
            if isinstance(node, ast.ImportFrom) and node.lineno in allow:
                index = node.lineno - 1
                if before[index].rstrip("\r\n") == IMPORT:
                    expected[index] = before[index].replace(IMPORT, ALIAS)
                    edits.append(node.lineno)
        if len(edits) != 1 or "".join(expected).encode() != candidate:
            raise ValueError("script drift outside approved import alias")
    tree = ast.parse(candidate)
    private_imports = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            prefix = (
                node.module + "."
                if isinstance(node, ast.ImportFrom) and node.module
                else ""
            )
            for alias in node.names:
                name = prefix + alias.name
                if any(part.startswith("_") for part in name.split(".")):
                    private_imports.append(name)
    for i, node in enumerate(tree.body):
        if node.lineno in edits:
            tree.body[i] = ast.parse(IMPORT).body[0]
    if ast.dump(tree) != ast.dump(ast.parse(original)):
        raise ValueError("script AST drift")
    return {
        "entry_edits": len(edits),
        "lines": edits,
        "body_edits": 0,
        "private_imports": private_imports,
        "aliases": ["EasyEDAPcb as KiCadPcb"] if edits else [],
    }


def differences(expected, actual):
    return {
        key: {"expected": expected.get(key), "actual": actual.get(key)}
        for key in sorted(expected.keys() | actual.keys())
        if key not in expected or key not in actual or expected[key] != actual[key]
    }


PROBE = """
import importlib, json, sys
result = dict(python=sys.version, executable=sys.executable, modules={}, status="ready")
for name in sys.argv[1:]:
    try:
        module = importlib.import_module(name)
        result['modules'][name] = dict(file=module.__file__, version=getattr(module, '__version__', None))
    except Exception as exc:
        missing = getattr(exc, "name", None) or name
        status = "blocked_upstream" if missing == "kicad_monkey" else "blocked_dependency"
        result.update(status=status, missing=missing, error=repr(exc))
        break
print(json.dumps(result))
"""


def probe(environment: Path, modules: list[str]) -> dict:
    command = [str(environment.absolute() / "bin/python"), "-IB", "-c", PROBE, *modules]
    try:
        result = subprocess.run(command, capture_output=True, check=True)
        return json.loads(result.stdout)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        return {"status": "blocked_interpreter", "error": str(exc)}


def save(path, value):
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def run_case(environment: Path, program: bytes, board: Path, case: Path) -> dict:
    case.mkdir()
    (case / "script.py").write_bytes(program)
    command = [
        str(environment.absolute() / "bin/python"),
        "-IB",
        "script.py",
        str(board.absolute()),
    ]
    save(case / "command.json", {"cwd": str(case.absolute()), "argv": command})
    result = subprocess.run(command, cwd=case, capture_output=True, check=False)
    (case / "stdout.txt").write_bytes(result.stdout)
    (case / "stderr.txt").write_bytes(result.stderr)
    trace = result.stderr.decode(errors="replace").replace(
        str(case.resolve() / "script.py"), "script.py"
    )
    error = (
        trace.strip().splitlines()[-1].split(":")[0]
        if result.returncode and trace.strip()
        else None
    )
    files = {
        str(path.relative_to(case)): digest(path.read_bytes())
        for path in case.rglob("*")
        if path.is_file()
        and path.relative_to(case).as_posix()
        not in {"command.json", "script.py", "stderr.txt"}
    }
    return {
        "exit_code": result.returncode,
        "error": error,
        "files": files,
        "stderr": digest(trace.encode()),
    }


def checked(root, spec):
    path = root / spec["file"]
    data = path.read_bytes()
    if digest(data) != spec["sha256"]:
        raise ValueError(f"input digest drift: {path}")
    return data


def replay(
    manifest: Path, environment: Path, output: Path, candidates: Path | None = None
) -> dict:
    """Keep missing expectations, materialized scripts, raw outputs and runtime provenance."""
    raw = manifest.read_bytes()
    data = json.loads(raw)
    output.mkdir()
    scripts = data["scripts"]
    boards = data["boards"]
    expected = data["expected"]
    if set(scripts) != {"K1", "K2"} or not {"archived", "filled"} <= boards.keys():
        raise ValueError("missing K1/K2 or archived/filled")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in boards):
        raise ValueError("invalid board key")
    cases = {}
    for name, script in scripts.items():
        folder = output / name
        folder.mkdir()
        try:
            original = checked(manifest.parent, script)
            program = (
                original
                if candidates is None
                else (candidates / f"{name}.py").read_bytes()
            )
            delta = difflib.unified_diff(
                original.decode().splitlines(True),
                program.decode(errors="replace").splitlines(True),
                fromfile="frozen",
                tofile="candidate",
            )
            (folder / "script.diff").write_text("".join(delta), encoding="utf-8")
            (folder / "candidate.py").write_bytes(program)
            review = audit(original, program, script["allow"])
            sdk = "easyeda_powertoys" if review["entry_edits"] else "kicad_monkey"
            runtime = probe(environment, [sdk] + (["shapely"] if name == "K2" else []))
            record = {
                "status": runtime["status"],
                "audit": review,
                "runtime": runtime,
                "sha256": digest(program),
            }
        except OSError as exc:
            record = {"status": "blocked_input", "error": str(exc)}
        except ValueError as exc:
            record = {"status": "drift", "error": str(exc)}
        for key, board in boards.items():
            label = f"{name}-{key}"
            entry = cases[label] = record.copy()
            if entry["status"] != "ready":
                continue
            try:
                subject = folder / key / Path(board["file"]).name
                subject.parent.mkdir()
                subject.write_bytes(checked(manifest.parent, board))
                subject.chmod(0o444)
                actual = run_case(environment, program, subject, output / label)
            except OSError as exc:
                entry.update(status="blocked_input", error=str(exc))
                continue
            except ValueError as exc:
                entry.update(status="drift", error=str(exc))
                continue
            diff = differences(expected.get(label, {}), actual)
            if digest(subject.read_bytes()) != board["sha256"]:
                diff["input"] = "modified"
            status = "precondition" if actual["exit_code"] else "matched"
            entry.update(
                status="mismatch" if diff else status, actual=actual, differences=diff
            )
    unmatched = sorted(expected.keys() ^ cases.keys())
    complete = not unmatched and all(
        c["status"] in {"matched", "precondition"} for c in cases.values()
    )
    report = {
        "status": "matched" if complete else "incomplete",
        "manifest_sha256": digest(raw),
        "cases": cases,
        "unmatched": unmatched,
    }
    save(output / "results.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("environment", type=Path, help="venv root")
    parser.add_argument("output", type=Path, help="new directory")
    parser.add_argument(
        "--candidates", type=Path, help="directory with K1.py and K2.py"
    )
    args = parser.parse_args()
    results = replay(args.manifest, args.environment, args.output, args.candidates)
    for label, case in results["cases"].items():
        print(label, case["status"])
    raise SystemExit(results["status"] != "matched")
