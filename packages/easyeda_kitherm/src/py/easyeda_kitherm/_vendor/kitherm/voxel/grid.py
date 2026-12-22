"""Rectilinear (tensor-product) grids: face coordinates along x, y and z.

Everything is in metres. Arrays are indexed [k, j, i] = [z, y, x] with x the
fastest index (C order), so a column along z is strided by nx*ny and a GPU
thread per (i, j) column reads neighbouring memory.
"""
from dataclasses import dataclass

import numpy as np


@dataclass
class Grid:
    xf: np.ndarray
    yf: np.ndarray
    zf: np.ndarray

    @property
    def nx(self): return len(self.xf) - 1
    @property
    def ny(self): return len(self.yf) - 1
    @property
    def nz(self): return len(self.zf) - 1
    @property
    def shape(self): return (self.nz, self.ny, self.nx)
    @property
    def size(self): return self.nx * self.ny * self.nz
    @property
    def dx(self): return np.diff(self.xf)
    @property
    def dy(self): return np.diff(self.yf)
    @property
    def dz(self): return np.diff(self.zf)
    @property
    def xc(self): return 0.5 * (self.xf[1:] + self.xf[:-1])
    @property
    def yc(self): return 0.5 * (self.yf[1:] + self.yf[:-1])
    @property
    def zc(self): return 0.5 * (self.zf[1:] + self.zf[:-1])

    def volumes(self):
        return self.dz[:, None, None] * self.dy[None, :, None] * self.dx[None, None, :]

    def describe(self):
        return (f"{self.nx} x {self.ny} x {self.nz} = {self.size:,} cells; "
                f"dx {self.dx.min()*1e3:.3g}-{self.dx.max()*1e3:.3g} mm, "
                f"dy {self.dy.min()*1e3:.3g}-{self.dy.max()*1e3:.3g} mm, "
                f"dz {self.dz.min()*1e6:.3g} um-{self.dz.max()*1e3:.3g} mm")


def uniform(a, b, h):
    n = max(1, int(round((b - a) / h)))
    return np.linspace(a, b, n + 1)


def _grow(length, h0, ratio, hmax):
    """Cell sizes that start at about h0, grow by `ratio` up to hmax and fill `length` exactly."""
    if length <= 0:
        return np.zeros(0)
    steps, h, tot = [], h0, 0.0
    while tot < length - 1e-15:
        h = min(h * ratio, hmax)
        steps.append(h)
        tot += h
    steps = np.array(steps)
    if len(steps) > 1 and tot - length > 0.5 * steps[-1]:
        steps = steps[:-1]
    return steps * (length / steps.sum())


def graded(a, b, lo, hi, h, ratio=1.15, hmax=None, h_lo=None):
    """Faces on [a, b]: uniform size h on [lo, hi] (exactly hitting lo and hi),
    growing geometrically by `ratio` towards a and b, capped at hmax."""
    hmax = hmax or (b - a)
    lo, hi = max(a, lo), min(b, hi)
    mid = uniform(lo, hi, h) if hi > lo else np.array([lo])
    hf = (hi - lo) / max(1, len(mid) - 1) if hi > lo else h
    left = _grow(lo - a, hf, ratio, hmax)
    right = _grow(b - hi, hf, ratio, hmax)
    xs = np.concatenate([lo - np.cumsum(left)[::-1], mid, hi + np.cumsum(right)])
    xs[0], xs[-1] = a, b
    return np.unique(np.round(xs, 12))


def merge_lines(*arrays, tol=1e-9):
    """Union of several face arrays, merging lines closer than tol."""
    xs = np.unique(np.concatenate(arrays))
    keep = np.concatenate([[True], np.diff(xs) > tol])
    return xs[keep]


def layered(layers, z0=0.0):
    """z faces for layers [(thickness, n_cells), ...] listed bottom to top."""
    zs = [z0]
    for t, n in layers:
        n = max(1, int(n))
        zs.extend(zs[-1] + t * (np.arange(1, n + 1) / n))
    return np.array(zs)


def overlap_1d(faces, lo, hi):
    """Length of each cell [faces[i], faces[i+1]] inside [lo, hi]."""
    return np.clip(np.minimum(faces[1:], hi) - np.maximum(faces[:-1], lo), 0.0, None)
