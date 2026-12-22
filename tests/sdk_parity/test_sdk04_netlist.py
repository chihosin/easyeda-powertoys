"""Netlist API, logical topology and source-scoped failures."""

import runpy
from pathlib import Path

import pytest
from easyeda_powertoys import AmbiguousLookupError, EasyEDADesign
from test_sdk02_design import manifest

_synthetic = runpy.run_path(str(Path(__file__).parents[1] / "test_schematic.py"))
fixture = _synthetic["fixture"]
FIRST, SECOND = _synthetic["FIRST"], _synthetic["SECOND"]


def test_public_netlist_constructors_and_mutation():
    from easyeda_powertoys import (
        EasyEDANet,
        EasyEDANetEndpoint,
        EasyEDANetlist,
        EasyEDANetlistComponent,
        EasyEDANetlistTerminal,
    )

    terminal = EasyEDANetlistTerminal("A", 1, source_pin_id=None)
    assert terminal.pin == "1" and terminal.source_pin_id == ""
    endpoint = EasyEDANetEndpoint(123, "label", name=None)
    assert endpoint.endpoint_id == "123" and endpoint.name == ""
    net = EasyEDANet("name", aliases=["a"])
    net.add_terminal(terminal)
    net.add_endpoint(endpoint)
    nl = EasyEDANetlist(nets=[net])
    assert nl.get_net("a") is nl.get_net("name") is net
    assert net.endpoints == [endpoint] and net.terminals == [terminal]
    net.aliases.clear()
    assert nl.get_net("a") is None
    nl.components.append(EasyEDANetlistComponent("A"))
    assert nl.get_component("A") is nl.components[0]
    assert not EasyEDANetlist().components


def test_pcb_only_does_not_supply_logical_nets(tmp_path):
    d = EasyEDADesign.from_file(manifest(tmp_path, ["b"], [("p", "b")]))
    with pytest.raises(ValueError, match="schematic"):
        d.to_netlist()


def test_scoped_components_aliases_and_nc(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path, fault="alias"))
    nl = d.to_netlist()
    assert len(nl.nets) == 5
    assert [c.value for c in nl.components] == ["A1", "B1"]
    assert [c.sheet_path_uuids for c in nl.components] == ["/a/", "/b/"]
    assert [c.sources[0].instance_path for c in nl.components] == [FIRST, SECOND]
    assert [s.tstamps for s in nl.design_metadata.sheets] == [
        i.sheet_path_uuids for i in d.schematic_instances()
    ]
    assert {p.number for p in nl.libparts[0].pins} == {"1", "2", "3"}
    for name, path, uid in [("A", FIRST, "/a/"), ("B", SECOND, "/b/")]:
        net = d.get_net(name)
        assert "ALIAS" in net.aliases
        (t,) = net.terminals
        assert (t.designator, t.pin, t.sheet_path) == ("R1", "1", uid)
        assert t.source.instance_path == path
        assert t.source.path.name == "child.esch2" and t.source.line > 0
    assert [t.sheet_path for t in nl.get_net("GND").terminals] == ["/a/", "/b/"]
    for query in (lambda: nl.get_net("ALIAS"), lambda: d.get_component("R1")):
        with pytest.raises(AmbiguousLookupError) as failure:
            query()
        assert [s.instance_path for s in failure.value.sources] == [FIRST, SECOND]
    auto = [n for n in nl.nets if n.auto_named]
    assert len(auto) == len({n.name for n in auto}) == 2
    assert all(n.name and n.terminals[0].nc for n in auto)
    assert nl.get_net("D3") is None
    assert [(d.code, d.source.path.name) for d in nl.diagnostics] == [
        ("BUS_MEMBERS_UNRESOLVED", "root.esch2")
    ]


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("duplicate_pin", "DUPLICATE_PIN"),
        ("nc", "NC_CONNECTED"),
        ("missing_wire", "MISSING_WIRE"),
    ],
)
def test_bad_connections_report_source(tmp_path, fault, code):
    from easyeda_powertoys import NetlistError

    d = EasyEDADesign.from_file(fixture(tmp_path, fault=fault))
    with pytest.raises(NetlistError) as failure:
        d.to_netlist()
    assert failure.value.code == code
    assert "child.esch2" in str(failure.value)


def test_port_mismatch_reports_page(tmp_path):
    path = fixture(tmp_path)
    child = tmp_path / "child.esch2"
    child.write_text(child.read_text().replace('"value":"IN"', '"value":"OUT"'))
    with pytest.raises(ValueError, match="child.esch2"):
        EasyEDADesign.from_file(path).to_netlist()


def test_hidden_power_pin_does_not_infer_global_net(tmp_path):
    from easyeda_powertoys import NetlistError

    path = fixture(tmp_path)
    child = tmp_path / "child.esch2"
    s = child.read_text().replace(
        '"x":10,"y":0,"yAxisDirection":"up","partId":"1"',
        '"x":10,"y":0,"display":false,"yAxisDirection":"up","partId":"1"',
    )
    child.write_text(s + _synthetic["attr"]("p2", "Pin Type", "Power"))
    with pytest.raises(NetlistError) as failure:
        EasyEDADesign.from_file(path).to_netlist()
    assert failure.value.code == "HIDDEN_POWER_UNRESOLVED"
    assert "child.esch2" in str(failure.value)


def test_multiunit_and_pinless_compilation(tmp_path):
    line, attr, component, symbol = (
        _synthetic[k] for k in ("line", "attr", "component", "symbol")
    )
    path = manifest(tmp_path, ["b"], [], [("page", "b")])
    body = _synthetic["doc"]("SCH_PAGE", "page")
    for index, part in enumerate(("1", "2")):
        body += component(
            "item" + part, index * 10, "unit", Designator="U1", **{"Unique ID": "u"}
        ).replace('"partId":"1"', f'"partId":"{part}"')
    body += component(
        "hole", 50, "mount", Designator="H1", **{"Unique ID": "h", "Add into BOM": "no"}
    )
    body += line("WIRE", "w") + line(
        "LINE", "l", lineGroup="w", startX=0, startY=0, endX=10, endY=0
    )
    body += symbol("unit", 2, [("A", 0)])
    body += line("PART", "2", title="unit2")
    body += line("PIN", "p2", x=0, y=0, partId="2")
    body += attr("p2", "Pin Number", "2") + attr("p2", "Pin Name", "B")
    body += symbol("mount", 2, [])
    (tmp_path / "page.esch2").write_text(body)
    d = EasyEDADesign.from_file(path)
    nl = d.to_netlist()
    assert [c.reference for c in nl.components] == ["H1", "U1"]
    assert not d.get_component("H1").in_bom and not d.get_component("H1").dnp
    u = d.get_component("U1")
    assert [(unit.name, unit.pins) for unit in u.units] == [("1", ["1"]), ("2", ["2"])]
    assert u.source_occurrences == [("/", "item1"), ("/", "item2")]
    (net,) = nl.nets
    assert net.auto_named and d.get_net(net.name) is net
    assert [(t.designator, t.pin, t.nc) for t in net.terminals] == [
        ("U1", "1", False),
        ("U1", "2", False),
    ]


def test_unsupported_bus_range(tmp_path):
    from easyeda_powertoys import NetlistError

    path = fixture(tmp_path)
    top = tmp_path / "root.esch2"
    top.write_text(top.read_text().replace("D[3:0]", "D[3:?]"))
    with pytest.raises(NetlistError) as failure:
        EasyEDADesign.from_file(path).to_netlist()
    assert failure.value.code == "UNSUPPORTED_BUS"
    assert "root.esch2" in str(failure.value)
