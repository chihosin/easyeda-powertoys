"""User installation and Skill management. The bootstrap embeds this module verbatim."""

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from http.client import HTTPException
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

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
WINDOWS = sys.platform == "win32"
UV = "uv.exe" if WINDOWS else "uv"
AGENTS = {"codex": ".agents/skills", "claude": ".claude/skills"}


def _root():
    return Path.home() / ".local/share" / NAME / "managed"


def _executable(env, name):
    return env / "Scripts" / f"{name}.exe" if WINDOWS else env / "bin" / name


def _junction(path):
    return WINDOWS and getattr(path, "is_junction", lambda: False)()


def _redirected(path):
    return path.is_symlink() or _junction(path)


def _owned(root):
    return not _redirected(root) and (root / ".powertoys-v1").is_file()


def _active(root):
    return (
        _owned(root)
        and _redirected(root / "current")
        and (root / "current").resolve() == Path(sys.prefix).resolve()
    )


def _target(path):
    if _junction(path):
        return Path(os.readlink(path).removeprefix("\\\\?\\"))
    return path.readlink() if path.is_symlink() else None


def _make_link(path, source):
    if WINDOWS:
        # NTFS directory junctions work without Developer Mode.
        import _winapi

        _winapi.CreateJunction(str(source), str(path))
    else:
        path.symlink_to(source)


def _unlink(path):
    if _junction(path):
        path.rmdir()
    else:
        path.unlink()


def _link(path, source):
    if _target(path) == source:
        return False
    if path.exists() or _redirected(path):
        raise ValueError(f"Existing path left untouched: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    _make_link(path, source)
    return True


def _replace(path, source):
    if path.exists() and not _redirected(path):
        raise ValueError(f"Expected a managed link at {path}")
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        link = Path(temp) / "link"
        _make_link(link, source)
        if WINDOWS and _junction(path):
            # Windows cannot replace a directory in one rename.
            old = path.rename(Path(temp) / "old")
            try:
                link.rename(path)
            except BaseException:
                old.rename(path)
                raise
        else:
            link.replace(path)


@contextmanager
def _lock(root):
    with (root / ".powertoys-v1").open("r+b") as lock:
        if WINDOWS:
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _commands(root):
    if WINDOWS:
        # The Windows PATH points directly at current/commands.
        return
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
    exists = path.exists() or _redirected(path)
    if args.action == "status":
        state = "linked" if linked else "conflict" if exists else "absent"
        return {"path": str(path), "status": state, "target": str(_target(path) or "")}
    if managed:
        record = root / "skills.json"
        paths = set(_skills(root))
    if args.action == "install":
        legacy = Path.home() / ".codex/skills" / NAME
        if path == Path.home() / AGENTS["codex"] / NAME and (
            _redirected(legacy) or legacy.exists()
        ):
            raise ValueError(f"Review existing Codex Skill at {legacy} before linking")
        _link(path, source)
        if managed:
            paths.add(str(path))
    else:
        if linked:
            _unlink(path)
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


MAIN = r"main-([1-9][0-9]*)-([1-9][0-9]*)-([0-9a-f]{40})"


def _identity(label):
    match = re.fullmatch(MAIN, label)
    if not match:
        _order(label)
        return {"channel": "stable"}
    build, attempt, commit = match.groups()
    return {
        "channel": "main",
        "build": int(build),
        "attempt": int(attempt),
        "commit": commit,
    }


def _fetch(url, limit, timeout=90):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=timeout) as response:
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("Download exceeds size limit")
                return data
        except (OSError, HTTPException) as error:
            if isinstance(error, HTTPError) and error.code not in (500, 502, 503, 504):
                raise ValueError(f"Download failed ({error})") from error
            if attempt == 2:
                raise ValueError(f"Download failed ({error})") from error
            time.sleep(2**attempt)


def _main_index(data):
    index = json.loads(data)
    if (
        not isinstance(index, dict)
        or index.get("schema") != 1
        or not isinstance(index.get("id"), str)
        or not re.fullmatch(MAIN, index["id"])
        or not isinstance(index.get("sha256"), str)
        or not re.fullmatch("[0-9a-f]{64}", index["sha256"])
    ):
        raise ValueError("Invalid Main index")
    return index["id"], index["sha256"]


def _stable_index(data):
    plan = _parse_sums(data, None)
    if "rc" in plan[0]:
        raise ValueError("Stable cannot select a release candidate")
    return plan


def _discover(root, channel, args):
    if channel == "main":
        url = f"https://raw.githubusercontent.com/{REPO}/channels/main.json"
        parse, ttl = _main_index, 300
    else:
        url = f"https://github.com/{REPO}/releases/latest/download/SHA256SUMS"
        parse, ttl = _stable_index, 900
    path = root / f"{channel}.index"
    previous = ""
    if not _redirected(path) and path.is_file():
        try:
            age = int(time.time() - path.stat().st_mtime)
            if path.stat().st_size > 65536:
                raise ValueError("Oversized cached index")
            cached = parse(path.read_bytes())
            if 0 <= age < ttl and not (args.check or args.channel or args.refresh):
                return cached
            previous = f" Last verified index: {cached[0]} ({age}s ago)."
        except (OSError, ValueError):
            pass
    try:
        data = _fetch(url, 65536, timeout=5)
        result = parse(data)
    except ValueError as error:
        raise ValueError(
            f"Cannot read {channel} updates: {error}.{previous} Installation unchanged."
        ) from error
    # Only replace the last valid index after fully parsing the new response.
    try:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            candidate = Path(tmp) / "index"
            candidate.write_bytes(data)
            candidate.replace(path)
    except OSError:
        pass  # A failed cache write must not prevent installation.
    return result


def _download_main(folder, label, digest):
    url = f"https://github.com/{REPO}/releases/download/main-builds/{label}.zip"
    limit = 64 * 1024 * 1024
    data = _fetch(url, limit)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Main archive checksum mismatch")
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            if sum(m.file_size for m in archive.infolist()) > limit:
                raise ValueError("Oversized Main archive")
            for name in archive.namelist():
                if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name):
                    raise ValueError("Invalid Main archive path")
                with (folder / name).open("xb") as file:
                    file.write(archive.read(name))
    except BadZipFile as error:
        raise ValueError("Invalid Main archive") from error


def _snapshot(folder, label, hashes):
    raw = (folder / "manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != hashes.get("manifest.json"):
        raise ValueError("Main manifest checksum mismatch")
    manifest = json.loads(raw)
    if (
        not isinstance(manifest, dict)
        or not isinstance(manifest.get("packages"), dict)
        or not isinstance(manifest.get("version"), str)
        or manifest.get("schema") != 1
        or manifest.get("id") != label
        or not re.fullmatch(MAIN, label)
    ):
        raise ValueError("Main build identity mismatch")
    return manifest


def _installed_main(env):
    if not re.fullmatch(MAIN, env.name):
        return None
    hashes = json.loads((env / "SHA256SUMS").read_text())
    return _snapshot(env, env.name, hashes)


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
    return _fetch(url, 64 * 1024 * 1024)


def _linux_arm():
    # The pinned Gmsh distribution does not publish Linux ARM64 wheels.
    return sys.platform == "linux" and platform.machine() in {"aarch64", "arm64"}


def _plan(args):
    label = args.version.removeprefix("v") if args.version else None
    if args.version is not None:
        _order(label or "")
    elif not args.from_dir:
        if not args.pre:
            return _discover(_root(), "stable", args)
        label = _latest(True)
    return _parse_sums(_read(args.from_dir, label, "SHA256SUMS"), label)


def _parse_sums(data, label):
    hashes = {}
    for line in data.decode().splitlines():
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
        selected[matches[0]] = (
            "" if package == "easyeda-kitherm" and _linux_arm() else extra
        )
        if package in (NAME, "easyeda-cruncher"):
            actual = matches[0].split("-")[1]
            if label and label != actual:
                raise ValueError(f"Version mismatch for {package}")
            label = actual
    if WINDOWS and "install.ps1" not in hashes:
        raise ValueError("This release predates managed Windows installs.")
    if "constraints.txt" not in hashes:
        raise ValueError("This release predates managed installs. Use RC3 or newer.")
    return label, selected, hashes


def _run(*command):
    env = {**os.environ, "UV_NO_CONFIG": "1", "UV_CACHE_DIR": str(_root() / "cache")}
    subprocess.run(command, check=True, stdout=sys.stderr, env=env)


def _verify(env, uv):
    python = _executable(env, "python")
    commands = {
        name: env / "commands" / f"{name}.exe" if WINDOWS else _executable(env, name)
        for name in COMMANDS
    }
    for name, path in commands.items():
        if not os.access(path, os.X_OK):
            raise ValueError(f"Missing command {name}")
    _run(uv, "pip", "check", "--python", python)
    _run(
        python,
        "-IB",
        "-c",
        "import easyeda_powertoys, easyeda_cruncher, easyeda_kitherm, easyeda_openems, shapely, PIL, scipy, gerbonara, fontTools, openpyxl",
    )
    info = json.loads(
        subprocess.check_output(
            [commands[NAME], "status"], env=dict(os.environ, PYTHONIOENCODING="utf-8")
        )
    )
    snapshot = _installed_main(env)
    expected = snapshot["version"] if snapshot else env.name
    packages = info["packages"]
    if (
        packages[NAME] != expected
        or packages["easyeda-cruncher"] != expected
        or any(not packages.get(name) for name in WHEELS)
        or (
            snapshot
            and (
                packages != snapshot["packages"]
                or info.get("commit") != _identity(env.name)["commit"]
            )
        )
    ):
        raise ValueError("Installed package metadata does not match the candidate")
    subprocess.check_output([commands["ecr"], "version"])
    subprocess.check_output([commands["easyeda-openems"], "--help"])
    subprocess.check_output([commands["easyeda-kitherm"], "--help"])
    if not (env / "skill/SKILL.md").is_file():
        raise ValueError("Missing bundled Skill")


def _build(root, uv, label, folder, selected, hashes):
    env = root / "versions" / label
    env.mkdir(parents=True)
    try:
        with tempfile.TemporaryDirectory(dir=root) as temp:
            local = Path(temp)
            for name in (*selected, "constraints.txt"):
                data = _read(folder, label, name)
                if hashlib.sha256(data).hexdigest() != hashes[name]:
                    raise ValueError(f"Checksum mismatch for {name}")
                (local / name).write_bytes(data)
            _run(uv, "venv", "--no-project", "--python", sys._base_executable, env)
            python = _executable(env, "python")
            _run(
                uv,
                "pip",
                "install",
                "--python",
                python,
                "--constraint",
                local / "constraints.txt",
                *(["scipy"] if _linux_arm() else []),
                *(str(local / name) + extra for name, extra in selected.items()),
            )
            if re.fullmatch(MAIN, label):
                (env / ".main-lease").touch()
            skill = subprocess.check_output(
                [
                    python,
                    "-IB",
                    "-c",
                    "import sys; from easyeda_powertoys import skill_path; sys.stdout.buffer.write(str(skill_path().parent).encode())",
                ],
                encoding="utf-8",
            ).strip()
            _make_link(env / "skill", Path(skill))
            if WINDOWS:
                # Only publish suite launchers. Keep python.exe off the user's PATH.
                commands = env / "commands"
                commands.mkdir()
                for name in COMMANDS:
                    shutil.copy2(_executable(env, name), commands)
            (env / "SHA256SUMS").write_text(json.dumps(hashes, sort_keys=True))
        if re.fullmatch(MAIN, label):
            shutil.copyfile(folder / "manifest.json", env / "manifest.json")
        _verify(env, uv)
    except BaseException:
        shutil.rmtree(env)
        raise
    return env


def _version_at(root, link):
    path = _target(root / link)
    if path is None:
        return None
    if path.parent != root / "versions" or _redirected(path) or not path.is_dir():
        raise ValueError(f"Invalid managed link: {link}")
    _identity(path.name)
    return path


def _switch(root, env, current):
    created = []
    prior = _version_at(root, "previous")
    try:
        for path, source in _commands(root):
            if _link(path, source):
                created.append(path)
        if current and current != env:
            _replace(root / "previous", current)
        try:
            _replace(root / "current", env)
        except BaseException:
            if current and current != env:
                if prior:
                    _replace(root / "previous", prior)
                else:
                    _unlink(root / "previous")
            raise
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    previous = _target(root / "previous")
    return {
        **_identity(env.name),
        "version": env.name,
        "previous": previous.name if previous else None,
    }


def _prune_main(root, keep):
    # Only collect inactive environments created by this manager.
    for env in (root / "versions").iterdir():
        if env in keep or not re.fullmatch(MAIN, env.name) or _redirected(env):
            continue
        marker = env / ".main-lease"
        try:
            if _redirected(marker) or not marker.is_file() or not _installed_main(env):
                continue
            if WINDOWS:
                # Open handles in other SDK processes prevent a Windows rename.
                marker.rename(env / ".retired")
                _detach_junctions(env)
                shutil.rmtree(env)
            else:
                import fcntl

                with marker.open("rb") as lease:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    shutil.rmtree(env)
        except (OSError, ValueError, KeyError, TypeError):
            # A busy or unrecognised environment can be checked on a later upgrade.
            continue


def _install(root, uv, args):
    current = _version_at(root, "current")
    active = current.name if current else None
    channel = args.channel
    if args.from_dir:
        manifest = args.from_dir / "manifest.json"
        if manifest.is_file():
            local = json.loads(manifest.read_bytes())
            label = local.get("id") if isinstance(local, dict) else None
            if not isinstance(label, str) or not re.fullmatch(MAIN, label):
                raise ValueError("Invalid local Main build")
            channel = "main"
        else:
            channel = "stable"
    elif not channel:
        channel = (
            "main"
            if current
            and current.name.startswith("main-")
            and not (args.version or args.pre)
            else "stable"
        )

    if channel == "main":
        if not args.from_dir:
            label, digest = _discover(root, "main", args)
        newer = (
            not active
            or not active.startswith("main-")
            or (
                tuple(map(int, label.split("-")[1:3]))
                > tuple(map(int, active.split("-")[1:3]))
            )
        )
    else:
        label, selected, hashes = _plan(args)
        newer = (
            not active or active.startswith("main-") or _order(label) > _order(active)
        )
    if args.check or (
        not newer and not args.version and not args.from_dir and not args.channel
    ):
        return {
            "installed": active,
            "available": label,
            "newer": newer,
            "channel": channel,
        }
    if channel == "main" and not newer and not args.from_dir and label != active:
        raise ValueError("Refusing an older Main build")

    with tempfile.TemporaryDirectory(dir=root) as temp:
        if channel == "main":
            folder = args.from_dir or Path(temp)
            if not args.from_dir:
                _download_main(folder, label, digest)
            package, selected, hashes = _plan(
                argparse.Namespace(from_dir=folder, version=None)
            )
            snapshot = _snapshot(folder, label, hashes)
            if snapshot.get("version") != package:
                raise ValueError("Main package version mismatch")
        else:
            folder = args.from_dir
        if _redirected(root / "versions"):
            raise ValueError("The managed versions directory cannot be a symlink")
        env = root / "versions" / label
        if _redirected(env):
            raise ValueError("Invalid environment link")
        if env.exists():
            installed = json.loads((env / "SHA256SUMS").read_text())
            if installed != hashes:
                raise ValueError(f"Version {label} already exists with different files")
            _verify(env, uv)
        else:
            env = _build(root, uv, label, folder, selected, hashes)
        if uv != root / UV:
            copy = Path(temp) / UV
            shutil.copy2(uv, copy)
            copy.replace(root / UV)
    result = _switch(root, env, current)
    try:
        _prune_main(root, {env, _target(root / "previous")})
    except OSError:
        result["cleanup"] = "deferred"
    if subprocess.run(
        [_executable(env, "python"), "-IB", "-c", "import gmsh"],
        check=False,
        capture_output=True,
    ).returncode:
        result["warning"] = (
            "Linux ARM64 has no pinned Gmsh wheel. KiTherm mesh solving is unavailable."
            if _linux_arm()
            else "Gmsh is unavailable. Run easyeda-powertoys doctor --install."
        )
    return result


def _uninstall(root):
    for path, source in _commands(root):
        if _target(path) == source:
            _unlink(path)
    for name in _skills(root):
        path = Path(name)
        if path.name == NAME and _target(path) == root / "current/skill":
            _unlink(path)
    if WINDOWS:
        # Python and the calling launcher remain locked until this command exits.
        return _defer_windows_removal(root)
    shutil.rmtree(root)
    return {"uninstalled": str(root)}


def _detach_junctions(folder):
    # Windows PowerShell 5.1 can mistake directory junctions for mounted volumes
    # during recursive deletion. Remove just the links, including uv's aliases.
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.is_junction():
                os.rmdir(entry.path)
            elif entry.is_dir(follow_symlinks=False):
                _detach_junctions(entry.path)


def _defer_windows_removal(root):
    import uuid

    _detach_junctions(root)
    marker = root / (".removing-" + uuid.uuid4().hex)
    marker.touch(exist_ok=False)
    script = """
$ErrorActionPreference = 'Stop'
Wait-Process -Id $env:EPT_PID -ErrorAction SilentlyContinue
$root = $env:EPT_ROOT
$trash = Join-Path ([IO.Path]::GetDirectoryName($root)) $env:EPT_TRASH
for ($i = 0; $i -lt 50; $i++) {
    if (!(Test-Path -LiteralPath (Join-Path $root $env:EPT_MARKER))) { exit 1 }
    try {
        [IO.Directory]::Move($root, $trash)
        break
    } catch {
        Start-Sleep -Milliseconds 200
    }
}
if (!(Test-Path -LiteralPath (Join-Path $trash $env:EPT_MARKER))) { throw "Close PowerToys and retry uninstall." }
[IO.Directory]::Delete($trash, $true)
"""
    shell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    subprocess.Popen(
        [shell, "-NoProfile", "-NonInteractive", "-Command", script],
        cwd=Path.home(),
        env=dict(
            os.environ,
            EPT_ROOT=str(root),
            EPT_MARKER=marker.name,
            EPT_TRASH=marker.name[-8:],
            EPT_PID=str(os.getpid()),
        ),
        stdin=subprocess.DEVNULL,
    )
    return {"removal_pending": str(root)}


def _options(parser):
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--channel",
        choices=("stable", "main"),
        help="Switch the managed installation and follow this channel.",
    )
    source.add_argument("--version", help="Select a release, for example v0.5.1.")
    source.add_argument(
        "--pre", action="store_true", help="Include public release candidates."
    )
    source.add_argument(
        "--from-dir", type=Path, help="Use trusted local release files."
    )
    parser.add_argument(
        "--refresh", action="store_true", help="Bypass the local channel index cache."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Refresh the index and report available version only.",
    )


def register(commands, probes):
    probes.add_argument(
        "--install",
        action="store_true",
        help="Check the Python tools without probing Pro.",
    )
    probes.add_argument(
        "--all",
        action="store_true",
        help="Check the Python suite, Pro CLI and solver bindings without opening a project.",
    )
    install = commands.add_parser("install", help="Set up optional native tools.")
    tools = install.add_subparsers(dest="component", required=True)
    pro = tools.add_parser("easyeda", help="Reuse Pro or install the desktop client.")
    pro.add_argument(
        "--edition",
        choices=("international", "mainland"),
        help="Use an existing client if present. New installs default to international.",
    )
    solver = tools.add_parser(
        "openems", help="Register openems-python or build a private solver."
    )
    deps = solver.add_mutually_exclusive_group()
    deps.add_argument(
        "--check-deps",
        action="store_true",
        help="Check source build prerequisites without installing anything.",
    )
    deps.add_argument(
        "--install-deps",
        dest="deps",
        action="store_const",
        const="install",
        help="Authorize missing Homebrew or APT packages for a source build.",
    )
    deps.add_argument(
        "--no-install-deps",
        dest="deps",
        action="store_const",
        const="never",
        help="Never prompt for or install system packages.",
    )
    solver.set_defaults(deps="ask")
    choice = solver.add_mutually_exclusive_group()
    choice.add_argument(
        "--python", type=Path, help="Register an existing trusted solver interpreter."
    )
    choice.add_argument(
        "--build", action="store_true", help="Build even if openems-python is on PATH."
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
            p.add_argument(
                "component",
                nargs="?",
                choices=("easyeda", "openems"),
                help="Remove just this optional tool. Omit to remove the entire suite.",
            )
            p.add_argument("--yes", action="store_true", help="Confirm removal.")
    skill = commands.add_parser("skill", help="Manage the bundled Skill.")
    actions = skill.add_subparsers(dest="action", required=True)
    actions.add_parser("path", help="Report the installed SKILL.md path.")
    for name in ("install", "status", "uninstall"):
        p = actions.add_parser(name)
        target = p.add_mutually_exclusive_group()
        target.add_argument(
            "--agent",
            choices=AGENTS,
            help="Default: ~/.agents/skills (shared with Codex).",
        )
        target.add_argument("--dir", type=Path, help="Custom skills parent directory.")


def installation_info():
    """Return the channel and immutable Main identity without a network request."""
    env = Path(sys.prefix).resolve()
    if (
        env.parent.name != "versions"
        or env.parent != (_root() / "versions").resolve()
        or not _owned(_root())
    ):
        return {"channel": "unmanaged"}
    info = _identity(env.name)
    if info["channel"] == "main" and (env / "manifest.json").is_file():
        info["built_at"] = _installed_main(env).get("built_at")
    return info


def _retain_main():
    # Retain the open handle for the lifetime of this interpreter.
    env = Path(sys.prefix).resolve()
    if (
        re.fullmatch(MAIN, env.name)
        and env.parent == (_root() / "versions").resolve()
        and _owned(_root())
    ):
        handle = (env / ".main-lease").open("rb")
        if not WINDOWS:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_SH)
        return handle


if __name__ != "__main__":
    _lease = _retain_main()


def _status(root, managed):
    packages = {}
    previous = _target(root / "previous") if managed else None
    for name in WHEELS:
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    return {
        **installation_info(),
        "managed": managed,
        "python": sys.executable,
        "packages": packages,
        "previous": previous.name if previous else None,
    }


def dispatch(args):
    root = _root()
    managed = _active(root)
    if args.command == "install" and args.component == "openems":
        if args.python and (args.check_deps or args.deps != "ask"):
            raise ValueError("Build dependency options cannot be used with --python.")
        if args.check_deps:
            from ._openems_deps import prepare

            prepare(root / "openems", "never")
            return {
                "status": "ready",
                "component": "openems",
                "check": "build dependencies",
            }, 0
    if args.command == "status":
        return _status(root, managed), 0
    if args.command == "doctor":
        result = _status(root, managed)
        problems = [f"Missing {k}" for k, v in result["packages"].items() if v is None]
        if managed:
            _verify(Path(sys.prefix).resolve(), root / UV)
        try:
            import gmsh  # noqa: F401
        except (ImportError, OSError) as error:
            if _linux_arm():
                result["warning"] = (
                    "KiTherm mesh solving requires Gmsh, unavailable from the pinned wheels on Linux ARM64."
                )
                if args.all:
                    problems.append(result["warning"])
            else:
                problems.append(
                    f"Gmsh unavailable ({error}). On Ubuntu install libglu1-mesa libgl1 libxcursor1 libxft2 libxinerama1 libgomp1."
                )
        if args.all:
            from ._optional import check_all

            result["tools"] = check_all(root, args.client, problems)
        return {**result, "problems": problems}, int(bool(problems))
    if args.command == "skill" and (not managed or args.action in ("path", "status")):
        return _skill(args, root, managed), 0
    if not managed:
        raise ValueError(
            "Use the managed installer (install.sh or install.ps1) for this command."
        )
    with _lock(root):
        if not _active(root):
            raise ValueError("Installation changed. Run the command again.")
        if args.command == "skill":
            return _skill(args, root, True), 0
        if args.command == "install":
            from ._optional import install

            return install(root, args), 0
        if args.command == "upgrade":
            return _install(root, root / UV, args), 0
        if args.command == "rollback":
            previous = _version_at(root, "previous")
            if previous is None:
                raise ValueError("No previous installation")
            _verify(previous, root / UV)
            return _switch(root, previous, _version_at(root, "current")), 0
        if args.command != "uninstall" or not args.yes:
            raise ValueError("Confirm removal with uninstall --yes")
        if args.component:
            from ._optional import remove

            return remove(root, args.component), 0
        return _uninstall(root), 0


if __name__ == "__main__":
    root, uv = map(Path, sys.argv[1:3])
    parser = argparse.ArgumentParser(prog="install.ps1" if WINDOWS else "install.sh")
    _options(parser)
    args = parser.parse_args(sys.argv[3:])
    try:
        if root != _root() or not _owned(root):
            raise ValueError("Invalid installation directory")
        with _lock(root):
            result = _install(root, uv, args)
        print(json.dumps(result, indent=2))
        if not args.check:
            if WINDOWS:
                print(
                    f"For future terminals, add this directory to your user PATH: {root / 'current/commands'}"
                )
            elif str(Path.home() / ".local/bin") not in os.get_exec_path():
                print('Add to your shell profile: export PATH="$HOME/.local/bin:$PATH"')
            print("Run easyeda-powertoys skill install to enable the Agent Skill.")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Installation failed: {exc}")
