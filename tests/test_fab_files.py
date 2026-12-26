"""Generated FabView, real Gerbonara parser, independent revision and receipt gates."""

import json
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from easyeda_powertoys import EasyEDAError, native
from easyeda_powertoys.artwork import gerber_geometry
from easyeda_powertoys.fab import FabView, Item
from easyeda_powertoys.fab.films import artwork_layers, write_excellon, write_gerber
from easyeda_powertoys.fab.ipc2581 import NS, read_ipc2581, write_ipc2581
from easyeda_powertoys.fab.paths import aperture
from easyeda_powertoys.stackup import Stackup
from gerbonara import ExcellonFile, GerberFile
from test_fab_view import artwork


def test_analytic_gerbers_and_slots():
    view = FabView.from_records(*artwork())
    layer = artwork_layers(view, (1, 2))[0]
    x2 = write_gerber(view, layer, origin=view.origin)
    assert "%MOMM*%" in x2 and "G02*" in x2 and "%TO.P,J1,P*%" in x2
    assert "X0Y-1270000D02" in x2
    film = GerberFile.from_string(x2)
    assert film.file_attrs[".FileFunction"] == ("Copper", "L1", "Top")
    legacy = write_gerber(view, layer, x2=False, origin=view.origin)
    assert not any(token in legacy for token in ("%TF", "%TO", "%TA", "%TD"))
    assert gerber_geometry(film).equals(gerber_geometry(GerberFile.from_string(legacy)))
    files = write_excellon(view)
    assert list(files) == ["NPTH"]
    assert "G85" in files["NPTH"]
    (slot,) = ExcellonFile.from_string(files["NPTH"]).objects
    assert slot.aperture.plated is False
    assert slot.aperture.diameter == pytest.approx(0.1016)
    assert abs(slot.y2 - slot.y1) == pytest.approx(0.1524)


def test_dark_island_drawn_after_clear_window():
    view = FabView.from_records(*artwork())
    layer = artwork_layers(view, (1, 2))[0]

    def circle(size):
        return aperture(0, 0, size, size, 0, "ROUND")

    view.layers["TOP"] = [
        Item("island", "pad_land", (circle(1),)),
        Item("pour", "pour", (circle(5), circle(3))),
    ]
    gerber = write_gerber(view, layer)
    assert "%LPC*%" in gerber and "%LPD*%" in gerber.split("%LPC*%")[1]
    image = gerber_geometry(GerberFile.from_string(gerber))
    from shapely import Point

    assert image.contains(Point(0, 0))
    assert not image.contains(Point(1, 0))
    assert image.contains(Point(2, 0))
    del view.layers["BOTTOM"]
    with pytest.raises(ValueError, match="Missing copper"):
        artwork_layers(view, (1, 2))


def test_ipc_b_layers_slots_and_revision():
    view = FabView.from_records(*artwork())
    stack = Stackup((1, 2), ("TOP", "BOTTOM"), (0.035, 0.035), (0.93,), "LAYER_PHYS")
    data = write_ipc2581(view, stack, [], 0)
    root = read_ipc2581(data)
    assert root.find(".//SlotCavity", {"": NS}).get("platingStatus") == "NONPLATED"
    assert root.find(".//PolyStepCurve", {"": NS}) is not None
    for bad in (
        b"{}",
        b"",
        data.replace(b'revision="B"', b'revision="C"'),
        data.replace(b'<LayerRef name="TOP" />', b""),
        data.replace(b"MILLIMETER", b"INCH"),
    ):
        with pytest.raises(ValueError):
            read_ipc2581(bad)


def test_pro_export_refuses_different_project_before_invoking_bridge(
    tmp_path, monkeypatch
):
    root = tmp_path / "board"
    (root / "pcb").mkdir(parents=True)
    path = root / "board.eprj3"
    path.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"B": {"title": "Board", "uuid": "B"}},
                    "pcbs": {"P": {"board": "B", "uuid": "P"}},
                }
            }
        )
    )
    pcb = root / "pcb" / "one.epcb2"
    pcb.write_text('{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"P"}|')
    check = tmp_path / "check.json"
    check.write_text(
        json.dumps(
            native.seal(
                {
                    "schema": "native-check/2",
                    "summary": {"status": "passed", "pcb_drc": 0},
                    "report": {
                        "project": "prior",
                        "board": "Board",
                        "pcb": "P",
                        "project_sha256": native.project_digest(path),
                        "design_sha256": native.design_digest(
                            native.read_documents(pcb)
                        ),
                    },
                }
            )
        )
    )
    monkeypatch.setattr(
        native, "compare_connections", lambda report: {"differences": []}
    )
    monkeypatch.setattr(
        native, "_closed_project", lambda *args, **kwargs: nullcontext("owned")
    )
    client = SimpleNamespace(
        _desktop=SimpleNamespace(call=lambda *a: {"mode": "HALF_OFFLINE"}),
        inspect_project=lambda session: {"project": {"uuid": "different"}},
    )
    with pytest.raises(EasyEDAError, match="different project"):
        native.export_native(client, path, check, tmp_path / "out")
    assert not (tmp_path / "out").exists()
