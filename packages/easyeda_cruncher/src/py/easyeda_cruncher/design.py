"""Verify the navigation graph and publish portable review directories or ZIPs."""

import base64
import csv
import hashlib
import os
import posixpath
import re
import unicodedata
import zipfile
from io import StringIO
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from easyeda_powertoys import EasyEDAProject
from easyeda_powertoys.eprj3 import compact, decode, inventory
from easyeda_powertoys.library import Library
from easyeda_powertoys.transaction import publish_directory

from .review import review
from .workstation import bind_parser, bound_board

MANIFEST = "design_review_manifest.json"


def register(commands):
    for name, aliases, desc in [
        ("design", ["design-review", "dr"], "Publish a navigable offline review."),
        ("megamaid", [], "Archive source, library, assets and design review."),
    ]:
        cli = commands.add_parser(name, aliases=aliases, help=desc, allow_abbrev=False)
        source = cli.add_mutually_exclusive_group()
        source.add_argument("file", nargs="?", type=Path)
        source.add_argument("--path", type=Path)
        bind_parser(cli)
        cli.add_argument("--board", "--doc", "--pcbdoc", help="Board UUID")
        cli.add_argument(
            "-o",
            "--output",
            "--out",
            type=Path,
            default=Path("output/design_review" if aliases else "output/megamaid"),
            help="New external directory or .zip archive",
        )
        cli.add_argument("--plan", type=Path, help="Assembly plan JSON")
        cli.add_argument("--variant", help="basis or plan name")
        cli.add_argument("--no-indexes", action="store_true")
        cli.add_argument(
            "--no-color", action="store_true", help="Output is always JSON"
        )
        if aliases:
            cli.add_argument(
                "--include-source-docs",
                action="store_true",
                help="Include raw project directory, design JSON and independent net table",
            )
        else:
            cli.set_defaults(include_source_docs=True)
            cli.add_argument(
                "--no-embed-models",
                action="store_true",
                help="Skip copies of referenced local models in the extracted library",
            )
            cli.add_argument("--include-asset-scan", action="store_true")
            cli.add_argument(
                "--all-embedded-models",
                action="store_true",
                help="Also export all project STEP files and STEP blobs under models/",
            )


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _index(files):
    return {key: _sha(files[key]) for key in sorted(files)}


def _safe(names):
    used = set()
    for name in names:
        key = unicodedata.normalize("NFC", name).casefold()
        if (
            key in used
            or any(x in ("", ".", "..") for x in name.split("/"))
            or re.search(r"[\\:\x00-\x1f]", name)
        ):
            raise ValueError(f"Unsafe archive member {name}")
        used.add(key)


def _targets(files):
    targets = {}
    links = []
    for name, raw in files.items():
        if name.startswith("source_documents/") or not name.endswith((".svg", ".html")):
            continue
        try:
            root = ElementTree.fromstring(raw)
        except ElementTree.ParseError as e:
            raise ValueError(f"Invalid drawing {name}") from e
        for item in root.iter():
            if key := item.get("id"):
                target = name + "#" + key
                if target in targets:
                    raise ValueError(f"Duplicate target {target}")
                targets[target] = item
            if href := item.get("href"):
                path, _, key = href.partition("#")
                target = (
                    posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
                    if path
                    else name
                )
                links.append(target + ("#" + key if key else ""))
    missing = [t for t in links if t not in targets and t not in files]
    if missing:
        raise ValueError(f"Broken link {missing[0]}")
    return targets


def verify_design(files):
    """Validate in-memory or extracted byte members, including SVG-space links."""
    _safe(files)

    def read(key):
        return decode(files[key].decode("utf8"))

    doc = read(MANIFEST)
    if doc["schema"] != "easyeda.design_review_manifest.d0" or doc["files"] != _index(
        {k: v for k, v in files.items() if k != MANIFEST}
    ):
        raise ValueError("Stale review manifest")
    targets = _targets(files)
    summary = read("review_summary.json")
    graph = read("compilation.json")
    if (
        summary["sha256"] != graph["baseline"]
        or graph["baseline"] != doc["project_sha256"]
        or doc["sheets"] != summary["sheets"]
        or doc["layers"] != summary["layers"]
        or graph["instances"] != [s["instance"] for s in doc["sheets"]]
    ):
        raise ValueError("Stale review index")

    def marker(href, point):
        node = targets[href]
        if dist([float(node.get(k)) for k in ("cx", "cy")], point) > 1e-6:
            raise ValueError(f"Misplaced marker {href}")

    for layer in doc["layers"]:
        if layer["svg"] not in files:
            raise ValueError("Missing layer")
    sheets = {}
    for sheet in doc["sheets"]:
        layout = read(sheet["layout"])
        if layout["instance"] != sheet["instance"]:
            raise ValueError("Wrong sheet")
        sheets[sheet["instance"]] = sheet["svg"]
        for pin in layout["pins"]:
            if "id" in pin:
                marker(sheet["svg"] + "#" + pin["id"], pin["point"])
    for group, network in zip(graph["groups"], summary["networks"], strict=True):
        for pin, entry in zip(group["pins"], network["pins"], strict=True):
            if not entry["sheet"].startswith(sheets[pin["instance"]] + "#") or (
                entry["ref"],
                entry["pin"],
            ) != (pin["ref"], pin["pin"]):
                raise ValueError("Wrong terminal")
            x, y = pin["point"]
            marker(entry["sheet"], (x, -y))
            for pad in entry["pads"]:
                x, y, w, h = pad["bbox"]
                marker(pad["href"], (x + w / 2, y + h / 2))
    for path, key in [("bom.csv", "bom_row"), ("pcb/pnp.csv", "pnp_row")]:
        if path not in files and not graph["pcb"] and key == "pnp_row":
            continue
        rows = list(csv.DictReader(StringIO(files[path].decode())))
        if [(r["Designator"], i) for i, r in enumerate(rows, 2)] != sorted(
            [(p["ref"], p[key]) for p in summary["components"] if p[key] is not None],
            key=lambda x: x[1],
        ):
            raise ValueError(f"Stale {path}")
    return doc


def _dissect(project, args, stage, files):
    lib = Library(project)
    path = stage / "library"
    lib.extract(path, include_models=not args.no_embed_models)
    health = decode((path / "library.json").read_text(encoding="utf8"))
    result = {
        "library/" + p.relative_to(path).as_posix(): p.read_bytes()
        for p in path.rglob("*")
        if p.is_file()
    }
    report = {
        "objects": len(health["assets"]),
        "model_status": health["model_status"],
        "issues": health["issues"],
        "models": health["models"],
        "blobs": [],
        "native_embedding": False,
    }
    if args.include_asset_scan:
        report["assets"] = health["assets"]
    for doc in lib.docs.values():
        if doc.kind != "BLOB":
            continue
        for item in doc.of("BLOB"):
            meta, _, data = item.body["content"].partition(",")
            if not meta.startswith("data:") or not meta.endswith(";base64"):
                raise ValueError("Unsupported embedded asset encoding")
            raw = base64.b64decode(data, validate=True)
            if not raw:
                raise ValueError("Empty embedded asset")
            name = "embedded_assets/" + _sha(raw)
            result[name] = raw
            report["blobs"].append(
                {"source": item.location(), "file": name, "media_type": meta[5:-7]}
            )
            if args.all_embedded_models and raw.lstrip().startswith(b"ISO-10303-21;"):
                result["models/" + _sha(raw) + ".step"] = raw
    if args.all_embedded_models:
        for name, digest in project.files.items():
            if Path(name).suffix.lower() in (".step", ".stp"):
                result["models/" + digest + ".step"] = files[
                    "source_documents/project/" + name
                ]
    result.update({"design_review/" + k: v for k, v in files.items()})
    result["library_extraction.json"] = compact(report).encode()
    result["README.md"] = (
        b"# Project archive\n\nOpen [design review](design_review/index.html). Check [asset status](library_extraction.json) for unavailable library references and external models. Only project-local data is archived. The unmodified input is under design_review/source_documents/project.\n"
    )
    result["megamaid_manifest.json"] = compact(
        {
            "schema": "easyeda.megamaid_manifest.a0",
            "project_sha256": project.digest,
            "files": _index(result),
        }
    ).encode()
    return result


def _project(args):
    path = args.file or args.path
    if path is None:
        options = list(Path().glob("*.eprj3"))
        if not options:
            options = [
                p
                for d in Path().iterdir()
                if not d.name.startswith(".") and d.is_dir() and not d.is_symlink()
                for p in d.glob("*.eprj3")
            ]
        if len(options) != 1:
            raise ValueError("Select one .eprj3")
        path = options[0]
    return EasyEDAProject.from_file(path).source


def dispatch(args):
    project = _project(args)
    bound_board(args, project)
    dest = args.output.absolute()
    root = project.manifest.parent.resolve()
    if (
        not args.output.name
        or ".." in dest.parts
        or dest.resolve().is_relative_to(root)
    ):
        raise ValueError("Choose a new destination outside the project")
    if os.path.lexists(dest):
        raise FileExistsError(str(dest))
    manifest, files = review(project, args)
    if args.include_source_docs:
        for path, digest in project.files.items():
            if _sha(files["source_documents/project/" + path]) != digest:
                raise ValueError("Project changed")
    manifest["files"] = _index(files)
    files[MANIFEST] = compact(manifest).encode()
    verify_design(files)
    dest.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        mega = args.command == "megamaid"
        if mega:
            files = _dissect(project, args, work, files)
            _safe(files)
        stage = work / "bundle"
        if dest.suffix.lower() == ".zip":
            with zipfile.ZipFile(stage, "x") as archive:
                for key in sorted(files):
                    archive.writestr(zipfile.ZipInfo(key), files[key])
            with zipfile.ZipFile(stage) as archive:
                if archive.namelist() != sorted(files) or any(
                    archive.read(k) != v for k, v in files.items()
                ):
                    raise ValueError("Archive readback mismatch")
        else:
            for key, data in files.items():
                path = stage / key
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(data)
        if inventory(root) != project.files:
            raise ValueError("Project changed")
        if stage.is_dir():
            publish_directory(stage, dest)
        else:
            os.link(stage, dest)
    return {
        "sha256": project.digest,
        "board": manifest["board"],
        "variant": manifest["variant"],
        "files": len(files),
        "manifest": "megamaid_manifest.json" if mega else MANIFEST,
    }
