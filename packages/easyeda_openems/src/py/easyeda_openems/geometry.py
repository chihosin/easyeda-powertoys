"""Construct a solver-neutral model. Copper is represented at its mid-surface."""

import itertools
import math

import numpy as np
import shapely as sh
from shapely.ops import split

from .mesh import check_contacts, drill_issues, merge_slivers, pin_walls
from .ports import bind
from .refine import check_sampling, grade, refine


def parts(g):
    """Partition interior rings without decomposing rectangles into triangles."""
    todo = list(sh.get_parts(g))
    while todo:
        p = todo.pop()
        if not p.is_valid or p.area <= 0:
            raise ValueError("Degenerate polygon")
        if not p.interiors:
            yield list(p.exterior.coords)[:-1]
            continue
        x = sh.Polygon(p.interiors[0]).representative_point().x
        _, a, _, b = p.bounds
        pieces = list(split(p, sh.LineString([(x, a - 1), (x, b + 1)])).geoms)
        if len(pieces) < 2 or sum(len(k.interiors) for k in pieces) >= len(p.interiors):
            raise ValueError("Cannot partition polygon holes")
        todo.extend(pieces)


def number(v, low=0, high=math.inf):
    if type(v) not in (int, float) or not low < v <= high or not math.isfinite(v):
        raise ValueError(f"Invalid numerical setting {v!r}")
    return v


def model(case, geometry_only=False):
    g = case["geometry"]
    s = case["settings"]
    if g["unit"] != "mm" or not s.get("materials"):
        raise ValueError("Missing material settings or units")
    mat = s["materials"]
    er = mat["epsilon_r"]
    sigma = mat["dielectric_S_m"]
    if (
        not isinstance(mat["source"], str)
        or not mat["source"].strip()
        or mat["copper"] != "PEC"
        or len(er) != len(g["dielectric_mm"])
        or len(sigma) != len(er)
    ):
        raise ValueError("Specify PEC and each dielectric layer with provenance")
    if set(mat) != {
        "source",
        "epsilon_r",
        "dielectric_S_m",
        "copper",
        "plating_mm",
        "band_hz",
    }:
        raise ValueError("Unsupported material model")
    lo, hi = mat["band_hz"]
    if number(lo) >= number(hi):
        raise ValueError("Invalid material band")
    plate = number(mat["plating_mm"])
    zs = [0.0]
    for i, t in enumerate(reversed(g["dielectric_mm"])):
        # Collapse the exterior foil thickness. Split each inner foil across adjacent gaps.
        inner = g["copper_mm"][1:-1][::-1]
        zs.append(zs[-1] + number(t) + sum(inner[max(0, i - 1) : i + 1]) / 2)
    layers = dict(zip(g["layer_ids"], zs[::-1], strict=True))
    edge = sh.geometry.shape(g["edge"])
    solids = []

    def solid(kind, n, z, d, p):
        solids.append(
            {"kind": kind, "index": n, "z": z, "depth": d, "polygons": list(parts(p))}
        )

    for i, (top, bot) in enumerate(zip(zs[::-1], zs[-2::-1])):
        number(er[i], 0, 1e4)
        if (
            type(sigma[i]) not in (int, float)
            or not math.isfinite(sigma[i])
            or sigma[i] < 0
        ):
            raise ValueError("Invalid dielectric conductivity")
        solid("dielectric", i, bot, top - bot, edge)
    metals = {}
    for m in g["metal"]:
        ly = m["layer"]
        metal = sh.geometry.shape(m["shape"])
        metals[ly, m["net"]] = metal
        solid("sheet", ly, layers[ly], 0, metal)
    for h in g["holes"]:
        bore = sh.geometry.shape(h["shape"])
        if h["plated"]:
            outer = bore.buffer(plate)
            if not edge.covers(outer):
                raise ValueError("Plating outside board")
            for (ly, n), metal in metals.items():
                if n != h["net"] and metal.intersects(outer):
                    raise ValueError("Plating touches another net")
            solid("wall", 0, 0, zs[-1], outer)
        solid("air", 0, -plate, zs[-1] + 2 * plate, bore)
    result = {
        "materials": mat,
        "solids": solids,
        "layers": layers,
        "settings": s,
        "assumptions": [
            "PEC sheets at dielectric interfaces, inner foils split across gaps",
            "No solder mask, finish, package bodies or enclosure",
            "Constant dielectric conductivity over the declared band",
        ],
    }
    if geometry_only:
        return result
    if case["unresolved"]:
        raise ValueError("Unresolved: " + ", ".join(case["unresolved"]))
    if set(s) - {
        "variant",
        "ports",
        "materials",
        "mesh",
        "analysis",
        "loads",
        "field_heights_mm",
    }:
        raise ValueError("Unsupported simulation settings")
    if not isinstance(s["variant"], str) or not s["variant"].strip():
        raise ValueError("Missing assembly variant")
    a = s["analysis"]
    if set(a) != {"mode", "steps", "frequencies_hz", "reference_ohm", "end_ratio"}:
        raise ValueError("Unsupported analysis setting")
    f = a["frequencies_hz"]
    if (
        not 2 <= len(f) <= 10001
        or f != sorted(set(f))
        or not 0 < number(lo) <= f[0] < f[-1] <= number(hi)
    ):
        raise ValueError("Invalid frequency sweep or material range")
    for v in f:
        number(v)
    number(a["reference_ohm"])
    number(a["end_ratio"], 0, 0.1)
    if type(a["steps"]) != int or not 1 <= a["steps"] <= 10**8:
        raise ValueError("Invalid time limit")
    mesh = s["mesh"]
    if set(mesh) - {
        "air_mm",
        "max_step_mm",
        "air_step_mm",
        "air_cells_mm",
        "pin_walls",
        "rf",
        "threads",
        "x_lines_mm",
        "y_lines_mm",
        "max_cells",
        "max_bytes",
        "max_growth",
        "boundaries",
    }:
        raise ValueError("Unknown mesh settings")
    if type(mesh.get("threads", 1)) is not int or not 1 <= mesh.get("threads", 1) <= 64:
        raise ValueError("Expected 1 to 64 solver threads")
    bc = mesh["boundaries"]
    if len(bc) != 6 or not set(bc) <= {"MUR", "PEC", "PML_8"}:
        raise ValueError("Unsupported boundaries")
    xmin, ymin, xmax, ymax = edge.bounds
    margins = mesh["air_mm"]
    if len(margins) != 6 or any(type(v) not in (int, float) or v < 0 for v in margins):
        raise ValueError("Invalid air box")
    dx, dy, dz = map(number, mesh["max_step_mm"])

    def axis(points, step):
        out = [points[0]]
        for p, q in itertools.pairwise(points):
            if q < p:
                raise ValueError("Invalid grid order")
            if q == p:
                continue
            n = math.ceil((q - p) / step - 1e-9)
            if n <= 0 or n + len(out) > 100001:
                raise ValueError("Grid dimension exceeds limit")
            out.extend(np.linspace(p, q, n + 1).tolist()[1:])
        return out

    def anchors(key, low, high):
        lines = mesh.get(key, [])
        if (
            not isinstance(lines, list)
            or any(type(v) not in (float, int) or not low < v < high for v in lines)
            or lines != sorted(set(lines))
        ):
            raise ValueError(f"Expected increasing interior mesh coordinates in {key}")
        return lines

    padding = mesh.get("air_cells_mm")
    if padding is not None:
        if "air_step_mm" in mesh or not isinstance(padding, list) or len(padding) != 6:
            raise ValueError("Use six air cell sequences instead of air_step_mm")
        for width, sequence in zip(margins, padding, strict=True):
            if (
                not isinstance(sequence, list)
                or len(sequence) > 100000
                or not math.isclose(
                    math.fsum(number(v) for v in sequence), width, abs_tol=1e-9
                )
            ):
                raise ValueError("Air cells must span the specified margin")

    def padded(interior, idx, step):
        lo, hi = interior[0], interior[-1]
        if padding is not None:
            left = (lo - np.cumsum(padding[idx]))[::-1].tolist()
            right = (hi + np.cumsum(padding[idx + 1])).tolist()
        else:
            left = axis([lo - margins[idx], lo], step)[:-1]
            top_step = number(mesh.get("air_step_mm", dz)) if idx == 4 else step
            right = axis([hi, hi + margins[idx + 1]], top_step)[1:]
        if len(left) + len(interior) + len(right) > 100001:
            raise ValueError("Grid dimension exceeds limit")
        return left + interior + right

    grid = [
        padded(axis([xmin, *anchors("x_lines_mm", xmin, xmax), xmax], dx), 0, dx),
        padded(axis([ymin, *anchors("y_lines_mm", ymin, ymax), ymax], dy), 2, dy),
        padded(axis(zs, dz), 4, dz),
    ]
    if "rf" in mesh:
        number(mesh["max_growth"], 1)
        result["refinement"] = refine(grid, s, g, metals, zs)
    if type(mesh.get("pin_walls", False)) is not bool:
        raise ValueError("pin_walls must be boolean")
    if mesh.get("pin_walls"):
        pin_walls(g["holes"], grid, plate)
    if "rf" in mesh:
        grade(grid, mesh["max_growth"])
        if grid[2].index(zs[-1]) - grid[2].index(zs[-2]) != mesh["rf"]["depth_cells"]:
            raise ValueError("Grading changed RF depth. Adjust the adjacent layers.")
    if min(map(len, grid)) < 3:
        raise ValueError("Grid must have at least three nodes per axis")
    if max(max(np.diff(axis)) for axis in grid) > 299792458000 / (
        max(f) * math.sqrt(max(er)) * 10
    ):
        raise ValueError("Grid too coarse for the shortest wavelength")
    cells = math.prod(map(len, grid))
    heights = s.get("field_heights_mm", [])
    if not isinstance(heights, list) or len(set(heights)) != len(heights):
        raise ValueError("Invalid field planes")
    for height in heights:
        if number(height) > margins[5] or not any(
            abs(z - zs[-1] - height) < 1e-7 for z in grid[2]
        ):
            raise ValueError("Field height must coincide with an air mesh plane")
    nports = len(s["ports"])
    dump_bytes = len(grid[0]) * len(grid[1]) * len(f) * len(heights) * 6 * 8
    # Include headroom for the solver, CSXCAD geometry, raw and converted fields.
    estimate = cells * 384 + 2 * dump_bytes + 96 * 1024**2
    if cells > number(mesh["max_cells"]) or estimate > number(mesh["max_bytes"]):
        raise ValueError(f"Grid over budget: {cells} cells, estimated {estimate} bytes")
    minimum = min(min(np.diff(line)) for line in grid)
    growth = max(
        max(np.maximum(ds[1:] / ds[:-1], ds[:-1] / ds[1:])) for ds in map(np.diff, grid)
    )
    if growth > number(mesh["max_growth"]) + 1e-6:
        raise ValueError("Mesh growth exceeds limit")
    for i, face in enumerate(bc):
        if face != "PML_8":
            continue
        axis_grid = grid[i // 2]
        if len(axis_grid) < 20:
            raise ValueError("PML domain too small")
        # Only uniform transmission-line ports may continue through an X absorber.
        if i < 2 and all(p["type"] == "msl" for p in s["ports"]):
            continue
        extent = axis_grid[-1] - axis_grid[-9] if i % 2 else axis_grid[8] - axis_grid[0]
        if margins[i] <= extent:
            raise ValueError("Board intersects PML")
        if i == 5 and heights and max(heights) >= margins[i] - extent:
            raise ValueError("Field plane inside PML")
    result.update(
        grid=grid,
        merged_slivers=merge_slivers(solids, grid),
        cells=cells,
        estimated_bytes=estimate,
        field_bytes=nports * dump_bytes,
        min_mm=minimum,
        growth=growth,
        drill_issues=drill_issues(g["holes"], grid, plate),
    )
    bind(result, g, edge, metals)
    if "rf" in mesh:
        check_sampling(result)
    if not result["drill_issues"] and any(
        p["type"] == "vertical" for p in result["ports"]
    ):
        check_contacts(result, g, metals)
    return result
