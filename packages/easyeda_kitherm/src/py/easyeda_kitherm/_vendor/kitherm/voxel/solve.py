"""Solve a KiTherm project's conduction case on the voxel grid (GPU).

The loops follow the mesh method (elmer._natural_iterations + fem.solve_system):
  outer loop  natural-convection h per surface group from its mean surface
              temperature, until every h moves < 1 % (natural.TOL), at most
              natural.MAX_SOLVES solves;
  inner loop  radiation to ambient (grey, no view factors), Newton on the face
              temperature, h_rad = 4 eps sigma T0^3 about the last face
              temperature, until the largest face-temperature change < 1e-4 K.
Each face: conductance A / (rhalf + 1 / (h + h_rad)) to its reference, where h
is the boundary part's (mask resistance in series already, elmer.bc_parts).
"""
from __future__ import annotations

import time

import numpy as np

from . import raster as RA, surfaces as SU
from .fv import assemble, energy_balance

SIGMA = 5.670374419e-8

# grid defaults (mm): the in-plane cell size automatic (autosize.py: from the
# copper the heat must pass through next to each source and the sources'
# sizes, within the GPU's memory; 0.2 mm on the buck board); 0.2 mm dielectric
# cells, 0.1 mm cells inside the parts (the Q2 gap check: 0.35 -> 0.1 mm took
# Q2's gap to the mesh method from 1.9 to 1.4 K, case_studies/voxel_gpu
# REPORT 5.5)
DEFAULTS = {"cell_mm": "auto", "dz_dielectric_mm": 0.2, "dz_part_mm": 0.1, "cell_part_mm": 0.0, "grading": 1.25,
            "margin_mm": 1.0, "dz_part_max_mm": 0.0}


def is_auto(v) -> bool:
    """Is a cell_mm value the automatic size? ("auto", or missing / 0 / empty)."""
    if isinstance(v, str):
        return v.strip().lower() in ("", "auto")
    return not v


def settings(proj: dict, resolve: bool = True, log=None) -> dict:
    """The project's voxel grid settings ("voxel": {...}) over the defaults.
    cell_mm: the in-plane cell size, a number (mm) or "auto" (the default:
    autosize.choose; resolved to a number here unless resolve is False, and
    then "auto" holds autosize's answer: the size, why, the cell count and
    budget), cell_part_mm: the in-plane cell size under the heat sources
    (local refinement, raster.local_lines; 0 = the same as cell_mm
    everywhere), grading: how fast cells grow away from them, margin_mm: how
    far the fine cells reach past a source, dz_part_max_mm: the tallest part
    cell (cells grow from dz_part_mm next to each flat face of a part; 0 = no
    growth)."""
    s = dict(DEFAULTS)
    for k, v in (proj.get("voxel") or {}).items():
        if k not in DEFAULTS:
            continue
        if k == "cell_mm" and is_auto(v):
            s[k] = "auto"
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"voxel grid: {k} must be a number in mm, not {v!r}") from None
        if v:
            s[k] = v
    if s["cell_mm"] == "auto" and resolve:
        from . import autosize
        a = autosize.choose(proj, settings={k: v for k, v in s.items() if k != "cell_mm"})
        s["cell_mm"] = a["cell_mm"]
        s["auto"] = autosize.brief(a)
        if log:
            log(autosize.summary(a))
    return s


def build_args(s: dict) -> dict:
    """raster.build's grid arguments (metres) from settings()."""
    return dict(h=s["cell_mm"] * 1e-3, dz_diel=s["dz_dielectric_mm"] * 1e-3, dz_body=s["dz_part_mm"] * 1e-3,
                h_part=(s["cell_part_mm"] * 1e-3) or None, ratio=s["grading"], margin=s["margin_mm"] * 1e-3,
                dz_body_max=(s["dz_part_max_mm"] * 1e-3) or None)


def face_theta(f, theta, p):
    """theta on the face: from (tc - tf) / rhalf = h (tf - theta_ref)."""
    tc = theta.ravel()[f.cell]
    h = np.broadcast_to(np.asarray(p.get("h", 0.0), float), tc.shape)
    th = np.broadcast_to(np.asarray(p.get("theta", 0.0), float), tc.shape)
    rh = f.rhalf
    fin = np.isfinite(rh)
    rhf = np.where(fin, rh, 0.0)
    return np.where(fin, (tc + rhf * h * th) / (1.0 + rhf * h), th)


def _solve(op, b, x0, tol, solver):
    if callable(solver):                          # tests: a reference solver
        return solver(op, b, x0, tol)
    from .native import solve_refined_native
    return solve_refined_native(op, b, backend=solver, x0=x0, tol=tol, pre=2, post=2)


def solve_project(proj, solver=None, tol=1e-9, log=print, frozen_h=None, rad_tol=1e-4, max_rad=30, grid=None,
                  rad_lin=None):
    """-> (res, raster, theta, recs, prts). solver: None (the GPU backend),
    a backend name, or a callable(op, b, x0, tol) -> (x, info) for tests.
    frozen_h: natural-convection h per group, kept (no h loop).
    rad_lin: callable(Faces) -> face temperatures (K) of a solved case:
    radiation linearised there (the secant h_rad = eps sigma (Tf^2 + Ta^2)
    (Tf + Ta), frozen), so the problem is linear and one solve settles it
    (the studies' unit solves, kitherm.voxel.studies; as elmer's _rad_lin)."""
    from .. import natural as N
    g = dict(settings(proj, log=log), **(grid or {}))
    if grid and "cell_mm" in grid:
        g.pop("auto", None)                      # a size given here is not the automatic one
    t0 = time.perf_counter()
    r = RA.build(proj, log=log, **build_args(g))
    t1 = time.perf_counter()
    log(f"voxel grid: {r.model.grid.describe()}; {int(r.model.active.sum()):,} active ({t1 - t0:.1f} s)")
    vt = r.frame.get("via_types") or []
    if vt:
        by = {}
        for row in vt:
            by[row["model"]] = by.get(row["model"], 0) + row["count"]
        log("vias: " + ", ".join(f"{n} by {m}" for m, n in by.items())
            + f" (via model: {(proj.get('materials') or {}).get('via_model') or 'auto'})")
    groups = SU.classify(r)
    groups, split, op_mask = SU.split_mask(groups, proj, r.frame, log=log)
    info = SU.board_info(r, proj)
    t2 = time.perf_counter()
    ta = float(proj.get("ambient_C", 25.0))
    Ta = ta + 273.15
    nat_h = dict(frozen_h) if frozen_h else None
    theta = np.zeros(r.model.grid.shape)
    hist, solves = [], []
    timing = {"raster": t1 - t0, "surfaces": t2 - t1, "assemble": 0.0, "solve": 0.0}
    n_solve = 0
    while True:
        prts = SU.parts(proj, groups, split, op_mask, info, nat_h)
        tf0, last_tf = {}, {}
        for _ in range(max_rad):
            bcs = []
            for ip, p in enumerate(prts):
                for gname in p["groups"]:
                    f = groups.get(gname)
                    if f is None:
                        continue
                    if p["type"] == "flux":
                        bcs.append((f, "flux", {"q": float(p.get("q", 0.0)), "name": gname, "part": ip}))
                        continue
                    hc = float(p.get("h") or 0.0)
                    eps = float(p.get("emissivity") or 0.0)
                    th = float(p.get("T", ta)) - ta
                    if p["type"] == "fixed" and not p.get("via_interface"):
                        bcs.append((f, "fixed", {"theta": th, "name": gname, "part": ip}))
                        continue
                    key = (ip, gname)
                    if eps > 0 and rad_lin is not None:          # linearised at a solved case: exact there
                        Tf = np.asarray(rad_lin(f), float)
                        hr = eps * SIGMA * (Tf ** 2 + Ta ** 2) * (Tf + Ta)
                        hn = hc + hr
                        tref = (hc * (th + Ta) + hr * Ta) / hn
                        bcs.append((f, "conv", {"h": hn, "theta": tref - Ta, "name": gname, "eps": eps, "hc": hc,
                                                "theta_air": th, "key": key, "part": ip, "rad_lin": True}))
                    elif eps > 0:
                        T0 = tf0.get(key, np.full(len(f.cell), Ta + 20.0))
                        hn = hc + 4 * eps * SIGMA * T0 ** 3
                        tref = (hc * (th + Ta) + eps * SIGMA * (3 * T0 ** 4 + Ta ** 4)) / hn
                        bcs.append((f, "conv", {"h": hn, "theta": tref - Ta, "name": gname, "eps": eps, "hc": hc,
                                                "theta_air": th, "key": key, "part": ip}))
                    else:
                        bcs.append((f, "conv", {"h": hc, "theta": th, "name": gname, "eps": 0.0, "hc": hc,
                                                "theta_air": th, "key": key, "part": ip}))
            ta0 = time.perf_counter()
            op, b, recs = assemble(r.model, bcs)
            ta1 = time.perf_counter()
            theta, sinfo = _solve(op, b, theta, tol, solver)
            ta2 = time.perf_counter()
            timing["assemble"] += ta1 - ta0
            timing["solve"] += ta2 - ta1
            solves.append({k: v for k, v in sinfo.items() if isinstance(v, (int, float, str))})
            if rad_lin is not None:
                break                                    # linear: nothing to iterate
            worst = 0.0
            for f, kind, p, G in recs:
                if kind != "conv" or p.get("eps", 0) <= 0:
                    continue
                tf = face_theta(f, theta, p) + Ta
                key = p["key"]
                worst = max(worst, float(np.abs(tf - last_tf[key]).max()) if key in last_tf else 1e9)
                last_tf[key] = tf
                tf0[key] = tf
            if worst < rad_tol or not any(p.get("eps", 0) > 0 for _, k, p, _ in recs if k == "conv"):
                break
        n_solve += 1
        nat_parts = [p for p in prts if p.get("nat_key")]
        if not nat_parts or frozen_h:
            break
        temps = group_surface_temps(recs, theta, ta)
        cur = {p["nat_key"]: p["h_natural"] for p in nat_parts}
        new, worst = {}, 0.0
        for p in nat_parts:
            key = p["nat_key"]
            gname = key.split(":", 1)[1]
            if gname not in temps:
                new[key] = cur[key]
                continue
            kind, L = N.group_geometry(gname, proj, info)
            hn = N.mixed(N.h_value(kind, L, temps[gname] - ta, ta), p.get("h_forced"))
            new[key] = hn
            worst = max(worst, abs(hn / cur[key] - 1))
        hist.append(dict(solve=n_solve, worst=worst))
        log(f"natural convection, solve {n_solve}: largest h change {100 * worst:.1f} % "
            f"({len(solves)} linear solves so far)")
        if worst < N.TOL or n_solve >= N.MAX_SOLVES:
            break
        nat_h = new
    timing["total"] = time.perf_counter() - t0
    res = dict(natural=hist, linear_solves=len(solves), solves=solves, timing=timing, nat_h=nat_h,
               grid=r.model.grid.describe(), cells=int(r.model.grid.size), active=int(r.model.active.sum()),
               settings=g)
    return res, r, theta, recs, prts


def group_surface_temps(recs, theta, ta):
    acc = {}
    for f, kind, p, G in recs:
        if kind != "conv":
            continue
        tf = face_theta(f, theta, p) + ta
        a, s = acc.get(p["name"], (0.0, 0.0))
        acc[p["name"]] = (a + float(f.area.sum()), s + float((tf * f.area).sum()))
    return {k: s / a for k, (a, s) in acc.items() if a > 0}


def face_heat(f, kind, p, G, theta):
    """Heat out of the model through each face (W), and the convection /
    radiation split for convection faces (None otherwise)."""
    tc = theta.ravel()[f.cell]
    if kind == "flux":
        return -p["q"] * f.area * p.get("weight", 1.0), None, None
    q = G * (tc - np.broadcast_to(np.asarray(p.get("theta", 0.0), float), tc.shape))
    if kind != "conv":
        return q, None, None
    tf = face_theta(f, theta, p)
    qc = float(p.get("hc", 0.0)) * (tf - float(p.get("theta_air", 0.0))) * f.area
    return q, qc, q - qc


def results(proj, case, res, r, theta, recs, prts, extra=None):
    """results.json in the mesh method's shape (results.Case.analyse)."""
    from .. import project as P_
    ta = float(proj.get("ambient_C", 25.0))
    m = r.model
    act = m.active
    vol = m.grid.volumes()
    T = theta + ta
    by_group = {}
    for f, kind, p, G in recs:
        q, qc, qr = face_heat(f, kind, p, G, theta)
        tf = (face_theta(f, theta, p) if kind == "conv" else
              theta.ravel()[f.cell] if kind == "flux" else np.full(len(f.cell), float(p["theta"]))) + ta
        d = by_group.setdefault(p["name"], dict(heat_out_W=0.0, area_mm2=0.0, T_max_C=-1e9, _Ta=0.0))
        d["heat_out_W"] += float(q.sum())
        d["area_mm2"] += float(f.area.sum() * 1e6)
        d["T_max_C"] = max(d["T_max_C"], float(tf.max()) if len(tf) else -1e9)
        d["_Ta"] += float((tf * f.area).sum() * 1e6)
        if kind == "conv":
            d["conv_W"] = d.get("conv_W", 0.0) + float(qc.sum())
            d["rad_W"] = d.get("rad_W", 0.0) + float(qr.sum())
            d["h_W_m2K"] = float(p.get("hc", 0.0))
            d["emissivity"] = float(p.get("eps", 0.0))
    for d in by_group.values():
        a = d.pop("_Ta")
        d["T_mean_C"] = a / d["area_mm2"] if d["area_mm2"] else None
    bcs = []
    for p in prts:
        q = sum(by_group.get(g, {}).get("heat_out_W", 0.0) for g in p["groups"])
        qc = sum(by_group.get(g, {}).get("conv_W", 0.0) for g in p["groups"])
        qr = sum(by_group.get(g, {}).get("rad_W", 0.0) for g in p["groups"])
        conv = p["type"] == "convection"
        prev = next((x for x in bcs if x["name"] == p["name"]), None)
        if prev is None:
            bcs.append(dict(name=p["name"], type=p.get("bc_type") or p["type"], groups=list(p["groups"]),
                            heat_out_W=q, parts={p.get("part") or "all": q}, conv_W=qc if conv else None,
                            rad_W=qr if conv else None, h_mode="natural" if p.get("nat_key") else "fixed"))
        else:
            prev["groups"] += p["groups"]
            prev["heat_out_W"] += q
            if conv:
                prev["conv_W"] = (prev["conv_W"] or 0.0) + qc
                prev["rad_W"] = (prev["rad_W"] or 0.0) + qr
            prev["parts"][p.get("part") or "all"] = prev["parts"].get(p.get("part") or "all", 0.0) + q
    fixed = [p for p in prts if p["type"] == "fixed" or p.get("via_interface")]
    t_ref = min([float(p["T"]) for p in fixed]) if fixed else ta
    eb = energy_balance(m, recs, theta)
    p_in, q_out = eb["q_in"], eb["q_out"]
    sources = []
    for s in proj.get("sources", []):
        rs = r.sources.get(s["ref"])
        if rs is None or not rs["body"].any():
            continue
        body = rs["body"]
        tmax = float(T[body].max())
        pw = P_.source_power(s)
        solids = []
        for i, c in (rs.get("solids") or {}).items():
            if c.any():
                solids.append(dict(name=(rs.get("names") or {}).get(i, str(i)), id=i, power_W=float(m.q[c].sum()), T_max_C=float(T[c].max()), T_min_C=float(T[c].min()),
                                   T_mean_C=float((T[c] * vol[c]).sum() / vol[c].sum())))
        sources.append(dict(ref=s["ref"], power_W=pw, T_max_C=tmax,
                            T_mean_C=float((T[body] * vol[body]).sum() / vol[body].sum()),
                            rise_K=tmax - t_ref, rth_K_per_W=(tmax - t_ref) / pw if pw else None, solids=solids))
    bodies = {}
    srcmask = np.zeros(m.grid.shape, bool)
    for ref, rs in r.sources.items():
        if rs["body"].any():
            bodies["src_" + P_.safe(ref)] = dict(T_max_C=float(T[rs["body"]].max()), T_min_C=float(T[rs["body"]].min()))
            srcmask |= rs["body"]
    brd = act & ~srcmask
    if brd.any():
        bodies["board"] = dict(T_max_C=float(T[brd].max()), T_min_C=float(T[brd].min()))
    err_pct = 100 * (q_out - p_in) / p_in if p_in else None
    problems = []
    if p_in and abs(err_pct) > 2:
        problems.append(f"heat out ({q_out:.3g} W) differs from heat in ({p_in:.3g} W) by {err_pct:+.1f} %")
    if not np.all(np.isfinite(T[act])):
        problems.append("the solution has NaN/inf temperatures")
    from . import notes as _notes
    notes = _notes(proj) + [f"Solved on the voxel grid ({res['grid']}), {res['linear_solves']} GPU solves, "
             f"{res['timing']['total']:.1f} s"]
    au = (res.get("settings") or {}).get("auto")
    if au:
        notes.append(f"Cell size {au['cell_mm']:g} mm, automatic: {au['why']}"
                     + (f" (the board asked for {au['coarsened']['from_mm']:g} mm; coarsened to fit the GPU)" if au.get("coarsened") else ""))
    out = dict(case=case, method="voxel", engine="voxel", T_ref_C=t_ref, T_max_C=float(T[act].max()),
               T_min_C=float(T[act].min()), problems=problems, power_in_W=p_in, heat_out_W=q_out, fixed_loads_W=None,
               energy_error_pct=err_pct, energy_from="boundary law", notes=notes, adapt=None, left_out=r.frame.get("left_out") or [],
               sources=sources, boundaries=bcs, surfaces=by_group, bodies=bodies,
               cells=res["cells"], active_cells=res["active"], grid=res["grid"], voxel=res["settings"],
               timing=res["timing"], linear_solves=res["linear_solves"],
               cg_iterations=[int(x.get("inner_iters", 0)) for x in res["solves"]],
               gpu=(res["solves"] or [{}])[-1].get("backend"), via_types=r.frame.get("via_types") or [])
    out["vtu"] = str(P_.output_dir(proj) / case / "grid.vtr")      # the ParaView file the Results step names
    out.update(extra or {})
    return out


def run(proj: dict, case: str | None = None, log=print, solver=None):
    """Solve the project's case with the voxel method and write <output>/<case>/
    (kitherm.voxel.case). Raises VoxelUnavailable without a usable GPU."""
    from .. import project as P
    from . import case as C
    from .native import backend
    case = P.safe(case or proj.get("case") or "baseline")
    if solver is None or isinstance(solver, str):
        B = backend(solver)                      # fails early, with what to do, before the grid is built
        solver = B
        log(f"voxel method on the GPU ({B.name})")
    if (proj.get("airflow") or {}).get("enabled"):            # board and air together (kitherm.voxel.air)
        from . import air
        return air.run(proj, case, solver, log=log)
    res, r, theta, recs, prts = solve_project(proj, solver=solver, log=log)
    out = results(proj, case, res, r, theta, recs, prts)
    d = C.write(P.output_dir(proj) / case, proj, res, r, theta, recs, prts, out, log=log)
    log(f"voxel case '{case}': T max {out['T_max_C']:.2f} C, energy error {out['energy_error_pct'] or 0:+.3f} %, "
        f"{res['timing']['total']:.1f} s")
    return d, out
