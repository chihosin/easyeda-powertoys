from dataclasses import replace

import pytest
from easyeda_powertoys import EasyEDADesign, NetRef, Segment, Via
from easyeda_powertoys.eprj3 import Stream
from test_assembly import saved


def line(net="D+", layer="F.Cu"):
    return Segment(1, 1, 3, 3, 0.2, layer, NetRef(name=net))


def test_routes(tmp_path):
    d = EasyEDADesign.from_file(saved(tmp_path).manifest)
    b = d.pcb
    view = b.segments
    s = line()
    assert b.add_object(s) is s and list(view) == [s]
    assert not b.remove_object(replace(s))
    assert b.by_source(s.source) is s
    v = b.add_object(Via(3, 3, 0.6, 0.25, net=NetRef(name="D+")))
    assert v is b.vias[0]
    assert len(d.preview()["actions"]) == 2
    c = d.fork()
    assert not c.pcb.remove_object(s)
    assert c.pcb.remove_object(c.pcb.segments[0])
    assert not c.pcb.segments and len(view) == 1
    with pytest.raises(ValueError):
        c.pcb.add_object(s)
    with pytest.raises(ValueError):
        c.pcb.add_object(line_with_ref(s.net))
    assert b.remove_object(s) and not b.remove_object(s)
    assert b.by_source(s.source) is None
    (data,) = d.updates().values()
    (via,) = [x for x in Stream.parse(data).active["P"] if x.key[1] == "VIA"]
    assert via.key[2] == v.uuid and via.body["holeDiameter"] * 0.0254 == pytest.approx(
        0.25
    )
    with pytest.raises(PermissionError):
        d.save_copy(tmp_path / "out", client=None, expected_digest=d.version)
    b.discard_geometry()
    assert not b.vias and not d.updates()
    assert not b.remove_object(v)


def line_with_ref(net):
    return Segment(1, 1, 3, 3, 0.2, "F.Cu", net)


def test_reject_and_retry(tmp_path):
    d = EasyEDADesign.from_file(saved(tmp_path).manifest)
    b = d.pcb
    b.authorize(nets={"D+"})
    for obj in (
        line("absent"),
        line("D-"),
        line(""),
        line(layer="F.SilkS"),
        Via(2, 2, 0.3, -1, net=NetRef(name="D+")),
        line_with_ref(NetRef(ordinal=2, name="D+")),
    ):
        with pytest.raises(ValueError):
            b.add_object(obj)
        assert not d.updates()
    with pytest.raises(TypeError):
        b.add_object("other")
    s = b.add_object(line())
    assert s.uuid
    s.width = -0.2
    with pytest.raises(ValueError, match="modified"):
        d.preview()
    s.width = 0.2
    assert b.remove_object(s)
    assert not d.updates()


def test_block_wrong_net_at_pad_and_layer_lock(tmp_path):
    p = saved(tmp_path)
    d = EasyEDADesign.from_file(p.manifest)
    b = d.pcb
    pin = b.footprints[0].pads[0]
    with pytest.raises(ValueError, match="Wrong net"):
        b.add_object(Segment(*pin.center, 4, 4, 0.25, "F.Cu", NetRef(name="D-")))
    path = p.manifest.parent / "b.epcb2"
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b'"locked":false', b'"locked":true', 1))
    locked = EasyEDADesign.from_file(p.manifest)
    with pytest.raises(ValueError, match="Locked"):
        locked.pcb.add_object(line())
    assert not locked.updates()


def test_batch_lifetime(tmp_path):
    from easyeda_powertoys.easyeda_design import StaleDesignError

    path = saved(tmp_path).manifest
    with EasyEDADesign.from_file(path) as d:
        b = d.pcb
        b.add_object(line())
        branch = d.fork()
        assert branch.updates() == d.updates()
    d.close()
    with pytest.raises(StaleDesignError):
        d.updates()
    with pytest.raises(StaleDesignError):
        b.add_object(line())
    assert branch.updates()
    assert not EasyEDADesign.from_file(path).updates()
