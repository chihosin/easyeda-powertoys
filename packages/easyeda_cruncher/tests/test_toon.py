import hashlib
import json
from xml.etree.ElementTree import parse

from test_cli import run


def _seed(manifest):
    rows = []

    def add(typ, uid, **attrs):
        rows.append(
            json.dumps({"type": typ, "id": uid}) + "||" + json.dumps(attrs) + "|"
        )

    add("CANVAS", "CANVAS", originX=0, originY=0)
    add("D3_ATTRIBUTE", "D3_ATTRIBUTE", boardColor="blue")
    for n, t in [
        (1, "TOP"),
        (2, "BOTTOM"),
        (3, "SILK"),
        (4, "SILK"),
        (5, "MASK"),
        (6, "MASK"),
        (11, "OUTLINE"),
        (360, "SUBSTRATE"),
    ]:
        add(
            "LAYER",
            json.dumps(["LAYER", n]),
            use=True,
            locked=False,
            layerType=t,
            layerName=str(n),
        )
    for i, (n, h) in enumerate([(5, 0.5), (1, 1), (360, 60), (2, 1), (6, 0.5)]):
        add("LAYER_PHYS", json.dumps(["LAYER_PHYS", n]), zIndex=i, thickness=h)
    add("POLY", "outline", layerId=11, path=["R", 0, 0, 500, 300, 0, 0], width=1)
    add(
        "COMPONENT",
        "c",
        x=100,
        y=-60,
        angle=37,
        layerId=2,
        locked=False,
        attrs={"3D Model": "my-part"},
    )
    for id_, key, value in [("a", "Footprint", "F"), ("b", "Designator", "R8")]:
        add("ATTR", id_, parentId="c", key=key, value=value)
    for pin, key in enumerate("pq", start=1):
        add("PAD_NET", json.dumps(["PAD_NET", "c", str(pin), key]), padNet="n")
    add("DOCHEAD", "H", docType="FOOTPRINT", uuid="F")
    add("META", "M", title="R")
    for key, pin, x in [("p", "1", 10), ("q", "2", -10)]:
        add(
            "PAD",
            key,
            layerId=1,
            centerX=x,
            centerY=0,
            num=pin,
            padAngle=0,
            plated=False,
            hole=None,
            specialPad=[],
            defaultPad={"padType": "RECT", "width": 9, "height": 11},
        )
    file = manifest.parent / "a.epcb2"
    with file.open("a") as handle:
        handle.write("\n" + "\n".join(rows))
    return file


def test_assembly_art_invalidation_and_publication(command, manifest, tmp_path):
    pcb = _seed(manifest)
    original = pcb.read_bytes()
    obj = tmp_path / "M.obj"
    obj.write_text(
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n"
    )
    models = tmp_path / "map.json"

    def bind():
        models.write_text(
            json.dumps(
                {
                    "my-part": {
                        "file": "M.obj",
                        "sha256": hashlib.sha256(obj.read_bytes()).hexdigest(),
                    }
                }
            )
        )

    bind()
    cache = tmp_path / "cache"

    def render(dest, *extra, status=0, side="bottom"):
        data = run(
            command,
            "toon",
            manifest,
            "--models",
            models,
            "--cache-dir",
            cache,
            "--assembly",
            "--side",
            side,
            "-o",
            tmp_path / dest,
            *extra,
            status=status,
        )
        if status == 0:
            report = json.loads(data)
            assert report == json.loads((tmp_path / dest / "manifest.json").read_text())
            return report["runs"][0]["cache"][0]

    first = render("cold", "--require-models")
    assert first["status"] == "miss"
    cold = tmp_path / "cold/views/bottom.svg"
    before = cold.read_bytes()
    parse(cold)
    assert (
        b'data-kind="projection"' in before
        and b"#1D4F91" in before
        and b'data-label="R8"' in before
    )
    assert render("hot") == {**first, "status": "hit"}
    assert (tmp_path / "hot/views/bottom.svg").read_bytes() == before
    assert render("other", side="top")["key"] != first["key"]
    assert render("font", "--font", "Newstroke Mono")["key"] != first["key"]
    plan = tmp_path / "pilot.json"
    plan.write_text('{"name":"pilot","parts":{"R8":{"fit":"dnp"}}}')
    assert render("alt", "--variant", plan)["key"] != first["key"]
    omitted = tmp_path / "alt/pilot/views/bottom.svg"
    assert (
        b'data-kind="projection"' not in omitted.read_bytes()
        and b'data-label="R8"' not in omitted.read_bytes()
    )
    entry = cache / (first["key"] + ".faces")
    entry.write_text("<script/>")
    assert render("repair")["status"] == "corrupt"
    assert (tmp_path / "repair/views/bottom.svg").read_bytes() == before
    obj.write_text(obj.read_text().replace("v 1 0 0", "v 2 0 0"))
    render("stale", status=1)
    assert not (tmp_path / "stale").exists()
    bind()
    assert render("changed")["key"] != first["key"]
    render("cold", status=1)
    render("bad", "--footprint", "R8", side="top", status=1)
    assert cold.read_bytes() == before and pcb.read_bytes() == original


def test_view_errors_and_configuration(command, manifest, tmp_path):
    _seed(manifest)
    new = tmp_path / "output"

    def fail(*args, status=1):
        run(command, "toon", manifest, "-o", new, *args, status=status)
        assert not new.exists()

    fail("--workers", "65", status=2)
    fail("--theme", "saved", "--soldermask-color", "auto", status=2)
    fail("--cache-dir", manifest.parent / "unsafe")
    fail("--timings", new / "report.json")
    fail("--all-variants")
    fail("--require-models", "--embedded-only")
    cfg = tmp_path / "views.json"
    data = json.loads(run(command, "toon", "--theme", "white", "--write-config", cfg))
    assert data["global"]["styles"]["TOP_SILK"]["color"] == "#000000"
    data["views"][0]["mirror"] = 1
    cfg.write_text(json.dumps(data))
    fail("--config", cfg)
    run(
        command,
        "pcb-svg",
        manifest,
        "--layers",
        "PIN1_BOTTOM,ASSEMBLY_HLR_BOTTOM",
        "--no-cache",
        "-o",
        new,
    )
    assert b'data-pin="1"' in (new / "layers/PIN1_BOTTOM.svg").read_bytes()
    assert (
        b'data-kind="fallback"' in (new / "layers/ASSEMBLY_HLR_BOTTOM.svg").read_bytes()
    )
