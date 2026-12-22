"""Check native film mapping, drill evidence, and the public render branch."""

import argparse
import base64
import hashlib
import json
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from easyeda_powertoys._desktop import EasyEDAError
from easyeda_powertoys.layout_cli import dispatch, register
from easyeda_powertoys.native_films import _read_archive

pytest.importorskip("gerbonara")

TARGET = {"project": "project-id", "board": "Board1", "pcb": "pcb-id"}


def gerber(name, *, outline=False):
    rows = [
        f"G04 Layer: {name}*",
        "%FSLAX45Y45*%",
        "%MOMM*%",
        "%ADD10C,0.1*%",
        "D10*",
        "X000000000Y000000000D02*",
        "X000100000Y000000000D01*",
    ]
    if outline:
        rows.extend(
            (
                "X000100000Y000100000D01*",
                "X000000000Y000100000D01*",
                "X000000000Y000000000D01*",
            )
        )
    return "\n".join([*rows, "M02*"])


def drill(layer, plating, x="0.5"):
    return "\n".join(
        [
            f";TYPE={plating}",
            f";Layer: {layer}",
            "M48",
            "METRIC,LZ,0000.00000",
            "T01C0.2",
            "%",
            "T01",
            f"X{x}Y0.5",
            "M30",
        ]
    )


@pytest.fixture
def films():
    return {
        "Gerber_TopLayer.GTL": gerber("TopLayer"),
        "Gerber_TopSilkscreenLayer.GTO": gerber("TopSilkscreenLayer"),
        "Gerber_TopSolderMaskLayer.GTS": gerber("TopSolderMaskLayer"),
        "Gerber_BoardOutlineLayer.GKO": gerber("BoardOutlineLayer", outline=True),
        "Drill_PTH_Through.DRL": drill("PTH_Through", "PLATED"),
        "Drill_NPTH_Through.DRL": drill("NPTH_Through", "NON_PLATED", x="0.2"),
        "Drill_PTH_Through_Via.DRL": drill("PTH_Through_Via", "PLATED"),
    }


def archive(entries):
    destination = BytesIO()
    with ZipFile(destination, mode="w") as bundle:
        for name, data in entries.items():
            bundle.writestr(name, data)
    return destination.getvalue()


def test_native_cli_renders_and_lists_verified_films(films, tmp_path):
    data = archive(films)
    calls = []

    class Client:
        def _invoke(self, session, bridge, arguments):
            calls.append((session, bridge, arguments))
            return {
                "status": "exported",
                "target": TARGET,
                "client_version": "4.1.126",
                "byte_count": len(data),
                "zip_base64": base64.b64encode(data).decode(),
            }

    parser = argparse.ArgumentParser()
    register(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args(
        [
            "layout",
            "render",
            "--session",
            "session",
            "--native-films",
            "--side",
            "top",
            "--out",
            str(tmp_path / "top.svg"),
            *[arg for key, value in TARGET.items() for arg in ("--" + key, value)],
        ]
    )
    result, exit_status = dispatch(Client(), args, None)
    assert exit_status == 0
    assert calls == [("session", "native_films.js", TARGET)]
    assert result["archive_sha256"] == hashlib.sha256(data).hexdigest()
    assert result["films"]["via_subset"]["included_in"] == "Drill_PTH_Through.DRL"

    svg = ElementTree.parse(Path(result["path"]))
    assert {row.attrib.get("id") for row in svg.iter()} >= {
        "l-top-copper",
        "l-top-mask",
        "l-top-silk",
        "l-mechanical-outline",
        "l-drill-0",
        "l-drill-1",
    }
    metadata = svg.find("{http://www.w3.org/2000/svg}metadata")
    assert json.loads(metadata.text)["films"] == result["films"]


def test_missing_and_unmapped_drill_files_keep_coverage_incomplete(films):
    del films["Drill_NPTH_Through.DRL"]
    svg, report = _read_archive(archive(films), "top")
    assert svg is None
    assert report["missing"] == ["Drill_NPTH_Through.DRL"]

    films["Drill_NPTH_Through.DRL"] = drill("NPTH_Through", "NON_PLATED")
    films["Drill_Unknown.DRL"] = drill("Unknown", "PLATED")
    svg, report = _read_archive(archive(films), "top")
    assert svg is None
    assert report["unsupported_drill_films"] == ["Drill_Unknown.DRL"]


def test_wrong_layer_and_open_outline_fail_before_rendering(films):
    wrong = films | {"Gerber_TopLayer.GTL": gerber("BottomLayer")}
    with pytest.raises(EasyEDAError, match="mismatched layer header"):
        _read_archive(archive(wrong), "top")

    open_outline = films | {"Gerber_BoardOutlineLayer.GKO": gerber("BoardOutlineLayer")}
    with pytest.raises(EasyEDAError, match="open or ambiguous endpoints"):
        _read_archive(archive(open_outline), "top")


def test_via_file_must_be_a_verified_subset(films):
    wrong = films | {
        "Drill_PTH_Through_Via.DRL": drill("PTH_Through_Via", "PLATED", x="0.8")
    }
    with pytest.raises(EasyEDAError, match="unique subset"):
        _read_archive(archive(wrong), "top")


def test_offline_native_film_archive(films):
    from easyeda_powertoys.native_films import read_native_films

    data = archive(films)
    svg, evidence = read_native_films(data, "top")
    assert evidence["archive_sha256"] == hashlib.sha256(data).hexdigest()
    assert evidence["source"] == "native_gerber"
    assert ElementTree.fromstring(svg).tag.endswith("svg")
    with pytest.raises(EasyEDAError):
        read_native_films(data, "unknown")
