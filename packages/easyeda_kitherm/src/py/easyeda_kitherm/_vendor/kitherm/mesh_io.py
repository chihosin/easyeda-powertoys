"""Gmsh model.msh -> Elmer mesh files, without ElmerGrid.

Does what `ElmerGrid 14 2 model.msh -autoclean -names -out <dir>` did for
our meshes (Gmsh 2.2 ASCII, linear tetrahedra + boundary triangles, or a 2D
mesh of triangles + boundary lines):

  - nodes and bulk elements keep the msh order; elements are renumbered 1..N
  - bodies and boundaries are numbered 1..n in order of their physical tag
    (-autoclean); names go to mesh.names (-names) and entities.sif
  - every boundary element gets its parent bulk elements (0 = none), the
    lower element number first

    python -m kitherm.mesh_io model.msh out_dir
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np

# gmsh element type -> (Elmer type, node count, dimension)
GMSH = {1: (202, 2, 1), 2: (303, 3, 2), 3: (404, 4, 2), 4: (504, 4, 3), 6: (706, 6, 3), 7: (605, 5, 3),
        15: (101, 1, 0)}

# prisms -> 3 tets each (Dompierre et al. 1999): put the prism's lowest-numbered
# vertex first, then cut the quad faces from their lowest-numbered vertex. Two
# neighbours cut a shared quad the same way, so the tets are conforming.
_PRISM_ROT = np.array([[0, 1, 2, 3, 4, 5], [1, 2, 0, 4, 5, 3], [2, 0, 1, 5, 3, 4],
                       [3, 5, 4, 0, 2, 1], [4, 3, 5, 1, 0, 2], [5, 4, 3, 2, 1, 0]])


def split_prisms(conn, X):
    """(n, 6) prisms (bottom 0 1 2, top 3 4 5, 0-3 1-4 2-5) -> (3n, 4) tets, positively oriented."""
    c = np.take_along_axis(conn, _PRISM_ROT[np.argmin(conn, axis=1)], axis=1)
    a = np.minimum(c[:, 1], c[:, 5]) < np.minimum(c[:, 2], c[:, 4])
    t = np.empty((len(c), 3, 4), np.int64)
    t[a] = np.stack([c[a][:, [0, 1, 2, 5]], c[a][:, [0, 1, 5, 4]], c[a][:, [0, 4, 5, 3]]], axis=1)
    b = ~a
    t[b] = np.stack([c[b][:, [0, 1, 2, 4]], c[b][:, [0, 4, 2, 5]], c[b][:, [0, 4, 5, 3]]], axis=1)
    t = t.reshape(-1, 4)
    P = X[t]
    vol = np.einsum("ij,ij->i", np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), P[:, 3] - P[:, 0])
    neg = vol < 0
    t[neg] = t[neg][:, [0, 2, 1, 3]]
    return t


def split_pyramids(conn, X):
    """(n, 5) pyramids (base 0 1 2 3, apex 4) -> (2n, 4) tets, the base cut as split_quads cuts it."""
    tri = split_quads(conn[:, :4]).reshape(-1, 2, 3)
    t = np.concatenate([tri, np.repeat(conn[:, 4:5], 2, axis=1)[:, :, None]], axis=2).reshape(-1, 4)
    P = X[t]
    vol = np.einsum("ij,ij->i", np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), P[:, 3] - P[:, 0])
    neg = vol < 0
    t[neg] = t[neg][:, [0, 2, 1, 3]]
    return t


def split_quads(conn):
    """(n, 4) quads -> (2n, 3) triangles, cut from the lowest-numbered vertex
    (the same cut split_prisms makes on a prism's quad face)."""
    k = np.argmin(conn, axis=1) % 2
    t0 = np.where(k[:, None] == 0, conn[:, [0, 1, 2]], conn[:, [0, 1, 3]])
    t1 = np.where(k[:, None] == 0, conn[:, [0, 2, 3]], conn[:, [1, 2, 3]])
    return np.stack([t0, t1], axis=1).reshape(-1, 3)


def read_msh(path: Path) -> dict:
    """Gmsh 2.2 ASCII. Returns node ids/xyz (mm), and per element type the
    connectivity (0-based node index) with physical tags, plus names."""
    path = Path(path)
    with open(path) as fh:
        text = fh.read()

    def block(tag):
        a = text.index(f"${tag}\n") + len(tag) + 2
        return text[a:text.index(f"$End{tag}", a)]
    fmt = block("MeshFormat").split()
    if not fmt[0].startswith("2") or fmt[1] != "0":
        raise ValueError(f"{path}: need Gmsh 2.2 ASCII (got format {fmt[0]}, file type {fmt[1]})")
    names = {}
    if "$PhysicalNames" in text:
        lines = block("PhysicalNames").splitlines()[1:]
        for ln in lines:
            d, t, nm = ln.split(maxsplit=2)
            names[(int(d), int(t))] = nm.strip().strip('"')
    nb = block("Nodes")
    n = int(nb[:nb.index("\n")])
    a = np.array(nb.split()[1:], dtype=float).reshape(n, 4)
    ids = a[:, 0].astype(np.int64)
    inv = np.full(ids.max() + 1, -1, dtype=np.int64)
    inv[ids] = np.arange(n)
    eb = block("Elements").splitlines()[1:]
    by_len: dict[int, list] = {}
    for ln in eb:
        p = ln.split()
        by_len.setdefault(len(p), []).append(p)
    elems = {}
    for rows in by_len.values():
        r = np.array(rows, dtype=np.int64)
        for gt in np.unique(r[:, 1]):
            m = r[:, 1] == gt
            if int(gt) not in GMSH:
                raise ValueError(f"{path}: unsupported element type {gt} (linear elements only)")
            et, nn, dim = GMSH[int(gt)]
            ntag = r[m, 2]
            if np.any(ntag != ntag[0]):
                raise ValueError(f"{path}: mixed tag counts")
            nt = int(ntag[0])
            e = elems.setdefault(et, dict(num=[], conn=[], phys=[], dim=dim))
            e["num"].append(r[m, 0])
            e["conn"].append(inv[r[m, 3 + nt:3 + nt + nn]])
            e["phys"].append(r[m, 3] if nt else np.zeros(m.sum(), np.int64))
    for e in elems.values():
        order = np.argsort(np.concatenate(e["num"]), kind="stable")    # file order
        e["conn"] = np.concatenate(e["conn"])[order]
        e["phys"] = np.concatenate(e["phys"])[order]
        e["num"] = np.concatenate(e["num"])[order]
    # boundary-layer prisms (and their quad faces) become tets (triangles)
    for src, dst, fn, k in ((706, 504, lambda c: split_prisms(c, a[:, 1:]), 3),
                            (605, 504, lambda c: split_pyramids(c, a[:, 1:]), 2), (404, 303, split_quads, 2)):
        if src in elems:
            e = elems.pop(src)
            d = elems.setdefault(dst, dict(num=np.zeros(0, np.int64), conn=np.zeros((0, dst % 100), np.int64),
                                           phys=np.zeros(0, np.int64), dim=e["dim"]))
            d["conn"] = np.vstack([d["conn"], fn(e["conn"])])
            d["phys"] = np.concatenate([d["phys"], np.repeat(e["phys"], k)])
            d["num"] = np.concatenate([d["num"], np.repeat(e["num"], k)])
    return dict(ids=ids, X=a[:, 1:], elems=elems, names=names)


def _faces(bulk_type, conn):
    """Sub-faces (boundary-dimension) of every bulk element: (nelem, nface, k)."""
    if bulk_type == 504:
        loc = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]
    elif bulk_type == 303:
        loc = [(0, 1), (1, 2), (0, 2)]
    else:
        raise ValueError(bulk_type)
    return np.stack([conn[:, list(f)] for f in loc], axis=1)


def _keys(f):
    """One sortable key per face (rows of node indices, any order)."""
    s = np.sort(f, axis=1).astype(np.int64)
    if s.shape[1] == 3 and s.max() < (1 << 21):
        return (s[:, 0] << 42) | (s[:, 1] << 21) | s[:, 2]
    if s.shape[1] == 2:
        return (s[:, 0] << 32) | s[:, 1]
    return np.ascontiguousarray(s).view([("", s.dtype)] * s.shape[1]).ravel()


def parents(bulk_type, bulk, bnd):
    """(nb, 2) parent element numbers (1-based, 0 = none), lower first."""
    F = _faces(bulk_type, bulk)
    nf = F.shape[1]
    fk = _keys(F.reshape(-1, F.shape[2]))
    order = np.argsort(fk, kind="stable")
    fk_s = fk[order]
    bk = _keys(bnd)
    lo = np.searchsorted(fk_s, bk, side="left")
    hi = np.searchsorted(fk_s, bk, side="right")
    cnt = hi - lo
    if np.any(cnt == 0):
        raise ValueError(f"{int((cnt == 0).sum())} boundary element(s) are not a face of any bulk element")
    if np.any(cnt > 2):
        raise ValueError(f"{int((cnt > 2).sum())} face(s) shared by more than two bulk elements")
    p = np.zeros((len(bnd), 2), np.int64)
    p[:, 0] = order[lo] // nf + 1
    two = cnt == 2
    p[two, 1] = order[lo[two] + 1] // nf + 1
    p[two] = np.sort(p[two], axis=1)
    return p


def to_elmer(msh: dict) -> dict:
    E = msh["elems"]
    bulk_t = 504 if 504 in E else 303
    bnd_t = {504: 303, 303: 202}[bulk_t]
    B = E[bulk_t]
    S = E.get(bnd_t, dict(conn=np.zeros((0, bnd_t % 100), np.int64), phys=np.zeros(0, np.int64)))
    dim_b, dim_s = B["dim"], B["dim"] - 1
    btags = np.unique(B["phys"])
    stags = np.unique(S["phys"])
    body = np.searchsorted(btags, B["phys"]) + 1
    bnd = np.searchsorted(stags, S["phys"]) + 1
    names = msh["names"]
    bodies = {names.get((dim_b, int(t)), f"body{i}"): i for i, t in enumerate(btags, 1)}
    bcs = {names.get((dim_s, int(t)), f"boundary{i}"): i for i, t in enumerate(stags, 1)}
    par = parents(bulk_t, B["conn"], S["conn"]) if len(S["conn"]) else np.zeros((0, 2), np.int64)
    return dict(X=msh["X"], ids=msh["ids"], bulk_t=bulk_t, bnd_t=bnd_t, bulk=B["conn"], body=body,
                bnd=S["conn"], bnd_id=bnd, parents=par, bodies=bodies, boundaries=bcs)


def write_elmer(m: dict, out: Path):
    """mesh.header/nodes/elements/boundary/names + entities.sif in `out`."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    nn, ne, nb = len(m["X"]), len(m["bulk"]), len(m["bnd"])
    types = [(m["bnd_t"], nb), (m["bulk_t"], ne)] if nb else [(m["bulk_t"], ne)]
    (out / "mesh.header").write_text(f"{nn} {ne} {nb}\n{len(types)}\n" +
                                     "".join(f"{t} {c}\n" for t, c in types))
    num = np.arange(1, nn + 1)                  # nodes renumbered 1..n in file order
    with open(out / "mesh.nodes", "w") as fh:
        a = np.column_stack([num, -np.ones(nn, np.int64), m["X"]])
        np.savetxt(fh, a, fmt=["%d", "%d", "%.17g", "%.17g", "%.17g"])
    with open(out / "mesh.elements", "w") as fh:
        a = np.column_stack([np.arange(1, ne + 1), m["body"], np.full(ne, m["bulk_t"]), m["bulk"] + 1])
        np.savetxt(fh, a, fmt="%d")
    with open(out / "mesh.boundary", "w") as fh:
        if nb:
            a = np.column_stack([np.arange(1, nb + 1), m["bnd_id"], m["parents"],
                                 np.full(nb, m["bnd_t"]), m["bnd"] + 1])
            np.savetxt(fh, a, fmt="%d")
    L = ["! ----- names for bodies -----"] + [f"$ {k} = {v}" for k, v in m["bodies"].items()]
    L += ["! ----- names for boundaries -----"] + [f"$ {k} = {v}" for k, v in m["boundaries"].items()]
    (out / "mesh.names").write_text("\n".join(L) + "\n")
    S = ["!------ Skeleton for body section -----"]
    for k, v in m["bodies"].items():
        S += [f"Body {v}", f"  Name = {k}", "End", ""]
    S += ["!------ Skeleton for boundary section -----"]
    for k, v in m["boundaries"].items():
        S += [f"Boundary Condition {v}", f"  Name = {k}", "End", ""]
    (out / "entities.sif").write_text("\n".join(S) + "\n")


NPZ_KEYS = ("X", "bulk", "body", "bnd", "bnd_id", "parents")


def save_npz(m: dict, path: Path):
    """The converted mesh as one binary file (arrays + names); written to a
    temporary file first, so a hard-linked copy elsewhere is never changed."""
    path = Path(path)
    tmp = path.with_suffix(".tmp.npz")
    np.savez(tmp, **{k: m[k] for k in NPZ_KEYS}, bulk_t=m["bulk_t"], bnd_t=m["bnd_t"],
             names=np.array(json.dumps(dict(bodies=m["bodies"], boundaries=m["boundaries"]))))
    os.replace(tmp, path)


def load_npz(path: Path) -> dict:
    with np.load(path) as z:
        m = {k: z[k] for k in NPZ_KEYS}
        m["bulk_t"], m["bnd_t"] = int(z["bulk_t"]), int(z["bnd_t"])
        m.update(json.loads(str(z["names"])))
    return m


def write_names(m: dict, out: Path):
    """mesh.names only (write_sif reads the body / boundary ids from it)."""
    L = ["! ----- names for bodies -----"] + [f"$ {k} = {v}" for k, v in m["bodies"].items()]
    L += ["! ----- names for boundaries -----"] + [f"$ {k} = {v}" for k, v in m["boundaries"].items()]
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / "mesh.names").write_text("\n".join(L) + "\n")


def cached(out: Path, msh: str = "model.msh", log=print) -> Path:
    """<out>/mesh.npz, converted from <out>/<msh> when missing or older."""
    out = Path(out)
    f = out / "mesh.npz"
    if not f.exists() or f.stat().st_mtime < (out / msh).stat().st_mtime:
        log("converting mesh (binary) ...")
        m = to_elmer(read_msh(out / msh))
        save_npz(m, f)
        log(f"mesh converted: {len(m['X'])} nodes, {len(m['bulk'])} elements, {len(m['bnd'])} boundary elements")
    return f


def convert(msh_path: Path, out: Path) -> dict:
    m = to_elmer(read_msh(msh_path))
    write_elmer(m, out)
    return m


if __name__ == "__main__":
    m = convert(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"{len(m['X'])} nodes, {len(m['bulk'])} bulk, {len(m['bnd'])} boundary elements")
