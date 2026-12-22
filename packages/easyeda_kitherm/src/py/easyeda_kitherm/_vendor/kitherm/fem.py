"""The SPARTA solver path (UI: Solve › Solver › SPARTA; project solver.engine
"own"): our own finite-element code, with SPARTA for the linear solve. An
alternative to ElmerSolver.

What is ours and what is SPARTA's:
- ours (this file and mesh_io.py): read the Gmsh mesh (model.msh as a binary
  mesh) and the case elmer.write_sif describes; build the finite-element
  system (P1 tetrahedra, conductivities, heat sources, fixed T, convection,
  radiation by Newton, heat flux); write the result in Elmer's VTU layout so
  results.Case reads it unchanged;
- SPARTA's: solving the sparse system K T = f (a sparse direct solver; it
  does not mesh, assemble or apply boundary conditions). SciPy stands in when
  SPARTA is missing. docs/OWN_SOLVER.md has the full table.

Reads the case folder that elmer.write_sif prepares (case.sif plus the mesh
in <case>/mesh: mesh.npz from mesh_io, or Elmer's text mesh files) and writes the same result file Elmer would
(<case>/mesh/case_t0001.vtu, ASCII, coordinates in mm, temperature in K,
GeometryIds, "temperature loads"), so results.Case reads it unchanged.

Physics: div(k grad T) + q = 0 on linear tetrahedra (Galerkin P1), with
  Temperature = T                           Dirichlet, eliminated
  Heat Transfer Coefficient h, External T   Robin, consistent face mass;
                                            lumped for contacts (h >=
                                            ROBIN_LUMP_H: a cold plate
                                            through the mask or a TIM)
  Radiation "Idealized", Emissivity e       eps*sigma*(T^4 - Te^4), Newton,
                                            Gauss points on each face
  Restart File + Nonlinear System Max       one Picard step from the restart
  Iterations = 1 (with radiation)           field T* (as Elmer): radiation h
                                            eps*sigma*(T*^2 + Te^2)(T* + Te)
                                            frozen at each Gauss point, so
                                            the case is linear (coupling
                                            unit solves; T* in <restart>.npy)
  Heat Flux q                               Neumann (into the body)
  Heat Conductivity scalar or (3,3) tensor  per body; Heat Source per body
                                            (W/m3: write_sif sets Density 1)

Linear solver: SPARTA (sparse direct LDL^T, github.com/FennisRobert/SPARTA,
AGPL-3.0) when installed, else SciPy (CG + Jacobi, then SuperLU).

    python -m kitherm.fem <case dir> [--solver sparta|scipy-direct|scipy-cg]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

SIGMA = 5.670374e-08


# ---------------------------------------------------------------- inputs
def _read_table(path: Path):
    """Rows of whitespace-separated integers/floats; ragged rows allowed."""
    rows = path.read_text().split("\n")
    rows = [r.split() for r in rows if r.strip()]
    return rows


def read_mesh(mesh_dir: Path):
    """Elmer mesh: node xyz (mm), tets (0-based) with body ids, boundary
    triangles (0-based) with boundary ids."""
    raw = (mesh_dir / "mesh.nodes").read_text().split()
    a = np.array(raw, dtype=float).reshape(-1, 5)
    ids = a[:, 0].astype(np.int64)
    X = a[:, 2:5]
    inv = np.full(ids.max() + 1, -1, dtype=np.int64)
    inv[ids] = np.arange(len(ids))

    def split(path, first_node_col, want_type):
        txt = path.read_text().split("\n")
        out, tag = [], []
        for line in txt:
            p = line.split()
            if not p:
                continue
            t = int(p[first_node_col - 1])
            if t != want_type:
                if t in (510, 306):
                    raise ValueError("quadratic elements are not supported by this prototype")
                continue
            out.append(p[first_node_col:])
            tag.append(p[1])
        return np.array(out, dtype=np.int64), np.array(tag, dtype=np.int64)

    tet, body = split(mesh_dir / "mesh.elements", 3, 504)
    tri, bnd = split(mesh_dir / "mesh.boundary", 5, 303)
    return X, ids, inv[tet], body, inv[tri] if len(tri) else np.zeros((0, 3), np.int64), bnd


def read_mesh_2d(mesh_dir: Path):
    """Elmer 2D mesh (linear triangles 303, boundary lines 202): node xy (mm),
    triangles and lines (0-based) with their body / boundary ids."""
    a = np.array((mesh_dir / "mesh.nodes").read_text().split(), dtype=float).reshape(-1, 5)
    ids = a[:, 0].astype(np.int64)
    inv = np.full(ids.max() + 1, -1, dtype=np.int64)
    inv[ids] = np.arange(len(ids))

    def rows(path, col, want):
        out, tag = [], []
        for line in path.read_text().split("\n"):
            p = line.split()
            if p and int(p[col - 1]) == want:
                out.append(p[col:])
                tag.append(p[1])
            elif p and int(p[col - 1]) in (306, 203):
                raise ValueError("quadratic elements are not supported")
        return np.array(out, dtype=np.int64).reshape(len(out), -1), np.array(tag, dtype=np.int64)
    tri, body = rows(mesh_dir / "mesh.elements", 3, 303)
    lin, bnd = rows(mesh_dir / "mesh.boundary", 5, 202)
    return a[:, 2:5], ids, inv[tri], body, inv[lin] if len(lin) else np.zeros((0, 2), np.int64), bnd


def mesh_dim(mesh_dir: Path) -> int:
    """3 for tetrahedra, 2 for triangles (from mesh.header's element types)."""
    types = {int(l.split()[0]) for l in (mesh_dir / "mesh.header").read_text().splitlines()[2:] if l.split()}
    return 3 if any(t // 100 in (5, 8) for t in types) else 2


def assemble_2d(X, tri, body, lin, bnd, setup, axisym=False):
    """Linear triangles in (x, y) = (r, z) for axisymmetric cases. With
    axisym every integral carries r (2 pi left out on both sides): exact for
    P1 (stiffness A * r_mean, sources and edge loads with the r-weighted
    shape-function integrals)."""
    from scipy import sparse
    n = len(X)
    P = X[tri][:, :, :2]
    d1, d2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]
    det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
    A = np.abs(det) / 2
    # gradients of N0..N2: rows of [[y1-y2, x2-x1], [y2-y0, x0-x2], [y0-y1, x1-x0]] / det
    y, x = P[:, :, 1], P[:, :, 0]
    g = np.stack([np.stack([y[:, 1] - y[:, 2], x[:, 2] - x[:, 1]], 1),
                  np.stack([y[:, 2] - y[:, 0], x[:, 0] - x[:, 2]], 1),
                  np.stack([y[:, 0] - y[:, 1], x[:, 1] - x[:, 0]], 1)], 1) / det[:, None, None]
    ub = np.unique(body)
    Kt = np.stack([setup["k"][b][:2, :2] for b in ub])[np.searchsorted(ub, body)]
    w = x.mean(axis=1) if axisym else np.ones(len(tri))
    Ke = np.einsum("eia,eab,ejb->eij", g, Kt, g) * (A * w)[:, None, None]
    K = sparse.csr_matrix((Ke.ravel(), (np.repeat(tri, 3, axis=1).ravel(), np.tile(tri, (1, 3)).ravel())), shape=(n, n))
    f = np.zeros(n)
    for b_, q in setup["q"].items():
        m = body == b_
        if axisym:     # int N_i r dA = A (2 r_i + r_j + r_k) / 12
            r = x[m]
            fi = A[m, None] * (r + r.sum(axis=1, keepdims=True)) / 12
        else:
            fi = np.repeat(A[m, None] / 3, 3, axis=1)
        np.add.at(f, tri[m].ravel(), (q * fi).ravel())
    Kb, fb = K.tocsr(), f.copy()
    L = np.linalg.norm(X[lin[:, 1], :2] - X[lin[:, 0], :2], axis=1) if len(lin) else np.zeros(0)
    ra, rb = (X[lin[:, 0], 0], X[lin[:, 1], 0]) if len(lin) else (np.zeros(0), np.zeros(0))
    fixed = np.zeros(n, bool)
    Tfix = np.zeros(n)
    vals, R, C = [], [], []
    for bc in setup["bcs"]:
        m = np.isin(bnd, bc["ids"])
        if not m.any():
            continue
        e = lin[m]
        if axisym:     # int N_a r dl, int N_a N_b r dl on a straight edge
            la = L[m] * (2 * ra[m] + rb[m]) / 6
            lb = L[m] * (ra[m] + 2 * rb[m]) / 6
            Maa = L[m] * (3 * ra[m] + rb[m]) / 12
            Mab = L[m] * (ra[m] + rb[m]) / 12
            Mbb = L[m] * (ra[m] + 3 * rb[m]) / 12
        else:
            la = lb = L[m] / 2
            Maa = Mbb = L[m] / 3
            Mab = L[m] / 6
        if bc["type"] == "fixed":
            nn = np.unique(e.ravel())
            nn = nn[~fixed[nn]]
            fixed[nn] = True
            Tfix[nn] = bc["T"]
        elif bc["type"] == "convection":
            if bc.get("eps"):
                raise ValueError("radiation is not supported on 2D cases")
            h = bc["h"]
            Me = np.stack([np.stack([Maa, Mab], 1), np.stack([Mab, Mbb], 1)], 1) * h
            vals.append(Me.ravel())
            R.append(np.repeat(e, 2, axis=1).ravel())
            C.append(np.tile(e, (1, 2)).ravel())
            np.add.at(f, e[:, 0], h * bc["Te"] * la)
            np.add.at(f, e[:, 1], h * bc["Te"] * lb)
        elif bc["type"] == "flux":
            np.add.at(f, e[:, 0], bc["q"] * la)
            np.add.at(f, e[:, 1], bc["q"] * lb)
    if vals:
        K = K + sparse.csr_matrix((np.concatenate(vals), (np.concatenate(R), np.concatenate(C))), shape=(n, n))
    return K.tocsr(), f, fixed, Tfix, [], dict(V=A, bad=int((A <= 0).sum()), Kb=Kb, fb=fb)


def parse_sif(path: Path) -> dict:
    """The subset of keywords elmer.write_sif emits, as {section: {key: values}}."""
    secs, cur = {}, None
    for line in path.read_text().splitlines():
        s = line.strip()
        if not s or s.startswith("!"):
            continue
        if cur is None:
            cur = {}
            secs[s] = cur
            continue
        if s == "End":
            cur = None
            continue
        if "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = re.sub(r"\(.*\)", "", k).strip().lower()
        v = v.strip()
        m = re.match(r"(Real|Integer|Logical|String)\s+(.*)", v)
        if m:
            v = m.group(2)
        cur[k] = v.strip().strip('"') if not re.match(r"^-?[\d.]", v.strip()) else v.split()
    return secs


def _num(v):
    return [float(x) for x in (v if isinstance(v, list) else v.split())]


def case_setup(secs: dict) -> dict:
    """Bodies, materials, sources and BCs from the parsed sif."""
    get = lambda pre: {int(n.split()[-1]): d for n, d in secs.items()
                       if re.fullmatch(pre + r" \d+", n)}
    mats, bodies, bfs, bcs = get("Material"), get("Body"), get("Body Force"), get("Boundary Condition")
    scale = float(_num(secs["Simulation"].get("coordinate scaling", ["1"]))[0])
    T0 = _num(get("Initial Condition")[1]["temperature"])[0] if get("Initial Condition") else 298.15
    kb, qb = {}, {}
    for d in bodies.values():
        bid = int(_num(d["target bodies"])[0])
        m = mats[int(_num(d["material"])[0])]
        k = _num(m["heat conductivity"])
        kb[bid] = np.diag([k[0]] * 3) if len(k) == 1 else np.array(k).reshape(3, 3)
        if "body force" in d:
            bf = bfs[int(_num(d["body force"])[0])]
            rho = _num(m.get("density", ["1"]))[0]
            qb[bid] = _num(bf["heat source"])[0] * rho
    out = []
    for i, d in sorted(bcs.items()):
        b = dict(name=d.get("name", f"bc{i}"), ids=[int(x) for x in _num(d["target boundaries"])])
        if "temperature" in d:
            b.update(type="fixed", T=_num(d["temperature"])[0])
        elif "heat transfer coefficient" in d:
            b.update(type="convection", h=_num(d["heat transfer coefficient"])[0],
                     Te=_num(d["external temperature"])[0],
                     eps=_num(d["emissivity"])[0] if "radiation" in d else 0.0,
                     Tr=_num(d.get("radiation external temperature", d["external temperature"]))[0])
        elif "heat flux" in d:
            b.update(type="flux", q=_num(d["heat flux"])[0])
        else:
            continue
        out.append(b)
    sb = _num(secs.get("Constants", {}).get("stefan boltzmann", [str(SIGMA)]))[0]
    cs = str(secs["Simulation"].get("coordinate system", "Cartesian")).lower().replace(" ", "")
    restart = secs["Simulation"].get("restart file")
    nl_max = int(_num(get("Solver").get(1, {}).get("nonlinear system max iterations", ["30"]))[0])
    return dict(k=kb, q=qb, bcs=out, scale=scale, T0=T0, sigma=sb, axisym=cs.startswith("axi"),
                restart=restart if isinstance(restart, str) else None, nl_max=nl_max)


# ---------------------------------------------------------------- assembly
def tet_geometry(X, tet):
    """Volumes and shape-function gradients (n, 4, 3) of linear tets."""
    p = X[tet]
    J = np.stack([p[:, 1] - p[:, 0], p[:, 2] - p[:, 0], p[:, 3] - p[:, 0]], axis=1)   # rows = edges
    det = np.linalg.det(J)
    V = np.abs(det) / 6.0
    ok = V > 1e-30 * max(1.0, float(np.abs(X).max()) ** 3)
    Jinv = np.zeros_like(J)
    Jinv[ok] = np.linalg.inv(J[ok])
    g = np.empty((len(tet), 4, 3))
    g[:, 1:, :] = np.transpose(Jinv, (0, 2, 1))       # grad N_i (i=1..3) = column i of J^-1
    g[:, 0, :] = -g[:, 1:, :].sum(axis=1)
    return V, g, ok


def assemble(X, tet, body, tri, bnd, setup, T_lin=None):
    """T_lin (nodal K): radiation linearised at this field, a Robin term with
    h = eps sigma (T*^2 + Tr^2)(T* + Tr) at each face Gauss point (exact at
    T_lin), instead of the non-linear Radiation term."""
    from scipy import sparse
    n = len(X)
    # element matrices in chunks: the full (e, 4, 4) arrays plus COO
    # indices cost ~1 kB per tet, more than the factorization itself
    ub = np.unique(body)
    Kt = np.stack([setup["k"][b] for b in ub])
    f = np.zeros(n)
    K = sparse.csr_matrix((n, n))
    V = np.empty(len(tet))
    nbad = 0
    for a in range(0, len(tet), 250_000):
        t = tet[a:a + 250_000]
        Vc, g, ok = tet_geometry(X, t)
        V[a:a + len(t)] = Vc
        nbad += int((~ok).sum())
        Ke = np.einsum("eia,eab,ejb->eij", g, Kt[np.searchsorted(ub, body[a:a + len(t)])], g) * Vc[:, None, None]
        K = K + sparse.csr_matrix((Ke.ravel(), (np.repeat(t, 4, axis=1).ravel(), np.tile(t, (1, 4)).ravel())),
                                  shape=(n, n))
        del g, Ke
    for b, q in setup["q"].items():
        m = body == b
        np.add.at(f, tet[m].ravel(), np.repeat(q * V[m] / 4.0, 4))
    Kb, fb = K.tocsr(), f.copy()     # bulk only: Elmer's "Temperature Loads" = Kb T - fb
    vals, R, C = [], [], []
    fixed = np.zeros(n, bool)
    Tfix = np.zeros(n)
    rad = []
    p = X[tri]
    area = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    Mf = (np.ones((3, 3)) + np.eye(3)) / 12.0              # consistent P1 face mass / area
    Ml = np.eye(3) / 3.0                                   # lumped: the same total, on the diagonal
    for bc in setup["bcs"]:
        m = np.isin(bnd, bc["ids"])
        if not m.any():
            continue
        t, A = tri[m], area[m]
        if bc["type"] == "fixed":
            # a node on two fixed boundaries keeps the first one's T (as Elmer)
            nn = np.unique(t.ravel())
            nn = nn[~fixed[nn]]
            fixed[nn] = True
            Tfix[nn] = bc["T"]
        elif bc["type"] == "convection":
            if bc["h"] > 0:
                R.append(np.repeat(t, 3, axis=1).ravel())
                C.append(np.tile(t, (1, 3)).ravel())
                # a contact (h of thousands: a cold plate through the solder mask
                # or a TIM) is lumped: the consistent matrix's positive
                # off-diagonals then outweigh the laminate's conduction and the
                # solution dips below the plate (buck DC-DC, cold plate: 24.0 C
                # under a 25 C plate on the auto mesh; issue #22)
                Mh = Ml if bc["h"] >= ROBIN_LUMP_H else Mf
                vals.append((bc["h"] * A[:, None, None] * Mh[None]).ravel())
                np.add.at(f, t.ravel(), np.repeat(bc["h"] * bc["Te"] * A / 3.0, 3))
            if bc["eps"] > 0 and T_lin is not None:
                Tq = T_lin[t] @ QL.T                                       # (nf, nq)
                hq = bc["eps"] * setup["sigma"] * (Tq ** 2 + bc["Tr"] ** 2) * (Tq + bc["Tr"])
                c = hq * A[:, None] * QW[None, :]
                R.append(np.repeat(t, 3, axis=1).ravel())
                C.append(np.tile(t, (1, 3)).ravel())
                vals.append(np.einsum("fq,qi,qj->fij", c, QL, QL).ravel())
                np.add.at(f, t.ravel(), ((c * bc["Tr"]) @ QL).ravel())
            elif bc["eps"] > 0:
                rad.append(Radiation(t, A, bc["eps"], bc["Tr"], n))
        elif bc["type"] == "flux":
            np.add.at(f, t.ravel(), np.repeat(bc["q"] * A / 3.0, 3))
    if vals:
        K = K + sparse.csr_matrix((np.concatenate(vals), (np.concatenate(R), np.concatenate(C))), shape=(n, n))
    return K.tocsr(), f, fixed, Tfix, rad, dict(V=V, bad=nbad, Kb=Kb, fb=fb)


# ---------------------------------------------------------------- solvers
# Robin terms with h at or above this (W/m2K) are lumped onto the nodes:
# contacts, where the consistent face mass breaks the discrete maximum
# principle on thin, poorly conducting layers. Natural or forced convection
# (h of tens) keeps the consistent matrix, as Elmer.
ROBIN_LUMP_H = 1000.0
GPU_RTOL = 1e-10       # refinement target (relative residual) for the GPU path
GPU_ACCEPT = 1e-8      # our own double-precision residual must be at most this
# Low memory (Settings › own solver, "solver_memory": "lowmem"): conjugate
# gradients instead of SPARTA's factorisation. LibreSolar BMS C1 (1.5 M
# nodes, 21.5 M nonzeros): direct 31 s / 5.4 GB; CG + pyamg smoothed
# aggregation 241 s / 1.3 GB (330 iterations); CG + Jacobi 352 s / 0.39 GB
# (5560 iterations); all within 2e-10 K of the direct solution.
LOWMEM_RTOL = 1e-10
LOWMEM_ACCEPT = 1e-7   # the true relative residual a low-memory solve must reach


_WARM: dict = {}       # low memory: the last field solved per case folder (the next round starts there)


def solver_memory() -> str:
    """"direct" (SPARTA's factorisation, the default) or "lowmem" (conjugate
    gradients): KT_LINEAR, else the setting "solver_memory" (Settings › Tool
    locations › Memory)."""
    v = (os.environ.get("KT_LINEAR") or "").strip().lower()
    if v not in ("direct", "lowmem"):
        try:
            from .elmer import load_settings
            v = str(load_settings().get("solver_memory") or "").lower()
        except Exception:      # noqa: BLE001
            v = ""
    return v if v in ("direct", "lowmem") else "direct"


def sparta_backend(backend: str | None = None) -> str:
    """"auto" (GPU when SPARTA can use one, else CPU), "gpu" or "cpu": the
    argument, else KT_SPARTA_BACKEND, else the setting "sparta_backend"."""
    b = backend or os.environ.get("KT_SPARTA_BACKEND")
    if not b:
        try:
            from .elmer import load_settings
            b = load_settings().get("sparta_backend")
        except Exception:      # noqa: BLE001
            b = None
    b = (b or "auto").lower()
    if b not in ("auto", "gpu", "cpu"):
        raise ValueError(f"unknown SPARTA backend {b!r} (auto, gpu or cpu)")
    return b


class Linear:
    """Factor once per pattern; SPARTA reuses its analysis on refactor.

    SPARTA backends:
      cpu  double precision LDL^T on the CPU (validated against Elmer)
      gpu  single-precision LDL^T on the GPU (Metal on Apple Silicon, Vulkan
           elsewhere), refined in double precision on the CPU to a relative
           residual of GPU_RTOL. Every solve is checked: SPARTA's factor
           quality, the refinement status, and our own double-precision
           residual (<= GPU_ACCEPT; a STAGNATED refinement within it counts). On a failure: the GPU again with
           equilibration, then the CPU; each step is logged and recorded.
      auto gpu when sparta.gpu_available(), else cpu
    hybrid (GPU only): the CPU factors part of the tree at the same time
    (Apple's shared memory); True or a fraction of the work.
    symmetric=False: an unsymmetric matrix (the air's convection-diffusion,
    airflow.py): SPARTA's LU on the whole matrix; SciPy: SuperLU (no CG)."""

    def __init__(self, kind, backend=None, hybrid=None, log=None, symmetric=True):
        self.kind, self.F, self.info = kind, None, {}
        self.symmetric = symmetric
        self.log = log or (lambda m: None)
        self.hybrid = hybrid
        self.backend = None
        if kind == "sparta":
            want = sparta_backend(backend)
            if want == "cpu":
                self.backend = "cpu"
            else:
                from .sparta_loader import import_sparta
                sparta = import_sparta()
                if sparta.gpu_available():
                    self.backend = "gpu"
                elif want == "gpu":
                    self.log(f"  SPARTA: no usable GPU ({sparta.gpu_status()}); using the CPU")
                    self.backend = "cpu"
                else:
                    self.backend = "cpu"
            self.info["backend"] = self.backend
        self.equilibrate = False

    def _analyze(self, A):
        from .sparta_loader import import_sparta
        sparta = import_sparta()
        gpu = self.backend == "gpu"
        kw = (dict(triangle="lower", mtype=sparta.MatrixType.REAL_SYMMETRIC, force_cpu=not gpu) if self.symmetric else
              dict(triangle="full", mtype=sparta.MatrixType.REAL_UNSYMMETRIC, force_cpu=not gpu))
        if gpu:
            kw.update(refinement_steps=-1, refinement_rtol=GPU_RTOL, equilibrate=self.equilibrate)
            if self.hybrid:
                kw["hybrid"] = self.hybrid
        else:
            kw.update(refinement_steps=0)
        return sparta.analyze(A, **kw)

    def _sparta(self, A, b):
        import warnings
        from scipy import sparse
        from .sparta_loader import import_sparta
        sparta = import_sparta()      # noqa: F841  (loaded; _analyze uses it)
        L = sparse.tril(A, format="csc") if self.symmetric else sparse.csc_matrix(A)
        t = time.perf_counter()
        if self.F is None:
            self.F = self._analyze(L)
            self.info["analyze_s"] = time.perf_counter() - t
            try:
                self.info["sparta_info"] = {k: (v if isinstance(v, (int, float, str, bool)) or v is None else str(v))
                                            for k, v in dict(self.F.info).items()}
            except Exception:      # noqa: BLE001
                pass
            self.F.factorize()
        else:
            self.F.factorize(matrix=L)
        if self.backend == "cpu":
            return np.real(self.F.solve(b))
        # GPU: check everything; never return an answer we could not verify
        why = None
        q = getattr(self.F, "quality", None)
        verdict = getattr(q, "verdict", "unknown") if q is not None else "unknown"
        if q is not None and getattr(q, "usable", True) is False:
            why = f"factor quality {verdict}"
        x = None
        if why is None:
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter("always")
                x = np.real(self.F.solve(b))
            reps = list(getattr(self.F, "refinement_reports", []) or [])
            r0 = reps[0] if reps else None
            status = str(getattr(r0, "status", "unknown")).split(".")[-1]
            res = float(np.linalg.norm(b - A @ x) / max(np.linalg.norm(b), 1e-300))
            num = lambda v, f=float: None if v is None else f(v)      # noqa: E731  (numpy -> JSON)
            self.info.setdefault("gpu_solves", []).append(dict(
                verdict=str(verdict), status=status, corrections=num(getattr(r0, "corrections", None), int),
                residual=res, est_rel_error=num(getattr(r0, "estimated_relative_error", None)),
                factor_s=num(getattr(self.F, "factor_seconds", None)), equilibrate=self.equilibrate,
                warnings=[str(m.message)[:200] for m in w if issubclass(m.category, Warning)]))
            # STAGNATED: the refinement stopped short of GPU_RTOL; our own
            # double-precision residual decides (Apple M6, the 4-layer buck DC-DC board: 4e-10,
            # 40x inside GPU_ACCEPT, was rejected twice per solve)
            ok_status = status in ("CONVERGED", "unknown") or (status == "STAGNATED" and res <= GPU_ACCEPT)
            if status == "STAGNATED" and ok_status:
                self.info["gpu_solves"][-1]["status"] = "STAGNATED (accepted)"
            if not ok_status or not np.all(np.isfinite(x)) or res > GPU_ACCEPT:
                why = f"refinement {status}, residual {res:.1e}"
        if why is None:
            return x
        # fall back: GPU with equilibration (once), then the CPU in double precision
        if not self.equilibrate:
            self.log(f"  SPARTA GPU: {why}; trying again with equilibration")
            self.equilibrate = True
        else:
            self.log(f"  SPARTA GPU: {why}; switching to the CPU (double precision)")
            self.backend = "cpu"
            self.info["backend"] = "cpu (after GPU)"
        self.info.setdefault("fallbacks", []).append(why)
        try:
            self.F.destroy()
        except Exception:      # noqa: BLE001
            pass
        self.F = None
        return self._sparta(A, b)

    def _lowmem(self, A, b, x0=None):
        """Conjugate gradients, preconditioned by pyamg's smoothed aggregation
        when pyamg is installed, else by the diagonal (Jacobi), from x0 (the
        caller's best guess: solve_system passes the current temperatures)."""
        from scipy import sparse
        from scipy.sparse import linalg as sla
        A = sparse.csr_matrix(A)
        n = A.shape[0]
        t = time.perf_counter()
        try:
            import pyamg
            ml = pyamg.smoothed_aggregation_solver(A, symmetry="symmetric")
            M, how, maxit = ml.aspreconditioner(cycle="V"), "pyamg smoothed aggregation", 5000
        except ImportError:
            M, how, maxit = sparse.diags(1.0 / A.diagonal()), "Jacobi", 200_000
        x0 = x0 if x0 is not None and len(x0) == n else None
        its = [0]

        def count(_):
            its[0] += 1
        nb = max(np.linalg.norm(b), 1e-300)
        for restart in range(4):
            # CG's own residual drifts from the true one over thousands of
            # iterations (Jacobi): restart from x until the true residual is met
            x, info = sla.cg(A, b, x0=x0, rtol=LOWMEM_RTOL, maxiter=maxit, M=M, callback=count)
            res = float(np.linalg.norm(A @ x - b) / nb)
            if not np.all(np.isfinite(x)) or res <= LOWMEM_ACCEPT:
                break
            x0 = x
        if not np.all(np.isfinite(x)) or res > LOWMEM_ACCEPT:
            raise RuntimeError(f"the low-memory solver (CG, {how}) did not converge: relative residual {res:.1e} after "
                               f"{its[0]} iterations. Use the direct solver (Settings › Memory and meshing).")
        lm = self.info.setdefault("lowmem", dict(preconditioner=how, its=[]))
        lm["its"].append(its[0])
        self.log(f"  low-memory solver (CG, {how}): {its[0]} iterations, residual {res:.1e}, "
                 f"{time.perf_counter() - t:.0f} s")
        return x

    def solve_many(self, A, bs):
        """Solve A x = b for each b in bs on one factor of A (a generator, so
        only one solution is held at a time). SPARTA: one factorisation, then
        back-substitutions; on the GPU each solve is checked as in _sparta and
        a failed one goes through _sparta again (equilibration, then the CPU).
        SciPy: one SuperLU factor (CG solves each in turn)."""
        from scipy import sparse
        from scipy.sparse import linalg as sla
        it = iter(bs)
        first = next(it, None)
        if first is None:
            return
        t = time.perf_counter()
        if self.kind == "sparta":
            yield self._sparta(A, first)          # analyse + factor (+ the GPU checks)
            self.info.setdefault("linear_s", []).append(time.perf_counter() - t)
            for b in it:
                t = time.perf_counter()
                x = np.real(self.F.solve(b))
                if self.backend != "cpu":
                    res = float(np.linalg.norm(b - A @ x) / max(np.linalg.norm(b), 1e-300))
                    if not np.all(np.isfinite(x)) or res > GPU_ACCEPT:
                        self.log(f"  SPARTA GPU: back-substitution residual {res:.1e}; solving this one again")
                        x = self._sparta(A, b)
                self.info.setdefault("linear_s", []).append(time.perf_counter() - t)
                yield x
            return
        if self.kind == "scipy-direct":
            lu = sla.splu(sparse.csc_matrix(A))
            for b in (first, *it):
                yield lu.solve(b)
            self.info.setdefault("linear_s", []).append(time.perf_counter() - t)
            return
        for b in (first, *it):
            yield self.solve(A, b)

    def solve(self, A, b, x0=None):
        """x0: a starting guess, used by the low-memory (iterative) solver only."""
        from scipy import sparse
        from scipy.sparse import linalg as sla
        t = time.perf_counter()
        if not self.symmetric and A is getattr(self, "_last", None):
            # the same unsymmetric matrix again (the air, each round of the
            # loop: only the tile temperatures change): back-substitution only
            x = np.real(self._factor_solve(b))
            self.info.setdefault("linear_s", []).append(time.perf_counter() - t)
            return x
        if not self.symmetric:
            self._last = A
            if self.kind == "lowmem":
                self.log("  low-memory solver: this system is not symmetric (the air); solved directly")
            if self.kind == "sparta":
                x = self._sparta(A, b)
                self._factor_solve = self.F.solve
            else:
                lu = sla.splu(A.tocsc())
                self._factor_solve = lu.solve
                x = lu.solve(b)
            self.info.setdefault("linear_s", []).append(time.perf_counter() - t)
            return x
        if self.kind == "sparta":
            x = self._sparta(A, b)
        elif self.kind == "lowmem":
            x = self._lowmem(A, b, x0)
        elif self.kind == "scipy-direct" or not self.symmetric:
            x = sla.spsolve(A.tocsc(), b)
        else:
            d = A.diagonal()
            M = sparse.diags(1.0 / d)
            x, it = sla.cg(A, b, rtol=1e-10, maxiter=20000, M=M)
            if it:
                raise RuntimeError(f"CG did not converge ({it})")
        self.info.setdefault("linear_s", []).append(time.perf_counter() - t)
        return x


# 7-point degree-5 Dunavant rule on the triangle (barycentric, weights sum 1):
# exact for N_i * T^4 on a linear triangle (a degree-5 polynomial).
_a1, _b1, _a2, _b2 = 0.059715871789770, 0.470142064105115, 0.797426985353087, 0.101286507323456
QL = np.array([[1 / 3, 1 / 3, 1 / 3], [_a1, _b1, _b1], [_b1, _a1, _b1], [_b1, _b1, _a1],
               [_a2, _b2, _b2], [_b2, _a2, _b2], [_b2, _b2, _a2]])
QW = np.array([0.225] + [0.132394152788506] * 3 + [0.125939180544827] * 3)


class Radiation:
    """eps*sigma*(T^4 - Tr^4) on boundary faces, integrated at Gauss points
    over each face (as Elmer does), not lumped to the nodes."""

    def __init__(self, tri, area, eps, Tr, n):
        self.tri, self.area, self.eps, self.Tr, self.n = tri, area, eps, Tr, n

    def terms(self, T, sigma, jac=True):
        """(nodal residual r, Jacobian dr/dT as a sparse matrix or None)."""
        from scipy import sparse
        Tq = T[self.tri] @ QL.T                                     # (nf, nq)
        c = self.eps * sigma * self.area[:, None] * QW[None, :]     # (nf, nq)
        fq = c * (Tq ** 4 - self.Tr ** 4)
        r = np.zeros(self.n)
        np.add.at(r, self.tri.ravel(), (fq @ QL).ravel())          # sum_q f_q N_i(q)
        if not jac:
            return r, None
        dq = 4 * c * Tq ** 3                                        # (nf, nq)
        Je = np.einsum("fq,qi,qj->fij", dq, QL, QL)
        J = sparse.csr_matrix((Je.ravel(), (np.repeat(self.tri, 3, axis=1).ravel(),
                                            np.tile(self.tri, (1, 3)).ravel())), shape=(self.n, self.n))
        return r, J


def solve_system(K, f, fixed, Tfix, rad, sigma, T0, kind="sparta", log=print, backend=None, hybrid=None, lin=None):
    """Steady state with Dirichlet elimination; Newton on radiation."""
    free = ~fixed
    Kff = K[free][:, free].tocsr()
    rhs0 = f[free] - K[free][:, fixed] @ Tfix[fixed]
    lin = lin or Linear(kind, backend=backend, hybrid=hybrid, log=log)     # reuse one: refactor, no re-analysis
    T = np.where(fixed, Tfix, T0)
    for it in range(1, 31):
        if rad:
            r = np.zeros(len(T))
            J = None
            for R in rad:
                ri, Ji = R.terms(T, sigma)
                r += ri
                J = Ji if J is None else J + Ji
            # Newton: (K + J) dT = -(K T - f + r)
            res = (Kff @ T[free] - rhs0) + r[free]
            A_ = Kff + J[free][:, free]
            if lin.kind == "lowmem":
                # iterative: the same step written for the new T, from the
                # current T, so its work shrinks as Newton converges
                dT = lin.solve(A_, A_ @ T[free] - res, x0=T[free]) - T[free]
            else:
                dT = lin.solve(A_, -res)
            T[free] += dT
            step = float(np.abs(dT).max())
            log(f"  radiation Newton {it}: max change {step:.3e} K")
            if step < 1e-8 * max(1.0, float(np.abs(T).max())):
                break
        else:
            T[free] = lin.solve(Kff, rhs0, x0=T[free] if lin.kind == "lowmem" else None)
            break
    loads = K @ T - f          # nodal reaction heat (W); nonzero only at fixed nodes
    for R in rad:
        loads += R.terms(T, sigma, jac=False)[0]
    loads[free] = 0.0
    return T, loads, lin.info


# ---------------------------------------------------------------- convection-diffusion (airflow)
def boundary_normals(X, tet, tri):
    """Unit outward normals of boundary triangles (the side away from the tet they bound)."""
    f = np.concatenate([tet[:, [1, 2, 3]], tet[:, [0, 2, 3]], tet[:, [0, 1, 3]], tet[:, [0, 1, 2]]])
    opp = np.concatenate([tet[:, 0], tet[:, 1], tet[:, 2], tet[:, 3]])
    fk = np.sort(f, axis=1)
    tk = np.sort(tri, axis=1)
    n = int(X.shape[0]) + 1
    kf = (fk[:, 0] * n + fk[:, 1]) * n + fk[:, 2]
    kt = (tk[:, 0] * n + tk[:, 1]) * n + tk[:, 2]
    order = np.argsort(kf)
    pos = np.searchsorted(kf[order], kt)
    pos = np.minimum(pos, len(order) - 1)
    hit = kf[order][pos] == kt
    o = opp[order][pos]
    P = X[tri]
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1), 1e-300)[:, None]
    away = np.einsum("ij,ij->i", nrm, P.mean(axis=1) - X[o])
    nrm[away < 0] *= -1
    nrm[~hit] = 0.0
    return nrm


def _outflow_elements(A, un, rho_cp):
    """Per-face rho cp int N_i N_j (u.n) dA (f, 3, 3); un: nodal u.n (f, 3)."""
    # int N_i N_j N_k = A/10 (i=j=k), A/30 (two equal), A/60 (all different)
    Be = np.empty((len(A), 3, 3))
    for i in range(3):
        for j in range(3):
            Be[:, i, j] = 0
            for kk in range(3):
                e = [i, j, kk]
                m = max(e.count(0), e.count(1), e.count(2))
                Be[:, i, j] += un[:, kk] * A * {1: 1 / 60, 2: 1 / 30, 3: 1 / 10}[m]
    return Be * rho_cp


def outflow_matrix(X, tri, vel, nrm, rho_cp):
    """rho cp int_face N_i N_j (u.n) dA over boundary faces (exact for linear u.n):
    the energy leaving with the air in the divergence form. Faces where u.n is
    zero (walls, slip) add nothing; the inlet's rows are fixed."""
    from scipy import sparse
    P = X[tri]
    A = 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
    un = np.einsum("fka,fa->fk", vel[tri], nrm)               # (f, 3) nodal u.n
    Be = _outflow_elements(A, un, rho_cp)
    n = len(X)
    return sparse.csr_matrix((Be.ravel(), (np.repeat(tri, 3, axis=1).ravel(), np.tile(tri, (1, 3)).ravel())),
                             shape=(n, n))


def _advection_elements(V, g, ue, ke, rho_cp, supg, conservative, GG=None):
    """Element matrices (e, 4, 4) of assemble_advection: diffusion,
    convection (Galerkin, or the divergence form) and SUPG. GG: the
    velocity-free int grad N_i . grad N_j (V g g^T), when kept."""
    if GG is None:
        GG = np.einsum("eia,eja->eij", g, g) * V[:, None, None]
    Ke = np.asarray(ke)[..., None, None] * GG
    # int N_i (u . grad N_j) = V/20 (u_i + sum_k u_k) . grad N_j
    w = (ue + ue.sum(axis=1, keepdims=True)) * (V[:, None, None] / 20.0)
    C = rho_cp * np.einsum("eia,eja->eij", w, g)
    # divergence form: -int T u.grad N_i = -(the transpose)
    Ke += -np.transpose(C, (0, 2, 1)) if conservative else C
    if supg:
        um = ue.mean(axis=1)                            # (e, 3)
        un = np.linalg.norm(um, axis=1)
        ug = np.einsum("ea,eja->ej", um, g)             # u . grad N_j
        s = np.abs(ug).sum(axis=1)
        h = np.where(s > 0, 2 * un / np.maximum(s, 1e-300), 0.0)
        pe = rho_cp * un * h / (2 * ke)
        xi = np.where(pe > 1e-6, 1 / np.tanh(np.maximum(pe, 1e-6)) - 1 / np.maximum(pe, 1e-6), pe / 3)
        tau = np.where(un > 0, h / (2 * np.maximum(un, 1e-300)) * xi, 0.0)
        Ke += (rho_cp * tau * V)[:, None, None] * ug[:, :, None] * ug[:, None, :]
    return Ke


def assemble_advection(X, tet, vel, k, rho_cp, supg=True, conservative=False, tri=None):
    """Steady rho cp u.grad T = div(k grad T) on linear tets, Galerkin plus
    SUPG (streamline upwind Petrov-Galerkin, Brooks & Hughes; tau from the
    element Peclet number, the streamline element length of Tezduyar).
    X in m, vel: nodal velocity (n, 3) in m/s, from the flow solve. The
    convection term uses the linear velocity exactly; SUPG the element mean.
    conservative: the convection in divergence form, div(rho cp u T), plus
    the outflow term on the boundary faces `tri`. Then the heat put in at
    fixed temperatures equals the heat carried out, exactly, even with a
    velocity that is not divergence-free cell by cell (Elmer's stabilised
    P1/P1: the convective form over-heated the air by 12-32 % on the 4-layer buck DC-DC board).
    Solve it for the rise above the inlet air (it is not shift-invariant).
    Returns the (unsymmetric) bulk matrix, CSR."""
    from scipy import sparse
    n = len(X)
    K = sparse.csr_matrix((n, n))
    for a in range(0, len(tet), 200_000):
        t = tet[a:a + 200_000]
        V, g, ok = tet_geometry(X, t)
        ue = vel[t]                                         # (e, 4, 3)
        # k: a number, or one per node (W/mK; the air's k plus a turbulent
        # conductivity from the flow's eddy viscosity), averaged per element
        ke = k if np.isscalar(k) else np.asarray(k, float)[t].mean(axis=1)
        Ke = _advection_elements(V, g, ue, ke, rho_cp, supg, conservative)
        Ke[~ok] = 0
        K = K + sparse.csr_matrix((Ke.ravel(), (np.repeat(t, 4, axis=1).ravel(), np.tile(t, (1, 4)).ravel())),
                                  shape=(n, n))
    if conservative:
        if tri is None:
            raise ValueError("the conservative form needs the boundary faces (tri)")
        K = K + outflow_matrix(X, tri, vel, boundary_normals(X, tet, tri), rho_cp)
    return K.tocsr()


def solve_advection(X, tet, tri, bnd, vel, k, rho_cp, fixed: dict, flux: dict | None = None,
                    kind: str | None = None, backend=None, log=print, cache: dict | None = None,
                    conservative=True, T_ref: float | None = None):
    """Air temperature with a given velocity. fixed: boundary id -> T (K),
    flux: boundary id -> W/m2 into the air; the rest insulated (or open
    outflow). X in m. Returns T (K), nodal loads (W, Elmer's sign: positive =
    heat into the air at fixed nodes), the Linear (reuse it next round: same
    matrix, so SPARTA only solves).
    cache: a dict kept between calls with the same mesh, velocity and
    boundary sets (the loop's rounds): the matrix is assembled and factored
    once, each later call is one back-substitution.
    conservative (default): the divergence form, energy-exact (see
    assemble_advection); solved for T - T_ref, T_ref the inlet air (K;
    default: the lowest fixed temperature)."""
    if kind is None:
        try:
            from .sparta_loader import import_sparta
            import_sparta()
            kind = "sparta"
        except ImportError:
            kind = "scipy-direct"
    n = len(X)
    t0 = time.perf_counter()
    cache = {} if cache is None else cache
    key = (tuple(sorted(fixed)), tuple(sorted(flux or {})), bool(conservative))
    if cache.get("key") != key:
        cache.clear()
        cache.update(key=key, K=assemble_advection(X, tet, vel, k, rho_cp, conservative=conservative, tri=tri))
    K = cache["K"]
    f = np.zeros(n)
    p = X[tri]
    area = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    for bid, q in (flux or {}).items():
        m = bnd == bid
        np.add.at(f, tri[m].ravel(), np.repeat(q * area[m] / 3.0, 3))
    fixed_n = np.zeros(n, bool)
    Tfix = np.zeros(n)
    if T_ref is None:
        T_ref = min(fixed.values()) if fixed else 0.0
    for bid, T in fixed.items():
        nn = np.unique(tri[bnd == bid].ravel())
        nn = nn[~fixed_n[nn]]
        fixed_n[nn] = True
        Tfix[nn] = T - T_ref                    # the rise above the inlet air
    free = ~fixed_n
    if "Kff" not in cache:
        cache["Kff"] = K[free][:, free].tocsr()
        cache["Kfx"] = K[free][:, fixed_n].tocsr()
        cache["lin"] = Linear(kind, backend=backend, log=log, symmetric=False)
    Kff, lin = cache["Kff"], cache["lin"]
    rhs = f[free] - cache["Kfx"] @ Tfix[fixed_n]
    t1 = time.perf_counter()
    T = Tfix.copy()
    T[free] = lin.solve(Kff, rhs)
    loads = K @ T
    loads[free] = 0.0
    info = dict(lin.info)
    if conservative:
        if "B" not in cache:
            cache["B"] = outflow_matrix(X, tri, vel, boundary_normals(X, tet, tri), rho_cp)
        info["heat_out_W"] = float((cache["B"] @ T).sum())      # carried out with the air
        info["heat_in_W"] = float(loads.sum())                 # put in at the fixed temperatures
    log(f"  air heat (own, {kind}{', conservative' if conservative else ''}): {n} nodes, {len(tet)} tets; "
        f"assemble {t1 - t0:.1f} s, solve {time.perf_counter() - t1:.1f} s")
    return T + T_ref, loads, info


class AdvectionStepper:
    """The air temperature for a velocity that changes a little from call to
    call (the buoyant flow's body force, every pseudo-time step of a round),
    on the same mesh with the same fixed temperatures. Kept between calls:
    - the tets' geometry and the sparse pattern (each call computes the
      element matrices of assemble_advection and adds them straight into
      the pattern: no COO -> CSR sort, no slicing into free and fixed);
    - with reuse=True only, the last factor: FGMRES on the new matrix,
      preconditioned by it and started from the last T; a new factor only
      when FGMRES needs more than `max_its` iterations. It keeps the factor
      in memory (the 4-layer buck DC-DC board: +1.5 GB) and, in round 1, where the flow changes
      fast, needed 17-25 iterations: no faster than a fresh factor with two
      runs on four cores. So by default each call factors and solves
      directly, and the factor is freed.
    The 4-layer buck DC-DC board, still air (1.13 M tets): assembly 4.5 s -> 1.7 s. The answer is
    the same system (direct, or FGMRES to `rtol`)."""

    def __init__(self, X, tet, tri, bnd, rho_cp, fixed: dict, T_ref: float, kind: str | None = None,
                 backend=None, rtol: float = 1e-8, max_its: int = 30, log=None, reuse: bool = False):
        from scipy import sparse
        if kind is None:
            try:
                from .sparta_loader import import_sparta
                import_sparta()
                kind = "sparta"
            except ImportError:
                kind = "scipy-direct"
        n = len(X)
        self.n, self.tet, self.tri, self.rho_cp, self.T_ref = n, tet, tri, rho_cp, T_ref
        self.rtol, self.max_its, self.log = rtol, max_its, log or (lambda *_: None)
        fixed_n = np.zeros(n, bool)
        Tfix = np.zeros(n)
        for bid, T in fixed.items():
            nn = np.unique(tri[bnd == bid].ravel())
            nn = nn[~fixed_n[nn]]
            fixed_n[nn] = True
            Tfix[nn] = T - T_ref
        self.fixed_n, self.free, self.Tfix = fixed_n, ~fixed_n, Tfix
        # geometry (no velocity in it)
        self.V, self.g, self.ok = tet_geometry(X, tet)
        P = X[tri]
        self.area = 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
        self.nrm = boundary_normals(X, tet, tri)
        # the pattern: every (i, j) of a tet; a boundary face's pairs are a tet's too
        ke = (np.repeat(tet, 4, axis=1).astype(np.int64) * n + np.tile(tet, (1, 4))).ravel()
        keys, inv = np.unique(ke, return_inverse=True)
        self.inv_e = inv.astype(np.int64 if len(keys) > 2 ** 31 - 1 else np.int32)
        kb = (np.repeat(tri, 3, axis=1).astype(np.int64) * n + np.tile(tri, (1, 3))).ravel()
        self.inv_b = np.searchsorted(keys, kb)
        self.nnz = len(keys)
        rows, cols = keys // n, keys % n
        idx = sparse.csr_matrix((np.arange(1, self.nnz + 1, dtype=float), (rows, cols)), shape=(n, n))
        del ke, keys, inv, kb, rows, cols
        pff = idx[self.free][:, self.free]
        pfx = idx[self.free][:, fixed_n]
        self.ff = (pff.data.astype(np.int64) - 1, pff.indices, pff.indptr, pff.shape)
        self.fx = (pfx.data.astype(np.int64) - 1, pfx.indices, pfx.indptr, pfx.shape)
        self.kind, self.backend, self.reuse = kind, backend, reuse
        self.lin = None
        self.x = None
        self.stats = dict(calls=0, factors=0, its=0)
        self.last = {}

    def _assemble(self, vel, k):
        """The full matrix's values in the kept pattern (assemble_advection,
        conservative, plus the outflow term)."""
        data = np.zeros(self.nnz)
        tet = self.tet
        for a in range(0, len(tet), 200_000):
            s = slice(a, a + 200_000)
            t = tet[s]
            ke = k if np.isscalar(k) else np.asarray(k, float)[t].mean(axis=1)
            Ke = _advection_elements(self.V[s], self.g[s], vel[t], ke, self.rho_cp, True, True)
            Ke[~self.ok[s]] = 0
            data += np.bincount(self.inv_e[16 * a:16 * (a + len(t))], weights=Ke.ravel(), minlength=self.nnz)
        un = np.einsum("fka,fa->fk", vel[self.tri], self.nrm)
        Be = _outflow_elements(self.area, un, self.rho_cp)
        data += np.bincount(self.inv_b, weights=Be.ravel(), minlength=self.nnz)
        return data

    def solve(self, vel, k):
        """T (K) for this velocity and conductivity (scalar or per node)."""
        from scipy import sparse
        t0 = time.perf_counter()
        data = self._assemble(vel, k)
        m, ind, ptr, sh = self.ff
        Kff = sparse.csr_matrix((data[m], ind, ptr), shape=sh)
        m, ind, ptr, sh = self.fx
        rhs = -(sparse.csr_matrix((data[m], ind, ptr), shape=sh) @ self.Tfix[self.fixed_n])
        t1 = time.perf_counter()
        its, res, fresh = 0, None, self.x is None or not self.reuse
        if not fresh:
            from .flow import fgmres
            x, its, res = fgmres(lambda v: Kff @ v, rhs, self.x, lambda v: np.real(self.lin._factor_solve(v)),
                                 rtol=self.rtol, restart=self.max_its, maxiter=self.max_its)
            fresh = not (np.isfinite(res) and res <= self.rtol)
        if fresh:                                  # a new factor (and its exact solve)
            self.lin = None                        # the old factor's memory first
            lin = Linear(self.kind, backend=self.backend, log=self.log, symmetric=False)
            x = lin.solve(Kff, rhs)
            self.lin = lin if self.reuse else None
            self.stats["factors"] += 1
        self.x = x
        self.stats["calls"] += 1
        self.stats["its"] += its
        self.last = dict(assemble_s=t1 - t0, solve_s=time.perf_counter() - t1, its=its, factored=fresh)
        T = self.Tfix.copy()
        T[self.free] = x
        return T + self.T_ref


# ---------------------------------------------------------------- output
def write_vtu(path: Path, X, tet, body, tri, bnd, T, loads):
    """ASCII VTU like Elmer's ResultOutputSolver (coordinates reverted to mm)."""
    nt, nb = len(tet), len(tri)
    kt, kb = tet.shape[1], (tri.shape[1] if nb else 1)
    vtk = {4: 10, 3: 5, 2: 3}                  # tetra, triangle, line
    conn = np.concatenate([tet.ravel(), tri.ravel()])
    offs = np.concatenate([kt * np.arange(1, nt + 1), kt * nt + kb * np.arange(1, nb + 1)])
    types = np.r_[np.full(nt, vtk[kt]), np.full(nb, vtk[kb])]
    geom = np.r_[body, bnd]

    def arr(a, fmt):
        return " ".join(fmt % v for v in a)
    with open(path, "w") as fh:
        fh.write('<?xml version="1.0"?>\n<VTKFile type="UnstructuredGrid" version="0.1" '
                 'byte_order="LittleEndian" header_type="UInt64">\n<UnstructuredGrid>\n'
                 f'<Piece NumberOfPoints="{len(X)}" NumberOfCells="{nt + nb}">\n<PointData>\n')
        fh.write('<DataArray type="Float64" Name="temperature" NumberOfComponents="1" format="ascii">\n')
        fh.write(arr(T, "%.10g") + "\n</DataArray>\n")
        fh.write('<DataArray type="Float64" Name="temperature loads" NumberOfComponents="1" format="ascii">\n')
        fh.write(arr(loads, "%.8g") + "\n</DataArray>\n</PointData>\n<CellData>\n")
        fh.write('<DataArray type="Int32" Name="GeometryIds" NumberOfComponents="1" format="ascii">\n')
        fh.write(arr(geom, "%d") + "\n</DataArray>\n</CellData>\n<Points>\n")
        fh.write('<DataArray type="Float64" NumberOfComponents="3" format="ascii">\n')
        fh.write(arr(X.ravel(), "%.10g") + "\n</DataArray>\n</Points>\n<Cells>\n")
        fh.write('<DataArray type="Int64" Name="connectivity" format="ascii">\n' + arr(conn, "%d") + "\n</DataArray>\n")
        fh.write('<DataArray type="Int64" Name="offsets" format="ascii">\n' + arr(offs, "%d") + "\n</DataArray>\n")
        fh.write('<DataArray type="UInt8" Name="types" format="ascii">\n' + arr(types, "%d") + "\n</DataArray>\n")
        fh.write("</Cells>\n</Piece>\n</UnstructuredGrid>\n</VTKFile>\n")


# ---------------------------------------------------------------- driver
def read_case(case_dir: Path, log=print):
    """A case folder's setup and mesh: (setup, X, tet, body, tri, bnd, dim,
    T_lin), T_lin being the field radiation is linearised at (or None)."""
    secs = parse_sif(case_dir / "case.sif")
    setup = case_setup(secs)
    if (case_dir / "mesh" / "mesh.npz").exists():      # binary mesh (mesh_io), straight from model.msh
        from .mesh_io import load_npz
        m = load_npz(case_dir / "mesh" / "mesh.npz")
        X, tet, body, tri, bnd = m["X"], m["bulk"], m["body"], m["bnd"], m["bnd_id"]
        dim = 3 if m["bulk_t"] == 504 else 2
    else:
        dim = mesh_dim(case_dir / "mesh")
        if dim == 2:
            X, _, tet, body, tri, bnd = read_mesh_2d(case_dir / "mesh")
        else:
            X, _, tet, body, tri, bnd = read_mesh(case_dir / "mesh")
    T_lin = None
    if dim == 3 and setup["restart"] and setup["nl_max"] == 1 and any(b.get("eps") for b in setup["bcs"]):
        # one Picard step from the restart field, as Elmer: radiation frozen at it
        T_lin = np.load(case_dir / (Path(setup["restart"]).stem + ".npy")).astype(float)
        if len(T_lin) != len(X):
            raise RuntimeError(f"restart field has {len(T_lin)} values for {len(X)} nodes")
        log(f"radiation linearised at the restart field ({Path(setup['restart']).stem}.npy): one linear solve")
    return setup, X, tet, body, tri, bnd, dim, T_lin


def _default_kind(kind):
    if kind is None and solver_memory() == "lowmem":
        return "lowmem"
    if kind is None:
        try:
            from .sparta_loader import import_sparta
            import_sparta()
            kind = "sparta"
        except ImportError:
            kind = "scipy-direct"
    return kind


def solve_case_units(case_dir: Path, groups: dict, kind: str | None = None, log=print, backend: str | None = None,
                     hybrid=None) -> dict:
    """Superposition on one factorisation (analysis.coupling): the case folder
    is solved once with every heat source off (T0) and once per source with
    only that source's bodies heated (groups: {ref: [body ids]}, at the Heat
    Source the case.sif gives them), all on one factor of the same matrix.
    The case must be linear: any boundaries, but radiation only when it is
    linearised (a restart field and one nonlinear iteration in the case.sif,
    elmer.write_rad_lin).

    Writes the case's VTU with T0 (so results.Case can read the folder) and
    returns dict(stats, X, T0 (K), T={ref: field (K)}, loads={ref: nodal
    boundary heat (W)}), each T[ref] equal to a solve of the case with only
    that source on."""
    case_dir = Path(case_dir)
    kind = _default_kind(kind)
    t0 = time.perf_counter()
    setup, X, tet, body, tri, bnd, dim, T_lin = read_case(case_dir, log)
    if dim != 3:
        raise RuntimeError("superposition solve: 3D cases only")
    src_bodies = {int(b) for bs in groups.values() for b in bs}
    setup0 = dict(setup, q={b: q for b, q in setup["q"].items() if int(b) not in src_bodies})
    t1 = time.perf_counter()
    K, f0, fixed, Tfix, rad, ex = assemble(X * setup["scale"], tet, body, tri, bnd, setup0, T_lin=T_lin)
    if rad:
        raise RuntimeError("superposition solve: radiation is not linearised (no restart field)")
    if not fixed.any() and not any(b["type"] == "convection" for b in setup["bcs"]):
        raise RuntimeError("no fixed or convection boundary: the steady state is undefined")
    V = ex["V"]
    n = len(X)

    def source_vector(bids):
        f = np.zeros(n)
        for b in bids:
            q = setup["q"].get(b, setup["q"].get(int(b), 0.0))
            m = body == int(b)
            if q and m.any():
                np.add.at(f, tet[m].ravel(), np.repeat(q * V[m] / 4.0, 4))
        return f
    fsrc = {r: source_vector(bs) for r, bs in groups.items()}
    t2 = time.perf_counter()
    log(f"{n} nodes, {len(tet)} tets, {len(tri)} boundary faces, {int(fixed.sum())} fixed nodes, {K.nnz} nonzeros; "
        f"solver {kind}: one factor for the case with no power and {len(groups)} source(s) at 1 W")
    free = ~fixed
    Kff = K[free][:, free].tocsr()
    rhs0 = f0[free] - K[free][:, fixed] @ Tfix[fixed]
    lin = Linear(kind, backend=backend, hybrid=hybrid, log=log)
    refs = list(groups)
    sols = lin.solve_many(Kff, [rhs0] + [fsrc[r][free] for r in refs])
    T0 = np.where(fixed, Tfix, 0.0)
    T0[free] = next(sols)
    out_T, out_loads = {}, {}
    for r in refs:
        u = np.zeros(n)
        u[free] = next(sols)
        T = T0 + u
        out_T[r] = T
        # nodal heat leaving through the boundaries, as solve_case (bulk equations only)
        out_loads[r] = ex["Kb"] @ T - (ex["fb"] + fsrc[r])
    t3 = time.perf_counter()
    info = lin.info
    stats = dict(solver=kind, nodes=n, tets=len(tet), nnz=int(K.nnz), read_s=t1 - t0, assemble_s=t2 - t1,
                 solve_s=t3 - t2, units=len(refs), Tmax_C=float(T0.max() - 273.15),
                 **{k: v for k, v in info.items()})
    write_vtu(case_dir / "mesh" / "case_t0001.vtu", X, tet, body, tri, bnd, T0, ex["Kb"] @ T0 - ex["fb"])
    stats["write_s"] = time.perf_counter() - t3
    (case_dir / "fem_stats.json").write_text(json.dumps(stats, indent=1))
    log("  " + ", ".join(f"{k} {v:.3g}" if isinstance(v, float) else f"{k} {v}" for k, v in stats.items()
                         if not isinstance(v, (list, dict))))
    return dict(stats, X=X, T0=T0, T=out_T, loads=out_loads)


def solve_case(case_dir: Path, kind: str | None = None, log=print, write=True, backend: str | None = None,
               hybrid=None) -> dict:
    case_dir = Path(case_dir)
    kind = _default_kind(kind)
    t0 = time.perf_counter()
    setup, X, tet, body, tri, bnd, dim, T_lin = read_case(case_dir, log)
    t1 = time.perf_counter()
    if dim == 2:
        K, f, fixed, Tfix, rad, ex = assemble_2d(X * setup["scale"], tet, body, tri, bnd, setup, setup["axisym"])
    else:
        K, f, fixed, Tfix, rad, ex = assemble(X * setup["scale"], tet, body, tri, bnd, setup, T_lin=T_lin)
    t2 = time.perf_counter()
    log(f"{len(X)} nodes, {len(tet)} {'triangles' if dim == 2 else 'tets'}{' (axisymmetric)' if dim == 2 and setup['axisym'] else ''}, "
        f"{len(tri)} boundary {'edges' if dim == 2 else 'faces'}, {int(fixed.sum())} fixed nodes, "
        f"{K.nnz} nonzeros; solver {kind}")
    if ex["bad"]:
        log(f"  {ex['bad']} degenerate tetrahedra (no heat carried)")
    if not fixed.any() and not any(b["type"] == "convection" for b in setup["bcs"]):
        raise RuntimeError("no fixed or convection boundary: the steady state is undefined")
    # the 2D via cells are tiny: the CPU in double precision is always right for them
    T0 = setup["T0"]
    warm = _WARM.get(str(case_dir.resolve()))
    if kind == "lowmem" and warm is not None and len(warm) == len(X):
        T0 = warm              # the natural-convection rounds: start from the last round's field
    T, loads, info = solve_system(K, f, fixed, Tfix, rad, setup["sigma"], T0, kind, log,
                                  backend="cpu" if dim == 2 else backend, hybrid=hybrid)
    if kind == "lowmem":
        _WARM.clear()
        _WARM[str(case_dir.resolve())] = T.copy()
    if info.get("backend"):
        g = info.get("gpu_solves") or []
        log(f"  SPARTA backend: {info['backend']}" + (f"; GPU refinement: {g[-1]['status']}, {g[-1]['corrections']} "
            f"correction(s), residual {g[-1]['residual']:.1e}" if g and info["backend"] == "gpu" else "")
            + (f"; fallbacks: {'; '.join(info['fallbacks'])}" if info.get("fallbacks") else ""))
    # nodal heat leaving through every boundary (W), from the bulk equations
    # alone, as Elmer's Calculate Loads: the reaction at fixed nodes, h and
    # radiation heat at convection nodes, minus the flux in at flux nodes
    loads = ex["Kb"] @ T - ex["fb"]
    fixed_load = float(loads[fixed].sum())
    t3 = time.perf_counter()
    P_in = float(f.sum()) if not any(b["type"] in ("convection", "flux") for b in setup["bcs"]) else None
    stats = dict(solver=kind, nodes=len(X), tets=len(tet), nnz=int(K.nnz), read_s=t1 - t0,
                 assemble_s=t2 - t1, solve_s=t3 - t2, Tmax_C=float(T.max() - 273.15),
                 fixed_load_W=fixed_load, **{k: v for k, v in info.items()})
    if P_in is not None:
        stats["heat_in_W"] = P_in
    if write:
        write_vtu(case_dir / "mesh" / "case_t0001.vtu", X, tet, body, tri, bnd, T, loads)
        stats["write_s"] = time.perf_counter() - t3
        (case_dir / "fem_stats.json").write_text(json.dumps(stats, indent=1))
    log("  " + ", ".join(f"{k} {v:.3g}" if isinstance(v, float) else f"{k} {v}" for k, v in stats.items()
                         if not isinstance(v, (list, dict))))
    return dict(stats, T=T, X=X)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("case_dir")
    ap.add_argument("--solver", choices=["sparta", "scipy-direct", "scipy-cg", "lowmem"])
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--backend", choices=["auto", "gpu", "cpu"], help="SPARTA backend (default: KT_SPARTA_BACKEND / setting / auto)")
    ap.add_argument("--hybrid", type=float, default=None, help="GPU: share of the factorization the CPU takes (Apple)")
    a = ap.parse_args(argv)
    solve_case(Path(a.case_dir), a.solver, write=not a.no_write, backend=a.backend, hybrid=a.hybrid)


if __name__ == "__main__":
    sys.exit(main())
