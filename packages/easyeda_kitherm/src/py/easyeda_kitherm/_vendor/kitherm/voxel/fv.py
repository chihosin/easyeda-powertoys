"""Cell-centred finite volumes for steady conduction on a rectilinear grid.

Unknown: theta = T - T_ref per cell. Per-cell conductivity per direction
(kx, ky, kz); k = 0 marks an inactive cell (air that is not modelled).

Face conductance between cells i and j along x (harmonic mean of the two
half-cells, exact for a piecewise-constant series path):
    G = A / (dx_i / (2 kx_i) + dx_j / (2 kx_j))

Boundary faces (an active cell next to the domain edge or an inactive cell)
are collected per direction with their area and half-cell resistance
dx/(2k); the BC models (fixed T, convection + mask, radiation, flux) turn
them into a conductance to a reference temperature and/or a heat load.

The operator A theta = b is
    (A theta)_c = diag_c theta_c - sum_faces G_f theta_nb
    diag_c      = sum_faces G_f + Gb_c          (Gb: boundary conductances)
It is symmetric positive definite once some boundary conductance anchors it.
"""
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp

from .grid import Grid

DIRS = ("-x", "+x", "-y", "+y", "-z", "+z")


def _half_r(width, k):
    """Half-cell resistance per unit area, width / (2 k); inf where k == 0."""
    with np.errstate(divide="ignore"):
        return np.where(k > 0, width / (2.0 * np.where(k > 0, k, 1.0)), np.inf)


def _g(area, r1, r2):
    with np.errstate(invalid="ignore", divide="ignore"):
        g = area / (r1 + r2)
    return np.where(np.isfinite(r1) & np.isfinite(r2), g, 0.0)


@dataclass
class Faces:
    """Boundary faces of one direction: flat cell index, area, half resistance, centre."""
    dir: str
    cell: np.ndarray
    area: np.ndarray
    rhalf: np.ndarray
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    dirs: np.ndarray = None            # per face: index in DIRS, -1 for a copper wall inside a cell

    def __post_init__(self):
        if self.dirs is None:
            self.dirs = np.full(len(self.cell), DIRS.index(self.dir) if self.dir in DIRS else -1, np.int8)


@dataclass
class Model:
    grid: Grid
    kx: np.ndarray
    ky: np.ndarray
    kz: np.ndarray
    q: np.ndarray                      # heat per cell, W
    tags: dict = field(default_factory=dict)   # name -> boolean cell mask (sources, layers ...)
    fill: np.ndarray = None            # fraction of the cell holding material (outer copper, attach); 1 elsewhere

    @property
    def active(self):
        return (self.kx > 0) | (self.ky > 0) | (self.kz > 0)


def face_conductances(m: Model):
    g = m.grid
    dx, dy, dz = g.dx, g.dy, g.dz
    Ax = dz[:, None, None] * dy[None, :, None]          # area of an x face, [nz, ny, 1]
    Ay = dz[:, None, None] * dx[None, None, :]
    Az = (dy[:, None] * dx[None, :])[None]
    rx = _half_r(dx[None, None, :], m.kx)
    ry = _half_r(dy[None, :, None], m.ky)
    rz = _half_r(dz[:, None, None], m.kz)
    Gx = _g(Ax, rx[:, :, :-1], rx[:, :, 1:])
    Gy = _g(Ay, ry[:, :-1, :], ry[:, 1:, :])
    Gz = _g(Az, rz[:-1], rz[1:])
    for k, (Gxl, Gyl) in (getattr(m, "G_over", None) or {}).items():     # layers with sub-row face conductances
        Gx[k], Gy[k] = Gxl, Gyl
    return Gx, Gy, Gz


def boundary_faces(m: Model):
    """Exposed faces of active cells, per direction (domain edge or inactive neighbour)."""
    g = m.grid
    act = m.active
    nz, ny, nx = g.shape
    out = {}
    K = np.arange(nz)[:, None, None]; J = np.arange(ny)[None, :, None]; I = np.arange(nx)[None, None, :]
    flat = (K * ny + J) * nx + I
    for d in DIRS:
        ax = {"x": 2, "y": 1, "z": 0}[d[1]]
        nb = np.zeros_like(act)
        sl_c = [slice(None)] * 3; sl_n = [slice(None)] * 3
        if d[0] == "+":
            sl_c[ax] = slice(0, -1); sl_n[ax] = slice(1, None)
        else:
            sl_c[ax] = slice(1, None); sl_n[ax] = slice(0, -1)
        nb[tuple(sl_c)] = act[tuple(sl_n)]
        if m.fill is not None and ax == 0:
            # a partly filled cell on top of a full one leaves part of the lower face exposed
            fn = np.zeros(act.shape)
            fn[tuple(sl_c)] = np.where(act[tuple(sl_n)], m.fill[tuple(sl_n)], 0.0)
            expo = np.where(act, np.clip(m.fill - fn, 0.0, None), 0.0)
            exposed = expo > 1e-9
        else:
            exposed = act & ~nb
            expo = None
        idx = np.nonzero(exposed)
        kk, jj, ii = idx
        if ax == 2:
            area = g.dz[kk] * g.dy[jj] * (m.fill[idx] if m.fill is not None else 1.0)
            r = _half_r(g.dx[ii], m.kx[idx])
            xf = g.xf[ii + 1] if d[0] == "+" else g.xf[ii]
            pos = (xf, g.yc[jj], g.zc[kk])
        elif ax == 1:
            area = g.dz[kk] * g.dx[ii] * (m.fill[idx] if m.fill is not None else 1.0)
            r = _half_r(g.dy[jj], m.ky[idx])
            yf = g.yf[jj + 1] if d[0] == "+" else g.yf[jj]
            pos = (g.xc[ii], yf, g.zc[kk])
        else:
            area = g.dy[jj] * g.dx[ii] * (expo[idx] if expo is not None else 1.0)
            r = _half_r(g.dz[kk], m.kz[idx] / (m.fill[idx] if m.fill is not None else 1.0))
            zf = g.zf[kk + 1] if d[0] == "+" else g.zf[kk]
            pos = (g.xc[ii], g.yc[jj], zf)
        out[d] = Faces(d, flat[idx], area, r, *pos)
    return out


class Operator:
    """Matrix-free 7-point operator (numpy, any float dtype)."""

    def __init__(self, Gx, Gy, Gz, Gb, active, dtype=np.float64):
        self.shape = Gb.shape
        self.Gx, self.Gy, self.Gz = (a.astype(dtype) for a in (Gx, Gy, Gz))
        d = Gb.astype(np.float64).copy()
        d[:, :, :-1] += Gx; d[:, :, 1:] += Gx
        d[:, :-1, :] += Gy; d[:, 1:, :] += Gy
        d[:-1] += Gz; d[1:] += Gz
        d[~active] = 1.0                       # inactive cells: identity rows
        self.diag = d.astype(dtype)
        self.Gb = Gb
        self.active = active

    def apply(self, x):
        y = self.diag * x
        y[:, :, :-1] -= self.Gx * x[:, :, 1:]
        y[:, :, 1:] -= self.Gx * x[:, :, :-1]
        y[:, :-1, :] -= self.Gy * x[:, 1:, :]
        y[:, 1:, :] -= self.Gy * x[:, :-1, :]
        y[:-1] -= self.Gz * x[1:]
        y[1:] -= self.Gz * x[:-1]
        return y

    def to_csr(self):
        nz, ny, nx = self.shape
        n = nz * ny * nx
        idx = np.arange(n).reshape(self.shape)
        rows, cols, vals = [idx.ravel()], [idx.ravel()], [self.diag.ravel().astype(np.float64)]
        for G, a, b in ((self.Gx, idx[:, :, :-1], idx[:, :, 1:]),
                        (self.Gy, idx[:, :-1, :], idx[:, 1:, :]),
                        (self.Gz, idx[:-1], idx[1:])):
            g = -G.ravel().astype(np.float64)
            keep = g != 0
            rows += [a.ravel()[keep], b.ravel()[keep]]
            cols += [b.ravel()[keep], a.ravel()[keep]]
            vals += [g[keep], g[keep]]
        return sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))


def assemble(m: Model, bcs):
    """bcs: list of (faces: Faces, kind, params) with kind in
    'fixed' (theta=..), 'conv' (h=.., theta=.., r_extra=..), 'flux' (q=W/m2 or weight array).
    Returns (Operator, b, bc_records) where bc_records lets energy_balance() recompute heat flows."""
    Gx, Gy, Gz = face_conductances(m)
    n = m.grid.size
    Gb = np.zeros(n); b = m.q.ravel().astype(np.float64).copy()
    recs = []
    for f, kind, p in bcs:
        if kind == "flux":
            w = p.get("weight", 1.0)
            np.add.at(b, f.cell, p["q"] * f.area * w)
            recs.append((f, kind, p, None))
            continue
        if kind == "fixed":
            G = f.area / f.rhalf
        elif kind == "conv":
            h = np.broadcast_to(np.asarray(p["h"], dtype=float), f.area.shape)
            r_extra = p.get("r_extra", 0.0)
            with np.errstate(divide="ignore"):
                G = np.where(h > 0, f.area / (f.rhalf + r_extra + 1.0 / np.where(h > 0, h, 1.0)), 0.0)
        else:
            raise ValueError(kind)
        G = np.where(np.isfinite(G), G, 0.0)
        th = p.get("theta", 0.0)
        np.add.at(Gb, f.cell, G)
        np.add.at(b, f.cell, G * th)
        recs.append((f, kind, p, G))
    act = m.active
    op = Operator(Gx, Gy, Gz, Gb.reshape(m.grid.shape), act)
    b = b.reshape(m.grid.shape)
    b[~act] = 0.0
    return op, b, recs


def energy_balance(m: Model, recs, theta):
    """Heat in (sources + flux BCs) and out (fixed/convection BCs), float64."""
    t = theta.ravel().astype(np.float64)
    q_in = float(np.sum(m.q, dtype=np.float64))
    out = {}
    for f, kind, p, G in recs:
        key = p.get("name", kind)
        if kind == "flux":                      # imposed heat into the model
            q_in += float(np.sum(p["q"] * f.area * p.get("weight", 1.0)))
            continue
        v = float(np.sum(G * (t[f.cell] - p.get("theta", 0.0))))
        out[key] = out.get(key, 0.0) + v
    removed = sum(out.values())
    err = (q_in - removed) / q_in if q_in else 0.0
    return {"q_in": q_in, "q_out": removed, "error": err, "by_bc": out}


def face_temperature(f: Faces, theta, flux=None):
    """Temperature on the boundary face itself: theta_c + q'' * rhalf (q'' into the cell)."""
    t = theta.ravel()[f.cell]
    if flux is not None:
        t = t + flux * f.rhalf
    return t
