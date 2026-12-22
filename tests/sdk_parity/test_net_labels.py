import pytest
from easyeda_powertoys import EasyEDAPcb, NetlistError
from easyeda_powertoys.netlist import EasyEDANetlistTerminal
from test_sdk06_connections import project


def test_migration_names_do_not_relabel_authored_nets(tmp_path):
    design = project(tmp_path)
    p = EasyEDAPcb.from_file(design.project_path, net_names="kicad")
    assert p.resolve_net_name(p.segments[0].net) == "ALIAS"
    assert p.resolve_net_name(None) == ""
    assert p.design.updates() == {}
    with pytest.raises(ValueError):
        p.resolve_net_name(design.pcb.segments[0].net)
    with pytest.raises(ValueError):
        EasyEDAPcb.from_file(design.project_path, net_names="unknown")


def test_migration_checks_physical_partition(tmp_path):
    design = project(tmp_path, change="short")
    with pytest.raises(NetlistError):
        EasyEDAPcb.from_file(design.project_path, net_names="kicad")


def test_named_pin_precedence_and_escapes():
    from easyeda_powertoys.net_labels import automatic_name

    a = EasyEDANetlistTerminal("C20", "1", "1")
    b = EasyEDANetlistTerminal("L1", "2", "~")
    c = EasyEDANetlistTerminal("U1", "3", "D/CLK")
    assert automatic_name([b, a], set()) == "Net-(C20-Pad1)"
    assert automatic_name([a, c], set()) == "Net-(U1-D{slash}CLK)"
    assert automatic_name([a, c], {("U1", "D/CLK", False)}) == "Net-(C20-Pad1)"
    assert automatic_name([c], set()) == "unconnected-(U1-D{slash}CLK-Pad3)"


def test_absolute_instance_paths_preserve_native_connections_and_forks(tmp_path):
    design = project(tmp_path)
    path = design.project_path
    native = [f.path for f in design.pcb.footprints]
    p = EasyEDAPcb.from_file(path, instance_paths="absolute", net_names="kicad")
    for candidate in (p, p.design.fork().pcb):
        assert [f.path for f in candidate.footprints] == ["/" + x for x in native]
        assert all(f.path == f.placement.path for f in candidate.footprints)
        assert [f.native_instance_id for f in candidate.footprints] == native
        assert len(candidate.design.connections()) == len(design.connections())
        assert candidate.design.to_json() == design.to_json()
        assert not candidate.design.updates()
    assert [f.path for f in EasyEDAPcb(path).footprints] == native
    with pytest.raises(ValueError, match="instance"):
        EasyEDAPcb.from_file(path, instance_paths="guess")


def test_absolute_paths_cannot_hide_an_identity_conflict(tmp_path):
    from easyeda_powertoys.footprint import FootprintPlacement

    design = project(tmp_path)
    p = EasyEDAPcb.from_file(design.project_path, instance_paths="absolute")
    fp = p.footprints[0]
    fp.placement = FootprintPlacement("/wrong")
    with pytest.raises(NetlistError):
        p.design.connections()
