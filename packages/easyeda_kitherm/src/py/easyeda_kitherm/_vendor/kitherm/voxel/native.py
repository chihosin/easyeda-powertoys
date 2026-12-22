"""The voxel solve on the GPU, without PyTorch.

float32 multigrid-preconditioned CG on the device, float64 defect correction
on the host. Every device step is one of the kernels in kitherm.voxel.msl,
dispatched through a small backend:

    MetalBackend  Apple GPUs through kitherm.voxel.metal (ctypes, no PyObjC): one
                  MTLBuffer per array in shared storage, so NumPy reads and
                  writes it in place (unified memory, no copies); dispatches
                  are queued into one command buffer and only committed when
                  the host needs a value (the coarse solve, a residual check).
    ShimBackend   the same MSL compiled as C++ on the CPU (kitherm.voxel.msl_host),
                  for the tests on machines without a GPU. Not a solve path:
                  backend() only returns it when KITHERM_VOXEL_BACKEND=shim.

The CG scalars (r.z, p.Ap, alpha, beta) never leave the device: they live in
a small buffer and tiny one-thread kernels update them, so a CG iteration
needs one host sync (the coarsest-level direct solve inside the V-cycle).

    from kitherm.voxel.native import solve_refined_native
    x, info = solve_refined_native(op, b)
"""
import time

import numpy as np

from .msl import MSL_ALL
from .mg import GMG

T_DOT = 4096                       # threads in a dot product's first pass




# ------------------------------------------------------------------ backends
class ShimBackend:
    """The kernels compiled for the CPU (tests only). Buffers are NumPy arrays."""
    name = "shim"

    def __init__(self):
        from .msl_host import build
        self.lib = build(MSL_ALL)
        self.libs = [self.lib]
        self.loaded = set()
        self.n_dispatch = 0
        self.n_sync = 0

    def load(self, src):
        """Add a library of kernels (e.g. msl_flow.MSL_FLOW), once."""
        if src not in self.loaded:
            from .msl_host import build
            self.libs.append(build(src))
            self.loaded.add(src)

    def buffer(self, shape, dtype=np.float32):
        return np.zeros(shape, dtype)

    def view(self, buf):
        return buf

    def dispatch(self, name, args, threads):
        lib = next(L for L in self.libs if name in L.sigs)
        getattr(lib, name)(*args, threads=threads)
        self.n_dispatch += 1

    def sync(self):
        self.n_sync += 1


class MetalBackend:
    """Apple GPUs through kitherm.voxel.metal (ctypes onto macOS's own Metal and
    Objective-C libraries: nothing to install). Buffers are MTLBuffers in shared
    storage; view() is a NumPy array over the same memory. dispatch() queues into
    the open command buffer; sync() commits it and waits."""
    name = "metal"

    def __init__(self):
        from .metal import Metal, MetalError
        try:
            self.M = Metal()
            self.pipes = self.M.compile(MSL_ALL, fast_math=False)      # IEEE division and sums, as the shim
        except MetalError as e:
            raise RuntimeError(str(e)) from None
        self.device_name = self.M.name
        self.loaded = set()
        self.n_dispatch = 0
        self.n_sync = 0

    def load(self, src):
        """Add a library of kernels (e.g. msl_flow.MSL_FLOW), once."""
        if src not in self.loaded:
            from .metal import MetalError
            try:
                self.pipes.update(self.M.compile(src, fast_math=False))
            except MetalError as e:
                raise RuntimeError(str(e)) from None
            self.loaded.add(src)

    def buffer(self, shape, dtype=np.float32):
        buf = self.M.buffer(int(np.prod(shape)) * np.dtype(dtype).itemsize)
        buf.view = buf.array(dtype, shape)
        return buf

    def view(self, buf):
        return buf.view

    def dispatch(self, name, args, threads):
        self.M.dispatch(self.pipes[name], args, threads)
        self.n_dispatch += 1

    def sync(self):
        self.M.sync()
        self.n_sync += 1


def make_backend(name="metal"):
    return MetalBackend() if name == "metal" else ShimBackend()


_BACKENDS = {}


def backend(name=None):
    """The GPU backend, created once per process (compiling the kernels takes a
    moment). name: "metal" (default) or "shim" (tests only); the environment
    variable KITHERM_VOXEL_BACKEND overrides the default. Raises
    VoxelUnavailable with what to do when the GPU cannot be used."""
    import os
    import platform
    from . import VoxelUnavailable
    name = name or os.environ.get("KITHERM_VOXEL_BACKEND") or "metal"
    if name in _BACKENDS:
        return _BACKENDS[name]
    if name == "shim":
        B = ShimBackend()
    elif name == "metal":
        if platform.system() != "Darwin":
            raise VoxelUnavailable("The voxel method runs on the GPU, and only Apple GPUs (Metal) are supported "
                                   "so far (CUDA is planned). Use the mesh method on this computer.")
        try:
            B = MetalBackend()
        except RuntimeError as e:
            raise VoxelUnavailable(f"The Metal GPU could not be used: {e}") from None
    else:
        raise ValueError(f"unknown voxel backend {name!r} (metal or shim)")
    _BACKENDS[name] = B
    return B


# ------------------------------------------------------------------- solver
class _Lev:
    def __init__(self, B, L):
        nz, ny, nx = L.active.shape
        self.shape, self.n = (nz, ny, nx), nz * ny * nx
        op = L.op

        def put(a):
            buf = B.buffer(a.shape)
            B.view(buf)[...] = a
            return buf
        self.diag, self.Gx, self.Gy, self.Gz = put(op.diag), put(op.Gx), put(op.Gy), put(op.Gz)
        self.m, self.cp = put(L.zl.m), put(L.zl.cp)
        self.act = put(L.active.astype(np.float32))
        self.x, self.b, self.r, self.tmp = (B.buffer(self.shape) for _ in range(4))


class NativeGMG:
    """Multigrid-preconditioned CG, float32, every step a kernel of MSL_ALL."""

    def __init__(self, op, backend="metal", **mg_kw):
        t0 = time.perf_counter()
        self.B = B = backend if not isinstance(backend, str) else make_backend(backend)
        self.host = GMG(op, **mg_kw)
        self.levels = [_Lev(B, L) for L in self.host.levels]
        self.omega, self.pre, self.post = self.host.omega, self.host.pre, self.host.post
        self._dims = {}
        w = B.buffer((1,)); B.view(w)[0] = self.omega; self.wbuf = w
        n0 = self.levels[0].n
        self.p, self.z, self.ap, self.xs, self.rs, self.bs = (B.buffer(self.levels[0].shape) for _ in range(6))
        self.part = B.buffer((T_DOT,))
        self.scal = B.buffer((8,))
        self.n0 = n0
        self.setup_s = time.perf_counter() - t0

    def d(self, *v):
        key = tuple(int(a) for a in v)
        buf = self._dims.get(key)
        if buf is None:
            buf = self.B.buffer((len(key),), np.int32)
            self.B.view(buf)[...] = key
            self._dims[key] = buf
        return buf

    # ---------------------------------------------------------------- V-cycle
    def _zline(self, L, x, b, c):
        nz, ny, nx = L.shape
        self.B.dispatch("zline_color", [x, L.tmp, b, L.diag, L.Gx, L.Gy, L.Gz, L.m, L.cp, self.d(nx, ny, nz, c)],
                        nx * ny)

    def vcycle(self, b, out, lev=0):
        """out = V-cycle(b) on level lev (b, out: device buffers of that level)."""
        B = self.B
        L = self.levels[lev]
        nz, ny, nx = L.shape
        if lev == len(self.levels) - 1:                      # coarsest: direct, on the host
            B.sync()
            bb = B.view(b).astype(np.float64).ravel()
            xc = np.zeros(bb.size)
            xc[self.host.cidx] = self.host.coarse.solve(bb[self.host.cidx])
            B.view(out)[...] = xc.reshape(L.shape)
            return
        B.dispatch("fill0", [out, self.d(L.n)], L.n)
        for _ in range(self.pre):
            self._zline(L, out, b, 0); self._zline(L, out, b, 1)
        B.dispatch("resid_mask", [L.r, b, out, L.diag, L.Gx, L.Gy, L.Gz, L.act, self.d(nx, ny, nz)], L.n)
        Lc = self.levels[lev + 1]
        _, NY, NX = Lc.shape
        B.dispatch("restrict2", [Lc.b, L.r, self.d(nx, ny, nz, NX, NY)], Lc.n)
        self.vcycle(Lc.b, Lc.x, lev + 1)
        B.dispatch("prolong_add", [out, Lc.x, L.act, self.wbuf, self.d(nx, ny, nz, NX, NY)], L.n)
        for _ in range(self.post):
            self._zline(L, out, b, 1); self._zline(L, out, b, 0)

    def _dot(self, a, b, slot):
        n = self.n0
        self.B.dispatch("dot_part", [self.part, a, b, self.d(n, T_DOT)], T_DOT)
        self.B.dispatch("dot_final", [self.scal, self.part, self.d(T_DOT, slot)], 1)

    # -------------------------------------------------------------------- CG
    def pcg(self, b_host, tol=1e-4, maxit=500, check_every=5):
        """Solve A x = b (b: float32 host array, level-0 shape). Returns x (host copy), iterations, rel."""
        B, L, n = self.B, self.levels[0], self.n0
        nz, ny, nx = L.shape
        bn = float(np.linalg.norm(b_host.astype(np.float64)))
        if bn == 0.0:
            return np.zeros(L.shape, np.float32), 0, 0.0
        B.view(self.bs)[...] = b_host
        B.view(self.rs)[...] = b_host
        dn = self.d(n)
        B.dispatch("fill0", [self.xs, dn], n)
        self.vcycle(self.rs, self.z)
        B.dispatch("copy1", [self.p, self.z, dn], n)
        self._dot(self.rs, self.z, 0)
        it, rel = 0, 1.0
        for it in range(1, maxit + 1):
            B.dispatch("apply7", [self.ap, self.p, L.diag, L.Gx, L.Gy, L.Gz, self.d(nx, ny, nz)], n)
            self._dot(self.p, self.ap, 1)
            B.dispatch("cg_alpha", [self.scal], 1)
            B.dispatch("cg_update", [self.xs, self.rs, self.p, self.ap, self.scal, dn], n)
            if it % check_every == 0:
                self._dot(self.rs, self.rs, 5)
                B.sync()
                rel = float(np.sqrt(max(float(B.view(self.scal)[5]), 0.0))) / bn
                if rel <= tol:
                    break
            self.vcycle(self.rs, self.z)
            self._dot(self.rs, self.z, 3)
            B.dispatch("cg_beta", [self.scal], 1)
            B.dispatch("cg_p", [self.p, self.z, self.scal, dn], n)
        B.sync()
        return B.view(self.xs).copy(), it, rel


def solve_refined_native(op, b, backend=None, tol=1e-9, inner_tol=1e-4, max_outer=10, x0=None, log=None, gmg=None,
                         **mg_kw):
    """float32 GPU solves + float64 host defect correction, as device.solve_refined.
    gmg: a NativeGMG already set up on this op (several right-hand sides on one
    operator: the studies' unit solves, kitherm.voxel.studies)."""
    t0 = time.perf_counter()
    if gmg is not None:
        M = gmg
    else:
        if backend is None or isinstance(backend, str):
            backend = globals()["backend"](backend)
        M = NativeGMG(op, backend=backend, **mg_kw)
    t1 = time.perf_counter()
    x = np.zeros_like(b) if x0 is None else x0.astype(np.float64).copy()
    bn = float(np.linalg.norm(b)) or 1.0
    hist, iters, t_dev = [], 0, 0.0
    for _ in range(max_outer):
        r = b - op.apply(x)
        r[~op.active] = 0.0
        rel = float(np.linalg.norm(r)) / bn
        hist.append(rel)
        if rel <= tol:
            break
        scale = float(np.abs(r).max()) or 1.0
        ts = time.perf_counter()
        d, it, _ = M.pcg((r / scale).astype(np.float32), tol=inner_tol)
        t_dev += time.perf_counter() - ts
        iters += it
        x += d.astype(np.float64) * scale
    return x, {"outer": len(hist) - 1, "inner_iters": iters, "rel_history": hist, "rel_residual": hist[-1],
               "setup_s": t1 - t0, "device_solve_s": t_dev, "total_s": time.perf_counter() - t0,
               "levels": len(M.levels), "backend": M.B.name, "dispatches": M.B.n_dispatch, "syncs": M.B.n_sync}
