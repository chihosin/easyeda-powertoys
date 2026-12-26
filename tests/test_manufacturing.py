"""Verify assembly selection and factory ZIP failure cases."""

import csv
import hashlib
import io
import json
from zipfile import ZipFile

import pytest
from easyeda_powertoys._desktop import EasyEDAError
from easyeda_powertoys.assembly_tables import assembly_tables
from easyeda_powertoys.manufacturing import _check_archive, _films
from test_native_films import archive, drill, gerber

PARTS = {
    "J1": {"fit": "manual", "lcsc": "C49257"},
    "R1": {"fit": "dnp", "lcsc": "C21190"},
    "D1": {"fit": "smt", "lcsc": "C2286"},
}
VARIANT = {"name": "led-disabled", "parts": PARTS}

BOM_FIELDS = ["Designator", "Quantity", "Supplier Part", "Comment", "Footprint"]
PLACEMENT_FIELDS = [
    "Designator",
    "Mid X",
    "Mid Y",
    "Ref X",
    "Ref Y",
    "Layer",
    "Rotation",
    "Footprint",
    "Comment",
    "SMD",
]


def native_tsv(rows, fields):
    destination = io.StringIO(newline="")
    writer = csv.DictWriter(destination, fields, delimiter="\t")
    writer.writeheader()
    writer.writerows(rows)
    return destination.getvalue().encode("utf-16")


@pytest.fixture
def physical_led():
    components = {
        "J1": {
            "footprint": {"name": "Header"},
            "x_nm": 5_080_000,
            "y_nm": 6_350_000,
            "rotation": 90,
            "side": "top",
        },
        "R1": {
            "footprint": {"name": "Resistor"},
            "x_nm": 11_430_000,
            "y_nm": 6_350_000,
            "rotation": 0,
            "side": "top",
        },
        "D1": {
            "footprint": {"name": "Asymmetric_LED"},
            "x_nm": 21_590_000,
            "y_nm": 14_224_000,
            "rotation": -37.25,
            "side": "bottom",
        },
    }
    # Ref X/Y are relative to a native canvas origin (30, 20) mil.
    bom, placements = [], []
    for ref, part in PARTS.items():
        pose = components[ref]
        footprint = pose["footprint"]["name"]
        x = pose["x_nm"] / 1_000_000
        y = pose["y_nm"] / 1_000_000
        center_x, center_y = (21.6352, 14.2527) if ref == "D1" else (x, y)
        bom.append(
            {
                "Designator": ref,
                "Quantity": "1",
                "Supplier Part": part["lcsc"],
                "Comment": footprint,
                "Footprint": footprint,
            }
        )
        placements.append(
            {
                "Designator": ref,
                "Mid X": f"{center_x}mm",
                "Mid Y": f"{center_y}mm",
                "Ref X": f"{x}mm",
                "Ref Y": f"{y}mm",
                "Layer": "B" if ref == "D1" else "T",
                "Rotation": str(pose["rotation"] % 360),
                "Footprint": footprint,
                "Comment": footprint,
                "SMD": "No" if ref == "J1" else "Yes",
            }
        )
    return components, bom, placements


def test_native_variant_bottom_center_and_rotation_at_nonzero_origin(physical_led):
    poses, bom, placements = physical_led
    procurement, cpl = assembly_tables(
        VARIANT,
        native_tsv(bom, BOM_FIELDS),
        native_tsv(placements, PLACEMENT_FIELDS),
        poses,
    )
    assert {row["Designator"]: row["LCSC Part #"] for row in procurement} == {
        "J1": "C49257",
        "D1": "C2286",
    }
    assert cpl == [
        {
            "Designator": "D1",
            "Layer": "Bottom",
            "Mid X": "21.6352",
            "Mid Y": "14.2527",
            "Rotation": "322.75",
        }
    ]


def test_rejects_clipped_native_table_and_absolute_bottom_origin(physical_led):
    poses, bom, placements = physical_led
    with pytest.raises(
        EasyEDAError, match="(?i)missing.*placement|placement.*missing|refs|designator"
    ):
        assembly_tables(
            VARIANT,
            native_tsv(bom, BOM_FIELDS),
            native_tsv(
                [row for row in placements if row["Designator"] != "R1"],
                PLACEMENT_FIELDS,
            ),
            poses,
        )
    placements[-1]["Ref X"] = (
        "22.352mm"  # Absolute anchor before subtracting the 30 mil origin.
    )
    with pytest.raises(EasyEDAError, match="Ref X"):
        assembly_tables(
            VARIANT,
            native_tsv(bom, BOM_FIELDS),
            native_tsv(placements, PLACEMENT_FIELDS),
            poses,
        )


def test_rejects_manual_part_in_machine_placement(physical_led):
    poses, bom, placements = physical_led
    bad = VARIANT | {"parts": {**PARTS, "J1": PARTS["J1"] | {"fit": "smt"}}}
    with pytest.raises(EasyEDAError, match="non-SMD"):
        assembly_tables(
            bad,
            native_tsv(bom, BOM_FIELDS),
            native_tsv(placements, PLACEMENT_FIELDS),
            poses,
        )


@pytest.fixture
def native_package_films():
    gerbers = {
        "Gerber_TopLayer.GTL": gerber("TopLayer"),
        "Gerber_TopSolderMaskLayer.GTS": gerber("TopSolderMaskLayer"),
        "Gerber_TopSilkscreenLayer.GTO": gerber("TopSilkscreenLayer"),
        "Gerber_TopPasteMaskLayer.GTP": gerber("TopPasteMaskLayer"),
        "Gerber_BottomLayer.GBL": gerber("BottomLayer"),
        "Gerber_BottomSolderMaskLayer.GBS": gerber("BottomSolderMaskLayer"),
        "Gerber_BottomSilkscreenLayer.GBO": gerber("BottomSilkscreenLayer"),
        "Gerber_BottomPasteMaskLayer.GBP": gerber("BottomPasteMaskLayer"),
        "Gerber_BoardOutlineLayer.GKO": gerber("BoardOutlineLayer", outline=True),
        "Drill_PTH_Through.DRL": drill("PTH_Through", "PLATED", x="0.254")
        .replace("Y0.5", "Y0.508")
        .replace("C0.2", "C0.3048"),
        "Drill_NPTH_Through.DRL": drill("NPTH_Through", "NON_PLATED", x="0.508")
        .replace("Y0.5", "Y0.508")
        .replace("C0.2", "C0.254"),
    }
    # Pad and mount coordinates are in board-space mil with a nonzero canvas origin.
    board = {
        "origin": {"offsetX": 10, "offsetY": -5},
        "vias": [],
        "pads": [
            {
                "PrimitiveId": "through",
                "Layer": 12,
                "X": 20,
                "Y": 15,
                "Hole": ["ROUND", 12],
                "Metallization": True,
            },
            {"PrimitiveId": "top", "Layer": 1, "Hole": None},
            {"PrimitiveId": "bottom", "Layer": 2, "Hole": None},
        ],
        "holes": [
            {"PrimitiveId": "mount", "Layer": 12, "path": [["CIRCLE", 30, 15, 5]]}
        ],
    }
    return gerbers, board


@pytest.mark.parametrize(
    "missing", ["Gerber_BottomLayer.GBL", "Drill_NPTH_Through.DRL"]
)
def test_factory_films_require_plotted_copper_and_drill_files(
    native_package_films, missing
):
    gerbers, board = native_package_films
    del gerbers[missing]
    with pytest.raises(EasyEDAError) as error:
        _films(archive(gerbers), board)
    assert error.value.code == "INCOMPLETE_FILMS"
    assert missing in str(error.value)


def test_factory_films_reject_empty_archives_and_undrawn_copper(native_package_films):
    gerbers, board = native_package_films
    for blob in (b"", archive({})):
        with pytest.raises(EasyEDAError):
            _films(blob, board)
    gerbers["Gerber_TopLayer.GTL"] = (
        "G04 Layer: TopLayer*\n%FSLAX45Y45*%\n%MOMM*%\nM02*"
    )
    with pytest.raises(EasyEDAError, match="no graphical objects"):
        _films(archive(gerbers), board)


def test_factory_drills_require_native_coordinates_and_diameters(native_package_films):
    gerbers, board = native_package_films
    _, _, counts = _films(archive(gerbers), board)
    assert counts == {"plated": 1, "non_plated": 1}
    gerbers["Drill_NPTH_Through.DRL"] = gerbers["Drill_NPTH_Through.DRL"].replace(
        "X0.508", "X0.608"
    )
    with pytest.raises(EasyEDAError, match="expected unique drill"):
        _films(archive(gerbers), board)


def test_existing_factory_zip_cannot_reuse_stale_identity_or_partial_members(tmp_path):
    target = tmp_path / "factory.zip"
    files = {
        name: b"test inventory data"
        for name in [
            "bom.csv",
            "placements.csv",
            "gerber.zip",
            "top.svg",
            "bottom.svg",
            "native/bom.tsv",
            "native/placements.tsv",
        ]
    }
    binding = {"candidate_id": "A", "project_sha256": "unchanged", "variant": VARIANT}
    report = {
        "binding": binding,
        "native_drc": {
            "state": "passed",
            "totalCount": 0,
            "failedItems": 0,
            "violations": [],
        },
        "files": {
            name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in files.items()
        },
    }

    def save(entries):
        with ZipFile(target, "w") as package:
            for name, data in entries.items():
                package.writestr(name, data)
            package.writestr("manifest.json", json.dumps(report))

    save(files)
    assert _check_archive(target, binding)["binding"] == binding
    with pytest.raises(EasyEDAError, match="binding"):
        _check_archive(target, binding | {"project_sha256": "different"})
    save({name: data for name, data in files.items() if name != "gerber.zip"})
    with pytest.raises(EasyEDAError, match="file inventory"):
        _check_archive(target, binding)
    save(files | {"native/placements.tsv": b"corrupted"})
    with pytest.raises(EasyEDAError, match="Missing or changed native/placements.tsv"):
        _check_archive(target, binding)
    report["native_drc"]["failedItems"] = 1
    save(files)
    with pytest.raises(EasyEDAError, match="DRC is incomplete"):
        _check_archive(target, binding)


@pytest.mark.parametrize("mistake", ["bad-quantity", "duplicate", "bad-center"])
def test_reject_inconsistent_native_rows(physical_led, mistake):
    poses, bom, placements = physical_led
    if mistake == "bad-quantity":
        bom[0]["Quantity"] = "2"
    if mistake == "duplicate":
        placements.append(placements[0])
    if mistake == "bad-center":
        placements[0]["Mid X"] = "NaNmm"
    with pytest.raises(EasyEDAError) as result:
        assembly_tables(
            VARIANT,
            native_tsv(bom, BOM_FIELDS),
            native_tsv(placements, PLACEMENT_FIELDS),
            poses,
        )
    assert result.value.code == "INVALID_ASSEMBLY"


@pytest.fixture
def factory_zip(tmp_path, monkeypatch, physical_led, native_package_films):
    """Export a real ZIP using captured-style route evidence and a desktop double."""
    import base64
    from contextlib import nullcontext
    from types import SimpleNamespace

    from easyeda_powertoys import manufacturing

    components, bom, placements = physical_led
    gerbers, board = native_package_films
    board["components"] = [
        {
            "Designator": ref,
            "Footprint": pose["footprint"],
            "Layer": 1 if pose["side"] == "top" else 2,
            "Rotation": pose["rotation"],
            "X": pose["x_nm"] / 25400 + board["origin"]["offsetX"],
            "Y": pose["y_nm"] / 25400 + board["origin"]["offsetY"],
        }
        for ref, pose in components.items()
    ]
    job = tmp_path / "job"
    job.mkdir()
    project = tmp_path / "delivery" / "board.eprj2"
    project.parent.mkdir()
    project.write_bytes(b"test project")
    target = {"project": "p", "board": "Board 1", "pcb": "pcb"}
    artifacts = {}
    for name in ("baseline", "dsn", "original_ses", "import_ses", "project", "after"):
        data = json.dumps(board).encode() if name == "after" else project.read_bytes()
        (job / name).write_bytes(data)
        artifacts[name] = {"sha256": hashlib.sha256(data).hexdigest(), "file": name}
    evidence = {
        "binding": {"target": target | {"nets": ["LED"]}},
        "source": {"path": str(project)},
        "reopened_target": target,
        "proof": {"drc": "passed", "violations": 0, "ratlines": 0, "nets": {"LED": {}}},
        "artifacts": artifacts,
    }
    candidate_id = hashlib.sha256(
        json.dumps(evidence, sort_keys=True).encode()
    ).hexdigest()
    status = dict(
        evidence,
        schema=1,
        status="verified",
        candidate_id=candidate_id,
        target=evidence["binding"]["target"],
        out=str(job.resolve()),
    )
    (job / "status.json").write_text(json.dumps(status))
    snapshot = {
        "digest": "sha256:" + "a" * 64,
        "status": "complete",
        "sections": {
            "components": {
                "data": [dict(pose, designator=ref) for ref, pose in components.items()]
            }
        },
    }
    native = {
        "gerber": archive(gerbers),
        "bom": native_tsv(bom, BOM_FIELDS),
        "placements": native_tsv(placements, PLACEMENT_FIELDS),
    }
    response = {
        "status": "exported",
        "target": target,
        "client_version": "test",
        "drc": {"state": "passed", "totalCount": 0, "failedItems": 0, "violations": []},
        "files": {
            key: {"byte_count": len(data), "base64": base64.b64encode(data).decode()}
            for key, data in native.items()
        },
    }
    client = SimpleNamespace(
        inspect_project=lambda session: {"project": {"uuid": "p"}},
        snapshot=lambda session, **kwargs: snapshot,
        _invoke=lambda *args: response,
    )
    options = {
        "candidate": job,
        "project": project,
        "variant": VARIANT,
        "out": tmp_path / "factory.zip",
    }

    def closed_project(client, path, *, require_half_offline):
        assert require_half_offline is True
        return nullcontext("session")

    with monkeypatch.context() as patch:
        patch.setattr(manufacturing, "_closed_project", closed_project)
        assert manufacturing.export_package(client, **options)["status"] == "exported"
    return options


def test_factory_verify_and_reuse_without_desktop(factory_zip):
    from easyeda_powertoys.manufacturing import export_package

    path = factory_zip["out"]
    before = path.stat().st_mtime_ns, path.read_bytes()
    for verify, expected in [(True, "verified"), (False, "already_exported")]:
        result = export_package(None, **factory_zip, verify_only=verify)
        assert result["status"] == expected
        assert result["exports"] == 0
        assert (path.stat().st_mtime_ns, path.read_bytes()) == before


@pytest.mark.parametrize(
    "member",
    [
        "gerber.zip",
        "top.svg",
        "bottom.svg",
        "bom.csv",
        "placements.csv",
        "native/bom.tsv",
        "native/placements.tsv",
        "films",
        "drills",
        "procurement",
        "placements",
        "wrong pcb",
        "shifted drill",
        "shifted reference",
    ],
)
def test_factory_rejects_rehashed_member_conflicts(
    factory_zip, member, native_package_films
):
    from easyeda_powertoys.manufacturing import export_package

    path = factory_zip["out"]
    with ZipFile(path) as package:
        files = {name: package.read(name) for name in package.namelist()}
    report = json.loads(files.pop("manifest.json"))
    if member == "wrong pcb":
        report["target"]["pcb"] = "other"
    elif member == "shifted drill":
        gerbers, _ = native_package_films
        name = "Drill_NPTH_Through.DRL"
        gerbers[name] = gerbers[name].replace("X0.508", "X0.608")
        files["gerber.zip"] = archive(gerbers)
        shifted = json.loads(json.dumps(native_package_films[1]))
        shifted["holes"][0]["path"][0][1] += 0.1 / 0.0254
        svgs, report["films"], report["drills"] = _films(files["gerber.zip"], shifted)
        files.update(svgs)
    elif member == "shifted reference":
        name = "native/placements.tsv"
        files[name] = (
            files[name].decode("utf-16").replace("21.59mm", "31.59mm").encode("utf-16")
        )
    elif member in files:
        files[member] = b"test inventory data"
    else:
        report[member] = None
    with ZipFile(path, "w") as package:
        for name, data in files.items():
            package.writestr(name, data)
            report["files"][name] = {
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        package.writestr("manifest.json", json.dumps(report))
    before = path.read_bytes()
    for verify in (True, False):
        with pytest.raises(EasyEDAError) as error:
            export_package(None, **factory_zip, verify_only=verify)
        assert error.value.code == "PACKAGE_CONFLICT"
        assert path.read_bytes() == before
