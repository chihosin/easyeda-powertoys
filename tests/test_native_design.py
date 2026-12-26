"""Synthetic Pro records exercise source planning, independent checks and path measurement."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from easyeda_powertoys import Client, EasyEDAError
from easyeda_powertoys.native import (
    check_project,
    compare_connections,
    encode_documents,
    examine,
    groups,
    parse_documents,
)


def test_no_optional_program(monkeypatch):
    client = Client.__new__(Client)
    client._desktop = SimpleNamespace(
        connection=lambda: {"connected": True, "versionMatch": True},
        call=lambda *args: {"mode": "HALF_OFFLINE"},
        help="",
        path="desktop",
        product="Pro",
        edition="mainland",
        version="4",
    )
    monkeypatch.setattr(
        "easyeda_powertoys.client.freerouting_info", lambda *_: pytest.fail("probe")
    )
    assert client.doctor(native_only=True)["freerouting"] == {"status": "skipped"}


def test_records_delete_and_preserve_unknown():
    doc = [
        ({"type": "DOCHEAD"}, {"uuid": "u"}),
        ({"type": "A", "id": "1"}, {"text": "⚡Ω||Test✓|"}),
        ({"type": "B", "id": "1"}, {}),
    ]
    text = encode_documents({"u": doc})
    assert parse_documents(text + '{"type":"B","id":"1"}||\n') == {"u": doc[:2]}
    for broken in [text + text, "", text + "broken", text + '{"type":"X"}||[]|']:
        with pytest.raises(ValueError):
            parse_documents(broken)


def test_page_coverage_and_pin_identity():
    props = {
        "Device": "Q",
        "Footprint": "fp",
        "Designator": "R1",
        "Add into BOM": "no",
        "Convert to PCB": "yes",
    }
    part = {
        "props": props,
        "pinInfoMap": {
            str(i): {"net": n} for i, n in enumerate(["A", "A", "B", ""], 1)
        },
    }
    report = {
        "components": [
            {
                "Designator": "R1",
                "UniqueId": "u",
                "Footprint": {"uuid": "fp"},
                "pads": [
                    {"PadNumber": p, "Net": d["net"]}
                    for p, d in part["pinInfoMap"].items()
                ],
            }
        ],
        "pcbNetlist": {"components": {"u": part}},
        "sheets": {},
    }
    for page in ["a", "b"]:
        report["sheets"][page] = {"netlist": deepcopy(report["pcbNetlist"])}
    assert not compare_connections(report)["differences"]
    remote = report["sheets"]["b"]["netlist"]["components"]["u"]
    remote["pinInfoMap"]["3"]["net"] = "C"
    assert not compare_connections(report)["differences"]
    remote["pinInfoMap"]["4"]["net"] = "D"
    assert ["b", "missing pins or NC assignment"] in compare_connections(report)[
        "differences"
    ]
    remote["pinInfoMap"]["1"]["net"] = "C"
    remote["props"]["Add into BOM"] = "yes"
    errors = compare_connections(report)["differences"]
    assert ["b", "pin groups"] in errors and ["b", "R1", "Add into BOM"] in errors
    assert len(groups({("X", "1"): "", ("X", "2"): ""})) == 2


def test_manifest_ownership_before_open(tmp_path):
    f = tmp_path / "p.eprj3"
    f.write_text(
        json.dumps(
            {"profile": {"boards": {"x": {"uuid": "x"}}, "pcbs": {"y": {"board": "z"}}}}
        )
    )
    with pytest.raises(ValueError, match="Unlinked"):
        examine(None, f)
    pytest.importorskip("shapely")
    with pytest.raises(EasyEDAError, match="unused"):
        check_project(None, f, tmp_path / "result")


@pytest.fixture
def design():
    pytest.importorskip("shapely")
    from easyeda_powertoys.design import MIL, Design

    pcb = [({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "p"})]
    lib = [({"type": "DOCHEAD"}, {"docType": "FOOTPRINT", "uuid": "f"})]
    pcb.append(
        (
            {"type": "COMPONENT", "id": "owner"},
            {"layerId": 1, "x": 0, "y": 0, "angle": 0, "locked": False},
        )
    )
    for k, v in [("Designator", "R1"), ("Footprint", "f")]:
        pcb.append(
            (
                {"type": "ATTR", "id": k},
                {
                    "parentId": "owner",
                    "key": k,
                    "value": v,
                    "valueVisible": False,
                    "keyVisible": False,
                },
            )
        )
    pcb.append(
        (
            {"type": "PAD_NET", "id": json.dumps(["PAD_NET", "owner", "1", "pad"])},
            {"padNet": "N"},
        )
    )
    lib.append(
        (
            {"type": "PAD", "id": "pad"},
            {
                "layerId": 1,
                "num": "1",
                "centerX": 1 / MIL,
                "centerY": 0,
                "padAngle": 0,
                "specialPad": [],
                "padOffsetX": 0,
                "padOffsetY": 0,
                "plated": False,
                "hole": {"width": 0},
                "defaultPad": {"padType": "RECT", "width": 1 / MIL, "height": 2 / MIL},
                "topSolderExpansion": 0,
                "bottomSolderExpansion": 0,
            },
        )
    )
    return Design({"p": pcb, "f": lib})


def test_allowlist_and_transform(design):
    with pytest.raises(ValueError, match="allowlist"):
        design.place({"R1": (3, 4, 90)}, movable=set())
    assert design.pose("R1") == (0, 0, 0)
    design.place({"R1": (3, 4, 90)}, movable={"R1"})
    (pad,) = design.pads()
    assert pad.center == pytest.approx((3, 3))
    assert pad.copper.bounds == pytest.approx((2, 2.5, 4, 3.5))
    design.parts["R1"][1]["locked"] = True
    with pytest.raises(ValueError, match="Locked"):
        design.place({"R1": (0, 0, 0)}, movable={"R1"})


def test_scoped_removal_and_stale_fill(design):
    from easyeda_powertoys.copper import CopperBoard
    from easyeda_powertoys.design import records

    design.trace("N", 1, 0.2, [(0, 0), (2, 2), (5, 2)])
    design.via("N", 5, 2, 0.5, 0.3)
    with pytest.raises(ValueError, match="routing"):
        design.place({"R1": (0, 0, 0)}, movable={"R1"})
    ids = {h["id"] for h, _ in records(design.doc, "LINE")}
    with pytest.raises(ValueError):
        design.remove_routes(ids, allowed_nets={"GND"})
    assert len(records(design.doc, "LINE")) == 2
    design.remove_routes(ids, allowed_nets={"N"})
    assert not records(design.doc, "LINE") and len(records(design.doc, "VIA")) == 1
    pts = [(0, 0), (1, 0), (1, 1), (0, 1)]
    design.pour("N", 2, pts, "plane", 1, 0.16)
    design.prohibit(1, pts, ["TRACK"])
    assert design.keepouts()[0][3].area == pytest.approx(1)
    with pytest.raises(ValueError, match="repour"):
        CopperBoard.from_design(design, [])
    from easyeda_powertoys.design import Design

    reopened = Design(design.docs)
    reopened.doc.append(({"type": "POURED"}, {}))
    reopened.trace("N", 1, 0.2, [(0, 0), (2, 2)])
    assert reopened.needs_repour and not records(reopened.doc, "POURED")
    with pytest.raises(ValueError):
        reopened.via("N", 0, 0, 0.2, 0.25)
    with pytest.raises(ValueError):
        reopened.trace("N", 2, 0.2, [(0, 0), (0, 0)])
    with pytest.raises(ValueError):
        reopened.prohibit(1, pts, ["UNKNOWN"])


def test_arcs_polygons_and_pour_holes():
    pytest.importorskip("shapely")
    from easyeda_powertoys.design import MIL, path_points, poured_shapes, shape

    arc = path_points([0, 0, "ARC", 180, 100, 0])
    assert max(abs(y) for x, y in arc) == pytest.approx(50 * MIL, abs=0.005)
    outer = [0, 0, "L", 10, 0, 10, 10, 0, 10, 0, 0]
    inner = [2, 2, "L", 2, 8, 8, 8, 8, 2, 2, 2]
    data = [
        {
            "Layer": 1,
            "PourPrimitiveId": "g",
            "fills": [{"fill": True, "width": 0, "path": [outer, inner]}],
        }
    ]
    assert poured_shapes(data)[1, "g"].area == pytest.approx(64 * (10 * MIL) ** 2)
    drawn = poured_shapes(data, fineness_mil={(1, "g"): 6})[1, "g"]
    assert drawn.bounds == pytest.approx((-3 * MIL, -103 * MIL, 103 * MIL, 3 * MIL))
    assert drawn.interiors[0].bounds == pytest.approx(
        (23 * MIL, -77 * MIL, 77 * MIL, -23 * MIL)
    )
    with pytest.raises(ValueError, match="fineness"):
        poured_shapes(data, fineness_mil={(1, "g"): 0})
    assert shape({"padType": "POLYGON", "path": outer}).area == pytest.approx(
        100 * MIL**2
    )
    data[0]["fills"][0]["path"][1] = inner[:-2]
    with pytest.raises(ValueError):
        poured_shapes(data)
    with pytest.raises(ValueError):
        shape({"padType": "RECT", "radius": 101, "width": 10, "height": 10})


def test_path_across_layers_and_audit(design):
    from dataclasses import replace

    from easyeda_powertoys.copper import CopperBoard, Trace, Via
    from easyeda_powertoys.measurements import manufacturing_gaps, trace_path
    from shapely import box

    (p,) = design.pads()
    q = replace(
        p,
        ref="R2",
        layers=(2,),
        center=(3, 2),
        copper=box(2.8, 1.8, 3.2, 2.2),
        opening=box(2.8, 1.8, 3.2, 2.2),
    )
    board = CopperBoard(
        [p, q],
        [Trace("N", 1, 0.2, (1, 0), (4, 0)), Trace("N", 2, 0.2, (3, 0), (3, 2))],
        [],
        [],
        box(-2, -2, 6, 6),
    )

    def path():
        return trace_path(board, ("R1", "1"), ("R2", "1"), via_length=1)

    assert path() is None and board.audit()["disconnected"]
    board.vias.append(Via("N", (3, 0), 0.5, 0.3))
    assert path()["estimated"] == 5 and path()["vias"] == 1
    result = board.audit()
    assert not result["disconnected"] and len(result["open_ends"]) == 1
    board.zones.append(("N", 2, box(4, 4, 5, 5)))
    board.traces.append(Trace("M", 1, 0.25, (2, -1), (2, 1)))
    assert board.audit()["shorts"] and board.audit()["isolated_fills"]
    assert manufacturing_gaps(board)["edge"][0] == pytest.approx(1 - 0.25 / 2)


def test_anchor_and_named_endpoints(design):
    from easyeda_powertoys.design import records

    assert design.pose_for_pad("R1", "1", (8, 4), 90) == pytest.approx((8, 5, 90))
    design.place({"R1": (8, 5, 90)}, movable={"R1"})
    assert design.pad("R1", "1").center == pytest.approx((8, 4))
    for net, layer, end in [("N", 2, "R1.1"), ("M", 1, "R1.1"), ("N", 1, "R1.2")]:
        with pytest.raises(ValueError):
            design.trace(net, layer, 0.2, [(1, 1), (2, 2), end])
    assert not records(design.doc, "LINE")
    ids = design.trace("N", 1, 0.2, [(1, 1), (2, 2), "R1.1"])
    assert ids == [h["id"] for h, _ in records(design.doc, "LINE")]
    design.remove_routes(ids, allowed_nets={"N"})
    assert not records(design.doc, "LINE")


def test_label_and_area_edits(design):
    from easyeda_powertoys.design import MIL

    r = design.attrs["owner"]["Designator"]
    r.update(layerId=3, x=0, y=0, angle=0, locked=False, mirror=True, valueVisible=True)
    design.silkscreen("Designator", (3, 4), angle=30, height=1, stroke=0.12)
    assert r["mirror"] and (r["x"] * MIL, -r["y"] * MIL, r["angle"]) == pytest.approx(
        (3, 4, 30)
    )
    r["locked"] = True
    with pytest.raises(ValueError):
        design.silkscreen("Designator", (2, 4))
    poly = [(1, 1), (5, 1), (5, 6), (1, 6)]
    z = design.pour("N", 1, poly, "signal", 1, 0.15)
    k = design.prohibit(2, poly, ["TRACK"])
    with pytest.raises(ValueError):
        design.remove_areas({k, z}, allowed_nets={"N"})
    assert len(design.keepouts()) == 1
    design.remove_areas({k, z}, allowed_nets={"N"}, allowed_keepouts={k})
    assert not design.keepouts()


def test_shared_fabrication_edits(design):
    from easyeda_powertoys.design import MIL, records
    from easyeda_powertoys.fabrication import edit_pad, paste_contours, silk_path

    lib = design.parts["R1"][2]
    pad = records(lib, "PAD")[0][1]
    pad.update(locked=False)
    design.parts["R2"] = ("owner2", {}, lib)
    with pytest.raises(ValueError, match="Shared"):
        edit_pad(design, ["R1"], "1", size=(2, 2))
    refs = {"R1", "R2"}
    edit_pad(
        design,
        refs,
        "1",
        size=(2, 2),
        mask=0.03,
        paste=-0.04,
        connection="DIVERGENCE",
        spokes=(0.2, 0.32, 45),
    )
    assert pad["connectMode"] == "DIVERGENCE"
    assert [
        pad[k] * MIL
        for k in ["bottomSolderExpansion", "topPasteExpansion", "spokeWidth"]
    ] == pytest.approx([0.03, -0.04, 0.32])
    assert pad["defaultPad"]["height"] * MIL == pytest.approx(2)
    for name, l in [("a", 7), ("b", 7), ("z", 3)]:
        lib.append(
            (
                {"type": "POLY", "id": name},
                {
                    "layerId": l,
                    "width": 0,
                    "locked": False,
                    "polyType": "NORMAL",
                    "path": [0, 0, "L", 1, 0, 1, 1, 0, 1, 0, 0],
                },
            )
        )
    with pytest.raises(ValueError):
        paste_contours(design, refs, solid={"a"}, remove={"z"})
    assert len(records(lib, "POLY")) == 3
    paste_contours(design, refs, solid={"a"}, remove={"b"})
    silk_path(design, "z", [(0, 0), (1, 3)], width=0.1, refs=refs)
    assert records(lib, "POLY")[0][1]["path"][-1] * MIL == pytest.approx(-3)
    assert (
        len(records(lib, "POLY")) == 1
        and records(lib, "FILL")[0][1]["fillStyle"] == "SOLID"
    )


def test_process_scoping_and_locked_footprint(design):
    from easyeda_powertoys.candidate import changes
    from easyeda_powertoys.fabrication import process_value

    design.doc.append(({"id": "s", "type": "RULE"}, {"ruleContext": {"dims": [1.0]}}))
    seed = deepcopy(design)
    path = ("ruleContext", "dims", 0)
    with pytest.raises(ValueError, match="Stale"):
        process_value(design, "RULE", "s", path, expected=3.0, value=4.0)
    process_value(design, "RULE", "s", path, expected=1.0, value=4.0)
    assert changes(seed, design)["process"] == [("RULE", "s")]
    design.parts["R1"][2][-1][1]["hole"]["width"] = 4
    with pytest.raises(ValueError, match="pad stack"):
        changes(seed, design)


def test_opt_in_repour_stages_a_clean_copy_without_trusting_orphan_fills(
    tmp_path, monkeypatch, design
):
    from easyeda_powertoys import Project
    from easyeda_powertoys.candidate import save_candidate
    from easyeda_powertoys.design import records
    from easyeda_powertoys.native import project_digest, read_documents

    seed = tmp_path / "seed"
    (seed / "pcb").mkdir(parents=True)
    manifest = seed / "seed.eprj3"
    manifest.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"B": {"uuid": "B", "title": "Board"}},
                    "pcbs": {"p": {"uuid": "p", "board": "B"}},
                }
            }
        )
    )
    design.doc.append(({"type": "POURED", "id": '["POURED","old"]'}, {"pourFill": []}))
    (seed / "pcb/test.epcb2").write_text(encode_documents(design.docs))
    baseline = project_digest(manifest)
    design.trace("N", 1, 0.2, [(1, 0), (2, 0)])
    design.via("N", 2, 0, 0.6, 0.3)
    design.pour("N", 2, [(0, 0), (3, 0), (3, 2), (0, 2)], "plane", 1, 0.16)
    dest = tmp_path / "verified"
    from test_native_session_mode import Host

    host = Host()
    binary = tmp_path / "Pro"
    binary.touch(mode=0o700)
    monkeypatch.setattr("subprocess.run", host.run)
    client = Client(binary)
    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *args: {})

    def save(**kw):
        return save_candidate(
            client, manifest, dest, design, expected_digest=baseline, **kw
        )

    with pytest.raises(ValueError, match="Stale poured data"):
        save()
    assert not dest.exists()
    with pytest.raises(ValueError):
        save(repour=True)
    assert json.loads((dest / "failure.json").read_text())["stage"] == "preflight"
    assert not (dest / "receipt.json").exists()
    staged = Project.read(next((dest / "input").glob("*.eprj3")))
    rows = read_documents(staged.manifest.parent / "pcb/test.epcb2")["p"]
    assert not records(rows, "POURED")
    for kind in ("LINE", "VIA", "POUR"):
        assert records(rows, kind) == records(design.doc, kind)
    assert project_digest(manifest) == baseline and records(design.doc, "POURED")


def test_copy_and_verify_embedded_libraries(tmp_path, monkeypatch, design):
    from easyeda_powertoys.candidate import save_candidate
    from easyeda_powertoys.fabrication import edit_pad
    from easyeda_powertoys.native import read_documents

    seed = tmp_path / "Seed"
    (seed / "pcb").mkdir(parents=True)
    (seed / "sch").mkdir()
    manifest = seed / "Seed.eprj3"
    manifest.write_text('{"name":"Seed"}')
    pad = design.parts["R1"][2][-1][1]
    pad["locked"] = False
    pcb = seed / "pcb/test.epcb2"
    pcb.write_text(encode_documents(design.docs))
    sch = seed / "sch/test.esch2"
    sch.write_text(encode_documents({"f": design.docs["f"]}))
    validated = []
    monkeypatch.setattr(
        "easyeda_powertoys.native.validate_source",
        lambda c, p: validated.append(p.name),
    )
    dest = tmp_path / "new"
    edit_pad(design, {"R1"}, "1", mask=0.045)
    with pytest.raises(ValueError, match="Unapproved"):
        save_candidate(None, manifest, dest, design)
    assert not dest.exists()
    output = save_candidate(None, manifest, dest, design, footprint_refs={"R1"})
    assert output.name == "new.eprj3" and output.exists()
    assert json.loads(output.read_text())["name"] == "new"
    assert validated == ["test.epcb2", "test.esch2"]
    assert (
        read_documents(dest / "sch/test.esch2")["f"]
        == read_documents(dest / "pcb/test.epcb2")["f"]
    )
    assert read_documents(pcb)["f"] != read_documents(dest / "sch/test.esch2")["f"]
    with pytest.raises(ValueError, match="new sibling"):
        save_candidate(None, manifest, dest, design, footprint_refs={"R1"})
    design.doc[-1][1]["padNet"] = "X"
    with pytest.raises(ValueError, match="net assignments"):
        save_candidate(None, manifest, tmp_path / "bad", design, footprint_refs={"R1"})


def test_report_binding_and_stale_export(tmp_path, design):
    from easyeda_powertoys.copper import CopperBoard, reopen_delta
    from easyeda_powertoys.native import export_native, project_digest

    with pytest.raises(ValueError, match="evidence"):
        CopperBoard.from_report(design, {"pcb": "p", "design_sha256": "x"})
    with pytest.raises(ValueError, match="Independent"):
        reopen_delta(design, {"session": "s"}, {"session": "s"})
    folder = tmp_path / "test"
    (folder / "pcb").mkdir(parents=True)
    manifest = folder / "test.eprj3"
    manifest.write_text("{}")
    evidence = tmp_path / "check.json"
    evidence.write_text(
        json.dumps({"report": {"project_sha256": project_digest(manifest)}})
    )
    (folder / "pcb/doc.epcb2").write_text("changed")
    with pytest.raises(EasyEDAError, match="passing"):
        export_native(None, manifest, evidence, tmp_path / "films")
    assert not (tmp_path / "films").exists()


def test_partial_path_and_geometric_queries(design):
    from dataclasses import replace

    from easyeda_powertoys.copper import CopperBoard, Trace, Via
    from easyeda_powertoys.geometry import (
        conflicts,
        envelope,
        features,
        parallel_sections,
        path_traces,
        reference_coverage,
        track_details,
    )
    from easyeda_powertoys.measurements import trace_path
    from shapely import box

    (p,) = design.pads()
    q = replace(
        p, ref="C1", center=(3.0, 2.0), copper=box(2.9, 1.9, 3.1, 2.1), layers=(2,)
    )
    a = Trace("N", 1, 0.4, (1, 0), (4, 0), "a")
    branch = Trace("N", 2, 0.2, (3, 0), (3, 2), "b")
    other = Trace("M", 2, 0.1, (2, -1), (2, 1), "x")
    b = CopperBoard(
        [p, q],
        [a, branch, other],
        [Via("N", (3, 0), 0.45, 0.2)],
        [("G", 2, box(0, -0.1, 5, 0.1))],
        box(0, -4, 5, 5),
    )
    path = trace_path(b, ("R1", "1"), ("C1", "1"), via_length=1.0)
    route = path_traces(b, path)
    assert len(route) == 2 and route[0].b == (3, 0)
    gaps = reference_coverage(b, route, "G")
    assert gaps[1]["missing_area"] > 0.4 and gaps[2]["missing_length"] == 2.0
    assert gaps[1]["missing_length"] == pytest.approx(0.1)
    guard = envelope(route, margin=0.15)
    hits = conflicts([f for f in features(b) if f.net == "M"], guard[1], 2)
    assert len(hits) == 1 and hits[0]["name"] == "x"
    assert not conflicts([f for f in features(b) if f.net == "M"], guard[1], 1)
    with pytest.raises(ValueError):
        reference_coverage(b, [], "G")
    rev = Trace("Q", 1, 0.4, (3, 0.6), (2, 0.6))
    (overlap,) = parallel_sections(route, [rev])
    assert (overlap["gap"], overlap["length"]) == pytest.approx((0.2, 1.0))
    assert not list(parallel_sections(route, [replace(rev, layer=2)]))
    detail = track_details(
        [a, Trace("N", 1, 0.3, (4, 0), (4.1, 0.1))], shorter_than=0.15
    )
    assert detail["segments"][1]["short"] and detail["junctions"][0][
        "angle"
    ] == pytest.approx(135)
    b.traces.append(replace(a, width=0.1))
    with pytest.raises(ValueError, match="ambiguous"):
        path_traces(b, path)


def test_artwork_order_and_bridges(tmp_path):
    pytest.importorskip("gerbonara")
    pytest.importorskip("shapely")
    from zipfile import ZipFile

    from easyeda_powertoys.artwork import aperture_map, film_geometry
    from shapely import box

    def build(name, stroke):
        f = tmp_path / name
        with ZipFile(f, "w") as z:
            z.writestr(
                "Gerber_TopPasteMaskLayer.GTP",
                """G04 Layer: TopPasteMaskLayer*
%FSLAX24Y24*%
%MOMM*%
%ADD10R,3.0X1.0*%
%ADD11R,0.2X2.0*%
%ADD12C,0.1*%
D10*
X020000Y010000D03*
%LPC*%
D11*
X020000Y010000D03*
%LPD*%
"""
                + stroke
                + "M02*\n",
            )
        return film_geometry(f, "top", "paste")

    pads = {"left": box(0.5, -1.5, 1.9, -0.5), "right": box(2.1, -1.5, 3.5, -0.5)}
    split = aperture_map(build("split.zip", ""), pads)
    assert split["count"] == 2 and split["missing_area"] == pytest.approx(0)
    merged = aperture_map(
        build("merged.zip", "D12*\nX010000Y010000D02*\nX030000Y010000D01*\n"), pads
    )
    assert (
        merged["shared"] == [["left", "right"]]
        and merged["count"] == 1
        and merged["extra_area"] > 0
    )


def test_network_settings_scope(design):
    from easyeda_powertoys.candidate import changes

    key = json.dumps(["NET", "N"])
    design.doc.append(
        (
            {"type": "NET", "id": key},
            {"retLine": True, "equalLengthGroupName": None, "differentialName": None},
        )
    )
    edited = deepcopy(design)
    edited.doc[-1][1].update(equalLengthGroupName="test", differentialName="test")
    assert ("NET", key) in changes(design, edited).get("networks", [])


@pytest.mark.parametrize(
    "offset",
    [0, 1],
)
def test_drill_cuts_conductor(offset):
    pytest.importorskip("shapely")
    from easyeda_powertoys.copper import CopperBoard, Trace
    from easyeda_powertoys.design import Pad
    from shapely import Point, Polygon, box

    pads = []
    for name, x in [("A", 0), ("B", 4)]:
        land = Point(x, 0).buffer(0.25)
        pads.append(Pad(name, "1", "N", (1,), (x, 0), land, land, Polygon(), False))
    hole = Point(2, offset).buffer(0.4)
    pads.append(Pad("H", "", "", (1, 2), (2, offset), hole, hole, hole, False))
    board = CopperBoard(
        pads, [Trace("N", 1, 0.2, (0, 0), (4, 0))], [], [], box(-1, -1, 5, 2)
    )
    assert ("N" in board.audit()["disconnected"]) == (offset == 0)


def test_plated_slot_and_cutouts(design):
    from dataclasses import replace

    from easyeda_powertoys.copper import CopperBoard, Trace
    from easyeda_powertoys.measurements import metal
    from shapely import box

    (p,) = design.pads()
    slot = replace(p, layers=(1, 2), hole=box(0.8, -0.6, 1.2, 0.6), plated=True)
    board = CopperBoard(
        [slot],
        [Trace("N", 1, 0.2, (0, 0), (1, 0)), Trace("N", 2, 0.2, (1, 0), (2, 0))],
        [],
        [],
        box(-1, -2, 3, 2),
    )
    assert not board.audit()["disconnected"]
    board.pads = [replace(slot, plated=False)]
    board.traces[1] = replace(board.traces[1], layer=1)
    assert board.audit()["disconnected"]
    board.pads = []
    assert not board.audit()["disconnected"]
    board.edge = board.edge.difference(slot.hole)
    assert board.audit()["disconnected"] and len(metal(board, "N", 1).geoms) == 2
    board.edge = box(-1, -2, 3, 2)
    board.zones = [("M", 1, box(1, 0.1, 2, 0.3))]
    assert board.audit()["shorts"]
    board.zones = [("M", 2, box(1, 0.1, 2, 0.3))]
    assert not board.audit()["shorts"] and board.audit()["isolated_fills"]
    board.traces = []
    board.zones = [("N", 1, box(0, 0, 1, 1)), ("N", 1, box(1, 1, 2, 2))]
    assert board.audit()["point_contacts"] and board.audit()["disconnected"]


def test_flip_arc_and_layers(design):
    import math

    from easyeda_powertoys.design import MIL, arc_length, records, route_points

    local = design.parts["R1"][2][-1][1]
    local["centerY"] = 0.4 / MIL
    local["layerId"] = 12
    local["specialPad"] = [
        {
            "startLayer": 1,
            "endLayer": 1,
            "pad": {"padType": "RECT", "width": 2 / MIL, "height": 2 / MIL},
        }
    ]
    design.place({"R1": (-2, -3, 37)}, movable={"R1"})
    orig = design.pad("R1", "1")
    assert orig.land(1).area == pytest.approx(4)
    with pytest.raises(ValueError):
        design.flip("R1", movable=[])
    design.flip("R1", movable={"R1"})
    assert design.pad("R1", "1").land(2).area == pytest.approx(4)
    design.flip("R1", movable={"R1"})
    assert orig.center == pytest.approx(design.pad("R1", "1").center)
    with pytest.raises(ValueError):
        design.arc("N", 1, 0.2, (0, 0), (1, 1), 360)
    design.arc("N", 1, 0.2, (1, 0), (0, -1), 90)
    _, arc = records(design.doc, "ARC")[0]
    assert arc_length(arc) == pytest.approx(math.pi / 2)
    assert all(abs(math.hypot(x, y) - 1) < 1e-8 for x, y in route_points(arc))


def test_move_after_disconnect(design):
    ids = design.trace("N", 1, 0.2, ["R1.1", (6, 0)])
    design.trace("N", 1, 0.2, [(7, 3), (10, 3)])
    with pytest.raises(ValueError, match="incident"):
        design.relocate("R1", (4, 0, 0), movable={"R1"})
    assert set(ids) == design.attached("R1")
    design.remove_routes(ids, allowed_nets={"N"})
    design.relocate("R1", (4, 0, 0), movable={"R1"})
    assert design.pad("R1", "1").center == pytest.approx((5, 0))


def test_protect_graphics_and_raw_pose(design):
    from copy import deepcopy

    from easyeda_powertoys.candidate import changes

    changed = deepcopy(design)
    changed.parts["R1"][1]["angle"] += 360
    assert changes(design, changed)["moved"] == ["R1"]
    changed.doc.append(({"type": "FILL", "id": "hidden"}, {"layerId": 1}))
    with pytest.raises(ValueError, match="Non-silk"):
        changes(design, changed)


def test_standalone_npth_flash_is_not_a_conductor():
    pytest.importorskip("shapely")
    from easyeda_powertoys.copper import CopperBoard
    from easyeda_powertoys.design import Design
    from easyeda_powertoys.geometry import features

    pad = {
        "num": "mount",
        "layerId": 12,
        "plated": False,
        "centerX": 200,
        "centerY": -200,
        "padAngle": 0,
        "relativeAngle": 0,
        "padOffsetX": 0,
        "padOffsetY": 0,
        "hole": {"holeType": "ROUND", "width": 100, "height": 100},
        "defaultPad": {"padType": "ELLIPSE", "width": 100, "height": 100},
        "specialPad": [],
    }
    doc = [
        ({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "P"}),
        ({"type": "POLY"}, {"layerId": 11, "path": ["R", 0, 0, 500, 500, 0, 0]}),
        ({"type": "PAD", "id": "mount"}, pad),
    ]
    board = CopperBoard.from_design(Design({"P": doc}), [])
    (mount,) = board.pads
    for layer in (1, 2):
        assert mount.land(layer).bounds == pytest.approx((3.81, 3.81, 6.35, 6.35))
    assert [item.kind for item in features(board)] == ["hole"]
    assert list(board.conductors()) == []
    for change in (
        {"padOffsetX": 20},
        {"defaultPad": {"padType": "ELLIPSE", "width": 80, "height": 80}},
        {"specialPad": [{"startLayer": 1, "endLayer": 1, "pad": pad["defaultPad"]}]},
    ):
        doc[-1] = (doc[-1][0], pad | change)
        (unknown,) = CopperBoard.from_design(Design({"P": doc}), []).pads
        assert unknown.land(1).is_empty
        assert not unknown.hole.is_empty


def test_round_land_is_circular_and_requires_equal_dimensions():
    import math

    from easyeda_powertoys.design import MIL, shape

    radius = 25 * MIL
    circle = shape({"padType": "ROUND", "width": 50, "height": 50})
    assert circle.bounds == pytest.approx((-radius, -radius, radius, radius))
    assert circle.area == pytest.approx(math.pi * radius**2, rel=0.0002)
    with pytest.raises(ValueError):
        shape({"padType": "ROUND", "width": 50, "height": 30})


def test_new_silk_does_not_discard_poured_copper(design):
    from easyeda_powertoys.design import MIL, Design, records

    design.doc.extend(
        [({"type": "POUR", "id": "p1"}, {}), ({"type": "POURED", "id": "c1"}, {})]
    )
    design = Design(design.docs)
    uid = design.add_silk_text("1", (2, 3), layer=4, height=1, stroke=0.13, angle=-90)
    assert not design.needs_repour and records(design.doc, "POURED")
    h, text = records(Design(design.docs).doc, "STRING")[0]
    assert h["id"] == uid and ("STRING", uid) in design.authorized
    assert text["text"] == "1" and text["mirror"] and text["layerId"] == 4
    assert text["angle"] == 270 and text["origin"] == "CENTER_MIDDLE"
    assert (
        text["x"],
        text["y"],
        text["fontSize"],
        text["strokeWidth"],
    ) == pytest.approx((2 / MIL, -3 / MIL, 1 / MIL, 0.13 / MIL))
    design.silkscreen(uid, position=(1, 2))
    assert records(design.doc, "STRING")[0][1]["x"] == pytest.approx(1 / MIL)


def test_silk_rejects_invalid_operations_without_changes(design):
    original = design.fork()
    for text, opts in [
        ("", {}),
        ("bad\ntext", {}),
        ("x", {"height": 0}),
        ("x", {"angle": float("nan")}),
        ("x", {"stroke": -1}),
        ("x", {"origin": "wrong"}),
        ("x", {"layer": 1}),
        ("x", {"font_family": "missing-font"}),
    ]:
        with pytest.raises(ValueError):
            design.add_silk_text(text, (1, 2), **opts)
        assert (
            design.docs == original.docs
            and design.ticket == original.ticket
            and not design.authorized
        )
    design.doc.append(
        ({"type": "LAYER", "id": '["LAYER",3]'}, {"layerId": 3, "locked": True})
    )
    with pytest.raises(ValueError, match="Locked"):
        design.add_silk_text("1", (1, 2))


def test_keepout_width_lock_and_pour_policy(design):
    from easyeda_powertoys.design import MIL, records

    pts = [(0, 0), (2, 0), (2, 3)]
    before = design.fork()
    for opts in [{"width": 0}, {"width": float("inf")}, {"locked": "false"}]:
        with pytest.raises(ValueError):
            design.prohibit(1, pts, ["TRACK"], **opts)
    assert design.docs == before.docs
    uid = design.prohibit(
        2, pts, iter(["VIA", "TRACK"]), locked=True, name="RF", width=0.1
    )
    with pytest.raises(ValueError):
        design.remove_areas([uid], allowed_nets=set(), allowed_keepouts=[uid])
    design.prohibit(1, pts, ["COPPER"])
    a, b = records(design.doc, "REGION")
    assert a[1]["locked"] and a[1]["width"] * MIL == pytest.approx(0.1)
    assert a[1]["name"] == "RF" and a[1]["prohibitType"] == ["VIA", "TRACK"]
    assert b[1]["width"] == pytest.approx(0.2)
    design.pour("N", 1, pts, "top", 1, 0.15, keep_islands=True)
    assert records(design.doc, "POUR")[0][1]["keepIsland"] is True


def test_priority_to_native_order():
    from easyeda_powertoys.design import pour_orders

    assert pour_orders(iter([0, 5, 0, 4])) == {5: 1, 4: 2, 0: 3}
    assert pour_orders([]) == {}
    for bad in (-1, 2.5, True, "1"):
        with pytest.raises(ValueError):
            pour_orders([1, bad])


def test_silk_rejects_disabled_layer_with_spaced_id(design):
    design.doc.append(({"type": "LAYER", "id": '["LAYER", 4]'}, {"use": False}))
    with pytest.raises(ValueError, match="disabled"):
        design.add_silk_text("D1", (1, 2), layer=4)


@pytest.mark.parametrize("reverse", [True, False])
def test_connected_move_keeps_anchor_width_identity_and_fork(design, reverse):
    from easyeda_powertoys.design import records, route_points

    coords = ["R1.1", (5, 0)]
    (uid,) = design.trace("N", 1, 0.21, coords[::-1] if reverse else coords)
    design.pour("N", 1, [(0, 0), (5, 2), (1, 2)], "N", 2, 0.15)
    original = design.fork()
    candidate = design.reconnected(
        "R1", (1, 1, 90), movable={"R1"}, allowed_nets={"N"}, primitives={uid}
    )
    assert design.docs == original.docs and design.pose("R1") == (0, 0, 0)
    assert candidate.pose("R1") == (1, 1, 90)
    (line,) = records(candidate.doc, "LINE")
    assert candidate.attached("R1") == {uid} and candidate.needs_repour
    assert line[0]["id"] == uid
    points = route_points(line[1])
    assert points[int(reverse)] == pytest.approx((1, 0))
    assert points[int(not reverse)] == pytest.approx((5, 0))
    for key, value in records(design.doc, "LINE")[0][1].items():
        if key not in ("startX", "startY", "endX", "endY"):
            assert line[1][key] == value


def test_connected_move_guard_and_recovery(design):
    from easyeda_powertoys.design import records

    (uid,) = design.trace("N", 1, 0.2, [(1, 0), (5, 0)])
    plan = {"movable": {"R1"}, "allowed_nets": {"N"}, "primitives": {uid}}
    original = design.fork()
    for bad in [
        {"movable": set()},
        {"allowed_nets": set()},
        {"primitives": {"other"}},
    ]:
        with pytest.raises(ValueError):
            design.reconnected("R1", (0, 1, 0), **(plan | bad))
        assert design.docs == original.docs
    with pytest.raises(ValueError):
        design.reconnected("R1", (4, 0, 0), **plan)
    row = records(design.doc, "LINE")[0][1]
    row["locked"] = True
    with pytest.raises(ValueError):
        design.reconnected("R1", (0, 1, 0), **plan)
    row["locked"] = False
    row["startX"] += 1
    with pytest.raises(ValueError, match="center"):
        design.reconnected("R1", (0, 1, 0), **plan)
    row["startX"] -= 1
    assert design.reconnected("R1", (0, 1, 0), **plan).pose("R1") == (0, 1, 0)
    design.via("N", 1, 0, 0.6, 0.3)
    with pytest.raises(ValueError):
        design.reconnected(
            "R1", (0, 1, 0), **(plan | {"primitives": design.attached("R1")})
        )


def test_via_keepout_physical_clearance_and_lost_host_rule(design):
    from easyeda_powertoys.design import records

    pts = [(0, 0), (2, 0), (2, 2), (0, 2)]
    area = design.prohibit(12, pts, ["VIA"], locked=True)
    design.prohibit(1, pts, ["COPPER"])
    a = design.via("N", 1, 1, 0.6, 0.3)
    b = design.via("N", 2.3, 1, 0.6, 0.3)
    c = design.via("N", 2.4, 1, 0.6, 0.3)
    lost = design.fork()
    records(lost.doc, "REGION")[0][1]["prohibitType"] = []
    assert not lost.via_keepouts()
    hits = design.via_keepouts()
    assert {(r["id"], r["layer"], r["via"]) for r in hits} == {
        (area, layer, via) for layer in (1, 2) for via in (a, b)
    }
    hits = design.via_keepouts(clearance=0.11)
    assert [r["distance_mm"] for r in hits if r["via"] == c] == pytest.approx(
        [0.1, 0.1]
    )
    for bad in (float("nan"), -0.01):
        with pytest.raises(ValueError):
            design.via_keepouts(clearance=bad)
    records(design.doc, "VIA")[0][1]["isBlind"] = True
    with pytest.raises(ValueError, match="span"):
        design.via_keepouts()


def test_via_prohibition_rejected_before_creating_copy(design, tmp_path):
    from easyeda_powertoys.candidate import save_candidate

    src = tmp_path / "base"
    (src / "pcb").mkdir(parents=True)
    manifest = src / "base.eprj3"
    manifest.write_text('{"name":"base"}')
    (src / "pcb/test.epcb2").write_text(encode_documents(design.docs))
    dest = tmp_path / "blocked"
    design.prohibit(2, [(0, 0), (4, 0), (4, 3), (0, 3)], ["VIA"], locked=True)
    design.via("N", 2, 2, 0.6, 0.3)
    with pytest.raises(ValueError, match="Via in prohibited region"):
        save_candidate(None, manifest, dest, design)
    assert not dest.exists()


def test_unnamed_region_omits_name_like_existing_scripts(design):
    from easyeda_powertoys.design import records

    design.prohibit(1, [(0, 0), (1, 0), (1, 1)], ["COPPER"])
    assert "name" not in records(design.doc, "REGION")[0][1]


def test_delta_rejects_damaged_receipt_before_extracting_inner_report(design):
    from easyeda_powertoys.copper import reopen_delta
    from easyeda_powertoys.native import seal

    envelope = seal({"schema": "native-check/2", "report": {"session": "a"}})
    envelope["report"]["session"] = "b"
    with pytest.raises(ValueError, match="native-check/2"):
        reopen_delta(design, {"session": "b"}, envelope)


def test_courtyard_rotates_mirrors_and_rejects_incomplete_geometry(design):
    from easyeda_powertoys.design import MIL
    from easyeda_powertoys.geometry import courtyard

    _, component, lib = design.parts["R1"]
    component.update(x=10 / MIL, y=-10 / MIL, angle=90)
    with pytest.raises(ValueError):
        courtyard(design, "R1", 76)
    p = {"layerId": 76, "path": ["R", 0, 0, 1 / MIL, 2 / MIL, 0, 0]}
    lib.append(({"type": "POLY", "id": "c"}, p))
    item = courtyard(design, "R1", 76)
    assert (item.name, item.kind, item.layers) == ("R1", "courtyard", (1,))
    assert item.geometry.bounds == pytest.approx((10, 9, 12, 10))
    component["layerId"] = 2
    flipped = courtyard(design, "R1", 76)
    assert flipped.layers == (2,) and flipped.geometry.bounds == pytest.approx(
        (8, 9, 10, 10)
    )
    p["path"] = ["CIRCLE", 0, 0, 0.5 / MIL]
    assert courtyard(design, "R1", 76).geometry.bounds == pytest.approx(
        (9.5, 9.5, 10.5, 10.5)
    )
    p["path"] = [0, 0, "L", 10, 0, 10, 20]
    with pytest.raises(ValueError):
        courtyard(design, "R1", 76)
    with pytest.raises(ValueError):
        courtyard(design, "missing", 76)


def test_native_mirror_flag_explicit_without_resetting_other_labels(design):
    from easyeda_powertoys.design import records

    a = design.add_silk_text("RF", (1, 2), layer=4, mirror=False)
    b = design.add_silk_text("RF", (1, 4), layer=4)
    rows = {h["id"]: r for h, r in records(design.doc, "STRING")}
    assert rows[a]["mirror"] is False and rows[b]["mirror"] is True
    design.silkscreen(b, mirror=False)
    assert rows[b]["mirror"] is False
    with pytest.raises(ValueError):
        design.silkscreen(a, mirror="false")
    with pytest.raises(ValueError):
        design.add_silk_text("RF", (1, 3), layer=4, mirror=1)
    assert rows[a]["mirror"] is False


def test_only_explicit_pcb_only_mechanical_components_may_have_unnumbered_pads():
    props = {
        "Device": "Q",
        "Footprint": "fp",
        "Designator": "R1",
        "Add into BOM": "yes",
        "Convert to PCB": "yes",
    }
    part = {"props": props, "pinInfoMap": {"1": {"net": "N"}}}
    hole = {
        "props": {"Designator": "H1", "Footprint": "mount"},
        "pinInfoMap": {"": {"net": ""}},
    }
    report = {
        "components": [
            {
                "Designator": "R1",
                "UniqueId": "r",
                "Footprint": {"uuid": "fp"},
                "pads": [{"PadNumber": "1", "Net": "N"}],
            },
            {
                "Designator": "H1",
                "UniqueId": "h",
                "Footprint": {"uuid": "mount"},
                "pads": [{"PadNumber": "", "Net": ""}],
            },
        ],
        "pcbNetlist": {"components": {"r": part, "h": hole}},
        "sheets": {
            page: {"netlist": {"components": {"r": deepcopy(part)}}}
            for page in ("a", "b")
        },
    }
    assert compare_connections(report)["differences"] == [
        [page, "component identities"] for page in ("a", "b")
    ]
    report["mechanical"] = ["H1"]
    result = compare_connections(report)
    assert result["differences"] == [] and result["numbered_pins"] == 1
    assert result["mechanical"] == ["H1"] and result["components"] == 2
    for bad in (["R1"], ["H2"], ["H1", "H1"], "H1"):
        with pytest.raises(ValueError):
            compare_connections({**report, "mechanical": bad})
    for number, net in (("1", ""), ("", "N")):
        physical = deepcopy(report)
        physical["components"][1]["pads"] = [{"PadNumber": number, "Net": net}]
        with pytest.raises(ValueError):
            compare_connections(physical)
        pcb = deepcopy(report)
        pcb["pcbNetlist"]["components"]["h"]["pinInfoMap"] = {number: {"net": net}}
        with pytest.raises(ValueError):
            compare_connections(pcb)
    report["sheets"]["b"]["netlist"]["components"]["h"] = {**hole, "pinInfoMap": {}}
    assert ["b", "component identities"] in compare_connections(report)["differences"]
