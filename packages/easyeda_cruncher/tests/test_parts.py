"""Read-only provider intake and identity checks on an asymmetric two-pin device."""

import hashlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from easyeda_cruncher import parts
from easyeda_cruncher._cli import parser
from easyeda_powertoys.eprj3 import inventory

UUID = "a" * 32
TRANSFORM = "10,20,0,90,0,0,0,0,0"


def _project(manifest):
    def record(kind, uid, **body):
        return json.dumps({"type": kind, "id": uid}) + "||" + json.dumps(body) + "|\n"

    def doc(kind, uid, **meta):
        return record("DOCHEAD", "head", uuid=uid, docType=kind) + record(
            "META", "META", title=uid, source=uid + "|lib", **meta
        )

    text = doc("SYMBOL", "symbol")
    for number in ("1", "2"):
        text += record("PIN", number)
        for key in ("Pin Name", "Pin Number"):
            text += record("ATTR", key + number, parentId=number, key=key, value=number)
    text += doc("FOOTPRINT", "footprint")
    for n in (1, 2):
        text += record(
            "PAD",
            str(n),
            num=str(n),
            centerX=n * 10,
            centerY=-n * 10,
            layerId=1,
            defaultPad={"padType": "RECT", "width": 5, "height": 8},
        )
    text += doc(
        "DEVICE",
        "device",
        attributes={
            "Symbol": "symbol",
            "Footprint": "footprint",
            "Manufacturer Part": "R-A",
            "Supplier Part": "C123",
            "3D Model": "b" * 32,
            "3D Model Transform": TRANSFORM,
        },
    )
    path = manifest.parent / "a.epcb2"
    path.write_text(path.read_text() + "\n" + text)
    return path


@pytest.fixture
def inputs(tmp_path, manifest, monkeypatch):
    _project(manifest)
    pose = {
        "c_origin": "10,20",
        "c_rotation": "0,0,90",
        "z": "0",
        "transform": "scale(1)",
    }
    shape = "SVGNODE~" + json.dumps({"attrs": {"uuid": UUID, **pose}})
    raw = tmp_path / "raw.json"
    raw.write_text(
        json.dumps(
            {
                "success": True,
                "result": {
                    "lcsc": {"number": "C123"},
                    "title": "R-A",
                    "uuid": "supplier-symbol",
                    "dataStr": {"head": {}, "shape": ["P~a", "P~b"]},
                    "packageDetail": {
                        "uuid": "supplier-footprint",
                        "dataStr": {
                            "head": {"x": 10, "y": 20},
                            "shape": ["PAD~a", "PAD~b", shape],
                        },
                    },
                },
            }
        )
    )
    models = tmp_path / "models"
    models.mkdir()
    (models / (UUID + ".obj")).write_bytes(b"example")
    pair = tmp_path / "pair.json"
    pair.write_text(
        json.dumps(
            {
                "lcsc": "C123",
                "variant": "R-A",
                "footprint": "supplier-footprint",
                "provider_uuid": UUID,
                "provider_transform": pose,
                "hashes": {"obj": hashlib.sha256(b"example").hexdigest()},
                "embedded_model": "b" * 32,
                "embedded_transform": TRANSFORM,
            }
        )
    )
    pro = tmp_path / "pro.json"
    pads = [
        {
            "padNumber": str(n),
            "type": "NORMAL",
            "shape": "RECT",
            "layerIds": [1],
            "rotation": 0,
            "x": 10 * n,
            "y": -10 * n,
            "width": 5,
            "height": 8,
        }
        for n in (1, 2)
    ]
    pro.write_text(
        json.dumps(
            {
                "status": "inspected",
                "lcsc": "C123",
                "matches": [
                    {
                        "lcsc": "C123",
                        "name": "R-A",
                        "library": "lib",
                        "device": "device",
                        "symbol": "symbol",
                        "footprint": "footprint",
                        "pins": [{"pinNumber": n, "pinName": n} for n in ("2", "1")],
                        "pads": pads,
                        "footprintGeometry": {"uuid": "footprint", "pads": pads},
                    }
                ],
            }
        )
    )

    def worker(argv, *, cwd, **kw):
        assert (
            argv[-2] == "cached"
            and (cwd / "source.json").read_bytes() == raw.read_bytes()
        )
        (cwd / "part.json").write_text(
            json.dumps(
                {
                    "lcsc": "C123",
                    "mil_per_unit": 10,
                    "pins": [{"number": n, "name": n} for n in ("1", "2")],
                    "pads": [
                        {
                            "number": str(n),
                            "shape": "RECT",
                            "x": 10 + n,
                            "y": 20 + n,
                            "width": 0.5,
                            "height": 0.8,
                            "layer_id": "1",
                            "rotation": 0,
                            "hole_length": 0,
                            "hole_radius": 0,
                        }
                        for n in (2, 1)
                    ],
                    "models": [{"uuid": UUID}],
                }
            )
        )

    monkeypatch.setattr(subprocess, "run", worker)
    bundle = tmp_path / "snapshot"
    cli = parser()
    fetch = cli.parse_args(
        [
            "parts",
            "fetch",
            "--lcsc",
            "C123",
            "--raw",
            str(raw),
            "--python",
            "provider",
            "--out",
            str(bundle),
            "--models",
            str(models),
            "--usage",
            "test",
            "--retrieved-at",
            datetime.now(UTC).isoformat(),
        ]
    )
    check = cli.parse_args(
        [
            "parts",
            "compare",
            "--path",
            str(manifest),
            "--device",
            "device",
            "--bundle",
            str(bundle),
            "--pro",
            str(pro),
            "--model-reference",
            str(pair),
            "--max-age-days",
            "1",
        ]
    )
    return fetch, check


def test_exact_match_then_reject_tampered_cache(inputs):
    fetch, check = inputs
    before = inventory(check.path.parent)
    check.expected_sha256 = parts.dispatch(fetch)["snapshot_sha256"]
    result = parts.dispatch(check)
    assert result["status"] == "matched" and result["use"] == "review_only"
    assert (
        result["supplier"]["pads"]
        == result["pro"]["pads"]
        == result["embedded"]["pads"]
    )
    assert inventory(check.path.parent) == before
    with pytest.raises(FileExistsError):
        parts.dispatch(fetch)
    (check.bundle / "part.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="replaced"):
        parts.dispatch(check)
    check.expected_sha256 = None
    with pytest.raises(ValueError, match="content"):
        parts.dispatch(check)


def test_missing_model_stale_input_and_ambiguous_library(inputs):
    fetch, check = inputs
    fetch.models = None
    fetch.retrieved_at = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    parts.dispatch(fetch)
    report = json.loads(check.pro.read_bytes())
    report["matches"] *= 2
    check.pro.write_text(json.dumps(report))
    check.model_reference = None
    result = parts.dispatch(check)
    assert result["status"] == "incomplete"
    assert {"stale_cache", "missing_model_files", "ambiguous_pro_device"} <= set(
        result["incomplete"]
    )


def test_variant_swapped_pads_and_model_transform(inputs):
    fetch, check = inputs
    parts.dispatch(fetch)
    path = check.path.parent / "a.epcb2"
    original = path.read_text()
    path.write_text(
        original.replace('"R-A"', '"R-B"')
        .replace(TRANSFORM, "10,20,0,0,0,0,0,0,0")
        .replace('"num": "1"', '"num": "X"')
        .replace('"num": "2"', '"num": "1"')
        .replace('"num": "X"', '"num": "2"')
    )
    result = parts.dispatch(check)
    assert result["status"] == "conflict"
    assert set(result["conflicts"]) == {
        "embedded_variant",
        "embedded_pads",
        "model_reference",
    }


def test_local_ids_and_multiple_units_require_review(inputs):
    fetch, check = inputs
    parts.dispatch(fetch)
    path = check.path.parent / "a.epcb2"
    data = path.read_text().replace('"source": "symbol|lib"', '"source": ""')
    rows = data.splitlines(keepends=True)
    for i, row in enumerate(rows):
        if '"type": "PIN"' in row and '"id": "1"' in row:
            rows[i] = row.replace("||{}", '||{"partId":"different"}')
    path.write_text("".join(rows))
    pro = json.loads(check.pro.read_bytes())
    pro["matches"][0]["symbol"] = "independent-source"
    check.pro.write_text(json.dumps(pro))
    result = parts.dispatch(check)
    assert result["status"] == "incomplete"
    assert set(result["incomplete"]) == {"multi_unit_symbol", "missing_symbol_source"}


def test_no_refresh_on_missing_source_or_unsafe_output(inputs):
    fetch, check = inputs
    fetch.out = check.path.parent / "out"
    with pytest.raises(ValueError, match="outside"):
        parts.dispatch(fetch)
    fetch.out = check.bundle
    fetch.raw = Path("absent")
    with pytest.raises(ValueError, match="regular file"):
        parts.dispatch(fetch)
    assert not check.bundle.exists()
