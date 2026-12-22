"""Explicit comparable placement datums and independently vetoed candidates."""

import pytest


def test_group_offsets_pitch_and_rotation_preserve_identity():
    from easyeda_powertoys.quality import placement_group

    result = placement_group(
        {"R3": (2.1, 1, -90), "R2": (1, 1.1, 270), "R1": (0, 1, 90)}, axis="x"
    )
    assert result["order"] == ["R1", "R2", "R3"]
    assert result["pitch_mm"] == pytest.approx([1, 1.1])
    assert result["offset_span_mm"] == pytest.approx(0.1)
    assert result["angle_counts"] == {90: 1, 270: 2}
    assert result["span_mm"] == pytest.approx([2.1, 0.1])
    assert result["furthest_mm"] == pytest.approx(2.1)
    vertical = placement_group({"A": (4, 9, 0), "B": (4, 3, 0)}, axis="y")
    assert vertical["offset_span_mm"] == 0
    assert vertical["pitch_mm"] == [6]


@pytest.mark.parametrize(
    "axis,poses",
    [
        ("z", {"x": (1, 1, 0), "y": (2, 2, 0)}),
        ("x", {"x": (1, 1, 0)}),
        ("x", {"x": (1, 1, 0), "y": (2, 2, float("inf"))}),
    ],
)
def test_incomplete_groups_cannot_suggest_alignment(poses, axis):
    from easyeda_powertoys.quality import placement_group

    with pytest.raises(ValueError):
        placement_group(poses, axis=axis)


def test_tradeoffs_block_failures_missing_and_nonfinite_results_before_comparison():
    from easyeda_powertoys.quality import compare_candidates

    def row(length, projection, failed=(), missing=()):
        return {
            "metrics": {"length": length, "projection": projection},
            "failed": failed,
            "missing": missing,
        }

    entries = {
        "direct": row(10, 0.70),
        "tightly paired": row(12, 0.90),
        "indistinguishable": row(10, 0.70),
        "detour": row(14, 0.70),
        "short": row(8, 1, failed=["copper.short"]),
        "unverified": row(7, 1, missing=["reopen"]),
        "unknown": row(6, float("nan")),
        "omitted": {"metrics": {"length": 4}, "failed": [], "missing": []},
    }
    report = compare_candidates(entries, minimize=["length"], maximize=["projection"])
    assert set(report["frontier"]) == {"direct", "tightly paired", "indistinguishable"}
    assert set(report["dominated_by"]["detour"]) == set(report["frontier"])
    assert report["excluded"]["short"]["failed"] == ["copper.short"]
    assert report["excluded"]["unverified"]["missing"] == ["reopen"]
    for key in ("unknown", "omitted"):
        assert report["excluded"][key]["unmeasured"] == ["projection"]
    assert entries["short"]["metrics"]["length"] == 8
    assert (
        compare_candidates({"bad": entries["short"]}, minimize=["length"])["frontier"]
        == []
    )


def test_comparison_requires_explicit_gates_and_unambiguous_goals():
    from easyeda_powertoys.quality import compare_candidates

    with pytest.raises(ValueError):
        compare_candidates({"a": {"metrics": {"mm": 1}}}, minimize=["mm"])
    with pytest.raises(ValueError):
        compare_candidates({"a": {"metrics": {}, "failed": [], "missing": []}})
    with pytest.raises(ValueError):
        compare_candidates(
            {"a": {"metrics": {}, "failed": [], "missing": []}},
            minimize=["mm"],
            maximize=["mm"],
        )
