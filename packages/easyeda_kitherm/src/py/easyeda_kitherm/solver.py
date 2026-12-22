"""Solve only the freshly staged export. Keep native library state in a worker."""

import json
import math
import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

from ._vendor.kitherm import project as P


def run(config: Path) -> str:
    """Return the verified results path relative to the portable export."""
    project = P.load(config)
    method = P.method(project)
    required = ["scipy", "gmsh"] if method == "mesh" else ["scipy"]
    missing = [name for name in required if find_spec(name) is None]
    if missing:
        raise RuntimeError(
            f"Missing {', '.join(missing)}. Install 'easyeda-kitherm[solver]' to solve."
        )
    # Gmsh writes to native stdout, installs signal handlers and uses global state.
    # Do not inherit an external KiTherm installation's solver or test overrides.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KT_", "KITHERM_"))}
    proc = subprocess.run(
        [sys.executable, "-IB", "-m", __name__],
        check=False,
        cwd=config.parent,
        env={**env, "KT_THREADS": "1", "KITHERM_QUIET": "1"},
        input=json.dumps(project).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if proc.returncode:
        detail = proc.stdout[-2000:].decode(errors="replace").strip()
        raise RuntimeError(f"KiTherm {method} failed ({proc.returncode}): {detail}")
    result = P.output_dir(project) / project["case"] / "results.json"
    data = json.loads(result.read_text())
    if data.get("problems") or not math.isfinite(data["T_max_C"]):
        raise ValueError(f"Unusable thermal result: {data.get('problems')}")
    expected = {s["ref"]: s["power"] for s in project["sources"]}
    if {s["ref"] for s in data["sources"]} != expected.keys() or not math.isclose(
        data["power_in_W"], sum(expected.values()), rel_tol=1e-6
    ):
        raise ValueError("Thermal solution does not account for every heat source")
    # Upstream records an absolute path in the temporary working directory.
    field = Path(data["vtu"])
    if not field.is_file() or not field.is_relative_to(result.parent):
        raise ValueError("Missing or misplaced thermal field")
    data["vtu"] = field.relative_to(result.parent).as_posix()
    result.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    # This optional cache is keyed by the absolute path of the staged board.
    (result.parent.parent / "mask_openings.json").unlink(missing_ok=True)
    return result.relative_to(config.parent).as_posix()


def _solve(project):
    from ._vendor.kitherm import results

    out = P.output_dir(project)
    if out != Path.cwd() / "thermal_sim" or project["case"] != "baseline":
        raise ValueError("Expected a fresh thermal export")
    out.mkdir()
    if P.method(project) == "voxel":
        from ._vendor.kitherm.voxel.solve import run as voxel

        voxel(project, solver="metal")
    else:
        from ._vendor.kitherm import elmer, model

        model.build(project)
        elmer.solve(project, engine="own")
    case = results.open_case(out, project["case"])
    results.check(case.analyse())


if __name__ == "__main__":
    try:
        _solve(json.load(sys.stdin))
    except (ImportError, OSError) as exc:
        sys.exit(f"{exc}. Check easyeda-kitherm[solver] and its native libraries.")
    except (ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
