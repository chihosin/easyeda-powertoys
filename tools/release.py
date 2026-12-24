"""Stage reviewed distributions and verify a tag or an index without upload credentials."""

import argparse
import ast
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import time
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SDK = "easyeda-powertoys"
WORKFLOW = "easyeda-cruncher"
THERMAL = "easyeda-kitherm"
EM = "easyeda-openems"
ADDONS = {THERMAL: "thermal", EM: "openems"}
INDEXES = {"testpypi": "test.pypi.org", "pypi": "pypi.org"}
RELEASE_TARGET = "linux-x86_64"
NATIVE_FILES = (
    "easyeda-cruncher-cli",
    "LICENSE",
    "NOTICE.md",
    "NEWSTROKE.txt",
    "THIRD_PARTY.txt",
)


def versions(root=ROOT):
    module = ast.parse((root / "src/py/easyeda_powertoys/_version.py").read_bytes())
    (sdk,) = [
        ast.literal_eval(n.value)
        for n in module.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__version__" for t in n.targets)
    ]
    result = {SDK: sdk}
    for name in (WORKFLOW, *ADDONS):
        path = root / "packages" / name.replace("-", "_") / "pyproject.toml"
        project = tomllib.loads(path.read_text())["project"]
        if project["name"] != name:
            raise ValueError(f"Unexpected project at {path}")
        result[name] = project["version"]
    if result[SDK] != result[WORKFLOW]:
        raise ValueError("SDK and Cruncher versions must match")
    return result


def check_tag(tag, packages):
    """Permit only stable and release-candidate versions, including for optional packages."""
    if tag != "v" + packages[SDK] or packages[WORKFLOW] != packages[SDK]:
        raise ValueError("Tag must match both SDK and Cruncher versions")
    for version in packages.values():
        if not re.fullmatch(
            r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}(?:rc[1-9]\d*)?", version, re.ASCII
        ):
            raise ValueError(f"Expected a stable or RC version, got {version}")
        if ("rc" in tag) != ("rc" in version):
            raise ValueError("Stable and RC packages cannot share a release")


def filenames(name, version):
    stem = f"{name.replace('-', '_')}-{version}"
    return (stem + "-py3-none-any.whl", stem + ".tar.gz")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checksums(folder):
    return "".join(
        f"{sha256(f)}  {f.relative_to(folder).as_posix()}\n"
        for f in sorted(folder.rglob("*"))
        if f.is_file() and f.name != "SHA256SUMS"
    )


def native_archive(target):
    native = tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["package"][
        "version"
    ]
    return f"easyeda-cruncher-cli-{native}-{target}.tar.gz"


def stage(bundle, output, target):
    """Keep each publisher's upload directory separate from all other assets."""
    packages = versions()
    dest = output / ("native-" + target)
    dest.mkdir(parents=True)
    archive = dest / native_archive(target)
    with tarfile.open(archive, "w:gz") as tar:
        for name in NATIVE_FILES:
            info = tar.gettarinfo(str(bundle / name), arcname=name)
            if not info.isfile():
                raise ValueError(f"Expected a regular file for {name}")
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o755 if name == "easyeda-cruncher-cli" else 0o644
            with (bundle / name).open("rb") as source:
                tar.addfile(info, source)
    (dest / "SHA256SUMS").write_text(checksums(dest))
    if target == RELEASE_TARGET:
        for name, version in packages.items():
            dest = output / name
            (dest / "dist").mkdir(parents=True)
            source = bundle / ADDONS.get(name, "")
            for filename in filenames(name, version):
                shutil.copyfile(source / filename, dest / "dist" / filename)
            (dest / "SHA256SUMS").write_text(checksums(dest))


def installer(output):
    """Build a self-contained installer and export the tested dependency constraints."""
    bootstrap = (ROOT / "tools/bootstrap.sh").read_text()
    manager = (ROOT / "src/py/easyeda_powertoys/_manage.py").read_text()
    label = versions()[SDK]
    if not re.fullmatch(r"[0-9a-z.]+", label):
        raise ValueError("Invalid installer version")
    (output / "install.sh").write_text(
        bootstrap
        + "\nwrite_manager() {\ncat <<'END_MANAGER'\n"
        + manager
        + "\nEND_MANAGER\n}\n\n"
        + f'if [ "$#" -eq 0 ]; then set -- --version {label}; fi\n'
        + 'main "$@"\n'
    )
    windows = (ROOT / "tools/bootstrap.ps1").read_text()
    (output / "install.ps1").write_text(
        windows.replace("__RELEASE__", label).replace("__MANAGER__", manager),
        encoding="ascii",
    )
    constraints = subprocess.check_output(
        [
            "uv",
            "export",
            "--locked",
            "--python",
            "3.12",
            "--all-packages",
            "--all-extras",
            "--no-dev",
            "--no-emit-workspace",
            "--no-hashes",
            "--no-header",
            "--no-annotate",
        ],
        cwd=ROOT,
    )
    (output / "constraints.txt").write_bytes(constraints)


def assemble(downloads, output):
    packages = versions()
    expected = {k: [f"dist/{f}" for f in filenames(k, v)] for k, v in packages.items()}
    expected["native-" + RELEASE_TARGET] = [native_archive(RELEASE_TARGET)]
    output.mkdir()
    for name, files in expected.items():
        folder = downloads / name
        actual = {
            f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file()
        }
        if (
            actual != {*files, "SHA256SUMS"}
            or checksums(folder) != (folder / "SHA256SUMS").read_text()
        ):
            raise ValueError(f"Invalid files or digests for {name}")
        for file in files:
            shutil.copyfile(folder / file, output / Path(file).name)
    installer(output)
    (output / "SHA256SUMS").write_text(checksums(output))


def indexed_files(host, name, version, expected):
    """Wait for both files to appear, stopping immediately on conflicting bytes."""
    url = f"https://{host}/pypi/{name}/{version}/json"
    for delay in (0, 2, 4, 8, 16, 30, 60):
        time.sleep(delay)
        try:
            with urlopen(url, timeout=30) as response:
                data = json.load(response)
        except HTTPError as exc:
            if exc.code == 404 or exc.code >= 500:
                continue
            raise
        if data["info"]["name"] != name or data["info"]["version"] != version:
            raise ValueError(f"Unexpected index identity for {name}")
        files = {}
        for item in data["urls"]:
            f = item["filename"]
            if (
                f not in expected
                or f in files
                or item.get("yanked")
                or item["digests"]["sha256"] != expected[f]
            ):
                raise ValueError(f"Unexpected or conflicting file on {host}: {f}")
            location = urlparse(item["url"])
            if location.scheme != "https" or location.hostname not in {
                "files.pythonhosted.org",
                "test-files.pythonhosted.org",
            }:
                raise ValueError("Unexpected package host")
            files[f] = item["url"]
        if files.keys() == expected.keys():
            return files
    raise RuntimeError(f"Missing files at {url}")


def fetch(index, assets, output):
    if checksums(assets) != (assets / "SHA256SUMS").read_text():
        raise ValueError("Candidate checksums differ")
    output.mkdir()
    for name, version in versions().items():
        expected = {f: sha256(assets / f) for f in filenames(name, version)}
        for file, url in indexed_files(INDEXES[index], name, version, expected).items():
            dest = output / file
            with urlopen(url, timeout=60) as source, dest.open("xb") as stream:
                shutil.copyfileobj(source, stream)
            if sha256(dest) != expected[file]:
                raise ValueError(f"Index download differs from candidate: {file}")
            print(f"Verified {file} from {index}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--tag")
    prepare = commands.add_parser("stage")
    prepare.add_argument("bundle", type=Path)
    prepare.add_argument("output", type=Path)
    prepare.add_argument("target", choices=[RELEASE_TARGET, "macos-arm64"])
    collect = commands.add_parser("assemble")
    collect.add_argument("downloads", type=Path)
    collect.add_argument("output", type=Path)
    verify = commands.add_parser("fetch")
    verify.add_argument("index", choices=INDEXES)
    verify.add_argument("assets", type=Path)
    verify.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "check":
        packages = versions()
        if args.tag is not None:
            check_tag(args.tag, packages)
        for name, version in packages.items():
            print(f"{name}=={version}")
    elif args.command == "stage":
        stage(args.bundle, args.output, args.target)
    elif args.command == "assemble":
        assemble(args.downloads, args.output)
    else:
        fetch(args.index, args.assets, args.output)


if __name__ == "__main__":
    main()
