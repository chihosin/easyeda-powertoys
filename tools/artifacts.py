"""Inspect source archives and wheels before a local release."""

import ast
import configparser
import hashlib
import json
import sys
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = {
    "easyeda_powertoys": {"easyeda-powertoys"},
    "easyeda_cruncher": {"easyeda-cruncher", "ecr"},
    "easyeda_kitherm": {"easyeda-kitherm"},
    "easyeda_openems": {"easyeda-openems"},
}


def check_members(paths):
    assert len(set(paths)) == len(paths)
    for name in paths:
        p = PurePosixPath(name)
        assert not p.is_absolute() and ".." not in p.parts
        assert not set(p.parts).intersection(
            {
                "node_modules",
                "target",
                ".venv",
                "plans",
                ".git",
                "__pycache__",
                "kicad_monkey",
                "easyeda_monkey",
                "kicad_cruncher",
            }
        ), p
        assert p.suffix not in {
            ".eprj2",
            ".eprj3",
            ".epcb2",
            ".esch2",
            ".pyc",
            ".so",
            ".dylib",
            ".pyd",
        }


def check_python(data, package):
    for node in ast.walk(ast.parse(data)):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module]
        for name in names:
            top = name.split(".")[0]
            assert top not in {
                "kicad_monkey",
                "kicad_cruncher",
                "easyeda_monkey",
                "kitherm",
            }
            if package == "easyeda_powertoys":
                assert top not in {
                    "easyeda_cruncher",
                    "easyeda_kitherm",
                    "easyeda_openems",
                    "openEMS",
                    "CSXCAD",
                    "kitherm",
                }


def inspect(dist, package):
    project = ROOT if package == "easyeda_powertoys" else ROOT / "packages" / package
    thermal = package == "easyeda_kitherm"
    license_id = "GPL-3.0-or-later" if thermal else "MIT"
    notices = {"LICENSE", "LICENSE-MIT", "NOTICE.md"} if thermal else {"LICENSE"}
    if thermal:
        assert (project / "LICENSE-MIT").read_bytes() == (ROOT / "LICENSE").read_bytes()
        assert "GNU GENERAL PUBLIC LICENSE" in (project / "LICENSE").read_text()
    (wheel,) = dist.glob(package + "-*.whl")
    (source,) = dist.glob(package + "-*.tar.gz")
    with tarfile.open(source) as tar:
        members = tar.getmembers()
        assert all(m.isfile() or m.isdir() for m in members)
        check_members([m.name for m in members])
        paths = {m.name.split("/", 1)[-1] for m in members}
        assert {"LICENSE", "README.md", "pyproject.toml"} <= paths
        for m in members:
            path = m.name.split("/", 1)[-1]
            if m.isfile() and (path in notices or path.startswith("src/py/")):
                assert tar.extractfile(m).read() == (project / path).read_bytes(), path
        assert notices <= paths
        assert "src/py/" + package + "/__init__.py" in paths
        assert any(x.startswith("tests/test_") for x in paths)
    with zipfile.ZipFile(wheel) as archive:
        files = archive.namelist()
        assert not archive.testzip()
        check_members(files)
        (meta,) = [f for f in files if f.endswith(".dist-info/METADATA")]
        info = BytesParser().parsebytes(archive.read(meta))
        prefix = meta.removesuffix("METADATA")
        assert info["Name"] == package.replace("_", "-")
        assert info["License-Expression"] == license_id
        assert set(info.get_all("License-File", [])) == notices
        for name in notices:
            assert (
                archive.read(prefix + "licenses/" + name)
                == (project / name).read_bytes()
            )
        eps = configparser.ConfigParser()
        eps.read_string(archive.read(prefix + "entry_points.txt").decode())
        cli = "cli" if package in ("easyeda_openems", "easyeda_kitherm") else "_cli"
        assert dict(eps["console_scripts"]) == {
            key: f"{package}.{cli}:main" for key in SCRIPTS[package]
        }
        req = info.get_all("Requires-Dist", [])
        assert not any("@" in r or "kicad" in r.lower() or "file:" in r for r in req)
        assert source.name == f"{package}-{info['Version']}.tar.gz"
        assert all(x.startswith((prefix, package + "/")) for x in files)
        members = {x for x in files if x.startswith(package + "/")}
        for name in members:
            data = archive.read(name)
            assert b"/Users/" not in data and b"/home/runner/" not in data
            if name.endswith(".py"):
                check_python(data, package)
        expected = {
            f.relative_to(project / "src/py").as_posix()
            for f in (project / "src/py" / package).rglob("*")
            if f.is_file() and "__pycache__" not in f.parts and f.name != ".DS_Store"
        }
        if package == "easyeda_powertoys":
            assert all("extra ==" in r for r in req)
            expected.update(
                {
                    package + "/examples/" + f.name
                    for f in (project / "examples").glob("*.json")
                }
            )
        elif package == "easyeda_openems":
            assert len(req) == 4 and {r.split(">")[0].split("<")[0] for r in req} == {
                "easyeda-powertoys[design]",
                "numpy",
                "pillow",
                "shapely",
            }
            assert {
                "easyeda_openems/worker.py",
                "easyeda_openems/fields.html",
            } <= members
            assert all("src/py/" + item in paths for item in members)
        elif thermal:
            assert info.get_all("Provides-Extra") == ["solver"]
            base = [r for r in req if ";" not in r]
            optional = [r for r in req if r.endswith("extra == 'solver'")]
            assert len(req) == 4 and len(base) == len(optional) == 2
            assert any(r.startswith("easyeda-powertoys[design]") for r in base)
            assert any(r.startswith("numpy") for r in base)
            assert any(r.startswith("scipy") for r in optional)
            assert any(r.startswith("gmsh") for r in optional)
            assert all("src/py/" + name in paths for name in members)
            assert {
                package + "/_vendor/kitherm/" + f
                for f in (
                    "kicad.py",
                    "mask.py",
                    "project.py",
                    "model.py",
                    "fem.py",
                    "voxel/solve.py",
                )
            } <= members
        else:
            assert (
                len([r for r in req if r.startswith("easyeda-powertoys[solid]")]) == 1
            )
        assert expected == members, (expected - members, members - expected)
        for name in members:
            local = project / "src/py" / name
            if name.startswith("easyeda_powertoys/examples/"):
                local = project / "examples" / Path(name).name
            assert archive.read(name) == local.read_bytes(), name
        print(info["Name"], info["Version"], len(members), "verified files", flush=True)


def main(dist, thermal=None, electromagnetic=None):
    for package in ("easyeda_powertoys", "easyeda_cruncher"):
        inspect(dist, package)
    if thermal is not None:
        inspect(thermal, "easyeda_kitherm")
    for path in ["Cargo.lock", "uv.lock", "src/tsp/package-lock.json"]:
        lock = (ROOT / path).read_text()
        assert not any(
            word in lock
            for word in ["/Users/", "kicad-monkey", "kicad-cruncher", "file://"]
        )
    names = {
        p["name"] for p in tomllib.loads((ROOT / "Cargo.lock").read_text())["package"]
    }
    assert not names.intersection({"pyo3", "pyo3-ffi", "cpython"})
    assert len([name for name in names if name.startswith("easyeda-")]) == 6
    entries = {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(dist.iterdir())
        if f.name.endswith((".tar.gz", ".whl"))
    }
    assert len(entries) == 4
    if thermal is not None:
        entries.update(
            {
                "thermal/" + f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                for f in sorted(thermal.iterdir())
                if f.name.endswith((".tar.gz", ".whl"))
            }
        )
        assert len(entries) == 6
    if electromagnetic is not None:
        inspect(electromagnetic, "easyeda_openems")
        entries.update(
            {
                "openems/" + f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                for f in electromagnetic.iterdir()
                if f.name.endswith((".tar.gz", ".whl"))
            }
        )
        assert len(entries) == 8
    print(json.dumps(entries, indent=2))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
