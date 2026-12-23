"""Measure spatial sensitivity of one unchanged vertical-port experiment."""

from copy import deepcopy
from itertools import combinations

import numpy as np

from .artifacts import digest, encoded, seal, stage
from .geometry import model, number
from .results import read_run


def level(folder):
    """Replay the exact grid and verify the raw probes before comparing levels."""
    run, case, m = read_run(folder)
    result = run["results"]
    if result["failures"]:
        raise ValueError("Rejected run in convergence study")
    if "rf" not in case["settings"]["mesh"]:
        raise ValueError("Use mesh.rf on every grid")
    if (
        digest(case["settings"]) != case["settings_sha256"]
        or encoded(model(case)) != (folder / "model.json").read_bytes()
    ):
        raise ValueError("Cannot reproduce the saved model")
    fixed = {k: v for k, v in case.items() if k not in ("sha256", "settings_sha256")}
    fixed["settings"] = deepcopy(case["settings"])
    rf = fixed["settings"]["mesh"]["rf"]
    pitch, depth = rf.pop("pitch_mm"), rf.pop("depth_cells")
    bounds = m["refinement"]["bounds_mm"]
    fixed.update(
        versions=result["versions"], ports=m["ports"], loads=m["loads"], bounds=bounds
    )
    if "contact_mm" in rf:
        # Preserve the internal segmentation of distributed lumped impedances.
        # A perfect short has no series values to distribute.
        fixed["element_nodes"] = []
        for item in m["loads"]:
            if item["values"]:
                axis = item["axis"]
                lo, hi = sorted([item["start"][axis], item["stop"][axis]])
                nodes = [v for v in m["grid"][axis] if lo <= v <= hi]
                fixed["element_nodes"].append(nodes)
    samples = [
        sum(lo <= x <= hi for x in line)
        for line, (lo, hi) in zip(m["grid"][:2], bounds, strict=True)
    ]
    info = {
        "run_sha256": run["sha256"],
        "grid_sha256": digest(m["grid"]),
        "cells": m["cells"],
        "pitch_mm": pitch,
        "depth_cells": depth,
        "xy_samples": samples,
        "window_delta": result["window_delta"],
    }
    s = np.asarray(result["s"])
    return digest(fixed), info, s[..., 0] + 1j * s[..., 1], case


def convergence(folders, limit, out):
    """Report the worst complex matrix difference over every pair of levels."""
    number(limit)
    if len(folders) < 3:
        raise ValueError("Supply a base run and at least two refinements")
    levels = []
    matrices = []
    for folder in folders:
        key, info, matrix, case = level(folder)
        if not levels:
            identity = key
        else:
            if identity != key:
                raise ValueError("Study design, contacts, solver or settings changed")
            prev = levels[-1]
            if (
                info["pitch_mm"] >= prev["pitch_mm"]
                or info["depth_cells"] <= prev["depth_cells"]
                or info["cells"] <= prev["cells"]
                or any(
                    x <= y
                    for x, y in zip(info["xy_samples"], prev["xy_samples"], strict=True)
                )
            ):
                raise ValueError(
                    "Expected finer RF sampling in X, Y and dielectric depth"
                )
        levels.append(info)
        matrices.append(matrix)
    pairs = []
    for i, j in combinations(range(len(levels)), 2):
        delta = abs(matrices[i] - matrices[j])
        row, col, k = np.unravel_index(delta.argmax(), delta.shape)
        pairs.append(
            {
                "levels": [i, j],
                "max_by_frequency": delta.max(axis=(0, 1)).tolist(),
                "peak": float(delta.max()),
                "frequency_index": int(k),
                "metric": f"S{row + 1}{col + 1}",
            }
        )
    peak = max(p["peak"] for p in pairs)
    with stage(out, *folders) as dest:
        return seal(
            dest / "convergence.json",
            "convergence",
            status="within_tolerance" if peak <= limit else "not_converged",
            source_sha256=case["source_sha256"],
            board=case["board"],
            pcb=case["pcb"],
            fixed_sha256=identity,
            contact_mm=case["settings"]["mesh"]["rf"].get("contact_mm"),
            surface_mm=case["settings"]["mesh"]["rf"].get("surface_mm"),
            levels=levels,
            pairs=pairs,
            frequencies_hz=case["settings"]["analysis"]["frequencies_hz"],
            peak=peak,
            limit=limit,
            scope="Spatial sensitivity only. No physical qualification or layout ranking.",
        )
