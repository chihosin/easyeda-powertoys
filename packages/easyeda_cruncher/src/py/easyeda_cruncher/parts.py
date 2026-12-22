"""Acquire a new supplier snapshot or compare an existing one without relinking."""

import hashlib
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import decode, digest, inventory
from easyeda_powertoys.transaction import publish_directory

from . import wavenumber
from .output import outside_project, publish

PROVIDER = {
    "name": "easyeda-monkey",
    "revision": wavenumber.REVISION,
    "version": wavenumber.VERSION,
    "source_sha256": wavenumber.SOURCE_SHA256,
}


def register(commands):
    sub = commands.add_parser(
        "parts", help="Fetch and compare isolated Wavenumber part data."
    )
    actions = sub.add_subparsers(dest="operation", required=True)
    fetch = actions.add_parser(
        "fetch", help="Create a new part snapshot.", allow_abbrev=False
    )
    fetch.add_argument("--lcsc", required=True)
    fetch.add_argument(
        "--python",
        type=Path,
        required=True,
        help="Python from a separate Wavenumber installation.",
    )
    source = fetch.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--raw",
        type=Path,
        help="Cached fetch-part --raw or download-part easyeda-api.json.",
    )
    source.add_argument(
        "--refresh",
        action="store_true",
        help="Explicitly fetch a fresh response over the network.",
    )
    fetch.add_argument(
        "--retrieved-at",
        help="Original ISO 8601 retrieval time of the cached response, with UTC offset.",
    )
    fetch.add_argument(
        "--usage", required=True, help="Recorded usage permissions or unknown."
    )
    fetch.add_argument(
        "--models", type=Path, help="Local download-part models directory."
    )
    fetch.add_argument(
        "--out",
        type=Path,
        required=True,
        help="New snapshot directory outside any project.",
    )
    check = actions.add_parser(
        "compare",
        help="Compare a snapshot with an embedded device.",
        allow_abbrev=False,
    )
    check.add_argument("--bundle", required=True, type=Path)
    check.add_argument(
        "--path", required=True, type=Path, help="Saved folder manifest."
    )
    check.add_argument(
        "--device", required=True, help="Exact embedded DEVICE UUID from ecr health."
    )
    check.add_argument("--expected-sha256", help="Original snapshot digest from fetch.")
    check.add_argument("--max-age-days", required=True, type=int)
    check.add_argument(
        "--pro", type=Path, help="Saved JSON from lib inspect for this supplier ID."
    )
    check.add_argument(
        "--model-reference",
        type=Path,
        help="Independently verified pair of provider and embedded transforms.",
    )
    check.add_argument(
        "--out",
        type=Path,
        help="New comparison report outside the project and snapshot.",
    )


def _time(text):
    stamp = datetime.fromisoformat(text)
    if stamp.utcoffset() is None:
        raise ValueError("Provide the original retrieval time with a UTC offset")
    return stamp.astimezone(UTC)


def _bytes(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file at {path}")
    return path.read_bytes()


def _identity(data, part):
    result = data["result"]
    head = result["dataStr"]["head"]
    attrs = head.get("c_para", {}) if isinstance(head, dict) else {}
    ids = [result.get(key, {}).get("number") for key in ("lcsc", "szlcsc")]
    ids.append(attrs.get("Supplier Part"))
    if data.get("success") is not True or {i for i in ids if i} != {part["lcsc"]}:
        raise ValueError("Conflicting supplier identity")
    package = result["packageDetail"]
    if isinstance(head, dict) and (
        head.get("puuid", package["uuid"]) != package["uuid"]
        or head.get("uuid", result["uuid"]) != result["uuid"]
    ):
        raise ValueError("Conflicting symbol or footprint identity")
    if sum(r.startswith("P~") for r in result["dataStr"]["shape"]) != len(
        part["pins"]
    ) or sum(r.startswith("PAD~") for r in package["dataStr"]["shape"]) != len(
        part["pads"]
    ):
        raise ValueError("Incomplete supplier pin or pad coverage")
    if not result["title"] or not result["uuid"] or not package["uuid"]:
        raise ValueError("Missing supplier part identity")
    for model in part["models"]:
        if not re.fullmatch(
            r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",
            model["uuid"],
        ):
            raise ValueError("Unsafe model identifier")
    return {
        "lcsc": part["lcsc"],
        "variant": attrs.get("Manufacturer Part") or result["title"],
        "title": result["title"],
        "symbol": result["uuid"],
        "footprint": package["uuid"],
    }


def _outside(path):
    parent = path.parent.resolve(strict=True)
    if any(next(p.glob("*.eprj3"), None) for p in (parent, *parent.parents)):
        raise ValueError("Keep part data outside project directories")
    return parent / path.name


def _fetch(args):
    if not re.fullmatch("C[1-9][0-9]*", args.lcsc) or not args.usage.strip():
        raise ValueError("Provide an LCSC ID and usage permissions")
    if args.refresh and args.retrieved_at:
        raise ValueError("A refresh records its own retrieval time")
    stamp = _time(args.retrieved_at) if args.retrieved_at else None
    if stamp and stamp > datetime.now(UTC):
        raise ValueError("Retrieval time is in the future")
    out = _outside(args.out)
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    mode = "refresh" if args.refresh else "cached"
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "snapshot"
        stage.mkdir()
        raw = stage / "source.json"
        if args.raw:
            content = _bytes(args.raw)
            raw.write_bytes(content)
            source = decode(content)
            if not isinstance(source, dict) or not isinstance(
                source.get("result"), dict
            ):
                raise ValueError("Expected fetch-part --raw or easyeda-api.json")
        try:
            subprocess.run(
                [
                    str(args.python.absolute()),
                    "-IB",
                    str(Path(wavenumber.__file__).resolve()),
                    args.lcsc,
                    mode,
                    sys.prefix,
                ],
                cwd=stage,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=45,
                check=True,
            )
        except subprocess.TimeoutExpired as error:
            raise ValueError("Wavenumber timed out") from error
        except subprocess.CalledProcessError as error:
            raise ValueError(
                "Wavenumber failed: "
                + error.stderr.decode(errors="replace").strip()[-600:]
            ) from error
        if args.refresh:
            stamp = datetime.now(UTC)
        elif raw.read_bytes() != content:
            raise ValueError("The provider changed the cached response")
        part = decode((stage / "part.json").read_bytes())
        identity = _identity(decode(raw.read_bytes()), part)
        if identity["lcsc"] != args.lcsc:
            raise ValueError("Unexpected supplier response")
        if args.models:
            if args.models.is_symlink() or not args.models.is_dir():
                raise ValueError("Expected a local model directory")
            for model in part["models"]:
                for ext in ("obj", "step"):
                    name = model["uuid"] + "." + ext
                    path = args.models / name
                    if path.exists():
                        content = _bytes(path)
                        if not content:
                            raise ValueError(f"Empty model {name}")
                        (stage / "models").mkdir(exist_ok=True)
                        (stage / "models" / name).write_bytes(content)
        record = {
            "provider": PROVIDER,
            "identity": identity,
            "source": mode,
            "retrieved_at": stamp.isoformat() if stamp else None,
            "usage": args.usage,
            "files": inventory(stage),
        }
        (stage / "receipt.json").write_text(
            json.dumps(record, indent=2) + "\n", encoding="utf-8"
        )
        snapshot = digest(inventory(stage))
        publish_directory(stage, out)
    return {**record, "snapshot_sha256": snapshot}


def _compare(args):
    from .parts_compare import compare

    if args.max_age_days <= 0:
        raise ValueError("Expected a positive maximum cache age")
    project = Project.read(args.path)
    root = args.bundle
    before = inventory(root)
    if args.expected_sha256 is not None and digest(before) != args.expected_sha256:
        raise ValueError("Stale or replaced part snapshot")
    receipt = decode(_bytes(root / "receipt.json"))
    if receipt["provider"] != PROVIDER or receipt["files"] != {
        k: v for k, v in before.items() if k != "receipt.json"
    }:
        raise ValueError("Snapshot content or provider changed")
    raw = decode(_bytes(root / "source.json"))
    part = decode(_bytes(root / "part.json"))
    if _identity(raw, part) != receipt["identity"]:
        raise ValueError("Snapshot identity changed")
    now = datetime.now(UTC)
    stamp = receipt["retrieved_at"]
    age = (now - _time(stamp)).total_seconds() if stamp else None
    sources = {}

    def evidence(path):
        if not path:
            return None
        data = _bytes(path)
        sources[path] = hashlib.sha256(data).hexdigest()
        return decode(data)

    result = compare(
        project,
        args.device,
        receipt,
        raw["result"],
        part,
        evidence(args.pro),
        evidence(args.model_reference),
    )
    if age is None or age < 0 or age > args.max_age_days * 86400:
        result["incomplete"].append(
            "unknown_retrieval_time" if age is None else "stale_cache"
        )
    result.update(
        status="conflict"
        if result["conflicts"]
        else "incomplete"
        if result["incomplete"]
        else "matched",
        use="review_only",
        project_sha256=project.digest,
        snapshot_sha256=digest(before),
        receipt=receipt,
        checked_at=now.isoformat(),
        max_age_days=args.max_age_days,
        pro_sha256=sources.get(args.pro),
        model_reference_sha256=sources.get(args.model_reference),
    )
    if any(
        hashlib.sha256(_bytes(path)).hexdigest() != sha for path, sha in sources.items()
    ):
        raise ValueError("Comparison evidence changed")
    if inventory(root) != before or inventory(project.manifest.parent) != project.files:
        raise ValueError("Snapshot or project changed during comparison")
    if args.out:
        outside_project(args.out.parent, root.resolve())
        publish(
            _outside(args.out),
            json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2).encode(),
            project.manifest.parent,
        )
    return result


def dispatch(args):
    return _fetch(args) if args.operation == "fetch" else _compare(args)
