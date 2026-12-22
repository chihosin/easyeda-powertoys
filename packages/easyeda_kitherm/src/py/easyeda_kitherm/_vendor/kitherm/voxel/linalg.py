"""Host-side linear algebra for the voxel operator.

- ZLine: the exact solve of each z column's tridiagonal part (batched Thomas).
  The GPU smoother does the same per column; its pivots (m, cp) are set up here.
- direct_solve: SciPy / SPARTA direct factorisation, a reference for tests only
  (the voxel method solves on the GPU, kitherm.voxel.native).
"""
import time

import numpy as np


class ZLine:
    """Solve (diag - Gz couplings) z = r per (i, j) column with the Thomas algorithm."""

    def __init__(self, op):
        d, Gz = op.diag, op.Gz
        nz = d.shape[0]
        self.cp = np.empty_like(d)
        self.m = np.empty_like(d)              # pivots
        self.Gz = Gz
        self.m[0] = d[0]
        self.cp[0] = -Gz[0] / self.m[0] if nz > 1 else 0.0
        for k in range(1, nz):
            self.m[k] = d[k] + Gz[k - 1] * self.cp[k - 1]
            if k < nz - 1:
                self.cp[k] = -Gz[k] / self.m[k]

    def __call__(self, r):
        nz = r.shape[0]
        y = np.empty_like(r)
        y[0] = r[0] / self.m[0]
        for k in range(1, nz):
            y[k] = (r[k] + self.Gz[k - 1] * y[k - 1]) / self.m[k]
        for k in range(nz - 2, -1, -1):
            y[k] -= self.cp[k] * y[k + 1]
        return y


def direct_solve(op, b, engine="scipy"):
    t0 = time.perf_counter()
    A = op.to_csr()
    if engine == "sparta":
        from .. import fem
        lin = fem.Linear("sparta", backend="cpu", log=lambda *a: None)
        x = lin.solve(A.tocsr(), b.ravel())
    else:
        import scipy.sparse.linalg as spla
        x = spla.spsolve(A.tocsc(), b.ravel())
    rel = float(np.linalg.norm(b.ravel() - A @ x) / (np.linalg.norm(b) or 1))
    return x.reshape(b.shape), {"rel_residual": rel, "time_s": time.perf_counter() - t0}
