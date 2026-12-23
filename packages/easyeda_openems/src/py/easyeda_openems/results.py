"""Independent voltage/current reduction and numerical acceptance checks."""

import math
import re

import numpy as np

from .artifacts import digest, load, manifest, seal, stage, verify


def complex_pairs(values):
    return np.stack((values.real, values.imag), axis=-1).tolist()


def waves(folder, ports, freq, z, fraction):
    def spectrum(probe):
        raw = np.loadtxt(folder / probe, comments="%")
        if (
            raw.ndim != 2
            or raw.shape[1] != 2
            or len(raw) < 8
            or not np.isfinite(raw).all()
        ):
            raise ValueError("Invalid probe")
        t, u = raw[: int(len(raw) * fraction)].T
        dt = t[1] - t[0]
        if dt <= 0 or not np.allclose(np.diff(t), dt, atol=dt * 1e-5):
            raise ValueError("Nonuniform time samples")
        return 2 * dt * np.array([u @ np.exp(-2j * np.pi * f * t) for f in freq])

    incident = []
    reflected = []
    for i, p in enumerate(ports, 1):
        if p["type"] == "msl":
            v = spectrum(f"port_ut_{i}B")
            current = (spectrum(f"port_it_{i}A") + spectrum(f"port_it_{i}B")) / 2
        else:
            v = spectrum(f"port_ut_{i}")
            current = spectrum(f"port_it_{i}")
        incident.append((v + z * current) / 2)
        reflected.append((v - z * current) / 2)
    return np.array(incident), np.array(reflected)


def scatter(drives):
    """Solve B = S A at each frequency, including residual inactive-port incidence."""
    inc, out = np.asarray(drives).transpose(1, 3, 2, 0)
    if (
        not np.isfinite(inc).all()
        or not np.isfinite(out).all()
        or np.max(np.linalg.cond(inc)) > 10
    ):
        raise ValueError("Ill-conditioned incident waves")
    return np.linalg.solve(inc.swapaxes(1, 2), out.swapaxes(1, 2)).transpose(2, 1, 0)


def reduce_run(folder, model):
    ports = model["ports"]
    settings = model["settings"]["analysis"]
    freq = np.asarray(settings["frequencies_hz"])
    z = settings["reference_ohm"]
    full = []
    early = []
    checks = []
    versions = []
    failures = []
    if model.get("drill_issues"):
        failures.append(f"{len(model['drill_issues'])} unresolved drills on this grid")
    for i in range(len(ports)):
        root = folder / f"drive-{i + 1}"
        log = (root / "solver.log").read_text(errors="replace")
        unused = log.count("Unused primitive")
        if unused:
            failures.append(
                f"Drive {i + 1}: {unused} unused geometry primitives. Check the mesh."
            )
        stats = np.loadtxt(root / "openEMS_stats.txt", comments="%")
        cells, dt, steps = stats[:3]
        if cells != model["cells"] or dt <= 0 or not np.isfinite(stats).all():
            raise ValueError("Invalid solver grid")
        match = re.search(
            r"end-criteria of .*? reached after (\d+) timesteps \(([-.\d]+)dB\)", log
        )
        decay = float(match[2]) if match else None
        if (
            not match
            or int(match[1]) != steps
            or steps >= settings["steps"]
            or decay > 10 * math.log10(settings["end_ratio"]) + 0.01
        ):
            failures.append(f"Drive {i + 1}: insufficient energy decay or step cap")
        versions.append(load(root / "versions.json"))
        inc, out = waves(root, ports, freq, z, 1)
        early_a, early_b = waves(root, ports, freq, z, 0.95)
        with np.load(root / "waves.npz", allow_pickle=False) as data:
            for j in range(len(ports)):
                for key, raw in (("a", inc), ("b", out)):
                    if not np.allclose(
                        raw[j], data[key + str(j)], rtol=1e-6, atol=1e-22
                    ):
                        raise ValueError("Probe verification failed")
            zl = complex_pairs(data[f"Z{i}"]) if f"Z{i}" in data else None
        if not np.all(abs(inc[i]) > 0) or not np.all(abs(early_a[i]) > 0):
            raise ValueError("No incident wave")
        column = out / inc[i]
        ratio = float(abs(inc[i]).min() / abs(inc[i]).max())
        error = float(abs(column - early_b / early_a[i]).max())
        reverse = float(np.max(abs(np.delete(inc, i, axis=0) / inc[i]), initial=0))
        if ratio < 0.01 or error > 0.04 or reverse > 0.1:
            failures.append(f"Drive {i + 1}: incident spectrum, window or termination")
        checks.append(
            {
                "unused_primitives": unused,
                "steps": int(steps),
                "dt_s": float(dt),
                "energy_db": decay,
                "window_delta": error,
                "incident_ratio": ratio,
                "inactive_ratio": reverse,
                "line_ohm": zl,
            }
        )
        full.append((inc, out))
        early.append((early_a, early_b))
    if any(v != versions[0] for v in versions):
        raise ValueError("Solver version changed")
    matrix = scatter(full)
    window = float(abs(matrix - scatter(early)).max())
    if window > 0.04:
        failures.append("Time window sensitivity exceeds limit")
    peak = float(np.linalg.svd(matrix.transpose(2, 0, 1), compute_uv=False).max())
    reciprocity = float(abs(matrix - matrix.swapaxes(0, 1)).max())
    if peak > 1.05 or reciprocity > 0.025:
        failures.append("Passivity or reciprocity outside screening limits")
    return {
        "versions": versions[0],
        "checks": checks,
        "failures": failures,
        "s": complex_pairs(matrix),
        "window_delta": window,
        "peak_gain": peak,
        "reciprocity": reciprocity,
    }


def consistent(actual, saved):
    """Allow only roundoff from recomputing transforms on other BLAS builds."""
    if type(actual) is not type(saved):
        return False
    if isinstance(actual, dict):
        return actual.keys() == saved.keys() and all(
            consistent(v, saved[k]) for k, v in actual.items()
        )
    if isinstance(actual, list):
        return len(actual) == len(saved) and all(
            consistent(x, y) for x, y in zip(actual, saved)
        )
    if isinstance(actual, float):
        return math.isclose(actual, saved, rel_tol=1e-10, abs_tol=1e-14)
    return actual == saved


def read_run(folder):
    run = verify(folder / "run.json", "run")
    if manifest(folder, "run.json") != run["files"]:
        raise ValueError("Run artifacts changed")
    case = verify(folder / "case.json", "case")
    if case["sha256"] != run["case_sha256"]:
        raise ValueError("Run and case differ")
    if run.get("exit_codes") != [0] * len(case["settings"]["ports"]):
        raise ValueError("Missing successful excitations")
    m = load(folder / "model.json")
    if m["settings"] != case["settings"]:
        raise ValueError("Settings mismatch")
    results = reduce_run(folder, m)
    if not consistent(results, run["results"]):
        raise ValueError("Inconsistent solver result")
    return run, case, m


def metrics(matrix, mode, z):
    values = {
        f"S{i + 1}{j + 1}": complex_pairs(row)
        for i, col in enumerate(matrix)
        for j, row in enumerate(col)
    }
    if mode == "pair":
        t = np.array(
            [[1, -1, 0, 0], [0, 0, 1, -1], [1, 1, 0, 0], [0, 0, 1, 1]]
        ) / np.sqrt(2)
        mixed = np.einsum("ij,jkf,lk->ilf", t, matrix, t)
        values.update(
            Sdd11=complex_pairs(mixed[0, 0]),
            Sdd21=complex_pairs(mixed[1, 0]),
            Scd21=complex_pairs(mixed[3, 0]),
        )
    if mode == "coupled":
        values.update(NEXT=values["S21"], FEXT=values["S41"])
    return values


def touchstone(file, matrix, freq, z):
    n = len(matrix)
    if (
        matrix.shape != (n, n, len(freq))
        or n not in (1, 2, 4)
        or not np.isfinite(matrix).all()
    ):
        raise ValueError("Incomplete S matrix")
    with file.open("x") as f:
        print("# Hz S RI R", z, file=f)
        for i, hz in enumerate(freq):
            block = matrix[:, :, i]
            if n == 2:
                block = block.T
            for j, row in enumerate(block.reshape(-1, min(4, n * n))):
                print(
                    hz if j == 0 else " ",
                    *(value for v in row for value in (v.real, v.imag)),
                    file=f,
                )


def report(folder, out):
    run, case, m = read_run(folder)
    a = m["settings"]["analysis"]
    r = run["results"]
    s = np.array(r["s"])
    matrix = s[..., 0] + 1j * s[..., 1]
    z = a["reference_ohm"]
    status = (
        "rejected"
        if r["failures"]
        else "exploratory"
        if m["exploratory"]
        else "screened"
    )
    freq = a["frequencies_hz"]
    values = metrics(matrix, a["mode"], z)
    with stage(out, folder) as dest:
        if status != "rejected":
            touchstone(dest / f"network.s{len(matrix)}p", matrix, freq, z)
        return seal(
            dest / "report.json",
            "report",
            run_sha256=run["sha256"],
            case_sha256=case["sha256"],
            geometry_sha256=digest(case["geometry"]),
            board=case["board"],
            pcb=case["pcb"],
            copper=case["copper"],
            receipt=case["receipt"],
            status=status,
            grid_sha256=digest(m["grid"]),
            stack_sha256=digest(
                {
                    k: case["geometry"][k]
                    for k in ("layer_ids", "copper_mm", "dielectric_mm")
                }
            ),
            refinement=m.get("refinement"),
            cell_count=m["cells"],
            merged_slivers=m.get("merged_slivers", 0),
            resolved_loads=m["loads"],
            solver_threads=m["settings"]["mesh"].get("threads", 1),
            jobs=run.get("jobs", 1),
            drill_issues=m.get("drill_issues", []),
            fields={
                "axes": ["frequency", "component", "x", "y"],
                "components": ["x", "y", "z"],
                "surface": "top PEC",
                "heights_mm": case["settings"].get("field_heights_mm", []),
                "sampling": "complex frequency-domain vectors, node interpolation",
                "scale": "solver excitation units per drive, no power calibration",
            },
            field_bytes=m["field_bytes"],
            min_step_mm=m["min_mm"],
            max_growth=m["growth"],
            assumptions=m["assumptions"],
            failures=r["failures"],
            checks=r["checks"],
            versions=r["versions"],
            reference_ohm=z,
            mixed_ohm={"differential": 2 * z, "common": z / 2}
            if a["mode"] == "pair"
            else None,
            normalization="B = S A at measurement planes",
            window_delta=r["window_delta"],
            peak_gain=r["peak_gain"],
            reciprocity=r["reciprocity"],
            ports=m["ports"],
            frequencies_hz=freq,
            metrics=values,
            settings=case["settings"],
            source_sha256=case["source_sha256"],
            uncertainty="Requires independent mesh, domain, window and model bounds",
            claims="Numerical screening only. No hardware accuracy, antenna efficiency or compliance claims.",
        )
