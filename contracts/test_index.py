"""Exercise the wire contract without requiring TypeSpec in installed SDKs."""

import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def contract():
    file = Path(__file__).resolve().parent / "generated/index_v1.py"
    spec = importlib.util.spec_from_file_location("index_v1", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_unknown_fields_and_source(contract):
    example = contract.example()
    example["settings"]["future"] = ["||", {"other": True}]
    assert contract.validate(json.dumps(example)) == example
    del example["pins"][0]["source"]
    with pytest.raises(ValueError):
        contract.validate(json.dumps(example))


def test_strict_json(contract):
    good = '{"error":{"code":"FILESYSTEM_ERROR","message":"missing file"}}'
    assert contract.validate(good) == json.loads(good)
    with pytest.raises(ValueError):
        contract.validate(good, major=2)
    for text in [
        good.replace("missing file", ""),
        good.replace("FILESYSTEM_ERROR", "UNKNOWN"),
        good.replace('"message"', '"message":"x","message"'),
        good.replace('"missing file"', "false"),
        good.replace('"missing file"', "NaN"),
        good.replace('"missing file"', "1e999"),
        good.replace('{"error"', '{"version":2,"error"'),
    ]:
        with pytest.raises(ValueError):
            contract.validate(text)
    for invalid in (0, True, "1", None, -1, 1.25):
        example = contract.example()
        example["source"]["line"] = invalid
        with pytest.raises(ValueError):
            contract.validate(json.dumps(example))
