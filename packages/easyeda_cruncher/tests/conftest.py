import json
import sys
from pathlib import Path

import pytest
from easyeda_powertoys import Project


@pytest.fixture
def manifest(tmp_path):
    root = tmp_path / "seed"
    root.mkdir()
    manifest = root / "seed.eprj3"
    profile = {
        "boards": {"board": {"uuid": "board", "title": "A"}},
        "pcbs": {"pcb": {"uuid": "pcb", "board": "board"}},
    }
    manifest.write_text(json.dumps({"profile": profile}))
    (root / "a.epcb2").write_bytes(
        b'{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"pcb"}|\r\n'
        b'{"type":"NET","id":"[\\"NET\\",\\"n\\"]"}||{"retLine":true}|'
    )
    return manifest


@pytest.fixture
def command():
    return Path(sys.executable).with_name("easyeda-cruncher")


@pytest.fixture
def board(manifest):
    path = manifest.parent / "a.epcb2"
    path.write_bytes(
        path.read_bytes()
        + b"""
{"type":"COMPONENT","id":"x"}||{"x":5,"y":10,"layerId":2,"angle":90,"locked":false}|
{"type":"ATTR","id":"xt"}||{"layerId":4,"parentId":"x","key":"Designator","value":"R1","keyVisible":false,"valueVisible":true,"mirror":true,"x":10,"y":0,"angle":90,"locked":false}|
{"type":"ATTR","id":"xf"}||{"layerId":4,"parentId":"x","key":"Footprint","value":"F","keyVisible":false,"valueVisible":false,"locked":false}|
{"type":"DOCHEAD"}||{"docType":"FOOTPRINT","uuid":"F"}|
"""
    )
    return Project.read(manifest)


@pytest.fixture
def fab_board(manifest):
    pcb = manifest.parent / "a.epcb2"
    with pcb.open("w") as f:

        def add(kind, uid=None, **body):
            head = {"type": kind}
            if uid is not None:
                head["id"] = uid
            f.write(json.dumps(head) + "||" + json.dumps(body) + "|\n")

        add("DOCHEAD", uuid="pcb", docType="PCB", updateTime=100000)
        add("CANVAS", "CANVAS", originX=10, originY=-10)
        add("NET", '["NET","n"]', retLine=True)
        for i, (lid, typ) in enumerate(
            [(1, "TOP"), (13, "SUBSTRATE"), (2, "BOTTOM"), (11, "BOARD_OUTLINE")]
        ):
            add(
                "LAYER",
                json.dumps(["LAYER", lid]),
                layerId=lid,
                use=True,
                locked=False,
                layerName=typ,
                layerType=typ,
            )
            if lid != 11:
                add(
                    "LAYER_PHYS", json.dumps(["LAYER_PHYS", lid]), zIndex=i, thickness=1
                )
        add("POLY", "outline", layerId=11, width=1, path=["R", 0, 0, 1000, 500, 0, 0])
        add("COMPONENT", "j", layerId=1, x=200, y=-200, angle=0, locked=False)
        for key, value in (("Designator", "J1"), ("Footprint", "fp"), ("Name", "Jack")):
            add(
                "ATTR",
                key,
                parentId="j",
                key=key,
                value=value,
                keyVisible=False,
                valueVisible=False,
            )
        add("PAD_NET", '["PAD_NET","j","1","a"]', padNet="n")
        add("DOCHEAD", docType="FOOTPRINT", uuid="fp")
        add("META", title="Jack")
        add(
            "PAD",
            "a",
            num="1",
            layerId=12,
            centerX=0,
            centerY=0,
            padAngle=0,
            padOffsetX=0,
            padOffsetY=0,
            relativeAngle=0,
            plated=True,
            defaultPad={"padType": "ROUND", "width": 50, "height": 50},
            specialPad=[],
            hole={"holeType": "ROUND", "width": 20, "height": 20},
        )
    return manifest
