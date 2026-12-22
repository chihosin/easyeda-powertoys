from pathlib import Path
from runpy import run_path

from easyeda_powertoys import EasyEDADesign, EasyEDALibrary


def test_cached_definition(tmp_path):
    project = run_path(str(Path(__file__).with_name("test_sdk15_library.py")))[
        "project"
    ](tmp_path / "source")
    d = EasyEDADesign.from_file(project.manifest)
    assert isinstance(d.library, EasyEDALibrary)
    assert d.library is d.library
    assert d.library.footprints[0] is d.library.footprints[0]
    other = d.fork()
    assert d.library is not other.library
    assert other.library.project is other.project.source
