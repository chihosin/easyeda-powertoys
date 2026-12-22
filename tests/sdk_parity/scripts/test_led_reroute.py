"""Two bottom tracks and a locked connector, in synthetic native coordinates."""

from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import EasyEDADesign
from easyeda_powertoys.eprj3 import compact


def board(folder, *, end_y=200, led_start=50):
    profile = {
        "boards": {"b": {"uuid": "b", "title": "LED"}},
        "pcbs": {"p": {"uuid": "p", "board": "b"}},
    }
    path = folder / "led.eprj3"
    path.write_text(compact({"profile": profile}))
    rows = []

    def row(kind, uid, **body):
        header = {"type": kind, "id": uid, "ticket": len(rows) + 1}
        rows.append(compact(header) + "||" + compact(body) + "|\n")

    row("DOCHEAD", "lib", docType="FOOTPRINT", uuid="lib")
    pins = [("1", "LED_A", 40, "em329"), ("2", "GND", -40, "em328")]
    for pin, _, x, _ in pins:
        row(
            "PAD",
            pin,
            num=pin,
            layerId=1,
            centerX=x,
            centerY=0,
            padAngle=0,
            specialPad=[],
            plated=True,
            hole=None,
            defaultPad={"padType": "RECT", "width": 20, "height": 20},
            topSolderExpansion=1,
            bottomSolderExpansion=1,
        )
    row("DOCHEAD", "p", docType="PCB", uuid="p")
    for i, kind in [(1, "TOP"), (2, "BOTTOM")]:
        row("LAYER", compact(["LAYER", i]), layerType=kind, layerName=kind, use=True)
    for ref, y in [("D1", 200), ("J1", 50)]:
        row("COMPONENT", ref, x=150, y=y, layerId=2, angle=0, locked=ref == "J1")
        for key, value in [("Footprint", "lib"), ("Designator", ref)]:
            row(
                "ATTR",
                ref + key,
                parentId=ref,
                key=key,
                value=value,
                keyVisible=False,
                valueVisible=False,
                locked=False,
            )
        for pin, net, _, _ in pins:
            row("PAD_NET", compact(["PAD_NET", ref, pin, pin]), padNet=net)
    for _, net, x, uid in pins:
        row("NET", compact(["NET", net]))
        row(
            "LINE",
            uid,
            layerId=2,
            netName=net,
            startX=150 + x,
            endX=150 + x,
            startY=led_start if net == "LED_A" else 50,
            endY=end_y,
            width=10,
            locked=False,
        )
    (folder / "board.epcb2").write_text("".join(rows))
    return EasyEDADesign.from_file(path)


@pytest.fixture
def modify():
    return run_path(str(Path(__file__).parents[3] / "examples/led_reroute.py"))[
        "modify"
    ]


def test_reconnects_both_pads_and_preserves_source(tmp_path, modify):
    base = board(tmp_path)
    d = base.fork()
    movable, allowed = modify(d)
    assert movable == {"D1"}
    assert not base.updates()
    assert base.pcb.pad("D1", "1").center == pytest.approx((4.826, -5.08))
    led, jack = d.pcb.footprints
    assert (led.layer, led.at_angle) == ("B.Cu", 0)
    assert jack.locked and jack.at_y == pytest.approx(-1.27)
    lines = d.pcb.segments
    assert len(lines) == 2
    assert allowed == {
        ("LINE", uid) for uid in ["em328", "em329", *(s.uuid for s in lines)]
    }
    for pin, x in [("1", 4.826), ("2", 2.794)]:
        pad = d.pcb.pad("D1", pin)
        assert pad.center == pytest.approx((x, -4.826))
        (s,) = [s for s in lines if s.net.name == pad.net.name]
        assert s.layer == "B.Cu" and s.width == pytest.approx(0.254)
        assert (s.start_x, s.start_y) == pytest.approx((x, -1.27))
        assert (s.end_x, s.end_y) == pytest.approx(pad.center)


def test_rejects_wrong_endpoint_before_detaching(tmp_path, modify):
    d = board(tmp_path, end_y=180)
    with pytest.raises(ValueError):
        modify(d)
    assert not d.updates()


def test_rolls_back_if_second_connection_would_collapse(tmp_path, modify):
    d = board(tmp_path, led_start=190)
    with pytest.raises(ValueError):
        modify(d)
    assert not d.updates()
    assert {s.uuid for s in d.pcb.segments} == {"em328", "em329"}
    assert d.pcb.pad("D1", "1").center == pytest.approx((4.826, -5.08))
