"""User installation and Skill management. The bootstrap embeds this module verbatim."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.request import urlopen

NAME = "easyeda-powertoys"
REPO = "chihosin/easyeda-powertoys"
WHEELS = {
    NAME: "[design,solid,films,typeface]",
    "easyeda-cruncher": "",
    "easyeda-kitherm": "[solver]",
    "easyeda-openems": "",
}
COMMANDS = (*WHEELS, "ecr")
VERSION = r"(\d+)\.(\d+)\.(\d+)(?:rc(\d+))?"
AGENTS = {"codex": ".agents/skills", "claude": ".claude/skills"}


def _root():
    return Path.home() / ".local/share" / NAME / "managed"


def _owned(root):
    return not root.is_symlink() and (root / ".powertoys-v1").is_file()


def _active(root):
    return (
        _owned(root)
        and (root / "current").is_symlink()
        and (root / "current").resolve() == Path(sys.prefix).resolve()
    )


def _target(path):
    return path.readlink() if path.is_symlink() else None


def _link(path, source):
    if _target(path) == source:
        return False
    if path.exists() or path.is_symlink():
        raise ValueError(f"Existing path left untouched: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(source)
    return True


def _replace(path, source):
    if path.exists() and not path.is_symlink():
        raise ValueError(f"Expected a managed link at {path}")
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        link = Path(temp) / "link"
        link.symlink_to(source)
        link.replace(path)


@contextmanager
def _lock(root):
    import fcntl

    with (root / ".powertoys-v1").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _commands(root):
    for name in COMMANDS:
        yield Path.home() / ".local/bin" / name, root / "current/bin" / name


def _skills(root):
    record = root / "skills.json"
    return json.loads(record.read_text()) if record.exists() else []


def _skill(args, root, managed):
    from .client import skill_path

    if args.action == "path":
        return {"path": str(skill_path())}
    folder = args.dir or Path.home() / AGENTS[args.agent or "codex"]
    path = folder.expanduser().absolute() / NAME
    source = root / "current/skill" if managed else skill_path().parent
    linked = _target(path) == source
    exists = path.exists() or path.is_symlink()
    if args.action == "status":
        state = "linked" if linked else "conflict" if exists else "absent"
        return {"path": str(path), "status": state, "target": str(_target(path) or "")}
    if managed:
        record = root / "skills.json"
        paths = set(_skills(root))
    if args.action == "install":
        legacy = Path.home() / ".codex/skills" / NAME
        if path == Path.home() / AGENTS["codex"] / NAME and (
            legacy.is_symlink() or legacy.exists()
        ):
            raise ValueError(f"Review existing Codex Skill at {legacy} before linking")
        _link(path, source)
        if managed:
            paths.add(str(path))
    else:
        if linked:
            path.unlink()
        elif exists:
            raise ValueError(f"Unrelated Skill left untouched: {path}")
        if managed:
            paths.discard(str(path))
    if managed:
        temp = record.with_suffix(".tmp")
        temp.write_text(json.dumps(sorted(paths)))
        temp.replace(record)
    return {
        "path": str(path),
        "status": "linked" if args.action == "install" else "absent",
    }


def _order(label):
    match = re.fullmatch(VERSION, label)
    if not match:
        raise ValueError(f"Invalid version: {label}")
    a, b, c, rc = match.groups()
    return int(a), int(b), int(c), rc is None, int(rc or 0)


def _latest(pre):
    with urlopen(
        f"https://api.github.com/repos/{REPO}/releases?per_page=100", timeout=30
    ) as response:
        releases = json.load(response)
    versions = [
        r["tag_name"][1:]
        for r in releases
        if not r["draft"]
        and (pre or not r["prerelease"])
        and re.fullmatch("v" + VERSION, r["tag_name"])
        and (pre or "rc" not in r["tag_name"])
    ]
    if not versions:
        raise ValueError("No matching public release. Use --pre for public candidates.")
    return max(versions, key=_order)


def _read(folder, label, name):
    if folder:
        return (folder / name).read_bytes()
    url = f"https://github.com/{REPO}/releases/download/v{label}/{name}"
    with urlopen(url, timeout=90) as response:
        return response.read()


def _plan(args):
    label = args.version.removeprefix("v") if args.version else None
    if args.version is not None:
        _order(label or "")
    elif not args.from_dir:
        label = _latest(args.pre)
    hashes = {}
    for line in _read(args.from_dir, label, "SHA256SUMS").decode().splitlines():
        digest, name = line.split()
        if not re.fullmatch("[0-9a-f]{64}", digest) or name in hashes:
            raise ValueError("Invalid checksum manifest")
        hashes[name] = digest
    selected = {}
    for package, extra in WHEELS.items():
        pattern = package.replace("-", "_") + "-" + VERSION + r"-py3-none-any\.whl"
        matches = [n for n in hashes if re.fullmatch(pattern, n)]
        if len(matches) != 1:
            raise ValueError(f"Expected one wheel for {package}")
        selected[matches[0]] = extra
        if package in (NAME, "easyeda-cruncher"):
            actual = matches[0].split("-")[1]
            if label and label != actual:
                raise ValueError(f"Version mismatch for {package}")
            label = actual
    if "constraints.txt" not in hashes:
        raise ValueError("This release predates managed installs. Use RC3 or newer.")
    return label, selected, hashes


def _run(*command):
    env = {**os.environ, "UV_NO_CONFIG": "1", "UV_CACHE_DIR": str(_root() / "cache")}
    subprocess.run(command, check=True, stdout=sys.stderr, env=env)


def _verify(env, uv):
    python = env / "bin/python"
    for name in COMMANDS:
        if not os.access(env / "bin" / name, os.X_OK):
            raise ValueError(f"Missing command {name}")
    _run(uv, "pip", "check", "--python", python)
    _run(
        python,
        "-IB",
        "-c",
        "import easyeda_powertoys, easyeda_cruncher, easyeda_kitherm, easyeda_openems, shapely, PIL, scipy, gerbonara, fontTools, openpyxl",
    )
    info = json.loads(subprocess.check_output([env / "bin" / NAME, "status"]))
    packages = info["packages"]
    if (
        packages[NAME] != env.name
        or packages["easyeda-cruncher"] != env.name
        or any(not packages.get(name) for name in WHEELS)
    ):
        raise ValueError("Installed package metadata does not match the candidate")
    subprocess.check_output([env / "bin/ecr", "version"])
    subprocess.check_output([env / "bin/easyeda-openems", "--help"])
    subprocess.check_output([env / "bin/easyeda-kitherm", "--help"])
    if not (env / "skill/SKILL.md").is_file():
        raise ValueError("Missing bundled Skill")


def _build(root, uv, label, args, selected, hashes):
    env = root / "versions" / label
    env.mkdir(parents=True)
    try:
        with tempfile.TemporaryDirectory(dir=root) as folder:
            local = Path(folder)
            for name in (*selected, "constraints.txt"):
                data = _read(args.from_dir, label, name)
                if hashlib.sha256(data).hexdigest() != hashes[name]:
                    raise ValueError(f"Checksum mismatch for {name}")
                (local / name).write_bytes(data)
            _run(uv, "venv", "--no-project", "--python", sys._base_executable, env)
            python = env / "bin/python"
            _run(
                uv,
                "pip",
                "install",
                "--python",
                python,
                "--constraint",
                local / "constraints.txt",
                *(str(local / name) + extra for name, extra in selected.items()),
            )
            skill = subprocess.check_output(
                [
                    python,
                    "-IB",
                    "-c",
                    "from easyeda_powertoys import skill_path; print(skill_path().parent)",
                ],
                text=True,
            ).strip()
            (env / "skill").symlink_to(skill)
            (env / "SHA256SUMS").write_text(json.dumps(hashes, sort_keys=True))
            _verify(env, uv)
    except BaseException:
        shutil.rmtree(env)
        raise
    return env


def _version_at(root, link):
    path = _target(root / link)
    if path is None:
        return None
    if path.parent != root / "versions" or path.is_symlink() or not path.is_dir():
        raise ValueError(f"Invalid managed link: {link}")
    _order(path.name)
    return path


def _switch(root, env, current):
    created = []
    try:
        for path, source in _commands(root):
            if _link(path, source):
                created.append(path)
        if current and current != env:
            _replace(root / "previous", current)
        _replace(root / "current", env)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    previous = _target(root / "previous")
    return {"version": env.name, "previous": previous.name if previous else None}


def _install(root, uv, args):
    current = _version_at(root, "current")
    label, selected, hashes = _plan(args)
    newer = current is None or _order(label) > _order(current.name)
    if args.check or (not newer and not args.version and not args.from_dir):
        return {
            "installed": current.name if current else None,
            "available": label,
            "newer": newer,
        }
    if (root / "versions").is_symlink():
        raise ValueError("The managed versions directory cannot be a symlink")
    env = root / "versions" / label
    if env.exists():
        if env.is_symlink() or json.loads((env / "SHA256SUMS").read_text()) != hashes:
            raise ValueError(f"Version {label} already exists with different files")
        _verify(env, uv)
    else:
        env = _build(root, uv, label, args, selected, hashes)
    if uv != root / "uv":
        with tempfile.TemporaryDirectory(dir=root) as stage:
            copy = Path(stage) / "uv"
            shutil.copy2(uv, copy)
            copy.replace(root / "uv")
    result = _switch(root, env, current)
    if subprocess.run(
        [env / "bin/python", "-IB", "-c", "import gmsh"],
        check=False,
        capture_output=True,
    ).returncode:
        result["warning"] = (
            "Gmsh is unavailable. Run easyeda-powertoys doctor --install."
        )
    return result


def _uninstall(root):
    for path, source in _commands(root):
        if _target(path) == source:
            path.unlink()
    for name in _skills(root):
        path = Path(name)
        if path.name == NAME and _target(path) == root / "current/skill":
            path.unlink()
    shutil.rmtree(root)
    return {"uninstalled": str(root)}


def _options(parser):
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--version", help="Select a release, for example v0.5.0rc3.")
    source.add_argument(
        "--pre", action="store_true", help="Include public release candidates."
    )
    source.add_argument(
        "--from-dir", type=Path, help="Use trusted local release files."
    )
    parser.add_argument(
        "--check", action="store_true", help="Report available version only."
    )


def register(commands, probes):
    probes.add_argument(
        "--install",
        action="store_true",
        help="Check the Python tools without probing Pro.",
    )
    for command, help_text in (
        ("status", "Show package versions and installation paths."),
        ("upgrade", "Check or install a release."),
        ("rollback", "Switch back to the previous installation."),
        ("uninstall", "Remove this managed installation and its Skill links."),
        ("python", "Run the Python interpreter used by the SDK."),
    ):
        p = commands.add_parser(command, help=help_text)
        if command == "upgrade":
            _options(p)
        if command == "uninstall":
            p.add_argument("--yes", action="store_true", help="Confirm removal.")
    skill = commands.add_parser("skill", help="Manage the bundled Skill.")
    actions = skill.add_subparsers(dest="action", required=True)
    actions.add_parser("path", help="Report the installed SKILL.md path.")
    for name in ("install", "status", "uninstall"):
        p = actions.add_parser(name)
        target = p.add_mutually_exclusive_group()
        target.add_argument("--agent", choices=AGENTS)
        target.add_argument("--dir", type=Path, help="Custom skills parent directory.")


def _status(root, managed):
    packages = {}
    previous = _target(root / "previous") if managed else None
    for name in WHEELS:
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    return {
        "managed": managed,
        "python": sys.executable,
        "packages": packages,
        "previous": previous.name if previous else None,
    }


def dispatch(args):
    root = _root()
    managed = _active(root)
    if args.command == "status":
        return _status(root, managed), 0
    if args.command == "doctor":
        result = _status(root, managed)
        problems = [f"Missing {k}" for k, v in result["packages"].items() if v is None]
        if managed:
            _verify(Path(sys.prefix), root / "uv")
        try:
            import gmsh  # noqa: F401
        except (ImportError, OSError) as error:
            problems.append(
                f"Gmsh unavailable ({error}). On Ubuntu install libglu1-mesa libgl1 libxcursor1 libxft2 libxinerama1 libgomp1."
            )
        return {**result, "problems": problems}, int(bool(problems))
    if args.command == "skill" and (not managed or args.action in ("path", "status")):
        return _skill(args, root, managed), 0
    if not managed:
        raise ValueError(
            "Use the managed installation from install.sh for this command."
        )
    with _lock(root):
        if not _active(root):
            raise ValueError("Installation changed. Run the command again.")
        if args.command == "skill":
            return _skill(args, root, True), 0
        if args.command == "upgrade":
            return _install(root, root / "uv", args), 0
        if args.command == "rollback":
            previous = _version_at(root, "previous")
            if previous is None:
                raise ValueError("No previous installation")
            _verify(previous, root / "uv")
            return _switch(root, previous, _version_at(root, "current")), 0
        if args.command != "uninstall" or not args.yes:
            raise ValueError("Confirm removal with uninstall --yes")
        return _uninstall(root), 0


if __name__ == "__main__":
    root, uv = map(Path, sys.argv[1:3])
    parser = argparse.ArgumentParser(prog="install.sh")
    _options(parser)
    args = parser.parse_args(sys.argv[3:])
    try:
        if root != _root() or not _owned(root):
            raise ValueError("Invalid installation directory")
        with _lock(root):
            result = _install(root, uv, args)
        print(json.dumps(result, indent=2))
        if not args.check:
            if str(Path.home() / ".local/bin") not in os.get_exec_path():
                print('Add to your shell profile: export PATH="$HOME/.local/bin:$PATH"')
            print("Run easyeda-powertoys skill install to enable the Agent Skill.")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Installation failed: {exc}")
