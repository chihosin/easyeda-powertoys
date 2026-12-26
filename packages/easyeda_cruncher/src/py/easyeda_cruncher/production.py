"""Checked manufacture and publication of complete, new directories."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys.transaction import publish_directory


def register(commands):
    native = commands.add_parser(
        "native-fab",
        help="Capture Pro films, optionally including Rev C.",
        allow_abbrev=False,
    )
    native.add_argument("--client", type=Path, required=True)
    native.add_argument("--ipc2581c", action="store_true")
    export = commands.add_parser(
        "export",
        help="Package reviewed native films and assembly data.",
        allow_abbrev=False,
    )
    export.add_argument("--films", type=Path, required=True)
    export.add_argument("--plan", type=Path, required=True)
    export.add_argument("--variant", required=True)
    export.add_argument(
        "--verify", action="store_true", help="Recompute and compare an existing output"
    )
    for command in (native, export):
        command.add_argument("--path", type=Path, required=True)
        command.add_argument(
            "--against", type=Path, required=True, help="Verified native-check/2 JSON"
        )
        command.add_argument("--out", "--output", "-o", type=Path, required=True)


def dispatch(args):
    if args.command == "export":
        return package(args)
    from easyeda_powertoys import Client
    from easyeda_powertoys.native import export_native

    path = args.path.resolve(strict=True)
    if (
        ".." in args.out.parts
        or args.out.resolve().is_relative_to(path.parent)
        or os.path.lexists(args.out)
    ):
        raise ValueError("Select a new directory outside the project")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.out.parent) as tmp:
        stage = Path(tmp) / "films"
        result = export_native(
            Client(args.client), path, args.against, stage, ipc2581c=args.ipc2581c
        )
        publish_directory(stage, args.out)
        return result


def _package_files(project, check, films, plan, variant):
    from hashlib import sha256
    from io import BytesIO
    from zipfile import BadZipFile, ZipFile, ZipInfo

    from easyeda_powertoys.assembly import (
        CPL_FIELDS,
        JLC_FIELDS,
        apply_variant,
        bom_rows,
        placement_rows,
        read_assembly,
    )
    from easyeda_powertoys.assembly_tables import distance_mm
    from easyeda_powertoys.delivery import checked_artwork
    from easyeda_powertoys.eprj3 import decode
    from easyeda_powertoys.native import seal

    from .assembly import _encode, _json

    decision = decode(plan)
    if decision["name"] != variant:
        raise ValueError("Assembly variant mismatch")
    parts = apply_variant(read_assembly(project), decision)
    dnp = [p.ref for p in parts if p.fit == "dnp"]
    mechanical = [p.ref for p in parts if not p.in_bom and p.fit == "manual"]
    try:
        result, members = checked_artwork(
            project, check, films, dnp=dnp, mechanical=mechanical, variant=decision
        )
    except BadZipFile as error:
        raise ValueError("Invalid manufacturing archive") from error
    by_ref = {p.ref: p for p in parts}
    for row in result["assembly"]["placements"]:
        pose = by_ref[row["Designator"]].placement
        if (
            abs(distance_mm(row["Mid X"]) - pose.x_mm) > 0.00056
            or abs(distance_mm(row["Mid Y"]) - pose.y_mm) > 0.00056
            or row["SMD"] != ("Yes" if pose.smd else "No")
        ):
            raise ValueError("Placement center or SMD mismatch: " + row["Designator"])
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, blob in sorted(members.items()):
            archive.writestr(ZipInfo(name), blob)
    proof = decode(check.read_bytes())
    receipt = decode((films / "receipt.json").read_bytes())
    files = {
        "gerber.zip": stream.getvalue(),
        "bom.csv": _encode("csv", bom_rows(parts, jlc=True), JLC_FIELDS),
        "placements.csv": _encode(
            "csv", placement_rows(parts, jlc=True, exclude_no_bom=True), CPL_FIELDS
        ),
        "variant.json": plan,
    }
    if "ipc.xml" in receipt["files"]:
        files["ipc.xml"] = (films / "ipc.xml").read_bytes()
    manifest = seal(
        {
            "schema": "easyeda.production.v1",
            "project_sha256": project.digest,
            "board": project.board().uuid,
            "check_sha256": proof["sha256"],
            "films_sha256": receipt["sha256"],
            "variant": variant,
            "dnp": dnp,
            "mechanical": mechanical,
            "manual": [p.ref for p in parts if p.fit == "manual" and p.in_bom],
            "missing_supplier": result["assembly"]["missing_supplier"],
            "erc_by_page": proof["summary"]["erc_by_page"],
            "drills": result["drills"],
            "members": sorted(members),
            "files": {k: sha256(blob).hexdigest() for k, blob in files.items()},
        }
    )
    files["manifest.json"] = _json(manifest)
    return files, manifest


def package(args):
    from easyeda_powertoys import Project
    from easyeda_powertoys.eprj3 import decode
    from easyeda_powertoys.native import project_digest, verified

    from .assembly import _publish

    project = Project.read(args.path)
    if (
        args.out.resolve().is_relative_to(project.manifest.parent.resolve())
        or args.out.is_symlink()
    ):
        raise ValueError("Select output outside the project")
    if not args.verify and os.path.lexists(args.out):
        raise FileExistsError(str(args.out))
    # Freeze untrusted evidence once. Review and deliver the same bytes.
    with TemporaryDirectory() as tmp:
        check = Path(tmp) / "check.json"
        check.write_bytes(args.against.read_bytes())
        films = Path(tmp) / "films"
        films.mkdir()
        receipt = (args.films / "receipt.json").read_bytes()
        sealed = verified(decode(receipt), "native-films/2")
        if "ipc.xml" in sealed["files"]:
            (films / "ipc.xml").write_bytes((args.films / "ipc.xml").read_bytes())
        (films / "receipt.json").write_bytes(receipt)
        for name in ("gerber.zip", "bom.csv", "placements.csv"):
            (films / name).write_bytes((args.films / name).read_bytes())
        files, report = _package_files(
            project, check, films, args.plan.read_bytes(), args.variant
        )
    if project_digest(project.manifest) != project.digest:
        raise ValueError("Project changed during review")
    if args.verify:
        if {p.name for p in args.out.iterdir()} != files.keys() or any(
            (args.out / k).is_symlink() or (args.out / k).read_bytes() != v
            for k, v in files.items()
        ):
            raise ValueError("Production package or evidence differs")
    else:
        _publish(args.out, files, project.manifest.parent)
    return report
