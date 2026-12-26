"""Check the native openEMS build dependencies before fetching sources."""

import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_BREW = {
    "CMake": "cmake",
    "Boost": "boost",
    "CGAL": "cgal",
    "VTK": "vtk",
    "HDF5": "hdf5",
}
_APT = {
    "Compiler": "build-essential",
    "CMake": "cmake",
    "Boost": "libboost-thread-dev libboost-date-time-dev libboost-serialization-dev libboost-chrono-dev libboost-program-options-dev",
    "CGAL": "libcgal-dev",
    "VTK": "libvtk9-dev",
    "HDF5": "libhdf5-dev",
    "TinyXML": "libtinyxml-dev",
}

_PROBE = """cmake_minimum_required(VERSION 3.12)
project(PowerToysDependencies C CXX)
set(CMAKE_CXX_STANDARD 17)
find_package(HDF5 COMPONENTS C HL QUIET)
find_package(Boost 1.46 COMPONENTS thread date_time serialization chrono program_options QUIET)
find_package(CGAL QUIET)
find_package(VTK COMPONENTS IOXML IOGeometry IOLegacy IOPLY CONFIG QUIET)
foreach(dep HDF5 Boost CGAL VTK)
  if(NOT ${dep}_FOUND)
    message(STATUS "Missing: ${dep}")
  endif()
endforeach()
if(NOT APPLE)
  find_path(TINYXML_INCLUDE tinyxml.h)
  find_library(TINYXML_LIBRARY tinyxml)
  if(NOT TINYXML_INCLUDE OR NOT TINYXML_LIBRARY)
    message(STATUS "Missing: TinyXML")
  endif()
endif()
"""


def _manager():
    if sys.platform == "darwin":
        if not shutil.which("brew"):
            raise ValueError("Install Homebrew and the Xcode Command Line Tools first.")
        if (
            not shutil.which("xcode-select")
            or subprocess.run(
                ["xcode-select", "-p"], check=False, capture_output=True
            ).returncode
        ):
            raise ValueError(
                "Install the Xcode Command Line Tools with xcode-select --install."
            )
        return "brew"
    if sys.platform != "linux":
        raise ValueError(
            "Source builds require macOS or Linux. Register a solver with --python PATH."
        )
    try:
        distro = platform.freedesktop_os_release().get("ID")
    except OSError:
        return None
    if (
        distro in ("debian", "ubuntu")
        and shutil.which("apt-get")
        and shutil.which("dpkg-query")
    ):
        return "apt"
    return None


def _packages(manager):
    if manager == "brew":
        return set(
            subprocess.check_output(["brew", "list", "--formula"], text=True).split()
        )
    rows = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Package} ${db:Status-Status}\\n"], text=True
    )
    return {row.split()[0] for row in rows.splitlines() if row.endswith(" installed")}


def _paths(prefix, manager):
    search = [str(prefix)]
    if manager == "brew":
        home = Path(subprocess.check_output(["brew", "--prefix"], text=True).strip())
        search.extend(
            [os.environ.get("HDF5_ROOT") or str(home / "opt/hdf5"), str(home)]
        )
    return "-DCMAKE_PREFIX_PATH=" + ";".join(search)


def _probe(paths):
    missing = []
    if not shutil.which("cmake"):
        missing.append("CMake")
    if not all(shutil.which(tool) for tool in ("cc", "c++", "make")):
        missing.append("Compiler")
    if missing:
        return missing
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder)
        (src / "CMakeLists.txt").write_text(_PROBE)
        result = subprocess.run(
            ["cmake", "-S", src, "-B", src / "build", paths],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    if result.returncode:
        print(result.stdout, file=sys.stderr)
        raise ValueError(
            "CMake dependency check failed. Review the compiler and library diagnostics above."
        )
    return [
        line.removeprefix("-- Missing: ")
        for line in result.stdout.splitlines()
        if line.startswith("-- Missing: ")
    ]


def _commands(manager, missing):
    if not manager:
        return []
    mapping = _BREW if manager == "brew" else _APT
    installed = _packages(manager)
    # Without the compiler or CMake we can only inspect package records.
    if "Compiler" in missing or "CMake" in missing:
        missing = [
            dep for dep in mapping if dep != "HDF5" or not os.environ.get("HDF5_ROOT")
        ]
    packages = [
        pkg
        for dep in missing
        for pkg in mapping.get(dep, "").split()
        if pkg not in installed
    ]
    if not packages:
        return []
    if manager == "brew":
        return [["brew", "install", *packages]]
    apt = (["sudo"] if os.geteuid() else []) + ["apt-get"]
    return [
        [*apt, "update"],
        [*apt, "install", "-y", "--no-remove", "--no-install-recommends", *packages],
    ]


def prepare(prefix, mode):
    manager = _manager()
    paths = _paths(prefix, manager)
    missing = _probe(paths)
    if not missing:
        return paths
    commands = _commands(manager, missing)
    message = "Missing openEMS build dependencies: " + ", ".join(missing) + "."
    if "HDF5" in missing and manager == "brew":
        message += ' Check HDF5 C and HL with HDF5_ROOT="$(brew --prefix hdf5)".'
    if not commands:
        raise ValueError(
            message + " Check development headers, libraries and PATH manually."
        )
    plan = (
        message
        + "\nSystem dependencies can use several GB and may upgrade existing packages.\n"
        + "\n".join(shlex.join(cmd) for cmd in commands)
    )
    interactive = sys.stdin is not None and sys.stdin.isatty() and sys.stderr.isatty()
    if mode != "install" and not (mode == "ask" and interactive):
        raise ValueError(
            plan
            + "\nRun these commands manually or authorize them with --install-deps."
        )
    print(plan, file=sys.stderr)
    if mode == "ask":
        print(
            "Install these system packages and their dependencies? [y/N] ",
            end="",
            file=sys.stderr,
            flush=True,
        )
        if sys.stdin.readline().strip().lower() not in ("y", "yes"):
            raise ValueError("System package installation declined.")
    for cmd in commands:
        if cmd[0] == "sudo":
            if not shutil.which("sudo"):
                raise ValueError("Ask an administrator to run:\n" + plan)
            if not interactive:
                cmd.insert(1, "-n")
        try:
            subprocess.run(
                cmd,
                check=True,
                stdout=sys.stderr,
                stdin=None if interactive else subprocess.DEVNULL,
            )
        except subprocess.CalledProcessError as error:
            raise ValueError(
                f"Dependency installation failed. Review the output and retry:\n{plan}"
            ) from error
    # Reconfigure in a fresh directory so CMake cannot reuse failed searches.
    paths = _paths(prefix, manager)
    remaining = _probe(paths)
    if remaining:
        raise ValueError(
            "Still unavailable after installation: "
            + ", ".join(remaining)
            + ". Check PATH, HDF5_ROOT and CMAKE_PREFIX_PATH."
        )
    return paths
