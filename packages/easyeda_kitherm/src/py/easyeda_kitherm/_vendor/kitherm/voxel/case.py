"""A voxel case on disk, and the views the app's Results step shows.

<output>/<case>/ holds, for the voxel method:
    case.json     what was solved (method "voxel", boundary parts, project)
    results.json  the summary, in the mesh method's shape (results.Case.analyse)
    voxel.npz     grid lines (mm, model frame), cell temperatures, heat-source
                  cells, and the boundary faces with their surface group
    grid.vtr      the same field as a rectilinear VTK file (ParaView etc.)

VoxelCase answers the calls the server makes on a mesh case (results.Case):
surface3d, surface_view, slice_view, probe, probe_surface, analyse. The grid is
rectilinear, so a section is exact: one rectangle per cell, no interpolation.
"""
import json
import struct
from pathlib import Path

import numpy as np

DIRS = ("-x", "+x", "-y", "+y", "-z", "+z")
FILE = "voxel.npz"


def is_voxel(case_dir: Path) -> bool:
    return (Path(case_dir) / FILE).exists()


# ---------------------------------------------------------------- writing
def write(case_dir: Path, proj: dict, res: dict, r, theta, recs, prts, results: dict, log=print, face_h=None,
          z_shift_mm=0.0, vtr_cells=None, vtr_vectors=None):
    """Write the case folder (see the module doc). With air (kitherm.voxel.air): face_h {group: h per face
    of that group's Faces} (W/m2K into the air), z_shift_mm (grid z -> board z, 0 at the board's bottom),
    and more cell arrays for grid.vtr."""
    import shutil
    case_dir = Path(case_dir)
    if case_dir.exists():
        shutil.rmtree(case_dir)
    case_dir.mkdir(parents=True)
    ta = float(proj.get("ambient_C", 25.0))
    m = r.model
    g = m.grid
    act = m.active
    T = np.where(act, theta + ta, np.nan).astype(np.float32)
    refs = [ref for ref, s in r.sources.items() if s["body"].any()]
    src = np.full(g.shape, -1, np.int16)
    for i, ref in enumerate(refs):
        src[r.sources[ref]["body"]] = i
    from .solve import face_theta
    names, cell, dirs, grp, tf, fh = [], [], [], [], [], []
    for f, kind, p, G in recs:
        drawn = f.dirs >= 0                      # copper walls inside a cell: not drawn
        if not drawn.any():
            continue
        if p["name"] not in names:
            names.append(p["name"])
        t = (face_theta(f, theta, p) if kind == "conv" else
             theta.ravel()[f.cell] if kind == "flux" else np.full(len(f.cell), float(p["theta"]))) + ta
        cell.append(f.cell[drawn])
        dirs.append(f.dirs[drawn])
        grp.append(np.full(int(drawn.sum()), names.index(p["name"]), np.int16))
        tf.append(t[drawn].astype(np.float32))
        if face_h is not None:
            hv = face_h.get(p["name"])
            fh.append((hv[drawn] if hv is not None else np.full(int(drawn.sum()), np.nan)).astype(np.float32))
    # faces with no boundary condition (insulated): drawn with the cell's temperature
    from .fv import boundary_faces
    have = (np.concatenate([c.astype(np.int64) * 8 + d for c, d in zip(cell, dirs)]) if cell
            else np.zeros(0, np.int64))
    for d, f in boundary_faces(m).items():
        key = f.cell.astype(np.int64) * 8 + DIRS.index(d)
        new = ~np.isin(key, have)
        if new.any():
            if "insulated" not in names:
                names.append("insulated")
            cell.append(f.cell[new])
            dirs.append(np.full(int(new.sum()), DIRS.index(d), np.int8))
            grp.append(np.full(int(new.sum()), names.index("insulated"), np.int16))
            tf.append(T.ravel()[f.cell[new]])
            if face_h is not None:
                fh.append(np.full(int(new.sum()), np.nan, np.float32))
    cat = (lambda a, dt: np.concatenate(a).astype(dt) if a else np.zeros(0, dt))
    fr = r.frame["frame"]
    zf = g.zf * 1e3 - z_shift_mm
    extra = dict(face_h=cat(fh, np.float32)) if face_h is not None else {}
    zb0 = float(r.frame.get("z_shift", 0.0)) * 1e3 - z_shift_mm          # the board's bottom face in this frame
    extra["board_z"] = np.array([zb0, zb0 + float(r.levels[-1]["z1"] - r.levels[0]["z0"])])
    np.savez_compressed(case_dir / FILE, xf=g.xf * 1e3, yf=g.yf * 1e3, zf=zf, T=T, src=src,
                        src_refs=np.array(refs), face_cell=cat(cell, np.int64), face_dir=cat(dirs, np.int8),
                        face_group=cat(grp, np.int16), face_T=cat(tf, np.float32), groups=np.array(names),
                        cx=fr["cx_mm"], cy=fr["cy_mm"], **extra)
    write_vtr(case_dir / "grid.vtr", g.xf * 1e3, g.yf * 1e3, zf, T, src, cells=vtr_cells, vectors=vtr_vectors)
    meta = dict(case=case_dir.name, method="voxel", engine="voxel", bcs=prts, ambient_C=ta,
                natural_h=res.get("nat_h"), grid=res["grid"], voxel=res["settings"], timing=res["timing"],
                gpu=results.get("gpu"), frame=dict(cx=fr["cx_mm"], cy=fr["cy_mm"]),
                project={k: v for k, v in proj.items() if not k.startswith("_")})
    (case_dir / "case.json").write_text(json.dumps(meta, indent=1, default=_json))
    (case_dir / "results.json").write_text(json.dumps(results, indent=1, default=_json))
    return case_dir


def _json(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def write_vtr(path, xf, yf, zf, T, src, cells=None, vectors=None):
    """Rectilinear grid, cell data Temperature (C; NaN where no material) and
    Source (heat-source index, -1 elsewhere), and any more cell arrays (cells:
    {name: [nz, ny, nx]}, vectors: {name: [nz, ny, nx, 3]}; the air with the
    airflow simulation). Coordinates in mm, model frame (x right, y up, z up;
    origin at the board centre). Binary, uncompressed."""
    import base64

    def arr(a, typ, name=None, ncomp=1):
        raw = np.ascontiguousarray(a).tobytes()
        data = base64.b64encode(struct.pack("<I", len(raw)) + raw).decode()
        nm = f' Name="{name}"' if name else ""
        nc = f' NumberOfComponents="{ncomp}"' if ncomp > 1 else ""
        return f'<DataArray type="{typ}"{nm}{nc} format="binary">{data}</DataArray>'
    nx, ny, nz = len(xf) - 1, len(yf) - 1, len(zf) - 1
    ext = f"0 {nx} 0 {ny} 0 {nz}"
    body = (f'<?xml version="1.0"?>\n<VTKFile type="RectilinearGrid" version="0.1" byte_order="LittleEndian">'
            f'<RectilinearGrid WholeExtent="{ext}"><Piece Extent="{ext}">'
            f'<CellData Scalars="Temperature">{arr(T.astype(np.float32).ravel(), "Float32", "Temperature")}'
            f'{arr(src.astype(np.int16).ravel(), "Int16", "Source")}'
            + "".join(arr(np.asarray(a, np.float32).ravel(), "Float32", k) for k, a in (cells or {}).items())
            + "".join(arr(np.asarray(a, np.float32).reshape(-1, 3), "Float32", k, 3) for k, a in (vectors or {}).items())
            + f'</CellData>'
            f'<Coordinates>{arr(np.asarray(xf, np.float64), "Float64")}{arr(np.asarray(yf, np.float64), "Float64")}'
            f'{arr(np.asarray(zf, np.float64), "Float64")}</Coordinates></Piece></RectilinearGrid></VTKFile>\n')
    Path(path).write_text(body)


# ---------------------------------------------------------------- reading
class VoxelCase:
    def __init__(self, out_dir: Path, case: str):
        self.out = Path(out_dir)
        self.dir = self.out / case
        self.name = case
        self.meta = json.loads((self.dir / "case.json").read_text())
        z = np.load(self.dir / FILE)
        self.xf, self.yf, self.zf = z["xf"], z["yf"], z["zf"]
        self.Tc = z["T"]
        self.src = z["src"]
        self.src_refs = [str(s) for s in z["src_refs"]]
        self.fcell, self.fdir, self.fgroup, self.fT = z["face_cell"], z["face_dir"], z["face_group"], z["face_T"]
        self.groups = [str(s) for s in z["groups"]]
        self.cx, self.cy = float(z["cx"]), float(z["cy"])
        self.face_h = z["face_h"] if "face_h" in z.files else None      # with air: h into the air per face
        self.board_z = tuple(float(v) for v in z["board_z"]) if "board_z" in z.files else None   # bottom, top (mm)
        self.air_file = self.dir / "air.npz"
        fin = np.isfinite(self.Tc)
        self.T_min, self.T_max = float(self.Tc[fin].min()), float(self.Tc[fin].max())
        self.vtu = self.dir / FILE                  # what the server stamps results with

    def analyse(self) -> dict:
        return json.loads((self.dir / "results.json").read_text())

    def to_board(self, x, y):
        return np.asarray(x) + self.cx, self.cy - np.asarray(y)

    def to_model(self, bx, by):
        return np.asarray(bx) - self.cx, self.cy - np.asarray(by)

    # ---------------------------------------------------------- geometry
    def _ijk(self, cell):
        nz, ny, nx = self.Tc.shape
        return cell // (nx * ny), (cell // nx) % ny, cell % nx

    def _quads(self, sel=None):
        """The 4 corners (model mm) of the boundary faces in sel, counter-clockwise seen from outside."""
        cell, d = (self.fcell, self.fdir) if sel is None else (self.fcell[sel], self.fdir[sel])
        k, j, i = self._ijk(cell)
        x0, x1 = self.xf[i], self.xf[i + 1]
        y0, y1 = self.yf[j], self.yf[j + 1]
        z0, z1 = self.zf[k], self.zf[k + 1]
        n = len(cell)
        Q = np.zeros((n, 4, 3))
        for code in range(6):
            m = d == code
            if not m.any():
                continue
            a, b, c0, c1, e0, e1 = x0[m], x1[m], y0[m], y1[m], z0[m], z1[m]
            if code in (0, 1):                     # x faces
                xv = a if code == 0 else b
                P = [(xv, c0, e0), (xv, c1, e0), (xv, c1, e1), (xv, c0, e1)]
            elif code in (2, 3):
                yv = c0 if code == 2 else c1
                P = [(a, yv, e0), (b, yv, e0), (b, yv, e1), (a, yv, e1)]
            else:
                zv = e0 if code == 4 else e1
                P = [(a, c0, zv), (b, c0, zv), (b, c1, zv), (a, c1, zv)]
            Q[m] = np.stack([np.stack(p, axis=1) for p in P], axis=1)
        return Q

    # ---------------------------------------------------------- views
    def surface3d(self, max_tris=1_500_000, field: str = "T") -> bytes:
        """The app's 3D surface payload (results.Case.surface3d): one flat value per face."""
        sel = np.ones(len(self.fcell), bool)
        note = ""
        if 2 * sel.sum() > max_tris:                 # keep up / down faces and the parts
            keep = (self.fdir >= 4) | np.char.startswith(np.array(self.groups)[self.fgroup].astype(str), "src_")
            sel &= keep
            note = f"large model: showing {2 * int(sel.sum())} of {2 * len(sel)} surface triangles"
        Q = self._quads(sel)
        n = len(Q)
        bx, by = self.to_board(Q[:, :, 0], Q[:, :, 1])
        pos = np.stack([bx, by, Q[:, :, 2]], axis=2).reshape(-1, 3).astype(np.float32)
        base = (np.arange(n, dtype=np.uint32) * 4)[:, None]
        idx = np.concatenate([base + np.array([0, 1, 2], np.uint32), base + np.array([0, 2, 3], np.uint32)], axis=1)
        idx = idx.reshape(-1, 3)
        extra = {}
        if field == "h":
            res = self.analyse()
            hg = {str(g): v.get("h_W_m2K") for g, v in (res.get("surfaces") or {}).items()}
            hv = np.array([hg.get(g) if hg.get(g) is not None else np.nan for g in self.groups], np.float32)
            air = res.get("airflow")
            if self.face_h is not None:              # the air: each face's own h (heat into the air / A / (T - T_in))
                fv = self.face_h[sel]
                V = np.repeat(fv, 4).astype(np.float32)
                fin = fv[np.isfinite(fv)]
                h_top = float(fin.max()) if len(fin) else 1.0
                hmax = max(float(np.percentile(fin, 95)), 1e-6) if len(fin) else 1.0   # leading edges saturate
            else:
                V = np.repeat(hv[self.fgroup[sel]], 4).astype(np.float32)
                fin = hv[np.isfinite(hv)]
                hmax = h_top = float(fin.max()) if len(fin) else 1.0
            fixed = [b["name"] for b in self.meta.get("bcs") or [] if b["type"] == "fixed"]
            extra = dict(field="h", unit="W/m²K", h_max=h_top, contact={}, fixed=sorted(set(fixed)),
                         groups={g: h for g, h in hg.items() if h is not None},
                         faces={f_["name"]: f_["h_W_m2K"] for f_ in (air or {}).get("faces", [])
                                if f_.get("h_W_m2K") is not None},
                         forced=bool(air), rounds=None, voxel_air=bool(air))
            lo, hi = 0.0, hmax
        else:
            V = np.repeat(self.fT[sel], 4).astype(np.float32)
            lo, hi = float(V.min()), float(V.max())
        head = json.dumps(dict(nodes=int(len(pos)), triangles=int(len(idx)), T_min=lo, T_max=hi, note=note,
                               cx=self.cx, cy=self.cy, **extra)).encode()
        head += b" " * ((4 - len(head) % 4) % 4)
        return struct.pack("<I", len(head)) + head + pos.tobytes() + V.tobytes() + idx.tobytes()

    def surface_view(self, side="top"):
        sel = self.fdir == (5 if side == "top" else 4)
        Q = self._quads(sel)
        zc = Q[:, 0, 2]
        order = np.argsort(zc if side == "top" else -zc)
        Q, t = Q[order], self.fT[sel][order]
        tri = np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]])
        tt = np.concatenate([t, t])
        bx, by = self.to_board(tri[:, :, 0], tri[:, :, 1])
        xy = np.stack([bx, by], axis=2).reshape(-1)
        return dict(side=side, xy=np.round(xy, 4).tolist(), T=np.round(np.repeat(tt, 3), 3).tolist(),
                    T_min=self.T_min, T_max=self.T_max)

    def slice_view(self, axis="x", pos=None):
        """Vertical section, as results.Case.slice_view: axis 'x' is the plane at
        board y = pos, shown in (x, z); axis 'y' the plane at board x = pos, in (y, z)."""
        if axis == "x":
            val = self.cy - pos if pos is not None else 0.0
            j = int(np.clip(np.searchsorted(self.yf, val, side="right") - 1, 0, len(self.yf) - 2))
            sec = self.Tc[:, j, :]                            # [nz, nx]
            h0, h1 = self.xf[:-1] + self.cx, self.xf[1:] + self.cx
        else:
            val = (pos - self.cx) if pos is not None else 0.0
            i = int(np.clip(np.searchsorted(self.xf, val, side="right") - 1, 0, len(self.xf) - 2))
            sec = self.Tc[:, :, i]                            # [nz, ny]
            h0, h1 = self.cy - self.yf[1:], self.cy - self.yf[:-1]
        kk, hh = np.nonzero(np.isfinite(sec))
        a, b = h0[hh], h1[hh]
        z0, z1 = self.zf[kk], self.zf[kk + 1]
        polys = np.round(np.stack([a, z0, b, z0, b, z1, a, z1], axis=1), 4).tolist()
        t = np.round(sec[kk, hh].astype(float), 3)
        temps = np.repeat(t[:, None], 4, axis=1).tolist()
        return dict(axis=axis, pos=pos, polys=polys, T=temps, T_min=self.T_min, T_max=self.T_max)

    # ---------------------------------------------------------- probes
    def _locate(self, lines, v):
        i = np.searchsorted(lines, v, side="right") - 1
        ok = (i >= 0) & (i < len(lines) - 1)
        return np.clip(i, 0, len(lines) - 2), ok

    def probe(self, pts_board, tol=1e-3):
        """Temperature of the cell holding each board-frame point (x, y, z mm); NaN outside.
        A point on a face between material and nothing (a mesh node on the
        board's surface) takes the material cell within tol mm of it."""
        p = np.asarray(pts_board, float).reshape(-1, 3)
        T = self._probe(p)
        if tol:
            for ax in (2, 0, 1):
                for sgn in (-1, 1):
                    miss = ~np.isfinite(T)
                    if not miss.any():
                        return T
                    q = p[miss].copy()
                    q[:, ax] += sgn * tol
                    T[miss] = self._probe(q)
        return T

    def _probe(self, p):
        mx, my = self.to_model(p[:, 0], p[:, 1])
        i, oi = self._locate(self.xf, mx)
        j, oj = self._locate(self.yf, my)
        k, ok_ = self._locate(self.zf, p[:, 2])
        T = self.Tc[k, j, i].astype(float)
        T[~(oi & oj & ok_)] = np.nan
        return T

    def probe_surface(self, side, xy_board):
        """Temperature on the top / bottom map at board (x, y): the uppermost
        (top) or lowest (bottom) material over that point. -> (T, z)"""
        p = np.asarray(xy_board, float).reshape(-1, 2)
        mx, my = self.to_model(p[:, 0], p[:, 1])
        i, oi = self._locate(self.xf, mx)
        j, oj = self._locate(self.yf, my)
        col = np.isfinite(self.Tc[:, j, i])                   # [nz, n]
        has = col.any(axis=0) & oi & oj
        nz = self.Tc.shape[0]
        k = (nz - 1 - np.argmax(col[::-1], axis=0)) if side == "top" else np.argmax(col, axis=0)
        T = self.Tc[k, j, i].astype(float)
        z = np.where(side == "top", self.zf[k + 1], self.zf[k]).astype(float)
        T[~has] = np.nan
        z[~has] = np.nan
        return T, z

    # ---------------------------------------------------------- the air (airflow simulation)
    def has_air(self) -> bool:
        return self.air_file.exists()

    def air_payload(self, plane="along", pos=None, field="T", frame="board", arrows_n=(26, 12)) -> bytes:
        """The air's temperature (C) or speed (m/s) on a section, with in-plane arrows: the payload of
        airview.field_payload (kind "air-field"), cut from the grid (one rectangle per cell, exact).
        plane: "along" (vertical, along the flow, at pos mm across it, model frame), "across" (normal to
        the flow at pos), "level" (horizontal, pos mm above the board's top face), "x" / "y" / "z"."""
        from ..airview import _pack
        z = np.load(self.air_file)
        Ta, ux, uy, uz = z["T"], z["ux"], z["uy"], z["uz"]
        T_in = float(z["T_in_C"])
        ax = int(z["axis"])
        o = 1 - ax
        t = self._board_thickness()
        if plane in ("x", "y", "z"):
            k = "xyz".index(plane)
            val, label = float(pos), f"{plane} = {float(pos):.2f} mm"
        elif plane == "level":
            k = 2
            dz = float(pos) if pos not in (None, "") else 1.0
            val, label = t + dz, f"level, {dz:.2f} mm above the board"
        elif plane == "across":
            k = ax
            val = float(pos) if pos not in (None, "") else 0.0
            label = f"across the flow, {'xy'[ax]} = {val:.2f} mm"
        else:
            k = o
            val = float(pos) if pos not in (None, "") else 0.0
            label = f"along the flow, {'xy'[o]} = {val:.2f} mm"
        lines = (self.xf, self.yf, self.zf)
        L = lines[k]
        c = int(np.clip(np.searchsorted(L, val, side="right") - 1, 0, len(L) - 2))
        take = lambda a: np.take(a, c, axis=2 - k)            # [z, y, x] arrays: axis 2 - k
        Ts, U3 = take(Ta), [take(a) for a in (ux, uy, uz)]
        sp = np.sqrt(U3[0] ** 2 + U3[1] ** 2 + U3[2] ** 2)
        q = [a for a in range(3) if a != k]                   # the section's two axes, ascending (x, y, z)
        A0, A1 = lines[q[0]], lines[q[1]]
        # the 2-D arrays are [second axis, first axis] (z or y rows, x or y columns)
        jj, ii = np.nonzero(np.isfinite(Ts))
        a0, a1 = A0[ii], A0[ii + 1]
        b0, b1 = A1[jj], A1[jj + 1]
        n = len(ii)
        P = np.zeros((n, 4, 3))
        for corner, (av, bv) in enumerate(((a0, b0), (a1, b0), (a1, b1), (a0, b1))):
            P[:, corner, q[0]] = av
            P[:, corner, q[1]] = bv
        P[:, :, k] = val
        vals_c = (Ts if field == "T" else sp)[jj, ii]
        vals = np.repeat(vals_c, 4)
        base = (np.arange(n, dtype=np.uint32) * 4)[:, None]
        tris = np.concatenate([base + np.array([0, 1, 2], np.uint32), base + np.array([0, 2, 3], np.uint32)], axis=1).reshape(-1, 3)
        pos = P.reshape(-1, 3)
        # arrows: the in-plane velocity of the cell nearest each node of a coarse grid
        arrows = np.zeros((0, 2, 3))
        if n:
            cen = P.mean(axis=1)
            lo_, hi_ = cen[:, q].min(axis=0), cen[:, q].max(axis=0)
            n0, n1 = arrows_n
            g0 = np.clip(((cen[:, q[0]] - lo_[0]) / max(hi_[0] - lo_[0], 1e-9) * n0).astype(int), 0, n0 - 1)
            g1 = np.clip(((cen[:, q[1]] - lo_[1]) / max(hi_[1] - lo_[1], 1e-9) * n1).astype(int), 0, n1 - 1)
            _, first = np.unique(g0 * n1 + g1, return_index=True)
            V = np.stack([U3[0][jj, ii], U3[1][jj, ii], U3[2][jj, ii]], axis=1)[first]
            V[:, k] = 0.0
            vmax = float(np.linalg.norm(V, axis=1).max()) or 1.0
            Lmax = 0.8 * min((hi_[0] - lo_[0]) / n0, (hi_[1] - lo_[1]) / n1)
            S0 = cen[first]
            S1 = S0 + V / vmax * Lmax
            keep = np.linalg.norm(V, axis=1) > 0.02 * vmax
            arrows = np.stack([S0[keep], S1[keep]], axis=1)

        def to_frame(Pm):
            if frame != "board" or not len(Pm):
                return Pm
            bx, by = self.to_board(Pm[:, 0], Pm[:, 1])
            return np.stack([bx, by, Pm[:, 2]], axis=1)
        allT = Ta[np.isfinite(Ta)]
        head = dict(kind="air-field", field=field, unit="°C" if field == "T" else "m/s", label=label, axis=int(k),
                    undershoot=dict(min_C=float(allT.min()) if len(allT) else T_in,
                                    below_K=float(max(T_in - allT.min(), 0.0)) if len(allT) else 0.0,
                                    below_half_K_pct=float(100 * np.mean(allT < T_in - 0.5)) if len(allT) else 0.0),
                    value=float(val),
                    T_min=(max(float(vals.min()), T_in) if field == "T" else float(vals.min())) if n else 0.0,
                    T_max=float(vals.max()) if n else 1.0, T_in_C=T_in,
                    air_T_max=float(np.nanmax(Ts)) if n else None, speed_max=float(sp[jj, ii].max()) if n else None,
                    speed_scale_m_s=float(np.sqrt(ux ** 2 + uy ** 2 + uz ** 2).max()))
        Ar = to_frame(arrows.reshape(-1, 3)).reshape(-1, 2, 3) if len(arrows) else None
        return _pack(head, to_frame(pos), vals, tris, arrows=Ar)

    def _board_thickness(self) -> float:
        """The board's top face (mm above its bottom)."""
        with np.load(self.air_file) as z:
            return float(z["thickness"]) if "thickness" in z.files else 1.6
