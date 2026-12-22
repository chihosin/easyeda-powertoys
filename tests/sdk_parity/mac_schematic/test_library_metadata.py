"""An in-memory symbol collection can carry caller-supplied provenance."""

import easyeda_powertoys as sdk
import pytest


def test_independent_symbol_collection_metadata():
    lib = sdk.EasyEDASymbolLib(
        version=42,
        generator="Example",
        generator_version="dev",
        symbols=[sdk.LibSymbol("Chip")],
    )
    assert (lib.version, lib.generator, lib.generator_version) == (42, "Example", "dev")
    assert lib.symbol_names() == ["Chip"]
    assert sdk.EasyEDASymbolLib().version is None


def test_saved_library_rejects_injected_metadata(tmp_path):
    p = sdk.EasyEDAProject.create("Probe", tmp_path / "out")
    p.add_schematic()
    path = p.write_project().project_file
    with pytest.raises(ValueError):
        sdk.EasyEDASymbolLib(path, generator="not-the-source")
