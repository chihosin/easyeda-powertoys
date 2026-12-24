"""Opt-in user installations of Pro and the independent openEMS runtime."""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

from ._desktop import Desktop, EasyEDAError, installed_clients
from ._manage import WINDOWS, _redirected

# Submodules of thliebig/openEMS-Project v0.37.0, in build order.
_SOURCES = {
    "fparser": (
        "4b9c845b449b520c4b8c5f23c74cd04820084f81",
        "07f320b67df0f80a13766b0a74b2372edcba465ee33366bc57962bdfb76c0d1b",
    ),
    "CSXCAD": (
        "c46e3206f20027b0b4605c797d07bddab76de942",
        "d1a2e032c3611a227252b860d727b926ebd8b311b505248f9f5c000aa8fced4c",
    ),
    "openEMS": (
        "305df56aa7df4d2f18c687083f484a96f9a22610",
        "34cfc4132e97c311ad52401757db49f7f24a7c9b66b202e70dfd565843527455",
    ),
}
_PRO_VERSION = "4.1.128"
_PRO_HASHES = {
    "easyeda-pro-linux-x64": "e68c5cc4b3150a792c530749706e01fc79e5de609a4e82fe6611bfef06808635",
    "easyeda-pro-linux-arm64": "60b542db11ea4d282bd7557dff77f92918537910e9b92aa6d22f9e68a44c18ae",
    "easyeda-pro-mac-arm64": "b3103de9242227bfe038d2bacdfda02441b8733cc8f7bd4f837217bf49e4c235",
    "lceda-pro-linux-x64": "461d5b2d6003f642ab96b6dc71d80c1dd3196c5829f8ba1ecbc6dfb1f1cb23f5",
    "lceda-pro-linux-arm64": "51359bce491101a430da34205e89d1c677a7af1977a84484f9e14e80a4d8906c",
    "lceda-pro-mac-arm64": "43eba15524f90bb35c05a1050f4905eb855b57f9ab7a336a7ff57116e3c09477",
    "lceda-pro-mac-x64": "6fcff40cf44f1ec9e6fb84a6a12505b1721bb4f9348b53049437bb327394cece",
    "easyeda-pro-mac-x64": "1b539b57158c531a370e2bb9aef5159ea2dc87e179fcd1b6c9d319e35c678fcf",
}


def _download(url, digest, file):
    print(f"Downloading {url}", file=sys.stderr)
    with urlopen(url, timeout=120) as response, file.open("xb") as out:
        shutil.copyfileobj(response, out)
    with file.open("rb") as data:
        if hashlib.file_digest(data, "sha256").hexdigest() != digest:
            raise ValueError(f"Checksum mismatch for {url}")


def _run(*command, env=None):
    subprocess.run(command, env=env, stdout=sys.stderr, check=True)


@contextmanager
def _new_directory(folder):
    # CMake and virtual environments embed absolute paths. Publish the link last.
    folder.mkdir(mode=0o700)
    try:
        yield
        (folder / ".installed").touch(exist_ok=False)
    except BaseException:
        shutil.rmtree(folder)
        raise


def _source(work, name, url, digest):
    archive = work / f"{name}.tgz"
    _download(url, digest, archive)
    dest = work / name
    with tarfile.open(archive) as tar:
        tar.extractall(dest, filter="data")
    (src,) = dest.iterdir()
    return src


def _build_solver(root, prefix, work):
    mac = sys.platform == "darwin"
    packages = (
        "brew install cmake boost cgal vtk hdf5"
        if mac
        else "Install build-essential cmake libboost-all-dev libcgal-dev libvtk9-dev libhdf5-dev libtinyxml-dev on Ubuntu"
    )
    if not all(shutil.which(x) for x in ("cmake", "c++", "make")):
        raise ValueError(f"Missing build tools. {packages}")
    print(f"Building openEMS 0.37.0. Prerequisites: {packages}", file=sys.stderr)
    search = [str(prefix)]
    if mac:
        brew = shutil.which("brew")
        if not brew:
            raise ValueError(f"Missing Homebrew. {packages}")
        search.append(subprocess.check_output([brew, "--prefix"], text=True).strip())
        tiny = _source(
            work,
            "tinyxml",
            "https://deb.debian.org/debian/pool/main/t/tinyxml/tinyxml_2.6.2.orig.tar.gz",
            "15bdfdcec58a7da30adc87ac2b078e4417dbe5392f3afb719f9ba6d062645593",
        )
        lib = prefix / "lib/libtinyxml.dylib"
        lib.parent.mkdir()
        (prefix / "include").mkdir()
        _run(
            "c++",
            "-DTIXML_USE_STL",
            "-dynamiclib",
            "-fPIC",
            "-O2",
            "-install_name",
            lib,
            *tiny.glob("tiny*.cpp"),
            "-o",
            lib,
        )
        for header in tiny.glob("*.h"):
            shutil.copyfile(header, prefix / "include" / header.name)
    sources = {}
    for name, (commit, digest) in _SOURCES.items():
        src = _source(
            work,
            name,
            f"https://codeload.github.com/thliebig/{name}/tar.gz/{commit}",
            digest,
        )
        sources[name] = src
        # Current VTK/CGAL headers require C++17.
        cmake = src / "CMakeLists.txt"
        cmake.write_text(
            cmake.read_text().replace("CMAKE_CXX_STANDARD 11", "CMAKE_CXX_STANDARD 17")
        )
        build = work / "build" / name
        _run(
            "cmake",
            "-S",
            src,
            "-B",
            build,
            f"-DCMAKE_INSTALL_PREFIX={prefix}",
            "-DCMAKE_PREFIX_PATH=" + ";".join(search),
            f"-DFPARSER_ROOT_DIR={prefix}",
            f"-DCSXCAD_ROOT_DIR={prefix}",
            "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
        )
        _run("cmake", "--build", build, "--parallel", "2", "--target", "install")
    python = prefix / "venv/bin/python"
    uv = root / "uv"
    env = dict(
        os.environ,
        OPENEMS_INSTALL_PATH=str(prefix),
        CSXCAD_INSTALL_PATH=str(prefix),
        OPENEMS_NOSCM="1",
        CSXCAD_NOSCM="1",
        UV_NO_CONFIG="1",
        UV_CACHE_DIR=str(root / "cache"),
    )
    _run(
        uv,
        "venv",
        "--no-project",
        "--python",
        sys._base_executable,
        prefix / "venv",
        env=env,
    )
    pip = [uv, "pip", "install", "--python", python]
    _run(
        *pip, "setuptools<81", "cython", "wheel", "numpy", "h5py", "matplotlib", env=env
    )
    for name in ("CSXCAD", "openEMS"):
        _run(
            *pip, "--no-build-isolation", "--no-deps", sources[name] / "python", env=env
        )
    _run(uv, "pip", "check", "--python", python, env=env)
    return python


def _probe_solver(python):
    script = """import json, openEMS, CSXCAD, numpy, h5py
from openEMS import openEMS as solver
from CSXCAD import ContinuousStructure
solver().SetCSX(ContinuousStructure())
print(json.dumps({"openEMS":openEMS.__version__, "CSXCAD":CSXCAD.__version__}))"""
    try:
        data = subprocess.check_output(
            [python, "-IB", "-c", script], text=True, timeout=60
        )
        versions = json.loads(data)
        if not isinstance(versions, dict) or not all(
            versions.get(k) for k in ("openEMS", "CSXCAD")
        ):
            raise ValueError("Missing solver versions")
        return {"python": str(python), **versions}
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise ValueError(
            f"Cannot load openEMS, CSXCAD, NumPy and h5py with {python}. "
            "Check the interpreter and its native dependencies."
        ) from error


def _solver(root, python=None, build=False, check=False):
    folder = root / "openems"
    selected = folder / "python.json"
    if python:
        python = python.expanduser().absolute()
    if _redirected(folder):
        raise ValueError(f"Unexpected link at {folder}")
    if (
        selected.is_file()
        and not _redirected(selected)
        and (folder / ".installed").is_file()
    ):
        current = Path(json.loads(selected.read_text()))
        if not current.is_absolute():
            raise ValueError(f"Invalid solver registration at {selected}")
        if (python and current != python) or (
            build and current != folder / "venv/bin/python"
        ):
            raise ValueError(
                f"Already configured with {current}. Remove the integration before changing it."
            )
        return {"status": "configured", **_probe_solver(current)}
    if folder.exists():
        raise ValueError(f"Existing incomplete installation left untouched: {folder}")
    if not build and not python and (found := shutil.which("openems-python")):
        python = Path(found).absolute()
    if check:
        if not python:
            raise ValueError("Run easyeda-powertoys install openems")
        return {
            "status": "available",
            "hint": "Run easyeda-powertoys install openems to register this interpreter.",
            **_probe_solver(python),
        }
    if WINDOWS and python is None:
        raise ValueError(
            "On Windows, install openEMS separately and register its Python with install openems --python PATH."
        )
    with _new_directory(folder):
        if python is None:
            with tempfile.TemporaryDirectory(dir=root) as temp:
                python = _build_solver(root, folder, Path(temp))
        result = _probe_solver(python)
        selected.write_text(json.dumps(str(python)))
    return {"status": "configured", **result}


def _mac_app(archive, folder, work, name):
    image = work / "client.dmg"
    with zipfile.ZipFile(archive) as source:
        (member,) = [
            n
            for n in source.namelist()
            if n.endswith(".dmg") and not Path(n).name.startswith("._")
        ]
        with source.open(member) as data, image.open("xb") as out:
            shutil.copyfileobj(data, out)
    mount = work / "volume"
    mount.mkdir()
    _run("hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, image)
    try:
        (app,) = mount.glob("*.app")
        target = folder / app.name
        _run("ditto", app, target)
        _run("codesign", "--verify", "--strict", target)
    finally:
        _run("hdiutil", "detach", mount)
    return target / "Contents/MacOS" / name


def _fetch_client(folder, work, edition):
    platform_name = {"darwin": "mac", "linux": "linux"}.get(sys.platform)
    arch = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x64"}.get(
        platform.machine()
    )
    if edition == "mainland":
        domain, name = "lceda.cn", "LCEDA-Pro"
    else:
        domain, name = "easyeda.com", "EasyEDA-Pro"
    key = f"{name.lower()}-{platform_name}-{arch}"
    if key not in _PRO_HASHES:
        raise ValueError(
            f"Unsupported Pro download: {sys.platform} {platform.machine()}"
        )
    archive = work / "pro.zip"
    _download(
        f"https://image.{domain}/files/{key}-{_PRO_VERSION}.zip",
        _PRO_HASHES[key],
        archive,
    )
    if platform_name == "mac":
        return _mac_app(archive, folder, work, name)
    _run("unzip", "-q", archive, f"{name.lower()}/*", "-d", folder)
    return folder / name.lower() / name.lower()


def _client_info(path, edition=None):
    desktop = Desktop(path)
    desktop.require_supported_cli()
    if edition and desktop.edition != edition:
        raise ValueError(f"Expected {edition} Pro at {path}")
    return {
        "client": str(desktop.path),
        "edition": desktop.edition,
        "version": desktop.version,
    }


def _client(root, edition=None, check=False, client=None):
    folder = root / "easyeda"
    if _redirected(folder):
        raise ValueError(f"Unexpected link at {folder}")
    if client or check or installed_clients():
        return {"status": "available", **_client_info(client, edition)}
    if WINDOWS:
        raise ValueError(
            "On Windows, install EasyEDA Pro or JLCEDA Pro from the vendor first. Use --client PATH for a custom location."
        )
    edition = edition or "international"
    with _new_directory(folder):
        with tempfile.TemporaryDirectory(dir=root) as temp:
            path = _fetch_client(folder, Path(temp), edition)
        info = _client_info(path, edition)
        (folder / "client").symlink_to(path)
    return {"status": "installed", **info}


def install(root, args):
    try:
        if args.component == "easyeda":
            return _client(root, args.edition, client=args.client)
        return _solver(root, args.python, args.build)
    except (tarfile.TarError, zipfile.BadZipFile) as error:
        raise ValueError(f"Invalid download for {args.component}: {error}") from error


def remove(root, component):
    folder = root / component
    if _redirected(folder) or not (folder / ".installed").is_file():
        raise ValueError(f"No managed {component} installation at {folder}")
    shutil.rmtree(folder)
    return {"uninstalled": str(folder)}


def check_all(root, client, problems):
    results = {}
    for name, probe in (
        ("easyeda", lambda: _client(root, check=True, client=client)),
        ("openems", lambda: _solver(root, check=True)),
    ):
        try:
            results[name] = probe()
        except (EasyEDAError, OSError, ValueError) as error:
            results[name] = {"status": "unavailable", "error": str(error)}
            problems.append(f"{name}: {error}")
    return results
