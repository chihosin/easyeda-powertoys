"""The voxel solver's GPU kernels, in Metal Shading Language (MSL).

Written once: Metal compiles them on Apple GPUs (kitherm.voxel.native), and
kitherm.voxel.msl_host compiles the same source as C++ for the tests. Layout
[k, j, i] = [z, y, x], x fastest; Gx is [nz, ny, nx-1], Gy [nz, ny-1, nx],
Gz [nz-1, ny, nx]. Small integer parameters go in an int32 buffer (dims).

MSL_MG   multigrid: 7-point apply, zebra z-line Gauss-Seidel, restriction,
         prolongation;
MSL_CG   conjugate gradients: vector ops, two-pass dot products, and the CG
         scalars kept on the device.
"""

MSL_MG = r"""
#include <metal_stdlib>
using namespace metal;

inline float Ax(int c, int i, int j, int k, int nx, int ny, int nz, device const float* x,
                device const float* diag, device const float* gx, device const float* gy, device const float* gz) {
    int sxy = nx * ny;
    float v = diag[c] * x[c];
    if (i + 1 < nx) v -= gx[(k * ny + j) * (nx - 1) + i] * x[c + 1];
    if (i > 0)      v -= gx[(k * ny + j) * (nx - 1) + i - 1] * x[c - 1];
    if (j + 1 < ny) v -= gy[(k * (ny - 1) + j) * nx + i] * x[c + nx];
    if (j > 0)      v -= gy[(k * (ny - 1) + j - 1) * nx + i] * x[c - nx];
    if (k + 1 < nz) v -= gz[c] * x[c + sxy];
    if (k > 0)      v -= gz[c - sxy] * x[c - sxy];
    return v;
}

// y = A x                                   one thread per cell
kernel void apply7(device float* y, device const float* x, device const float* diag,
                   device const float* gx, device const float* gy, device const float* gz,
                   device const int* dims, uint gid [[thread_position_in_grid]]) {
    int nx = dims[0], ny = dims[1], nz = dims[2];
    if ((int)gid >= nx * ny * nz) return;
    int i = gid % nx, j = (gid / nx) % ny, k = gid / (nx * ny);
    y[gid] = Ax(gid, i, j, k, nx, ny, nz, x, diag, gx, gy, gz);
}

// z-line Gauss-Seidel on the columns of one colour   one thread per column
// tmp: scratch [N]; dims = nx, ny, nz, colour
kernel void zline_color(device float* x, device float* tmp, device const float* b,
                        device const float* diag, device const float* gx, device const float* gy,
                        device const float* gz, device const float* m, device const float* cp,
                        device const int* dims, uint gid [[thread_position_in_grid]]) {
    int nx = dims[0], ny = dims[1], nz = dims[2], colour = dims[3];
    int sxy = nx * ny;
    if ((int)gid >= sxy) return;
    int i = gid % nx, j = gid / nx;
    if (((i + j) & 1) != (colour == 0 ? 1 : 0)) return;   // colour 0 = the (i+j) odd columns (twin: L.color[0])
    for (int k = 0; k < nz; k++) {
        int c = gid + k * sxy;
        tmp[c] = b[c] - Ax(c, i, j, k, nx, ny, nz, x, diag, gx, gy, gz);
    }
    float prev = tmp[gid] / m[gid];
    tmp[gid] = prev;
    for (int k = 1; k < nz; k++) {
        int c = gid + k * sxy;
        prev = (tmp[c] + gz[c - sxy] * prev) / m[c];
        tmp[c] = prev;
    }
    x[gid + (nz - 1) * sxy] += tmp[gid + (nz - 1) * sxy];
    for (int k = nz - 2; k >= 0; k--) {
        int c = gid + k * sxy;
        tmp[c] = tmp[c] - cp[c] * tmp[c + sxy];
        x[c] += tmp[c];
    }
}

// rc = sum of the (up to) 2 x 2 fine cells     one thread per coarse cell; dims = nx, ny, nz, NX, NY
kernel void restrict2(device float* rc, device const float* r, device const int* dims,
                      uint gid [[thread_position_in_grid]]) {
    int nx = dims[0], ny = dims[1], nz = dims[2], NX = dims[3], NY = dims[4];
    if ((int)gid >= NX * NY * nz) return;
    int I = gid % NX, J = (gid / NX) % NY, k = gid / (NX * NY);
    float s = 0.0f;
    for (int b = 0; b < 2; b++) {
        int j = 2 * J + b; if (j >= ny) break;
        for (int a = 0; a < 2; a++) {
            int i = 2 * I + a; if (i >= nx) break;
            s += r[(k * ny + j) * nx + i];
        }
    }
    rc[gid] = s;
}

// x += omega * e(coarse parent) on active cells   one thread per fine cell; omega in wbuf[0]
kernel void prolong_add(device float* x, device const float* ec, device const float* act,
                        device const float* wbuf, device const int* dims, uint gid [[thread_position_in_grid]]) {
    int nx = dims[0], ny = dims[1], nz = dims[2], NX = dims[3], NY = dims[4];
    if ((int)gid >= nx * ny * nz) return;
    int i = gid % nx, j = (gid / nx) % ny, k = gid / (nx * ny);
    x[gid] += wbuf[0] * ec[(k * NY + j / 2) * NX + i / 2] * act[gid];
}
"""

MSL_CG = r"""
// y = 0                                                  dims = n
kernel void fill0(device float* y, device const int* dims, uint gid [[thread_position_in_grid]]) {
    if ((int)gid >= dims[0]) return;
    y[gid] = 0.0f;
}

// y = x                                                  dims = n
kernel void copy1(device float* y, device const float* x, device const int* dims, uint gid [[thread_position_in_grid]]) {
    if ((int)gid >= dims[0]) return;
    y[gid] = x[gid];
}

// r = (b - A x) * act                                    dims = nx, ny, nz
kernel void resid_mask(device float* r, device const float* b, device const float* x, device const float* diag,
                       device const float* gx, device const float* gy, device const float* gz,
                       device const float* act, device const int* dims, uint gid [[thread_position_in_grid]]) {
    int nx = dims[0], ny = dims[1], nz = dims[2];
    if ((int)gid >= nx * ny * nz) return;
    int i = gid % nx, j = (gid / nx) % ny, k = gid / (nx * ny);
    r[gid] = (b[gid] - Ax(gid, i, j, k, nx, ny, nz, x, diag, gx, gy, gz)) * act[gid];
}

// dot product, first pass: part[t] = sum over c = t, t + T, ... of a[c] b[c]     dims = n, T
kernel void dot_part(device float* part, device const float* a, device const float* b, device const int* dims,
                     uint gid [[thread_position_in_grid]]) {
    int n = dims[0], T = dims[1];
    if ((int)gid >= T) return;
    float s = 0.0f;
    for (int c = gid; c < n; c += T) s += a[c] * b[c];
    part[gid] = s;
}

// dot product, second pass (one thread): scal[slot] = sum of part     dims = T, slot
kernel void dot_final(device float* scal, device const float* part, device const int* dims,
                      uint gid [[thread_position_in_grid]]) {
    if (gid != 0) return;
    int T = dims[0], slot = dims[1];
    float s = 0.0f;
    for (int t = 0; t < T; t++) s += part[t];
    scal[slot] = s;
}

// scal: 0 rz, 1 pAp, 2 alpha, 3 rz_new, 4 beta, 5 r.r
kernel void cg_alpha(device float* scal, uint gid [[thread_position_in_grid]]) {
    if (gid != 0) return;
    float pap = scal[1];
    scal[2] = pap != 0.0f ? scal[0] / pap : 0.0f;
}

// x += alpha p, r -= alpha Ap                            dims = n
kernel void cg_update(device float* x, device float* r, device const float* p, device const float* ap,
                      device const float* scal, device const int* dims, uint gid [[thread_position_in_grid]]) {
    if ((int)gid >= dims[0]) return;
    float a = scal[2];
    x[gid] += a * p[gid];
    r[gid] -= a * ap[gid];
}

kernel void cg_beta(device float* scal, uint gid [[thread_position_in_grid]]) {
    if (gid != 0) return;
    float rz = scal[0];
    scal[4] = rz != 0.0f ? scal[3] / rz : 0.0f;
    scal[0] = scal[3];
}

// p = z + beta p                                         dims = n
kernel void cg_p(device float* p, device const float* z, device const float* scal, device const int* dims,
                 uint gid [[thread_position_in_grid]]) {
    if ((int)gid >= dims[0]) return;
    p[gid] = z[gid] + scal[4] * p[gid];
}
"""

MSL_ALL = MSL_MG + MSL_CG
