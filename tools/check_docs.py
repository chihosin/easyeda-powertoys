"""Exercise installed parsers, local links, and executable example syntax."""

import ast
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from easyeda_cruncher._cli import parser
from easyeda_powertoys import skill_path

ROOT = Path(__file__).resolve().parents[1]
REPO_BLOB = "https://github.com/chihosin/easyeda-powertoys/blob/main/"
REPO_RAW = "https://raw.githubusercontent.com/chihosin/easyeda-powertoys/main/"
INDEX_PAGES = {
    ROOT / "README.md",
    ROOT / "packages/easyeda_cruncher/README.md",
    ROOT / "packages/easyeda_kitherm/README.md",
    ROOT / "packages/easyeda_openems/README.md",
}


def main():
    cli = parser()
    sdk = Path(sys.executable).with_name("easyeda-powertoys")
    native = os.environ["ECR_NATIVE"]
    help_cache = {}
    pages = set(ROOT.glob("*.md"))
    for folder in (
        ".github",
        "docs",
        "examples",
        "contracts",
        "tests/desktop",
        "packages/easyeda_cruncher",
        "packages/easyeda_kitherm",
        "packages/easyeda_openems",
    ):
        pages.update((ROOT / folder).glob("*.md"))
    pages.update((ROOT / "docs/sdk").glob("*.md"))
    pages.update((ROOT / "engineering/plans").rglob("*.md"))
    local = ROOT / "src/py/easyeda_powertoys/skills/easyeda-powertoys"
    installed = Path(skill_path()).parent
    for path in local.rglob("*.md"):
        assert path.read_bytes() == (installed / path.relative_to(local)).read_bytes()
        pages.add(path)
    total = links = 0
    for path in sorted(pages):
        doc = path.read_text()
        assert not re.search(
            r"/Users/|/home/runner/|docs/plans/|packages/easyeda_powertoys/", doc
        ), path
        assert doc.count("```") % 2 == 0, path
        for link in re.findall(r"\]\(([^)]+)\)", doc):
            if link.startswith(REPO_RAW):
                dest = (ROOT / link.removeprefix(REPO_RAW)).resolve()
            elif link.startswith(REPO_BLOB):
                dest = (ROOT / link.removeprefix(REPO_BLOB).split("#")[0]).resolve()
            elif "://" in link or link.startswith("#"):
                continue
            else:
                assert path not in INDEX_PAGES, ("Relative link on PyPI", path, link)
                dest = (path.parent / link.split("#")[0]).resolve()
            assert dest.is_relative_to(ROOT) and dest.exists(), (path, link)
            links += 1
        for kind, body in re.findall(r"```(\w+)\n(.*?)\n```", doc, re.DOTALL):
            if kind == "python":
                ast.parse(body, filename=str(path))
            if kind == "json":
                json.loads(body)
            if kind not in ("sh", "bash"):
                continue
            subprocess.run(["bash", "-n"], input=body, text=True, check=True)
            for line in body.replace("\\\n", " ").splitlines():
                line = line.removeprefix(".venv/bin/")
                if not line.startswith(
                    (
                        "ecr ",
                        "easyeda-cruncher ",
                        "easyeda-powertoys ",
                        "easyeda-kitherm ",
                        "easyeda-openems ",
                        "target/release/easyeda-cruncher-cli ",
                        '"$BIN" ',
                        "easyeda-cruncher-cli ",
                    )
                ):
                    continue
                words = shlex.split(line)
                if ">" in words:
                    words = words[: words.index(">")]
                total += 1
                exe, *args = words
                if exe in ("ecr", "easyeda-cruncher"):
                    if args not in (["--build-info"], ["--version"]):
                        try:
                            cli.parse_args(args)
                        except SystemExit as exc:
                            raise AssertionError((path, line)) from exc
                    continue
                program = str(sdk) if exe == "easyeda-powertoys" else native
                if exe in ("easyeda-kitherm", "easyeda-openems"):
                    program = os.environ.get(
                        exe.upper().replace("-", "_") + "_BIN", str(sdk.with_name(exe))
                    )
                elif args[0] == "--client":
                    args = args[2:]
                if exe == "easyeda-kitherm" or args[0].startswith("-"):
                    sub = ()
                else:
                    count = (
                        2
                        if program == str(sdk)
                        and args[0]
                        in {"project", "layout", "circuit", "lib", "pcb", "skill"}
                        else 1
                    )
                    sub = tuple(args[:count])
                key = (program, sub)
                if key not in help_cache:
                    help_cache[key] = subprocess.check_output(
                        [program, *sub, "--help"], text=True
                    )
                flags = set(re.findall(r"--[a-z][a-z0-9-]*", help_cache[key]))
                for arg in args:
                    if arg.startswith("--"):
                        assert arg.split("=")[0] in flags, (path, line, arg)
    print(f"{len(pages)} documents, {links} links, {total} CLI examples checked")
    with TemporaryDirectory() as tmp:
        orbit = Path(tmp) / "orbit"
        summary = subprocess.check_output(
            [sys.executable, "-IB", ROOT / "examples/orbit.py", orbit]
        )
        assert json.loads(summary) == {
            "pads": 73,
            "tracks": 152,
            "vias": 33,
            "shorts": 0,
            "disconnected_nets": 0,
            "open_ends": 0,
        }
        for name, layer in [("board", "TOP_SILK"), ("copper", "BOTTOM")]:
            image = ElementTree.parse(orbit / f"{name}.svg")
            assert image.findall(f".//*[@data-key='{layer}']/*")
    sample = subprocess.check_output(
        [sys.executable, "-IB", ROOT / "examples/check_led.py"]
    )
    assert json.loads(sample) == {
        "components": 3,
        "pins": 7,
        "locked": ["J1"],
        "nets": ["GND", "LED_A", "VCC"],
    }


if __name__ == "__main__":
    main()
