import json
from hashlib import sha256

from test_cli import run


def test_fab_files_aliases_and_integrity(command, fab_board, tmp_path):
    out = tmp_path / "fab"
    opts = ["fab", fab_board, "--ipc2581", "-o", out]
    report = json.loads(run(command, *opts))
    assert set(report["files"]) == {
        "gerbers/seed.GTL",
        "gerbers/seed.GBL",
        "gerbers/seed.GM1",
        "gerbers/seed-PTH.drl",
        "ipc2581/seed.cvg",
    }
    for name, digest in report["files"].items():
        assert sha256((out / name).read_bytes()).hexdigest() == digest
    run(command, *opts, "--verify")
    run(command, *opts, status=1)
    prior = (out / "gerbers/seed.GTL").read_bytes()
    (out / "gerbers/seed.GTL").write_bytes(b"{}")
    run(command, *opts, "--verify", status=1)
    (out / "gerbers/seed.GTL").write_bytes(prior)
    (out / "gerbers/seed.GBL").unlink()
    run(command, *opts, "--verify", status=1)
    fresh = tmp_path / "new"
    run(command, "fab", fab_board, "--layers", "UNKNOWN", "-o", fresh, status=1)
    run(command, "fab", fab_board, "--no-gerbers", "-o", fresh, status=1)
    dry = json.loads(
        run(command, "gerbz", fab_board, "--no-drill", "--dry-run", "-o", fresh)
    )
    assert not any(k.endswith("drl") for k in dry["files"]) and not fresh.exists()
    run(command, "ipc2581", fab_board, "-o", fresh)
    assert (fresh / "ipc2581/seed.cvg").is_file() and not (fresh / "gerbers").exists()


def test_fab_config_and_selection(command, fab_board, tmp_path):
    cfg = tmp_path / "fab.jsonc"
    cfg.write_text(
        '{// Only Gerber X1\n"gerbers":{"x2_attributes":false},"nc_drill":{"enabled":false}}'
    )
    out = tmp_path / "legacy"
    result = json.loads(
        run(command, "fab", fab_board, "--layers", "TOP", "--config", cfg, "-o", out)
    )
    assert list(result["files"]) == ["gerbers/seed.GTL"]
    assert "%TF" not in (out / "gerbers/seed.GTL").read_text()
    run(command, "fab", fab_board, "--stem", "../bad", "-o", tmp_path / "bad", status=1)
    run(
        command,
        "fab",
        fab_board,
        "--variant",
        "unknown",
        "-o",
        tmp_path / "bad",
        status=1,
    )
    assert not (tmp_path / "bad").exists()


def test_jlc_can_include_independent_films(command, fab_board, tmp_path):
    dest = tmp_path / "kit"
    args = ["jlc", fab_board, "--format", "csv", "--gerbers", "-o", dest]
    run(command, *args)
    assert len(list(dest.glob("*.csv"))) == 2
    assert {p.suffix for p in (dest / "gerbers").iterdir()} == {
        ".GTL",
        ".GBL",
        ".GM1",
        ".drl",
    }
    before = {
        p: sha256(p.read_bytes()).hexdigest() for p in dest.rglob("*") if p.is_file()
    }
    run(command, *args, status=1)
    assert before == {
        p: sha256(p.read_bytes()).hexdigest() for p in dest.rglob("*") if p.is_file()
    }


def test_inspect_uses_the_same_round_lands_as_fab(command, fab_board, tmp_path):
    data = json.loads(run(command, "pcb", "inspect", fab_board, "--refs", "J1"))
    assert [p["reference"] for p in data["footprints"]] == ["J1"]
    assert len(data["footprints"][0]["pads"]) == 1
    opts = ("fab", fab_board, "-o", tmp_path / "from-inspected")
    assert json.loads(run(command, *opts)) == json.loads(
        run(command, *opts, "--verify")
    )
    board = fab_board.parent / "a.epcb2"
    head = {"type": "LAYER", "id": json.dumps(["LAYER", 5])}
    row = {
        "layerId": 5,
        "layerType": "TOP_SOLDER_MASK",
        "use": True,
        "layerName": "Mask",
        "locked": False,
    }
    text = board.read_text().splitlines(keepends=True)
    text.insert(1, f"{json.dumps(head)}||{json.dumps(row)}|\n")
    board.write_text("".join(text))
    error = json.loads(run(command, "pcb", "inspect", fab_board, status=1))
    assert "solder expansion" in error["error"]["message"]
