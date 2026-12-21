import json
import runpy
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).parents[2] / "tools/sdk_parity/benchmark.py"


def test_budget_rejects_output_drift_short_samples_and_noisy_control():
    assess = runpy.run_path(str(TOOL))["assess"]
    a = {"ns": 600000000, "rss_bytes": 100, "digest": "abc", "repeats": 2}
    for changed, expected in [
        ({}, "pass"),
        ({"digest": "def"}, "different outputs"),
        ({"ns": 499000000}, "short batch"),
        ({"ns": 691000000}, "time"),
        ({"rss_bytes": 121}, "memory"),
        ({"repeats": 1}, "different batches"),
    ]:
        assert assess([a] * 7, [a | changed] * 7, "P1")["status"] == expected
    assert assess([a] * 6, [a] * 6, "P1")["status"] == "incomplete"
    assert (
        assess([a] * 6 + [a | {"ns": 900000000}], [a] * 7, "P1")["status"]
        == "noisy control"
    )


def test_interpreter_results_and_failures_are_preserved(tmp_path):
    invoke = runpy.run_path(str(TOOL))["invoke"]
    work = tmp_path / "example.py"
    work.write_text("def prepare(path, side): return lambda: [str(path), side, 1, 1]")
    for side in "AB":
        output = tmp_path / side
        result = invoke(Path(sys.prefix), work, tmp_path, side, 1, output)
        assert json.loads(output.with_suffix(".json").read_text())["value"] == [
            str(tmp_path),
            side,
            1,
            1,
        ]
        assert Path(result["python"]).resolve() == Path(sys.executable).resolve()
    work.write_text("import unavailable_sdk_dependency")
    with pytest.raises(RuntimeError):
        invoke(Path(sys.prefix), work, tmp_path, "B", 1, tmp_path / "failed")
    assert "ModuleNotFoundError" in (tmp_path / "failed.log").read_text()
