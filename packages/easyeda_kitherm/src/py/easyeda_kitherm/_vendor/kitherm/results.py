"""Read a solved case and compute what the UI shows.

Inputs in <output>/<case>/: case.json, scalars.dat, mesh/case_t0001.vtu
(Elmer ResultOutputSolver, ASCII VTU), and <output>/model.msh (to know which
surface group every boundary triangle belongs to).

Computed:
  - per heat source: max / mean temperature, rise above the reference
    temperature (coolest fixed boundary, else ambient), thermal resistance
  - heat leaving through every boundary condition and surface group, from
    the temperature gradient of the tetrahedron behind each boundary face
    (and Elmer's own reaction loads for fixed-temperature boundaries)
  - energy balance (heat in vs heat out)
  - top / bottom surface temperature maps and vertical cross-sections

    python -m kitherm report project.thermal.json --case baseline
"""
from __future__ import annotations

import base64
import json
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from . import project as P_

K0 = 273.15
ENERGY_FAIL_PCT = 5.0          # an energy balance off by more than this (reaction heat / boundary laws): not a solution


def physical_problems(temp, meta: dict, t_ref: float, p_in: float, q_out: float, err_pct, energy_from: str) -> list[str]:
    """Why a solved field cannot be right (empty if it can): non-finite
    temperatures, a point colder than every boundary (heat sources only add
    heat), an absurd rise, or an energy balance far off. A singular system
    (a body with no path to a boundary) shows up as all of these."""
    out = []
    if not np.isfinite(temp).all():
        return ["temperatures are not finite"]
    t_min, t_max = float(temp.min()), float(temp.max())
    bcs = meta.get("bcs") or []
    temps = [float(meta.get("ambient_C", 25.0))] + [float(b["T"]) for b in bcs if b.get("T") is not None]
    cooling = any(b["type"] == "flux" and float(b.get("q") or 0) < 0 for b in bcs)
    if not cooling and t_min < min(temps) - 1.0:
        out.append(f"the coldest point ({t_min:.4g} °C) is below every boundary temperature ({min(temps):g} °C)")
    if t_max - t_ref > 1e4:
        out.append(f"the hottest point is {t_max - t_ref:.3g} K above the reference")
    if err_pct is not None and energy_from != "gradient estimate" and abs(err_pct) > ENERGY_FAIL_PCT:
        out.append(f"the energy balance is off by {err_pct:+.1f} % ({p_in:.4g} W in, {q_out:.4g} W out)")
    return out


def check(res: dict):
    """Raise when analyse() found the solution non-physical."""
    if res.get("problems"):
        raise RuntimeError(f"case {res.get('case')}: the solution is not physical: " + "; ".join(res["problems"])
                           + ". Usually a body with no path to the board or to a boundary (see the build log), or "
                           "a missing boundary condition. results.json is written and marked with these problems.")


# ---------------------------------------------------------------- readers
def _data_array(da, header_type="UInt32"):
    fmt = da.get("format", "ascii")
    typ = da.get("type", "Float64")
    dtype = {"Float32": np.float32, "Float64": np.float64, "Int32": np.int32, "Int64": np.int64,
             "UInt8": np.uint8, "UInt32": np.uint32, "UInt64": np.uint64, "Int8": np.int8}[typ]
    if fmt == "ascii":
        return np.array(da.text.split(), dtype=float).astype(dtype)
    if fmt == "binary":
        raw = base64.b64decode("".join(da.text.split()))
        hs = 8 if header_type == "UInt64" else 4
        n = struct.unpack("<Q" if hs == 8 else "<I", raw[:hs])[0]
        return np.frombuffer(raw[hs:hs + n], dtype=dtype).copy()
    raise ValueError(f"unsupported VTU data format: {fmt} (use Ascii Output = True)")


def read_vtu(path: Path):
    root = ET.parse(path).getroot()
    if root.get("compressor"):
        raise ValueError("compressed VTU not supported; set Ascii Output = True")
    ht = root.get("header_type", "UInt32")
    piece = root.find(".//Piece")

    def arr(parent, name=None):
        for da in piece.find(parent).findall("DataArray"):
            if name is None or da.get("Name") == name:
                return _data_array(da, ht)
        raise KeyError(f"{parent}/{name}")
    X = arr("Points").astype(float).reshape(-1, 3)
    conn = arr("Cells", "connectivity").astype(np.int64)
    offs = arr("Cells", "offsets").astype(np.int64)
    types = arr("Cells", "types").astype(int)
    geom = None
    cd = piece.find("CellData")
    if cd is not None:
        for da in cd.findall("DataArray"):
            if da.get("Name", "").lower() == "geometryids":
                geom = _data_array(da, ht).astype(int)
    temp = loads = None
    for da in piece.find("PointData").findall("DataArray"):
        n = da.get("Name", "").lower()
        if n.startswith("temperature") and "load" not in n and "flux" not in n:
            temp = _data_array(da, ht).astype(float)
        elif n == "temperature loads":         # Elmer's nodal reaction heat (W) at fixed temperatures
            loads = _data_array(da, ht).astype(float)
    if temp is None:
        raise KeyError("no temperature field in VTU")
    starts = np.r_[0, offs[:-1]]
    tet = types == 10
    idx = starts[tet][:, None] + np.arange(4)[None, :]
    T = conn[idx]
    # Elmer also writes the boundary triangles (type 5) with their boundary ids:
    # the case's own surfaces, whatever mesh is current now
    tr = types == 5
    tri = conn[starts[tr][:, None] + np.arange(3)[None, :]] if tr.any() else None
    tri_g = geom[tr] if (geom is not None and tr.any()) else None
    return X, T, (geom[tet] if geom is not None else None), temp, loads, tri, tri_g


def read_msh22(path: Path):
    """Nodes, triangles with physical tags, physical names of a Gmsh 2.2 ASCII file."""
    names, nodes, tris, tri_tag = {}, None, [], []
    with open(path) as fh:
        it = iter(fh)
        for line in it:
            s = line.strip()
            if s == "$PhysicalNames":
                n = int(next(it))
                for _ in range(n):
                    d, tag, name = next(it).split(maxsplit=2)
                    names[int(tag)] = (int(d), name.strip().strip('"'))
            elif s == "$Nodes":
                n = int(next(it))
                ids = np.empty(n, dtype=np.int64)
                xyz = np.empty((n, 3))
                for i in range(n):
                    p = next(it).split()
                    ids[i] = int(p[0])
                    xyz[i] = (float(p[1]), float(p[2]), float(p[3]))
                nodes = (ids, xyz)
            elif s == "$Elements":
                n = int(next(it))
                for _ in range(n):
                    p = next(it).split()
                    if p[1] == "2":
                        ntag = int(p[2])
                        tri_tag.append(int(p[3]) if ntag else 0)
                        tris.append([int(q) for q in p[3 + ntag:6 + ntag]])
    return names, nodes, np.array(tris, dtype=np.int64).reshape(-1, 3), np.array(tri_tag, dtype=int)


def group_temperatures(out_dir: Path, case: str) -> dict:
    """Area-weighted mean temperature (C) of every surface group of a solved
    case (natural.py updates h from it)."""
    c = Case(out_dir, case)
    Tm = c.temp[c.tri].mean(axis=1)
    out = {}
    for g in np.unique(c.tri_group):
        m = c.tri_group == g
        a = c.tri_area[m]
        if a.sum() > 0:
            out[str(g)] = float((Tm[m] * a).sum() / a.sum())
    return out


def surface_ids(case_dir: Path, ntri: int):
    """Surface (boundary name) id of each boundary triangle in a case's VTU, in
    the VTU's order: saved at solve time (boundary.npz), else the case's own
    mesh (mesh.npz of the own solver, or column 2 of Elmer's mesh.boundary:
    same triangles, same order; needed during the natural-convection loop,
    before boundary.npz exists). None when
    neither is there or the count differs."""
    f = Path(case_dir) / "boundary.npz"
    try:
        if f.exists():
            ids = np.load(f)["surface"]
        elif (Path(case_dir) / "mesh" / "mesh.npz").exists():      # own solver: binary case mesh
            with np.load(Path(case_dir) / "mesh" / "mesh.npz") as z:
                ids = z["bnd_id"]
        elif (Path(case_dir) / "mesh" / "mesh.boundary").exists():
            ids = np.loadtxt(Path(case_dir) / "mesh" / "mesh.boundary", usecols=1, dtype=np.int64, ndmin=1)
        else:
            return None
    except (OSError, ValueError, KeyError):
        return None
    return ids if len(ids) == ntri else None


def _match_nodes(msh_xyz, vtu_xyz):
    """Index into vtu points for each msh node (same order in practice)."""
    if len(msh_xyz) == len(vtu_xyz) and np.abs(msh_xyz - vtu_xyz).max() < 1e-3:
        return np.arange(len(msh_xyz))
    # fallback: hash on a 1 um grid with neighbour search
    h = 1e-3
    key = np.floor(vtu_xyz / h).astype(np.int64)
    table = {}
    for i, k in enumerate(map(tuple, key)):
        table.setdefault(k, []).append(i)
    out = np.full(len(msh_xyz), -1, dtype=np.int64)
    for i, p in enumerate(msh_xyz):
        k = np.floor(p / h).astype(np.int64)
        best, bd = -1, 2e-3
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in table.get((k[0] + dx, k[1] + dy, k[2] + dz), ()):
                        d = np.abs(vtu_xyz[j] - p).max()
                        if d < bd:
                            best, bd = j, d
        out[i] = best
    return out


# ---------------------------------------------------------------- point location
class Locator:
    """Find which simplex (tetrahedron in 3D, triangle in 2D) holds each of a
    set of points: a uniform grid of cells, each listing the simplices whose
    bounding box overlaps it, then a barycentric test on the candidates.
    P: (n, d+1, d) vertex coordinates."""

    def __init__(self, P):
        P = np.asarray(P, float)
        self.P = P
        self.d = P.shape[2]
        lo, hi = P.min(axis=1), P.max(axis=1)
        self.lo0 = lo.min(axis=0)
        span = np.maximum(hi.max(axis=0) - self.lo0, 1e-9)
        # cell about twice the median simplex size, at most ~4 M cells
        cell = max(2 * float(np.median((hi - lo).max(axis=1))), float(span.max()) / 400, 1e-6)
        cell = max(cell, float(np.prod(span) / 4e6) ** (1 / self.d))
        self.cell = cell
        self.dims = np.maximum(np.ceil(span / cell).astype(np.int64), 1)
        i0 = np.clip(((lo - self.lo0) / cell).astype(np.int64), 0, self.dims - 1)
        i1 = np.clip(((hi - self.lo0) / cell).astype(np.int64), 0, self.dims - 1)
        cnt = np.prod(i1 - i0 + 1, axis=1)
        owner = np.repeat(np.arange(len(P)), cnt)
        # every (simplex, cell) pair: offsets within each simplex's box
        start = np.repeat(np.cumsum(cnt) - cnt, cnt)
        k = np.arange(len(owner)) - start
        ext = (i1 - i0 + 1)[owner]
        idx = np.zeros(len(owner), np.int64)
        mult = 1
        for a in range(self.d - 1, -1, -1):
            c = i0[owner, a] + k % ext[:, a]
            k //= ext[:, a]
            idx += c * mult
            mult *= int(self.dims[a])
        order = np.argsort(idx, kind="stable")
        self.cells = idx[order]
        self.items = owner[order]
        # inverse of each simplex's edge matrix, for barycentric coordinates
        D = np.stack([P[:, i + 1] - P[:, 0] for i in range(self.d)], axis=2)    # (n, d, d)
        det = np.linalg.det(D)
        ok = np.abs(det) > 1e-30
        self.Dinv = np.zeros_like(D)
        self.Dinv[ok] = np.linalg.inv(D[ok])

    def _cell(self, pts):
        c = np.clip(((pts - self.lo0) / self.cell).astype(np.int64), 0, self.dims - 1)
        idx = np.zeros(len(pts), np.int64)
        mult = 1
        for a in range(self.d - 1, -1, -1):
            idx += c[:, a] * mult
            mult *= int(self.dims[a])
        return idx

    def find(self, pts, pick=None, tol=1e-7):
        """-> (simplex index per point or -1, barycentric weights (m, d+1)).
        pick(candidates, point_index) chooses among several hits (default: the
        first); used on surfaces to take the uppermost triangle."""
        pts = np.asarray(pts, float).reshape(-1, self.d)
        ci = self._cell(pts)
        a = np.searchsorted(self.cells, ci, "left")
        b = np.searchsorted(self.cells, ci, "right")
        n = b - a
        pi = np.repeat(np.arange(len(pts)), n)
        off = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
        cand = self.items[np.repeat(a, n) + off]
        lam = np.einsum("nij,nj->ni", self.Dinv[cand], pts[pi] - self.P[cand, 0])
        w = np.concatenate([1 - lam.sum(axis=1, keepdims=True), lam], axis=1)
        inside = (w >= -tol).all(axis=1)
        out = np.full(len(pts), -1, np.int64)
        W = np.zeros((len(pts), self.d + 1))
        hit_p, hit_c, hit_w = pi[inside], cand[inside], w[inside]
        if pick is None:
            first = np.unique(hit_p, return_index=True)[1]
            out[hit_p[first]] = hit_c[first]
            W[hit_p[first]] = hit_w[first]
        else:
            for p_ in np.unique(hit_p):
                m = hit_p == p_
                j = pick(hit_c[m], hit_w[m])
                out[p_] = hit_c[m][j]
                W[p_] = hit_w[m][j]
        return out, W


# ---------------------------------------------------------------- case
SIGMA = 5.670374e-8


def rad_flux(eps: float, T_C, Tr_C: float, T_lin_C=None):
    """Radiated heat flux (W/m2) at surface temperatures T_C (C) to Tr_C:
    eps sigma (T^4 - Tr^4), or, linearised at T_lin_C (a superposition
    variant, elmer.write_rad_lin), h_rad (T - Tr) with h_rad =
    eps sigma (T*^2 + Tr^2)(T* + Tr) frozen at T_lin_C."""
    T, Tr = np.asarray(T_C, float) + K0, Tr_C + K0
    if T_lin_C is None:
        return eps * SIGMA * (T ** 4 - Tr ** 4)
    Ts = np.asarray(T_lin_C, float) + K0
    return eps * SIGMA * (Ts ** 2 + Tr ** 2) * (Ts + Tr) * (T - Tr)


class Case:
    def __init__(self, out_dir: Path, case: str):
        self.out = Path(out_dir)
        self.dir = self.out / case
        self.name = case
        self.meta = json.loads((self.dir / "case.json").read_text())
        # the model summary as it was when this case was solved (kept with the
        # case since; older cases: the shared one)
        own = self.dir / "model.json"
        self.model = json.loads((own if own.exists() else self.out / "model.json").read_text())
        vtus = sorted(self.dir.rglob("case*.vtu"), key=lambda p: p.stat().st_mtime)
        if not vtus:
            raise FileNotFoundError(f"no result VTU in {self.dir}")
        self.vtu = vtus[-1]
        X, T, G, temp, self.node_loads, vtri, vtri_g = read_vtu(self.vtu)
        if np.abs(X).max() < 0.5 and self.model["thickness"] > 0.5:
            X = X * 1000.0                      # metres -> mm if not reverted
        if not np.all(np.isfinite(temp)):
            raise ValueError(f"the solution contains NaN/inf temperatures ({self.vtu}); "
                             "the solver diverged, usually because of degenerate mesh elements")
        self.X, self.T, self.temp = X, T, temp - K0
        id2name = {v: k for k, v in self.meta["bodies"].items()}
        if G is None:
            raise KeyError("VTU has no GeometryIds (Save Geometry Ids = True)")
        self.body = np.array([id2name.get(g, "?") for g in G])
        self.cx, self.cy = self.model["frame"]["cx"], self.model["frame"]["cy"]
        self._boundary(vtri, vtri_g)

    # boundary faces with their surface group and outward normal
    def _boundary(self, vtri=None, vtri_g=None):
        """Boundary triangles of this case's own mesh: from its VTU (Elmer writes
        them with their boundary ids). The shared model.msh is only the
        fallback for VTUs without them; it may be a newer mesh than the one the
        case was solved on, which gave torn surfaces."""
        bmap = {v: k for k, v in (self.meta.get("boundaries") or {}).items()}
        sid = surface_ids(self.dir, len(vtri)) if vtri is not None else None
        if sid is not None and bmap:
            tri = vtri
            group = np.array([bmap.get(int(g), "?") for g in sid])
        else:
            names, (ids, mxyz), tris, tags = read_msh22(self.out / "model.msh")
            pos = {int(i): j for j, i in enumerate(ids)}
            m2v = _match_nodes(mxyz, self.X)
            if len(tris) and (m2v < 0).any():
                raise ValueError(f"case '{self.name}' was solved on an earlier mesh and its result file has no "
                                 "boundary faces: solve it again to view it")
            tri = m2v[np.vectorize(pos.get)(tris)] if len(tris) else np.zeros((0, 3), int)
            group = np.array([names.get(t, (2, "?"))[1] for t in tags])
        # tet faces, keyed by sorted node triple
        T = self.T
        faces = np.concatenate([T[:, [1, 2, 3]], T[:, [0, 2, 3]], T[:, [0, 1, 3]], T[:, [0, 1, 2]]])
        opp = np.concatenate([T[:, 0], T[:, 1], T[:, 2], T[:, 3]])
        owner = np.tile(np.arange(len(T)), 4)
        fs = np.sort(faces, axis=1)
        ts = np.sort(tri, axis=1)
        # lexicographic match of triangles to tet faces
        allf = np.concatenate([fs, ts])
        order = np.lexsort((allf[:, 2], allf[:, 1], allf[:, 0]))
        srt = allf[order]
        same = np.all(srt[1:] == srt[:-1], axis=1)
        nf = len(fs)
        face_of_tri = np.full(len(ts), -1, dtype=np.int64)
        a = np.nonzero(same)[0]
        i, j = order[a], order[a + 1]
        m1 = (i >= nf) & (j < nf)
        face_of_tri[i[m1] - nf] = j[m1]
        m2 = (j >= nf) & (i < nf)
        face_of_tri[j[m2] - nf] = i[m2]
        ok = face_of_tri >= 0
        self.tri, self.tri_group = tri[ok], group[ok]
        f = face_of_tri[ok]
        self.tri_tet, opp_node = owner[f], opp[f]
        P = self.X[self.tri]
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        flip = np.einsum("ij,ij->i", n, self.X[opp_node] - P[:, 0]) > 0
        n[flip] *= -1
        self.tri_area = 0.5 * np.linalg.norm(n, axis=1)
        self.tri_n = n / np.maximum(2 * self.tri_area, 1e-30)[:, None]

    def gradients(self, tets):
        P = self.X[self.T[tets]]
        D = np.stack([P[:, 1] - P[:, 0], P[:, 2] - P[:, 0], P[:, 3] - P[:, 0]], axis=1)
        tt = self.temp[self.T[tets]]
        dT = np.stack([tt[:, 1] - tt[:, 0], tt[:, 2] - tt[:, 0], tt[:, 3] - tt[:, 0]], axis=1)
        return np.linalg.solve(D, dT[..., None])[..., 0]          # K/mm

    def _adapt_history(self):
        try:
            h = json.loads((self.dir / "adapt.json").read_text())
        except (OSError, ValueError):
            return None
        # left over from an adaptive run on another mesh (e.g. rebuilt since)
        if h.get("elements") and h["elements"] != len(self.T):
            return None
        return h

    def rad_lin_face(self):
        """Face-mean temperatures (C) radiation was linearised at, for a
        superposition variant (case.json rad_linearised); else None."""
        if not self.meta.get("rad_linearised"):
            return None
        if getattr(self, "_rad_lin_face", None) is None:
            T = np.load(self.dir / "rad_lin.npy") - K0
            self._rad_lin_face = T[self.tri].mean(axis=1)
        return self._rad_lin_face

    def analyse(self) -> dict:
        meta, cond = self.meta, self.meta["conductivity"]
        proj = meta["project"]
        k_tet = np.array([cond.get(b, 0.0) for b in self.body])
        g = self.gradients(self.tri_tet)
        q_tri = -k_tet[self.tri_tet] * np.einsum("ij,ij->i", g, self.tri_n) * self.tri_area * 1e-3  # W out
        by_group = {}
        # convection and flux boundaries: use the boundary law itself, which is
        # exact; the gradient estimate is only reliable at fixed temperatures
        amb = float(meta["ambient_C"])
        Tm = self.temp[self.tri].mean(axis=1)
        A = self.tri_area * 1e-6                                   # m2
        q_conv = np.zeros(len(q_tri))                              # convection / radiation split (W)
        q_rad = np.zeros(len(q_tri))
        law = {}                                                   # group -> (h, emissivity) of its boundary part
        lin = self.rad_lin_face()                                  # radiation linearised (superposition variant)
        for b in meta["bcs"]:
            m = np.isin(self.tri_group, b["groups"])
            if b["type"] == "convection":
                Ta = float(b.get("T", amb))
                Tr = float(b.get("T_rad", Ta))           # radiation reference (forced-air tiles: the ambient)
                qc = float(b.get("h", 0.0)) * (Tm[m] - Ta) * A[m]
                eps = float(b.get("emissivity") or 0.0)
                qr = rad_flux(eps, Tm[m], Tr, lin[m] if lin is not None else None) * A[m] if eps > 0 else 0.0 * qc
                q_conv[m], q_rad[m] = qc, qr
                q_tri[m] = qc + qr
                for g in b["groups"]:
                    law[g] = (float(b.get("h", 0.0)), eps)
            elif b["type"] == "flux":
                q_tri[m] = -float(b.get("q", 0.0)) * A[m]
        for name in np.unique(self.tri_group):
            m = self.tri_group == name
            if str(name) in law:
                by_group[str(name)] = dict(conv_W=float(q_conv[m].sum()), rad_W=float(q_rad[m].sum()),
                                           h_W_m2K=law[str(name)][0], emissivity=law[str(name)][1])
            else:
                by_group[str(name)] = {}
            by_group[str(name)].update(heat_out_W=float(q_tri[m].sum()), area_mm2=float(self.tri_area[m].sum()),
                                       T_max_C=float(self.temp[self.tri[m]].max()),
                                       T_mean_C=float((self.temp[self.tri[m]].mean(axis=1) * self.tri_area[m]).sum()
                                                      / self.tri_area[m].sum()))
        # only the heat sources in the model (a cropped region leaves some out)
        modelled = {v.get("ref") for v in self.model.get("volumes", {}).values() if v.get("kind") == "source"}
        p_in = sum(P_.source_power(s) for s in proj["sources"] if not modelled or s["ref"] in modelled)
        fixed = [b for b in meta["bcs"] if b["type"] == "fixed" or b.get("via_interface")]   # rise above the plate
        # rises above the coolest fixed temperature, else above the ambient air
        t_ref = min([float(b["T"]) for b in fixed]) if fixed else float(meta["ambient_C"])
        # surfaces with no boundary condition are insulated: no heat crosses
        # them (the gradient estimate there is only discretisation noise)
        bc_groups = {g for b in meta["bcs"] for g in b["groups"]}
        for name, d in by_group.items():
            if name not in bc_groups:
                d["heat_out_W"] = 0.0
        q_out_grad = sum(by_group.get(gn, {}).get("heat_out_W", 0.0) for b in meta["bcs"] for gn in b["groups"])
        loads = None
        try:
            if not meta.get("fixed_loads_saved", True):
                raise ValueError("no fixed-temperature boundary")
            vals = (self.dir / "scalars.dat").read_text().split()
            loads = -float(vals[0])            # reaction heat at fixed-T boundaries (W out)
        except (OSError, IndexError, ValueError):
            pass
        # Heat through fixed-temperature boundaries: Elmer's reaction heat is
        # exact (the FE balance itself). The gradient of the element behind
        # each face (-k grad T . n A) is a poor estimate on coarse elements,
        # worst in copper: +8.9 % on the 4-layer buck DC-DC board where Elmer's balance
        # is 0.02 %. Per surface group: the nodal reaction loads of its nodes
        # (from the VTU), a node shared by several groups split between them;
        # without that field, the gradient estimates share out Elmer's total.
        fixed_groups = [g for b in fixed for g in b["groups"] if g in by_group]
        notes = []
        lo_ = self.model.get("left_out") or []
        if lo_:
            notes.append("Left out, outside the region simulated (not meshed, their heat is not in the model): "
                         + ", ".join(f"{d['ref']} ({d['power_W']:.3g} W)" for d in lo_) + ".")
        nl = self.node_loads
        if nl is not None and fixed_groups and len(nl) == len(self.X):
            nodes = {g: np.unique(self.tri[self.tri_group == g]) for g in fixed_groups}
            cnt = np.zeros(len(self.X))
            for nn in nodes.values():
                cnt[nn] += 1
            for g, nn in nodes.items():
                by_group[g]["heat_out_grad_W"] = by_group[g]["heat_out_W"]
                by_group[g]["heat_out_W"] = float(-(nl[nn] / cnt[nn]).sum())
            loads = sum(by_group[g]["heat_out_W"] for g in fixed_groups)
            # fixed boundaries at different temperatures that touch: heat
            # runs straight from one to the other along the shared edge
            for i, b1 in enumerate(fixed):
                for b2 in fixed[i + 1:]:
                    if abs(float(b1["T"]) - float(b2["T"])) < 1e-9:
                        continue
                    n1 = set().union(*(set(nodes[g].tolist()) for g in b1["groups"] if g in nodes))
                    n2 = set().union(*(set(nodes[g].tolist()) for g in b2["groups"] if g in nodes))
                    if n1 & n2:
                        notes.append(f"'{b1['name']}' ({float(b1['T']):g} C) and '{b2['name']}' ({float(b2['T']):g} C) "
                                     "touch: heat flows straight from one to the other along their shared edge, so "
                                     "their heat-out figures include that exchange")
        elif loads is not None and fixed_groups:
            est = {g: by_group[g]["heat_out_W"] for g in fixed_groups}
            tot = sum(est.values())
            if tot * loads > 0 and abs(tot) > 1e-3 * abs(loads):
                share = {g: v / tot for g, v in est.items()}
            else:                               # estimate unusable: share by area
                area = sum(by_group[g]["area_mm2"] for g in fixed_groups) or 1.0
                share = {g: by_group[g]["area_mm2"] / area for g in fixed_groups}
            for g in fixed_groups:
                by_group[g]["heat_out_grad_W"] = est[g]
                by_group[g]["heat_out_W"] = loads * share[g]
        bcs = []
        for b in meta["bcs"]:      # a boundary split in parts (solder mask) is reported once
            q = sum(by_group.get(gn, {}).get("heat_out_W", 0.0) for gn in b["groups"])
            prev = next((x for x in bcs if x["name"] == b["name"]), None)
            qc = sum(by_group.get(gn, {}).get("conv_W", 0.0) for gn in b["groups"])
            qr = sum(by_group.get(gn, {}).get("rad_W", 0.0) for gn in b["groups"])
            if prev is None:
                bcs.append(dict(name=b["name"], type=b.get("bc_type") or b["type"], groups=list(b["groups"]),
                                heat_out_W=q, parts={b.get("part") or "all": q},
                                conv_W=qc if b["type"] == "convection" else None,
                                rad_W=qr if b["type"] == "convection" else None,
                                h_mode="natural" if b.get("nat_key") else "fixed"))
            else:
                prev["groups"] += b["groups"]
                prev["heat_out_W"] += q
                if b["type"] == "convection":
                    prev["conv_W"] = (prev["conv_W"] or 0.0) + qc
                    prev["rad_W"] = (prev["rad_W"] or 0.0) + qr
                prev["parts"][b.get("part") or "all"] = prev["parts"].get(b.get("part") or "all", 0.0) + q
        airflow = self._airflow_faces(bcs, by_group, amb)
        fq = meta.get("forced_quick")
        if airflow is None and fq:              # forced air, quick method: flat-plate h blended with natural
            airflow = dict(fq, method="quick", conv_W=sum(b["conv_W"] or 0.0 for b in bcs if b["conv_W"] is not None),
                           rad_W=sum(b["rad_W"] or 0.0 for b in bcs if b["rad_W"] is not None))
            hF = float(fq.get("h") or 0.0)
            hs = [(d["area_mm2"], d["h_W_m2K"]) for g, d in by_group.items()
                  if d.get("h_W_m2K") is not None and d.get("area_mm2")]
            if hs:
                A_ = sum(a for a, _ in hs)
                # natural share of h^3: h_N^3 / h^3 = 1 - h_F^3 / h^3, area-weighted
                airflow["natural_share"] = sum(a * max(0.0, 1 - (hF / h) ** 3) for a, h in hs if h > 0) / A_
                airflow["h_range"] = [min(h for _, h in hs), max(h for _, h in hs)]
            dT_ = [(d["T_mean_C"] - amb, d["area_mm2"]) for g, d in by_group.items()
                   if d.get("h_W_m2K") is not None and d.get("area_mm2") and g.startswith(("top", "bottom"))]
            if dT_ and fq.get("U"):
                from . import airflow as _A
                rise = sum(x * a for x, a in dT_) / sum(a for _, a in dT_)
                airflow["Ri"] = float(_A.richardson(max(rise, 0.1), fq["L_mm"] * 1e-3, fq["U"]))
            for b in bcs:
                if b["type"] == "convection":
                    b["h_mode"] = "forced (quick)"
        q_out = sum(b["heat_out_W"] for b in bcs)
        sources = []
        vols = self.model.get("volumes", {})
        for s in proj["sources"]:
            gname = "src_" + P_.safe(s["ref"])
            names = [n for n, v in vols.items() if v.get("kind") == "source" and v.get("ref") == s["ref"]] or [gname]
            m = np.isin(self.body, names)
            if not m.any():
                continue
            nodes = np.unique(self.T[m])
            tmax = float(self.temp[nodes].max())
            tmean = self._vol_mean(m)
            p = P_.source_power(s)
            solids = []
            for n in names:
                v = vols.get(n, {})
                if not v.get("solid"):
                    continue
                mm = self.body == n
                if not mm.any():
                    continue
                nn = np.unique(self.T[mm])
                hs = (meta.get("heat_sources") or {}).get(n, {})
                solids.append(dict(name=v.get("solid_name") or n, id=v["solid"], role=v.get("role"),
                                   power_W=float(hs.get("power", 0.0)), k=cond.get(n),
                                   T_max_C=float(self.temp[nn].max()), T_mean_C=self._vol_mean(mm),
                                   T_min_C=float(self.temp[nn].min())))
            sources.append(dict(ref=s["ref"], power_W=p, T_max_C=tmax, T_mean_C=tmean,
                                rise_K=tmax - t_ref, rth_K_per_W=((tmax - t_ref) / p if p else None),
                                solids=solids))
        bodies = {}
        for b in np.unique(self.body):
            nodes = np.unique(self.T[self.body == b])
            bodies[str(b)] = dict(T_max_C=float(self.temp[nodes].max()), T_min_C=float(self.temp[nodes].min()),
                                  k=cond.get(str(b)))
        err_pct = 100 * (q_out - p_in) / p_in if p_in else None
        e_from = ("elmer" if loads is not None and fixed_groups else "boundary law" if not fixed else "gradient estimate")
        problems = physical_problems(self.temp, meta, t_ref, p_in, q_out, err_pct, e_from)
        if problems:
            notes.insert(0, "NOT PHYSICAL: " + "; ".join(problems) + ".")
        res = dict(case=self.name, T_ref_C=t_ref, T_max_C=float(self.temp.max()), T_min_C=float(self.temp.min()),
                   problems=problems,
                   power_in_W=p_in, heat_out_W=q_out, fixed_loads_W=loads,
                   energy_error_pct=(100 * (q_out - p_in) / p_in if p_in else None),
                   engine=self.meta.get("engine") or "elmer", own_backend=self.meta.get("own_backend"),
                   energy_from=("elmer" if loads is not None and fixed_groups else "boundary law" if not fixed
                                else "gradient estimate"),
                   energy_error_grad_pct=(100 * (q_out_grad - p_in) / p_in if p_in else None),
                   notes=notes, adapt=self._adapt_history(), left_out=self.model.get("left_out") or [],
                   sources=sources, boundaries=bcs, surfaces=by_group, bodies=bodies,
                   nodes=int(len(self.X)), elements=int(len(self.T)), vtu=str(self.vtu),
                   vias=self.meta.get("vias"))
        if airflow is not None:
            res["airflow"] = airflow
        (self.dir / "results.json").write_text(json.dumps(res, indent=1))
        return res

    def _airflow_faces(self, bcs, by_group, amb):
        """Forced air (airbox.run_board_loop): the "Airflow" boundary has one
        part per tile (hundreds). Sum them per face (board top / bottom /
        edges, each part), with the effective h = convection / (A (T_mean -
        T_in)); give each tile that effective h too (its Robin h_f has a
        shifted T_ext where the loop guarded it). Returns the loop summary
        (<case>/airflow.json) with the faces, or None for other cases."""
        b = next((x for x in bcs if x["name"] == "Airflow"), None)
        if b is None:
            return None
        from .airbox import tile_group, finite
        f = self.dir / "airflow.json"
        try:
            info = finite(json.loads(f.read_text())) if f.exists() else {}
        except ValueError:
            info = {}
        T_in = float((info.get("settings") or {}).get("T_in_C", amb))
        faces = {}
        for g in dict.fromkeys(b["groups"]):
            d = by_group.get(g)
            if not d or d.get("conv_W") is None:
                continue
            dT = d["T_mean_C"] - T_in
            A = d["area_mm2"]
            if dT > 0.05 and A > 0:
                d["h_robin_W_m2K"] = d["h_W_m2K"]
                d["h_W_m2K"] = d["conv_W"] / (A * 1e-6 * dT)
            fc = faces.setdefault(tile_group(g), dict(area_mm2=0.0, heat_out_W=0.0, conv_W=0.0, rad_W=0.0, TA=0.0,
                                                      tiles=0))
            fc["area_mm2"] += A
            fc["heat_out_W"] += d["heat_out_W"]
            fc["conv_W"] += d["conv_W"]
            fc["rad_W"] += d["rad_W"] or 0.0
            fc["TA"] += d["T_mean_C"] * A
            fc["tiles"] += 1
        rows = []
        for name, fc in faces.items():
            Tm = fc.pop("TA") / fc["area_mm2"] if fc["area_mm2"] > 0 else T_in
            dT = Tm - T_in
            rows.append(dict(name=name, T_mean_C=Tm, h_W_m2K=(fc["conv_W"] / (fc["area_mm2"] * 1e-6 * dT)
                                                              if dT > 0.05 and fc["area_mm2"] > 0 else None), **fc))
        order = {"board top": 0, "board bottom": 1, "board edges": 2}
        rows.sort(key=lambda r: (order.get(r["name"], 3), -r["heat_out_W"]))
        b["h_mode"] = "forced"
        b["faces"] = rows
        b["parts"] = {r["name"]: r["heat_out_W"] for r in rows}
        info = {k: v for k, v in info.items()}
        info.setdefault("method", "simulation")
        info["faces"] = rows
        bf = [r for r in rows if r["name"] in ("board top", "board bottom") and r["area_mm2"] > 0]
        U_ = float((info.get("settings") or {}).get("speed_m_s") or 0.0)
        if bf and U_ > 0 and info.get("L_mm"):
            from . import airflow as _A
            rise = sum((r["T_mean_C"] - T_in) * r["area_mm2"] for r in bf) / sum(r["area_mm2"] for r in bf)
            info["Ri"] = float(_A.richardson(max(rise, 0.1), info["L_mm"] * 1e-3, U_))
        info["T_in_C"] = T_in
        return info

    def _vol_mean(self, mask) -> float:
        """Volume-weighted mean temperature over the tets in mask (exact for
        linear elements: a tet's mean is the mean of its 4 nodes). A plain
        mean over nodes leans towards where the mesh is finest."""
        if getattr(self, "_tvol", None) is None:
            P4 = self.X[self.T]
            self._tvol = np.abs(np.einsum("ij,ij->i", np.cross(P4[:, 1] - P4[:, 0], P4[:, 2] - P4[:, 0]),
                                          P4[:, 3] - P4[:, 0])) / 6.0
        w = self._tvol[mask]
        return float((self.temp[self.T[mask]].mean(axis=1) * w).sum() / w.sum()) if w.sum() > 0 else float("nan")

    # ---------------------------------------------------------------- views
    def surface3d(self, max_tris=1_500_000, field: str = "T") -> bytes:
        """Boundary surface + a value per node as one binary payload: uint32
        header length, JSON header (padded to 4 bytes), float32 xyz (board mm:
        x, y, z up), float32 value, uint32 triangle indices.

        field "T": the temperature (C) at each node. field "h": the heat-
        transfer coefficient (W/m2K) each surface group got (results.json
        "surfaces"; NaN where no convection boundary acts), one flat value per
        triangle (the triangles do not share nodes then)."""
        tri, grp = self.tri, self.tri_group
        note = ""
        if len(tri) > max_tris:              # keep up/down faces and the heat sources only
            nz = np.abs(self.tri_n[:, 2])
            gs = self.tri_group.astype(str)       # forced-air tiles of parts: <air tile>@src_<REF>_...
            keep = (nz > 0.9) | np.char.startswith(gs, "src_") | (np.char.find(gs, "@src_") >= 0)
            tri, grp = tri[keep], grp[keep]
            note = f"large model: showing {len(tri)} of {len(self.tri)} surface triangles (top, bottom and heat sources)"
        if field == "h":
            f = self.dir / "results.json"
            res = json.loads(f.read_text()) if f.exists() else self.analyse()
            hg = {str(g): v.get("h_W_m2K") for g, v in (res.get("surfaces") or {}).items()}
            hv = np.array([hg.get(g) if hg.get(g) is not None else np.nan for g in grp.astype(str)], np.float32)
            X = self.X[tri.reshape(-1)]
            bx, by = self.to_board(X[:, 0], X[:, 1])
            pos = np.stack([bx, by, X[:, 2]], axis=1).astype(np.float32)
            V = np.repeat(hv, 3).astype(np.float32)
            idx = np.arange(3 * len(tri), dtype=np.uint32).reshape(-1, 3)
            fin = hv[np.isfinite(hv)]
            hmax = float(fin.max()) if len(fin) else 1.0
            if res.get("airflow") and len(fin):
                # forced air: the leading-edge tiles' h is several times the
                # rest; scale to the 95th percentile (higher values saturate)
                hmax = max(float(np.percentile(fin, 95)), 1e-6)
            # contacts (a plate or heatsink through the mask or a TIM): their
            # h is the layers' conductance k/t, not convection; and faces
            # held at a fixed temperature (copper on the plate) have no h
            contact, fixed = {}, []
            for b in self.meta.get("bcs") or []:
                if b.get("via_interface") and b.get("h"):
                    lo, hi = contact.get(b["name"], (b["h"], b["h"]))
                    contact[b["name"]] = (min(lo, b["h"]), max(hi, b["h"]))
                elif b["type"] == "fixed" and b["name"] not in fixed:
                    fixed.append(b["name"])
            head = json.dumps(dict(nodes=int(len(pos)), triangles=int(len(idx)), T_min=0.0,
                                   T_max=hmax, h_max=float(fin.max()) if len(fin) else None, field="h", unit="W/m²K",
                                   contact={k: list(v) for k, v in contact.items()}, fixed=fixed,
                                   groups={g: h for g, h in hg.items() if h is not None},
                                   faces={f_["name"]: f_["h_W_m2K"] for f_ in (res.get("airflow") or {}).get("faces", [])
                                          if f_.get("h_W_m2K") is not None},
                                   forced=bool(res.get("airflow")), rounds=(res.get("airflow") or {}).get("rounds"),
                                   note=note, cx=self.cx, cy=self.cy)).encode()
            head += b" " * ((4 - len(head) % 4) % 4)
            return struct.pack("<I", len(head)) + head + pos.tobytes() + V.tobytes() + idx.tobytes()
        used, inv = np.unique(tri.reshape(-1), return_inverse=True)
        X = self.X[used]
        bx, by = self.to_board(X[:, 0], X[:, 1])
        pos = np.stack([bx, by, X[:, 2]], axis=1).astype(np.float32)
        T = self.temp[used].astype(np.float32)
        idx = inv.reshape(-1, 3).astype(np.uint32)
        head = json.dumps(dict(nodes=int(len(used)), triangles=int(len(idx)), T_min=float(T.min()),
                               T_max=float(T.max()), note=note, cx=self.cx, cy=self.cy)).encode()
        head += b" " * ((4 - len(head) % 4) % 4)
        return struct.pack("<I", len(head)) + head + pos.tobytes() + T.tobytes() + idx.tobytes()

    def to_board(self, x, y):
        return x + self.cx, self.cy - y

    def to_model(self, bx, by):
        return np.asarray(bx) - self.cx, self.cy - np.asarray(by)

    # ---------------------------------------------------------------- probes
    def probe(self, pts_board):
        """Temperature at 3D points given in board coordinates (x, y, z mm);
        NaN outside the model."""
        if getattr(self, "_loc3", None) is None:
            self._loc3 = Locator(self.X[self.T])
        p = np.asarray(pts_board, float).reshape(-1, 3)
        mx, my = self.to_model(p[:, 0], p[:, 1])
        tet, w = self._loc3.find(np.stack([mx, my, p[:, 2]], axis=1))
        T = np.einsum("ij,ij->i", self.temp[self.T[np.maximum(tet, 0)]], w)
        T[tet < 0] = np.nan
        return T

    def surface_tris(self, side="top"):
        """Indices of the boundary triangles that the top / bottom map shows
        (facing up / down)."""
        nz = self.tri_n[:, 2]
        return np.nonzero(nz > 0.3 if side == "top" else nz < -0.3)[0]

    def probe_surface(self, side, xy_board):
        """Temperature seen on the top / bottom map at board (x, y): the
        uppermost (top) or lowest (bottom) surface over that point; NaN off
        the board. -> (T, z)"""
        key = "_locs_" + side
        if getattr(self, key, None) is None:
            ti = self.surface_tris(side)
            P = self.X[self.tri[ti]]
            setattr(self, key, (Locator(P[:, :, :2]), ti))
        loc, ti = getattr(self, key)
        p = np.asarray(xy_board, float).reshape(-1, 2)
        mx, my = self.to_model(p[:, 0], p[:, 1])
        zc = self.X[self.tri[ti]][:, :, 2].mean(axis=1)
        sgn = 1 if side == "top" else -1
        k, w = loc.find(np.stack([mx, my], axis=1), pick=lambda c, _w: int(np.argmax(sgn * zc[c])))
        tri = self.tri[ti[np.maximum(k, 0)]]
        T = np.einsum("ij,ij->i", self.temp[tri], w)
        z = np.einsum("ij,ij->i", self.X[tri][:, :, 2], w)
        T[k < 0] = np.nan
        z[k < 0] = np.nan
        return T, z

    def source_nodes(self, ref: str):
        """Mesh nodes of a heat source's modelled body (all its solids)."""
        vols = self.model.get("volumes", {})
        names = [n for n, v in vols.items() if v.get("kind") == "source" and v.get("ref") == ref] \
            or ["src_" + P_.safe(ref)]
        m = np.isin(self.body, names)
        return np.unique(self.T[m]) if m.any() else np.zeros(0, np.int64)

    def surface_view(self, side="top"):
        nz = self.tri_n[:, 2]
        m = nz > 0.3 if side == "top" else nz < -0.3
        tri = self.tri[m]
        zc = self.X[tri][:, :, 2].mean(axis=1)
        order = np.argsort(zc if side == "top" else -zc)
        tri = tri[order]
        P = self.X[tri]
        bx, by = self.to_board(P[:, :, 0], P[:, :, 1])
        xy = np.stack([bx, by], axis=2).reshape(-1)
        return dict(side=side, xy=np.round(xy, 4).tolist(), T=np.round(self.temp[tri].reshape(-1), 3).tolist(),
                    T_min=float(self.temp.min()), T_max=float(self.temp.max()))

    def slice_view(self, axis="x", pos=None):
        """Vertical section. axis 'x': plane at board y = pos, section in (x, z);
        axis 'y': plane at board x = pos, section in (y, z)."""
        if axis == "x":
            c = 1
            val = self.cy - pos if pos is not None else 0.0
        else:
            c = 0
            val = (pos - self.cx) if pos is not None else 0.0
        val += 1e-6                              # keep the plane off node layers
        P = self.X[self.T]                       # (n, 4, 3)
        d = P[:, :, c] - val
        cross = (d.min(axis=1) < 0) & (d.max(axis=1) > 0)
        P, d, tt = P[cross], d[cross], self.temp[self.T[cross]]
        edges = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
        h = 1 - c                                # horizontal coordinate index in the section
        polys, temps = [], []
        for i in range(len(P)):
            pts, ts = [], []
            for a, b in edges:
                da, db = d[i, a], d[i, b]
                if (da < 0) != (db < 0):
                    t = da / (da - db)
                    p = P[i, a] + t * (P[i, b] - P[i, a])
                    pts.append((p[h], p[2]))
                    ts.append(tt[i, a] + t * (tt[i, b] - tt[i, a]))
            if len(pts) < 3:
                continue
            pts = np.array(pts)
            ctr = pts.mean(axis=0)
            o = np.argsort(np.arctan2(pts[:, 1] - ctr[1], pts[:, 0] - ctr[0]))
            pts, ts = pts[o], np.array(ts)[o]
            if axis == "x":
                pts[:, 0] += self.cx
            else:
                pts[:, 0] = self.cy - pts[:, 0]
            polys.append(np.round(pts.reshape(-1), 4).tolist())
            temps.append(np.round(ts, 3).tolist())
        return dict(axis=axis, pos=pos, polys=polys, T=temps,
                    T_min=float(self.temp.min()), T_max=float(self.temp.max()))


def open_case(out_dir: Path, case: str):
    """A solved case: results.Case (mesh method) or voxel.case.VoxelCase (voxel method)."""
    from .voxel.case import VoxelCase, is_voxel
    if is_voxel(Path(out_dir) / case):
        return VoxelCase(out_dir, case)
    return Case(out_dir, case)


def list_cases(out_dir: Path):
    out = []
    for d in sorted(Path(out_dir).glob("*/case.json")):
        if d.parent.name.startswith("_"):      # working cases of the analyses (coupling, sweep)
            continue
        r = d.parent / "results.json"
        out.append(dict(case=d.parent.name, solved=r.exists(),
                        summary=(json.loads(r.read_text()) if r.exists() else None)))
    return out
