"""Synthetic sheets exercise occurrence semantics, never desktop acceptance."""

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import Stream, compact
from easyeda_powertoys.schematic import Schematic
from easyeda_powertoys.schematic_graph import compare_netlist, connection_key


def line(kind, uid, **data):
    return compact({"type": kind, "id": uid}) + "||" + compact(data) + "|\r\n"


def doc(kind, uid):
    return line("DOCHEAD", "head", docType=kind, uuid=uid)


def attr(owner, key, data):
    return line(
        "ATTR",
        f"{owner}-{key}",
        parentId=owner,
        key=key,
        value=data,
        valueVisible=False,
    )


def component(uid, x, symbol, **props):
    return (
        line(
            "COMPONENT",
            uid,
            x=x,
            y=0,
            partId="1",
            rotation=0,
            isMirror=False,
            yAxisDirection="up",
        )
        + attr(uid, "Symbol", symbol)
        + "".join(attr(uid, k, v) for k, v in props.items())
    )


def symbol(uid, kind, pins):
    data = (
        doc("SYMBOL", uid)
        + line("META", "META", docType=kind)
        + line("PART", "1", title=uid)
    )
    for i, (name, x) in enumerate(pins, 1):
        pin = "p" + str(i)
        data += line("PIN", pin, x=x, y=0, yAxisDirection="up", partId="1")
        data += attr(pin, "Pin Number", str(i)) + attr(pin, "Pin Name", name)
    return data


def wire(key, a, b, label):
    return (
        line("WIRE", key)
        + line(
            "LINE",
            key + "-line",
            lineGroup=key,
            startX=a,
            startY=0,
            endX=b,
            endY=0,
            yAxisDirection="up",
        )
        + attr(key, "NET", label)
    )


FIRST = "sch_$root~a_$child"
SECOND = "sch_$root~b_$child"


def fixture(root, *, fault=None):
    root.mkdir(exist_ok=True)
    profile = {
        "boards": {"board": {"uuid": "board", "title": "board"}},
        "schematics": {"sch": {"uuid": "sch", "name": "top", "board": "board"}},
        "sheets": {
            k: {"uuid": k, "title": "Same", "schematic_uuid": "sch"}
            for k in ("root", "child")
        },
        "pcbs": {"pcb": {"uuid": "pcb", "board": "board"}},
    }
    path = root / "fixture.eprj3"
    path.write_text(compact({"profile": profile}))
    (root / "config.ecfg").write_text(doc("SCH", "sch"))
    top = (
        doc("SCH_PAGE", "root")
        + component("a", 0, "block")
        + component("b", 100, "block")
    )
    top += component("frame", 150, "frame", **{"@Label": "Demo", "Title": "Root"})
    top += line("TEXT", "text", value="${Label} ${Unknown}")
    top += wire("left", 0, 10, "A") + wire("right", 100, 110, "B")
    top += line(
        "BUS",
        "bus",
        busEntry={
            "x": {
                "pointX": 0,
                "pointY": 5,
                "order": 1,
                "rotation": 0,
                "yAxisDirection": "up",
            }
        },
    )
    top += line(
        "LINE", "bus-line", lineGroup="bus", startX=0, startY=5, endX=10, endY=5
    )
    top += attr("bus", "NET", "D[3:0]")
    top += symbol("block", 17, [("IN", 0)]) + symbol("frame", 20, [])
    (root / "root.esch2").write_text(top)

    child = doc("SCH_PAGE", "child") + component("i", 0, "port", Name="IN")
    child += component("g", 50, "flag", Name="GND", **{"Global Net Name": "GND"})
    child += component("r", 20, "res", Designator="R1", Value="1k")
    if fault != "missing_wire":
        child += wire("local", 0, 20, "LOCAL")
    child += wire("ground", 30, 50, "GND") + attr("r-p3", "NO_CONNECT", "yes")
    if fault == "nc":
        child += wire("nc", 40, 55, "OTHER")
    if fault == "lost_line":
        child += line("WIRE", "empty")
    if fault == "alias":
        child += line("ATTR", "alias", parentId="local", key="NET", value="ALIAS")
    child += symbol("port", 19, [("IN", 0)]) + symbol("flag", 18, [("ground", 0)])
    child += symbol("res", 2, [("A", 0), ("B", 10), ("NC", 20)])
    if fault == "duplicate_pin":
        child = child.replace(
            '"key":"Pin Number","value":"2"', '"key":"Pin Number","value":"1"'
        )
    (root / "child.esch2").write_text(child)
    config = doc("CONFIG", "cfg") + line(
        "UNIVERSAL",
        "UNIVERSAL",
        wireMultipleNet=True,
        netLabelCrossPageConnection=False,
    )
    (root / "config.ecfg").write_text(doc("SCH", "sch") + config)
    overlays = pcb = ""
    for group, uid in [("A", FIRST), ("B", SECOND)]:
        overlays += (
            doc("INSTANCE", uid)
            + attr("r", "Unique ID", group)
            + attr("r", "Value", group + "1")
            + attr("r", "Designator", "R1")
        )
        pcb += line("COMPONENT", group, attrs={"Unique ID": group})
        pcb += attr(group, "Footprint", "footprint") + attr(group, "Designator", "R1")
        for n, pad, net in [
            ("1", "a", group),
            ("1", "b", group),
            ("2", "c", "GND"),
            ("3", "d", ""),
        ]:
            if fault == "wrong_net" and pad == "b":
                net = "GND"
            if fault == "lost_pad" and pad == "a":
                continue
            pcb += line("PAD_NET", compact(["PAD_NET", group, n, pad]), padNet=net)
    (root / "instances.eins").write_text(overlays)
    footprint = doc("FOOTPRINT", "footprint")
    for n, pad in zip("1123", "abcd"):
        footprint += line("PAD", pad, num=n)
    (root / "board.epcb2").write_text(doc("PCB", "pcb") + pcb + footprint)
    return path


def test_reused_sheet_ports_and_labels(tmp_path):
    s = Schematic(Project.read(fixture(tmp_path)))
    g = s.graph()
    assert not g["diagnostics"]
    assert g["instances"] == ["sch_$root", FIRST, SECOND]
    assert g["buses"][0]["members"] == ["D3", "D2", "D1", "D0"]
    assert g["buses"][0]["entries"][0]["point"] == [0, 5]
    local = [r for r in g["groups"] if "LOCAL" in r["names"]]
    assert [r["names"] for r in local] == [["A", "IN", "LOCAL"], ["B", "IN", "LOCAL"]]
    assert [r["pins"][0]["instance"] for r in local] == [FIRST, SECOND]
    assert all([p["pad"] for p in r["pins"][0]["pads"]] == ["a", "b"] for r in local)
    (global_net,) = [r for r in g["groups"] if "GND" in r["names"]]
    assert {p["component"] for p in global_net["pins"]} == {"A", "B"}
    assert sum(p["nc"] for r in g["groups"] for p in r["pins"]) == 2
    assert all(p["source"]["document"] == "res" for r in g["groups"] for p in r["pins"])
    assert len(connection_key(g)) == 5


def test_alias_and_title_variable_sources(tmp_path):
    s = Schematic(Project.read(fixture(tmp_path, fault="alias")))
    assert sum("ALIAS" in g["names"] for g in s.graph()["groups"]) == 2
    row = s.variables("sch_$root")["instances"][0]["texts"][0]
    assert row["resolved"] == "Demo ${Unknown}"
    assert row["unresolved"] == ["Unknown"]
    assert row["definitions"]["@Label"]["path"] == "root.esch2"


@pytest.mark.parametrize(
    "fault,code",
    [
        ("missing_wire", "MISSING_WIRE"),
        ("wrong_net", "WRONG_NET"),
        ("lost_pad", "MISSING_PAD_NET"),
        ("duplicate_pin", "DUPLICATE_PIN"),
        ("nc", "NC_CONNECTED"),
    ],
)
def test_reject_unverified_group(tmp_path, fault, code):
    graph = Schematic(Project.read(fixture(tmp_path, fault=fault))).graph()
    assert any(
        d.get("code") == code and d["source"]["line"] for d in graph["diagnostics"]
    )
    with pytest.raises(ValueError, match="Unresolved"):
        connection_key(graph)


def test_empty_group_and_broken_reference(tmp_path):
    s = Schematic(Project.read(fixture(tmp_path, fault="lost_line")))
    with pytest.raises(ValueError, match="Missing LINE"):
        s.graph()
    (tmp_path / "instances.eins").write_text(doc("INSTANCE", "sch_$root~bad_$child"))
    with pytest.raises(ValueError, match="Missing block"):
        Schematic(Project.read(tmp_path / "fixture.eprj3"))


def test_edit_by_instance_in_isolated_copy(tmp_path, monkeypatch):
    source = fixture(tmp_path / "fixture")
    project = Project.read(source)
    schema = Schematic(project)
    edit = schema.edit(expected_digest=project.digest)
    with pytest.raises(ValueError, match="ambiguous"):
        edit.properties(["R1"], values={"Value": "2k"})
    with pytest.raises(ValueError, match="Stale"):
        edit.properties(
            ["R1"], instance=FIRST, values={"Value": "2k"}, expected={"Value": "stale"}
        )
    with pytest.raises(ValueError, match="protected"):
        edit.properties(["R1"], instance=FIRST, values={"Unique ID": "C"})
    edit.properties(
        ["R1"],
        instance=FIRST,
        values={"Value": "2k"},
        expected={"Value": "A1"},
        visible={"Value": True},
    )
    actions = edit.preview()["actions"]
    assert actions[0]["document"] == FIRST
    actions[0]["set"]["value"] = "tamper"
    assert set(edit.updates()) == {"instances.eins"}
    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *args: None)
    new = Project.read(edit.write_copy(tmp_path / "copy", client=None))
    assert connection_key(Schematic(new).graph()) == connection_key(schema.graph())
    changed = new.streams["instances.eins"]
    original = project.streams["instances.eins"]
    assert sum(a != b for a, b in zip(changed.lines, original.lines, strict=True)) == 1
    assert changed.active[SECOND] == original.active[SECOND]
    assert Schematic(new).pages[FIRST].attrs["r"]["Value"].body["value"] == "2k"
    assert Project.read(source).digest == project.digest
    (source.parent / "extra").write_bytes(b"stale")
    with pytest.raises(ValueError, match="Stale"):
        edit.updates()


def test_variable_edits_and_native_match(tmp_path):
    schema = Schematic(Project.read(fixture(tmp_path)))
    edit = schema.edit(expected_digest=schema.project.digest)
    edit.variables(
        instance="sch_$root",
        values={"Label": "new", "Build": "x"},
        titles={"Title": "next"},
    )
    changes = edit.updates()
    assert set(changes) == {"root.esch2"}
    attrs = {
        a.body["key"]: a.body.get("value")
        for a in Stream.parse(changes["root.esch2"]).active["root"]
        if a.key[1] == "ATTR"
    }
    assert (attrs["@Label"], attrs["@Build"], attrs["Title"]) == ("new", "x", "next")
    graph = schema.graph()
    reading = {
        "netlist": {
            "components": {
                uid: {
                    "props": {"Designator": "R1"},
                    "pinInfoMap": {
                        "1": {"net": uid},
                        "2": {"net": "GND"},
                        "3": {"net": ""},
                    },
                }
                for uid in ("A", "B")
            }
        }
    }
    report = {"pcb": "pcb", "sheets": {"child": reading, "root": reading}}
    assert compare_netlist(graph, report)["differences"] == []
    reading["netlist"]["components"]["B"]["pinInfoMap"]["1"]["net"] = "A"
    (difference,) = compare_netlist(graph, report)["differences"]
    assert difference["page"] == "root" and difference["unexpected"]


def test_block_owned_by_ecfg_and_reused_from_second_board(tmp_path):
    profile = {
        "boards": {k: {"uuid": k, "title": k} for k in ("b", "c")},
        "schematics": {
            k: {"uuid": k, "board": v} for k, v in [("sch", "b"), ("module", "c")]
        },
        "sheets": {
            k: {"uuid": k, "title": "P1", "schematic_uuid": v}
            for k, v in [("root", "sch"), ("child", "module")]
        },
    }
    path = tmp_path / "test.eprj3"
    path.write_text(compact({"profile": profile}))
    (tmp_path / "root.ecfg").write_text(doc("SCH", "sch"))
    block = symbol("block", 17, [("PORT", 0)])
    (tmp_path / "module.ecfg").write_text(block + doc("SCH", "module"))
    root = doc("SCH_PAGE", "root") + component("a", 0, "block", Designator="U1")
    root += component("b", 100, "block", Designator="U2")
    (tmp_path / "root.esch2").write_text(block + root)
    child = doc("SCH_PAGE", "child") + component(
        "r",
        0,
        "res",
        Designator="R1",
        Device="dev",
        Value="1k",
        **{"Unique ID": "gge1"},
    )
    child += (
        wire("link", 0, 10, "VCC")
        + symbol("res", 2, [("A", 0), ("B", 10)])
        + doc("DEVICE", "dev")
    )
    (tmp_path / "child.esch2").write_text(child)
    project = Project.read(path)
    with pytest.raises(ValueError, match="Select board"):
        Schematic(project)
    assembly = Schematic(project, "b")
    graph = assembly.graph(include_pcb=False)
    assert graph["instances"] == ["sch_$root", FIRST, SECOND]
    assert [g["names"] for g in graph["groups"]] == [["VCC"], ["VCC"]]
    expected = {
        "root": {
            "netlist": {
                "components": {
                    uid: {
                        "props": {
                            "Designator": ref,
                            "Device": "dev",
                            "Symbol": "res",
                            "Unique ID": uid,
                        },
                        "pinInfoMap": {
                            pin: {"net": uid + "\\VCC"} for pin in ("1", "2")
                        },
                    }
                    for uid, ref in (("new1", "R1$U1"), ("new2", "R1$U2"))
                }
            }
        }
    }
    result = compare_netlist(graph, {"sheets": expected})
    assert result["differences"] == []
    assert result["generated_ids"] == {
        FIRST + "/gge1": "new1",
        SECOND + "/gge1": "new2",
    }
    expected["root"]["netlist"]["components"]["new2"]["props"]["Device"] = "different"
    assert compare_netlist(graph, {"sheets": expected})["differences"]
    template = Schematic(project, "c")
    assert list(template.pages) == ["module_$child"]
    for schematic, instance in [(assembly, FIRST), (template, None)]:
        edit = schematic.edit(expected_digest=project.digest)
        with pytest.raises(ValueError, match="Shared template"):
            edit.properties(["R1"], instance=instance, values={"Value": "2k"})


def test_manifest_settings_are_resolved_without_guessing_precedence(tmp_path):
    from easyeda_powertoys.eprj3 import decode

    path = fixture(tmp_path)
    payload = decode(path.read_text())
    data = {"netFlagCrossLayerConnection": False, "wireMultipleNet": True}
    payload["config"] = {
        "settings": {"UNIVERSAL": {"dataType": "UNIVERSAL", "data": data}}
    }
    path.write_text(compact(payload))
    graph = Schematic(Project.read(path)).graph()
    assert graph["settings"] == {**data, "netLabelCrossPageConnection": False}
    data["netLabelCrossPageConnection"] = True
    path.write_text(compact(payload))
    with pytest.raises(ValueError, match="netLabelCrossPageConnection"):
        Schematic(Project.read(path)).graph()
    (tmp_path / "config.ecfg").write_text(doc("SCH", "sch"))
    assert Schematic(Project.read(path)).graph()["settings"] == data
    data["netLabelCrossPageConnection"] = 1
    path.write_text(compact(payload))
    with pytest.raises(ValueError, match="netLabelCrossPageConnection"):
        Schematic(Project.read(path)).graph()


def mounting_project(
    root,
    *,
    pin="",
    net="",
    pins=(),
    bom="no",
    embedded=True,
    plated=False,
    width=118,
    device=True,
    channels=("$1I4", "$1I5"),
):
    root.mkdir()
    path = root / "board.eprj3"
    profile = {
        "boards": {"b": {"uuid": "b", "title": "Board"}},
        "schematics": {"sch": {"uuid": "sch", "board": "b"}},
        "sheets": {"page": {"uuid": "page", "schematic_uuid": "sch"}},
        "pcbs": {"pcb": {"uuid": "pcb", "board": "b"}},
    }
    path.write_text(compact({"profile": profile}))
    (root / "config.ecfg").write_text(doc("SCH", "sch"))
    library = (
        symbol("mount", 2, pins)
        + doc("FOOTPRINT", "fp")
        + line(
            "PAD",
            "hole",
            num=pin,
            netName="",
            plated=plated,
            layerId=12,
            hole={"holeType": "ROUND", "width": width, "height": width},
        )
        + doc("DEVICE", "device")
        + line(
            "META",
            "META",
            attributes={
                "Symbol": "mount",
                "Footprint": "fp",
                "Convert to PCB": "yes",
                "Add into BOM": bom,
            },
        )
    )
    (root / "page.esch2").write_text(
        (library if embedded else "\ufeff")
        + doc("SCH_PAGE", "page")
        + line("TEXT", "text", value="preserve", unknown=True)
    )
    pcb = library + doc("PCB", "pcb")
    for i in (1, 2):
        key = f"p{i}"
        attrs = {"Unique ID": f"u{i}"}
        if channels:
            attrs["Channel ID"] = channels[i - 1]
        pcb += line("COMPONENT", key, attrs=attrs)
        pcb += attr(key, "Designator", f"H{i}")
        if device:
            pcb += attr(key, "Device", "device")
        pcb += attr(key, "Footprint", "fp")
        pcb += line("PAD_NET", compact(["PAD_NET", key, pin, "hole"]), padNet=net)
    (root / "board.epcb2").write_text(pcb)
    return path


@pytest.mark.parametrize(
    ("embedded", "native_result"),
    [
        (False, "passed"),
        (True, "passed"),
        (True, "failed"),
        (True, "wrong_symbol"),
        (True, "wrong_channel"),
    ],
)
def test_pair_mounting_holes_preserves_pcb_and_zero_pin_identity(
    tmp_path, embedded, native_result, monkeypatch
):
    from easyeda_powertoys.mounting import pair_mounting_holes

    path = mounting_project(tmp_path / "source", embedded=embedded)
    source = Project.read(path)
    out = tmp_path / "paired"
    args = {
        "expected_digest": source.digest,
        "sheet": "page",
        "placements": {"H2": (100, 60), "H1": (30, 60)},
    }
    preview = pair_mounting_holes(path, **args)
    assert preview["status"] == "preview" and not out.exists()
    assert [(h["ref"], h["channel_id"]) for h in preview["holes"]] == [
        ("H2", "$1I5"),
        ("H1", "$1I4"),
    ]
    assert Project.read(path).digest == source.digest

    def check(client, manifest, receipt, *, published_at):
        from easyeda_powertoys.native import seal

        assert not out.exists()
        assert published_at == out / "check.json"
        candidate = Project.read(manifest)
        assert candidate.files["board.epcb2"] == source.files["board.epcb2"]
        assert set(candidate.streams["page.esch2"].active) == {
            "page",
            "mount",
            "fp",
            "device",
        }
        (page,) = Schematic(candidate).pages.values()
        assert [a.body["unknown"] for a in page.document.of("TEXT")] == [True]
        assert [(c.ref, c.uid, c.pins) for c in page.components.values()] == [
            ("H2", "u2", []),
            ("H1", "u1", []),
        ]
        for comp in page.components.values():
            assert comp.attrs["Device"].body["value"] == "device"
            assert comp.attrs["Footprint"].body["value"] == "fp"
            assert comp.record.body["x"] == args["placements"][comp.ref][0]
        failed = native_result == "failed"
        summary = {
            "status": "failed" if failed else "passed",
            "pcb_drc": int(failed),
            "out": str(published_at),
        }
        components = {
            c.uid: {
                "pinInfoMap": {},
                "props": {
                    **{k: a.body["value"] for k, a in c.attrs.items()},
                    "Convert to PCB": "yes",
                    "Add into BOM": "no",
                },
            }
            for c in page.components.values()
        }
        if native_result == "wrong_symbol":
            components["u2"]["props"]["Symbol"] = "other"
        if native_result == "wrong_channel":
            components["u2"]["props"]["Channel ID"] = "$1I4"
        report = {
            "board": "Board",
            "pcb": "pcb",
            "project_sha256": candidate.digest,
            "sheets": {"page": {"netlist": {"components": components}}},
        }
        receipt.write_text(
            compact(
                seal(
                    {
                        "schema": "native-check/2",
                        "files": candidate.files,
                        "summary": summary,
                        "report": report,
                    }
                )
            )
        )
        return summary, 3 if failed else 0

    monkeypatch.setattr(
        "easyeda_powertoys.native._require_edit_client", lambda client: None
    )
    monkeypatch.setattr("easyeda_powertoys.native.validate_sources", lambda *a: {})
    monkeypatch.setattr("easyeda_powertoys.native._write_project_check", check)
    if native_result in ("wrong_symbol", "wrong_channel"):
        with pytest.raises(ValueError, match="native schematic binding for H2"):
            pair_mounting_holes(path, **args, destination=out, client=object())
        assert not out.exists()
        return
    result = pair_mounting_holes(path, **args, destination=out, client=object())
    assert result["status"] == native_result
    assert result["summary"]["out"] == result["check"] == str(out / "check.json")
    assert (out / "check.json").is_file()
    assert Project.read(path).digest == source.digest
    paired = Project.read(result["manifest"])
    with pytest.raises(ValueError, match="already"):
        pair_mounting_holes(
            paired.manifest, **{**args, "expected_digest": paired.digest}
        )


@pytest.mark.parametrize(
    "bad",
    [
        {"pin": "1"},
        {"net": "GND"},
        {"pins": [("A", 0)]},
        {"bom": "yes"},
        {"plated": True},
        {"width": 0},
        {"device": False},
        {"channels": ("$1I4", "$1I4")},
    ],
)
def test_pair_mounting_holes_rejects_electrical_or_purchased_parts(tmp_path, bad):
    from easyeda_powertoys.mounting import pair_mounting_holes

    path = mounting_project(tmp_path / "source", **bad)
    with pytest.raises(ValueError):
        pair_mounting_holes(
            path,
            expected_digest=Project.read(path).digest,
            sheet="page",
            placements={"H1": (10, 30)},
        )


def test_native_pair_holes_preview_and_invalid_input(tmp_path, capsys):
    from easyeda_powertoys._cli import main
    from easyeda_powertoys.eprj3 import decode

    path = mounting_project(tmp_path / "source", channels=None)
    digest = Project.read(path).digest
    args = [
        "native-pair-holes",
        "--path",
        str(path),
        "--digest",
        digest,
        "--sheet",
        "page",
        "--hole",
        "H1",
        "10",
        "15",
    ]
    assert main(args) == 0
    assert decode(capsys.readouterr().out)["holes"][0]["y"] == 15
    for extra in (
        ["--digest", "wrong"],
        ["--sheet", "other"],
        ["--hole", "H1", "1", "2"],
        ["--hole", "H2", "10", "15"],
        ["--hole", "H2", "nan", "5"],
    ):
        assert main([*args, *extra]) == 1
        assert decode(capsys.readouterr().out)["error"]["code"] == "INVALID_PROJECT"
    assert Project.read(path).digest == digest


def test_pair_mounting_holes_does_not_publish_invalid_source(tmp_path, monkeypatch):
    from easyeda_powertoys.mounting import pair_mounting_holes

    path = mounting_project(tmp_path / "source")
    digest = Project.read(path).digest
    args = {"expected_digest": digest, "sheet": "page", "placements": {"H1": (1, 2)}}
    for dest in (path.parent / "new", tmp_path):
        with pytest.raises(ValueError, match="outside"):
            pair_mounting_holes(path, **args, destination=dest)
    dest = tmp_path / "paired"

    def fail(client, candidate):
        assert candidate.manifest != path
        raise ValueError("Invalid source")

    monkeypatch.setattr("easyeda_powertoys.native._require_edit_client", lambda _: None)
    monkeypatch.setattr("easyeda_powertoys.native.validate_sources", fail)
    with pytest.raises(ValueError, match="Invalid source"):
        pair_mounting_holes(path, **args, destination=dest, client=object())
    assert not dest.exists() and Project.read(path).digest == digest
