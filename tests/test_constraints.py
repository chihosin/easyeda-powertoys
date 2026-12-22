import pytest
from easyeda_powertoys import EasyEDADesign, Project
from easyeda_powertoys.assembly import bom_rows, placement_rows
from easyeda_powertoys.constraints import Constraints
from test_assembly import saved
from test_pcb import row


def make(tmp_path, *rows):
    project = saved(tmp_path)
    path = project.manifest.parent / "b.epcb2"
    with path.open("ab") as f:
        f.write("".join(rows).encode())
    return Project.read(project.manifest)


@pytest.mark.parametrize("fit", ["yes", "no"])
@pytest.mark.parametrize("include", ["yes", "no"])
def test_independent_flags(tmp_path, fit, include):
    p = make(
        tmp_path,
        row("ATTR", "d", parentId="o", key="DNP", value=fit),
        row("ATTR", "b", parentId="o", key="Add into BOM", value=include),
    )
    c = EasyEDADesign.from_file(p.manifest).constraints()
    r = c["U1"]
    assert r.fitted == (fit == "no") == bool(placement_rows(c.parts))
    assert r.bom == (r.fitted and include == "yes") == bool(bom_rows(c.parts))
    assert not r.placement and not placement_rows(c.parts, jlc=True)
    assert r.bom_enabled == (include == "yes")
    assert r.fit_source == "DNP"
    assert r.record_id == "o"


def test_scopes_and_protection(tmp_path):
    p = make(tmp_path, row("STRING", "silk", layerId=4, text="Brand", mirror=True))
    c = Constraints(p, fixed={"U1"}, movable={"U1"}, nets={"D+"})
    assert c["U1"].blocked_by == ("fixed",)
    assert c.require_net("D+") == "D+"
    with pytest.raises(ValueError, match="fixed"):
        c.require_move("U1")
    with pytest.raises(ValueError, match="D-"):
        c.require_net("D-")
    with pytest.raises(ValueError, match="mechanical"):
        Constraints(p, mechanical=["U1"]).require_move("U1")
    with pytest.raises(ValueError, match="scope"):
        Constraints(p, movable=[]).require_move("U1")
    c.verify(p)
    path = p.manifest.parent / "b.epcb2"
    before = path.read_bytes()
    for key, new, reason in [
        (b"Brand", b"Changed", "silk"),
        (b'"x":-50', b'"x":-10', "U1"),
        (b'"locked":false', b'"locked":true', "lock"),
    ]:
        path.write_bytes(before.replace(key, new))
        with pytest.raises(ValueError, match=reason):
            c.verify(Project.read(p.manifest))
    path.write_bytes(before)
    c.verify(Project.read(p.manifest))
    assert Constraints(p).require_move("U1").movable


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"movable": "U1"}, "collection"),
        ({"fixed": ["U1", "U1"]}, "duplicate"),
        ({"fixed": ["U2"]}, "U2"),
        ({"nets": ["d+"]}, "d\\+"),
        ({"require_variant": "factory"}, "factory"),
        ({"expected_digest": "bad"}, "digest"),
        (
            {
                "variant": {
                    "name": "x",
                    "parts": {"U1": {"fit": "manual", "lcsc": "C999"}},
                }
            },
            "stale",
        ),
        (
            {
                "variant": {"name": "x", "parts": {"U1": {"fit": "manual"}}},
                "require_variant": "y",
            },
            "y",
        ),
    ],
)
def test_reject(tmp_path, kwargs, reason):
    with pytest.raises(ValueError, match=reason):
        Constraints(saved(tmp_path), **kwargs)


def test_locked_fields_and_invalid_flags(tmp_path):
    p = make(
        tmp_path,
        row("ATTR", "n", parentId="o", key="Other", locked=True, value="value"),
    )
    c = Constraints(p)
    with pytest.raises(ValueError, match="Other"):
        c.require_property("U1", "Other")
    c.require_property("U1", "Note")
    path = p.manifest.parent / "b.epcb2"
    with path.open("ab") as f:
        f.write(row("ATTR", "d", parentId="o", key="DNP", value="maybe").encode())
    with pytest.raises(ValueError, match="DNP"):
        Constraints(Project.read(p.manifest))
