"""Compare preselected metrics only on like-for-like numerical screens."""

from copy import deepcopy

import numpy as np

from .artifacts import digest, load, seal, stage, verify


def compatible(a, b, variation=None):
    for report in (a, b):
        if report["status"] != "screened" or report["failures"]:
            raise ValueError("Only screened results may be compared")
    for name in (
        "ports",
        "versions",
        "assumptions",
        "frequencies_hz",
        "reference_ohm",
        "mixed_ohm",
        "normalization",
        "copper",
    ):
        if a[name] != b[name]:
            raise ValueError(f"Incompatible {name}")
    if a["stack_sha256"] != b["stack_sha256"]:
        raise ValueError("Stack changed")
    if (a["grid_sha256"] != b["grid_sha256"]) != (variation in ("mesh", "domain")):
        raise ValueError("Unexpected or ineffective grid change")
    original, modified = deepcopy(a["settings"]), deepcopy(b["settings"])
    if variation:
        if any(
            a[key] != b[key]
            for key in ("source_sha256", "geometry_sha256", "board", "pcb", "receipt")
        ):
            raise ValueError("Study design changed")
        if variation == "mesh":
            before = original["mesh"].pop("max_step_mm")
            after = modified["mesh"].pop("max_step_mm")
            if not any(x > y for x, y in zip(before, after)) or any(
                x < y for x, y in zip(before, after)
            ):
                raise ValueError("Expected a finer grid")
        elif variation == "domain":
            before = original["mesh"].pop("air_mm")
            after = modified["mesh"].pop("air_mm")
            if not any(x < y for x, y in zip(before, after)) or any(
                x > y for x, y in zip(before, after)
            ):
                raise ValueError("Expected a larger domain")
        elif variation == "model" and original["materials"].pop(
            "epsilon_r"
        ) == modified["materials"].pop("epsilon_r"):
            raise ValueError("No dielectric variation")
    if original != modified:
        raise ValueError("Incompatible settings")


def magnitude(r, key):
    vals = np.array(r["metrics"][key])
    if not np.isfinite(vals).all() or vals.shape != (len(r["frequencies_hz"]), 2):
        raise ValueError("Frequency mismatch")
    return np.linalg.norm(vals, axis=1)


def study(paths, base, key, limit):
    if not paths:
        return None
    if len(paths) != 4:
        raise ValueError(
            "Supply two refinements, one larger domain and one dielectric variation"
        )
    records = [verify(p, "report") for p in paths]
    changes = []
    for original, r, kind in zip(
        [base, records[0], base, base],
        records,
        ["mesh", "mesh", "domain", "model"],
        strict=True,
    ):
        compatible(original, r, kind)
        changes.append(float(np.max(abs(magnitude(original, key) - magnitude(r, key)))))
    return {
        "reports": [r["sha256"] for r in records],
        "mesh": changes[:2],
        "domain": changes[2],
        "model": changes[3],
        "window": base["window_delta"],
        "bound": sum(changes) + base["window_delta"],
        "stable": max(changes[:2]) <= limit,
    }


def compare(left, right, rule, out, left_study=None, right_study=None):
    policy = load(rule)
    a, b = [verify(p, "report") for p in (left, right)]
    compatible(a, b)
    if (
        set(policy) != {"change", "metric", "goal", "mesh_tolerance"}
        or not isinstance(policy["change"], str)
        or not policy["change"].strip()
    ):
        raise ValueError(
            "Specify one metric, goal, mesh tolerance and intentional change"
        )
    key = policy["metric"]
    goal = policy["goal"]
    limit = policy["mesh_tolerance"]
    if (
        goal not in ("minimize", "maximize")
        or type(limit) not in (float, int)
        or limit <= 0
    ):
        raise ValueError("Invalid goal or tolerance")
    values = [magnitude(r, key) for r in [a, b]]
    studies = [
        study(paths, r, key, limit) for paths, r in [(left_study, a), (right_study, b)]
    ]
    scores = [float(np.max(v) if goal == "minimize" else np.min(v)) for v in values]
    decision = "inconclusive"
    reasons = []
    for side, probe in zip(["left", "right"], studies):
        if not probe:
            reasons.append(f"{side}: missing sensitivity study")
        elif not probe["stable"]:
            reasons.append(f"{side}: mesh tolerance exceeded")
    if a["geometry_sha256"] == b["geometry_sha256"]:
        reasons.append("Identical geometry")
    if all(studies):
        for i, (left_path, right_path) in enumerate(
            zip(left_study, right_study, strict=True)
        ):
            pair = [verify(path, "report") for path in (left_path, right_path)]
            if any(
                record["sha256"] != study_data["reports"][i]
                for record, study_data in zip(pair, studies)
            ):
                raise ValueError("Study files changed during comparison")
            compatible(*pair)
        if abs(scores[1] - scores[0]) <= sum(x["bound"] for x in studies):
            reasons.append("Sensitivity intervals overlap")
        if not reasons:
            decision = (
                "left" if (scores[0] < scores[1]) == (goal == "minimize") else "right"
            )
    with stage(
        out,
        left.parent,
        right.parent,
        *(p.parent for seq in (left_study, right_study) if seq for p in seq),
    ) as dest:
        return seal(
            dest / "comparison.json",
            "comparison",
            decision=decision,
            metric=key,
            goal=goal,
            change=policy["change"],
            reports=[a["sha256"], b["sha256"]],
            rule_sha256=digest(policy),
            frequencies_hz=a["frequencies_hz"],
            delta_magnitude=(values[1] - values[0]).tolist(),
            worst_case=scores,
            studies=studies,
            reasons=reasons,
            scope="Numerical screening only. Sensitivity estimates are not statistical confidence limits.",
        )
