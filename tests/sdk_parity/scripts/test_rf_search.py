import runpy
from pathlib import Path

import pytest
from easyeda_powertoys import EasyEDADesign


def test_rf_search_rejects_unrelated_board(tmp_path):
    path = tmp_path / "demo.eprj3"
    path.write_text(
        '{"profile":{"boards":{"b":{"uuid":"b","title":"board"}},"pcbs":{"p":{"uuid":"p","board":"b"}}}}'
    )
    (tmp_path / "p.epcb2").write_text(
        '{"type":"DOCHEAD"}||{"uuid":"p","docType":"PCB"}|'
    )
    design = EasyEDADesign.from_file(path)
    fn = runpy.run_path(str(Path(__file__).parents[3] / "examples" / "rf_search.py"))[
        "choose"
    ]
    with pytest.raises(ValueError, match="Expected the saved RF branch"):
        fn(design)
    assert not design.updates()
