"""Geometric multigrid for the 7-point FV operator: the GPU-portable solver.

- Coarsening: 2 x 2 aggregation in x-y only (z is kept: thin layers make the
  operator stiff in z, which the z-line smoother handles), until the x-y
  grid is small; then a direct solve.
- Coarse operator: Galerkin with piecewise-constant aggregation. It stays a
  7-point operator in the same (Gx, Gy, Gz, Gb) form:
      coarse face G = sum of the fine face G across that coarse face,
      coarse Gz     = sum of the fine Gz in the aggregate,
      coarse Gb     = sum of the fine boundary conductances,
  so every level runs the same stencil kernel. Inactive cells stay out.
- Smoother: zebra (red-black columns) z-line Gauss-Seidel; each column is
  one tridiagonal solve (Thomas), one GPU thread per column.
- Used as a preconditioner for CG (a symmetric V-cycle). Piecewise-constant
  prolongation is weak, so the correction is over-relaxed (factor `omega`).
Every step is a pointwise or per-column loop: stencil apply, residual,
Thomas, restriction (sum of 2 x 2), prolongation (copy), axpy, dot.
"""
import time

import numpy as np

from .fv import Operator
from .linalg import ZLine


class Level:
    def __init__(self, Gx, Gy, Gz, Gb, active):
        self.op = Operator(Gx, Gy, Gz, Gb, active)
        self.active = active
        self.zl = ZLine(self.op)
        nz, ny, nx = active.shape
        jj, ii = np.meshgrid(np.arange(ny), np.arange(nx), indexing="ij")
        self.color = ((ii + jj) % 2).astype(bool)          # [ny, nx]


def _coarsen(Gx, Gy, Gz, Gb, active, scale_xy=1.0):
    nz, ny, nx = active.shape
    NX, NY = (nx + 1) // 2, (ny + 1) // 2
    def agg_sum(a, axis_y=True, axis_x=True):
        out = a
        if axis_x:
            pad = (-out.shape[2]) % 2
            if pad:
                out = np.concatenate([out, np.zeros(out.shape[:2] + (pad,))], axis=2)
            out = out[:, :, 0::2] + out[:, :, 1::2]
        if axis_y:
            pad = (-out.shape[1]) % 2
            if pad:
                out = np.concatenate([out, np.zeros((out.shape[0], pad, out.shape[2]))], axis=1)
            out = out[:, 0::2, :] + out[:, 1::2, :]
        return out
    act = active.astype(float)
    Gbc = agg_sum(Gb * act)
    Gzc = agg_sum(Gz)
    actc = agg_sum(act) > 0
    # x faces between aggregates: fine faces at odd i (between 2I+1 and 2I+2)
    Gx_between = Gx[:, :, 1::2]                     # faces i = 1, 3, 5 ...: between fine cols 2I+1 and 2I+2
    Gxc = agg_sum(Gx_between, axis_y=True, axis_x=False)[:, :, :NX - 1]
    Gy_between = Gy[:, 1::2, :]
    Gyc = agg_sum(Gy_between, axis_y=False, axis_x=True)[:, :NY - 1, :]
    return Gxc * scale_xy, Gyc * scale_xy, Gzc, Gbc, actc


class GMG:
    def __init__(self, op: Operator, min_xy=12, omega=1.0, pre=1, post=1, scale_xy=0.5, log=None):
        t0 = time.perf_counter()
        act = op.active
        Gx, Gy, Gz, Gb = op.Gx, op.Gy, op.Gz, op.Gb
        self.levels = [Level(Gx, Gy, Gz, Gb, act)]
        while min(self.levels[-1].active.shape[1:]) > min_xy:
            Gx, Gy, Gz, Gb, act = _coarsen(Gx, Gy, Gz, Gb, act, scale_xy)
            self.levels.append(Level(Gx, Gy, Gz, Gb, act))
        # coarsest: direct (active cells only)
        import scipy.sparse.linalg as spla
        L = self.levels[-1]
        A = L.op.to_csr()
        self.cidx = np.nonzero(L.active.ravel())[0]
        self.coarse = spla.splu(A[self.cidx][:, self.cidx].tocsc())
        self.omega, self.pre, self.post = omega, pre, post
        self.setup_s = time.perf_counter() - t0

    def _smooth(self, L, x, b, order):
        for c in order:
            r = b - L.op.apply(x)
            d = L.zl(r)
            m = L.color if c else ~L.color
            x[:, m] += d[:, m]
        return x

    def vcycle(self, b, lev=0):
        L = self.levels[lev]
        if lev == len(self.levels) - 1:
            x = np.zeros(b.size)
            x[self.cidx] = self.coarse.solve(b.ravel()[self.cidx])
            return x.reshape(b.shape)
        x = np.zeros_like(b)
        for _ in range(self.pre):
            x = self._smooth(L, x, b, (0, 1))
        r = (b - L.op.apply(x)) * L.active
        rc = _restrict(r, self.levels[lev + 1].active.shape)
        ec = self.vcycle(rc, lev + 1)
        x += self.omega * _prolong(ec, b.shape) * L.active
        for _ in range(self.post):
            x = self._smooth(L, x, b, (1, 0))
        return x

    __call__ = vcycle


def _restrict(r, shape_c):
    nz, NY, NX = shape_c
    out = r
    if out.shape[2] % 2:
        out = np.concatenate([out, np.zeros(out.shape[:2] + (1,))], axis=2)
    out = out[:, :, 0::2] + out[:, :, 1::2]
    if out.shape[1] % 2:
        out = np.concatenate([out, np.zeros((out.shape[0], 1, out.shape[2]))], axis=1)
    out = out[:, 0::2, :] + out[:, 1::2, :]
    return out


def _prolong(e, shape_f):
    nz, ny, nx = shape_f
    return np.repeat(np.repeat(e, 2, axis=1), 2, axis=2)[:, :ny, :nx]
