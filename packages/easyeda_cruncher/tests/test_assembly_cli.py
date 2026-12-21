import csv
import json

import pytest
from openpyxl import load_workbook
from test_cli import run


@pytest.fixture
def saved(manifest):
    path = manifest.parent / "a.epcb2"
    with path.open("a") as f:

        def row(kind, uid, **body):
            header = {"type": kind}
            if uid:
                header["id"] = uid
            f.write("\n" + json.dumps(header) + "||" + json.dumps(body) + "|")

        row("CANVAS", None, originX=10, originY=0)
        for ref in ("D10", "D2"):
            row("COMPONENT", ref, layerId=2, x=20, y=5, angle=-90, locked=False)
            for key, value in (
                ("Designator", ref),
                ("Footprint", "fp"),
                ("Supplier Part", "C123"),
                ("Name", "=2+2"),
            ):
                row("ATTR", ref + key, parentId=ref, key=key, value=value)
            row("PAD_NET", json.dumps(["PAD_NET", ref, "1", "p"]), padNet="n")
        row("DOCHEAD", None, uuid="fp", docType="FOOTPRINT")
        row("META", None, title="Diode")
        row(
            "PAD",
            "p",
            num="1",
            layerId=1,
            centerX=2,
            centerY=1,
            padAngle=0,
            plated=True,
        )
    return manifest


def test_external_variant(command, saved, tmp_path):
    plan = tmp_path / "alt.json"
    args = ["variant", "edit", saved, "--variant", "alt", "--dnp", "D2", "--out", plan]
    run(command, *args, "--dry-run")
    assert not plan.exists()
    run(command, *args, "--fit", "D2", "--apply", status=1)
    assert not plan.exists()
    run(command, *args, "--apply")
    out = tmp_path / "out"
    run(command, "jlc", "--path", saved, "--plan", plan, "-o", out, "--format", "csv")
    with (out / "seed_alt_cpl.csv").open() as stream:
        assert list(csv.DictReader(stream)) == [
            {
                "Designator": "D10",
                "Layer": "Bottom",
                "Mid X": "0.2286",
                "Mid Y": "0.0762",
                "Rotation": "270",
            }
        ]
    with (out / "seed_alt_bom.csv").open() as stream:
        assert next(csv.DictReader(stream))["Designator"] == "D10"
    prior = (out / "seed_alt_cpl.csv").read_bytes()
    run(command, "jlc", saved, "--plan", plan, "-o", out, "--format", "csv", status=1)
    assert prior == (out / "seed_alt_cpl.csv").read_bytes()
    plan.write_text('{"name":"x","parts":{"D2":{},"D2":{}}}')
    run(command, "jlc", saved, "--plan", plan, "-o", tmp_path / "err", status=1)
    assert not (tmp_path / "err").exists()


def test_grouped_workbook(command, saved, tmp_path):
    out = tmp_path / "out"
    run(
        command,
        "bom",
        saved,
        "-o",
        out,
        "--format",
        "grouped-xlsx",
        "--group-by",
        "Supplier Part",
        "--fields",
        "Comment,Quantity,Designator",
    )
    book = load_workbook(out / "seed_bom.xlsx")
    assert list(book.active.values) == [
        ("Comment", "Quantity", "Designator"),
        ("=2+2", 2, "D2,D10"),
    ]
    assert book.active["A2"].data_type == "s"
    book.close()
    run(command, "jlc", saved, "-o", tmp_path / "err", "--units", "mils", status=1)
    assert not (tmp_path / "err").exists()
    run(command, "pnp", saved, "-o", saved.parent / "bad", status=1)
    assert not (saved.parent / "bad").exists()


def test_json_sources_and_alias_config(command, saved, tmp_path):
    config = tmp_path / "config"
    config.write_text("""{
        // project review
        "bom":{"outputs":["raw-json","grouped-json","legacy-json"],
               "output_fields":["Designator","Comment","Quantity","Part"],
               "group_fields":["Part"]},
        "field_aliases":{"Part":["supplier part"]},
        "output":{"dir_template":"{Command}","name_template":"{OutputKind}"}
    }""")
    dest = tmp_path / "out"
    run(command, "bom", saved, "--config", config, "-o", dest)
    raw = json.loads((dest / "bom/raw-json.json").read_bytes())
    assert raw[0]["source"]["document"] == "pcb"
    assert raw[0]["parameters"]["Supplier Part"] == "C123"
    grouped = json.loads((dest / "bom/grouped-json.json").read_bytes())
    assert grouped["component_count"] == 2 and grouped["line_count"] == 1
    assert grouped["lines"][0]["Part"] == "C123"
    legacy = json.loads((dest / "bom/legacy-json.json").read_bytes())
    assert len(legacy["components"]) == 2
    assert legacy["variant"] == "basis"
    for bad in (
        '{"bom":{"include_dnp":"false"}}',
        '{"output":{"dir_template":"../escape"}}',
    ):
        config.write_text(bad)
        run(command, "bom", saved, "--config", config, "-o", tmp_path / "bad", status=1)
        assert not (tmp_path / "bad").exists() and not (tmp_path / "escape").exists()
