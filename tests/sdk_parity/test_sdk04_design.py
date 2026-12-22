import json

import pytest
from easyeda_powertoys import EasyEDADesign


def test_no_schematic_requires_explicit_failure():
    d = EasyEDADesign()
    assert d.schematic_instances() == []
    for operation in (
        d.to_netlist,
        d.refresh_netlist,
        lambda: d.get_net("X"),
        lambda: d.get_component("U1"),
    ):
        with pytest.raises(ValueError, match="schematic"):
            operation()


def test_compilation_cache_is_local_to_design(tmp_path):
    path = tmp_path / "demo.eprj3"
    path.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "Demo"}},
                    "schematics": {"s": {"uuid": "s", "board": "b"}},
                    "sheets": {"p": {"uuid": "p", "schematic_uuid": "s", "title": "P"}},
                }
            }
        )
    )
    for kind, uid, name in [("SCH", "s", "page.ecfg"), ("SCH_PAGE", "p", "page.esch2")]:
        (tmp_path / name).write_text(
            '{"type":"DOCHEAD"}||' + json.dumps({"docType": kind, "uuid": uid}) + "|"
        )
    d = EasyEDADesign.from_file(path)
    n = d.to_netlist()
    assert (
        n is d.to_netlist()
        and d.get_component("absent") is None
        and d.get_net("none") is None
    )
    assert d.refresh_netlist() is not n
    other = d.fork()
    assert other.to_netlist() is not d.to_netlist()
    assert list(d.iter_schematic_instances()) == d.schematic_instances()


@pytest.mark.parametrize(
    "line",
    [
        '{"type":"DOCHEAD","type":"DOCHEAD"}||{"docType":"SCH","uuid":"s"}|',
        '{"type":"DOCHEAD","a":1e999}||{"docType":"SCH","uuid":"s"}|',
        '{"type":"DOCHEAD"}||{"docType":"SCH","uuid":"s","nested":{"x":1,"x":3}}|',
        '{"type":"DOCHEAD"}||{"docType":"SCH","uuid":"s","x":NaN}|',
    ],
)
def test_stream_decoder_preserves_validation(line):
    from easyeda_powertoys.eprj3 import Stream

    with pytest.raises(ValueError, match="bad:1"):
        Stream.parse(line.encode(), "bad")
