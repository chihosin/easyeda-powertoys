"""Check contacts in physical and sampled geometry before creating excitations."""

import itertools

import numpy as np
import shapely as sh


def check_strip(poly, grid):
    """Check row runs for four-connected paths on the rectangular node grid."""
    x, y = map(np.asarray, grid[:2])
    sh.prepare(poly)
    previous = []
    labels = []

    def root(i):
        while labels[i] != i:
            labels[i] = labels[labels[i]]
            i = labels[i]
        return i

    for v in y:
        mask = sh.intersects_xy(poly, x, v)
        runs = []
        for lo, hi in np.flatnonzero(
            np.diff(mask, prepend=False, append=False)
        ).reshape(-1, 2):
            key = len(labels)
            labels.append(key)
            for a, b, idx in previous:
                if a < hi and b > lo:
                    labels[root(key)] = root(idx)
            runs.append((lo, hi, key))
        previous = runs
    if len({root(i) for i in range(len(labels))}) != 1:
        raise ValueError("Disconnected feed on mesh")


def load_gap(a, b, axis, grid, terminals, metal):
    """Keep the complete lumped impedance on free edges between conductor ends."""
    start, stop = [p["net"] for p in terminals]
    if start == stop:
        raise ValueError("Both load terminals are on the same net")
    line = grid[axis]
    i, j = line.index(a[axis]), line.index(b[axis])
    direction = 1 if i < j else -1
    nodes = list(range(i, j + direction, direction))
    labels = []
    for left, right in itertools.pairwise(nodes):
        xy = a[:2]
        xy[axis] = (line[left] + line[right]) / 2
        owners = [
            net
            for (layer, net), shape in metal.items()
            if layer == 1 and sh.intersects_xy(shape, *xy)
        ]
        if len(owners) > 1:
            raise ValueError("Overlapping conductors at load")
        labels.append(owners[0] if owners else None)
    first, last = 0, len(labels)
    while first < last and labels[first] == start:
        first += 1
    while last > first and labels[last - 1] == stop:
        last -= 1
    if first == last or any(v is not None for v in labels[first:last]):
        raise ValueError("Load needs a single resolved gap without intervening metal")
    a, b = a.copy(), b.copy()
    a[axis], b[axis] = line[nodes[first]], line[nodes[last]]
    return a, b


def top_pad(g, spec):
    rows = [p for p in g["pads"] if p["id"] == spec["pad"] and p["net"] == spec["net"]]
    if len(rows) != 1 or 1 not in rows[0]["layers"]:
        raise ValueError("Unresolved top pad")
    return rows[0]["xy_mm"]


def bind(model, g, edge, metal):
    s = model["settings"]
    cfg = s["ports"]
    grid = model["grid"]
    zs = model["layers"]
    ports = []
    loads = []

    def match(layer, net, x, y):
        if (
            not net
            or (layer, net) not in metal
            or not metal[layer, net].covers(sh.Point(x, y))
        ):
            raise ValueError("Floating terminal or wrong net")

    def snap(layer, net, x, y):
        match(layer, net, x, y)
        a, b = [min(line, key=lambda v: abs(v - p)) for line, p in zip(grid, [x, y])]
        match(layer, net, a, b)
        return [a, b, zs[layer]]

    mode = s["analysis"]["mode"]
    expected = {"single": 1, "two": 2, "pair": 4, "coupled": 4}
    if expected.get(mode) != len(cfg):
        raise ValueError("Port count mismatch")
    if len(cfg) == 4 and [p["role"] for p in cfg] != ["near+", "near-", "far+", "far-"]:
        raise ValueError("Invalid four-port order")
    if len(cfg) == 4:
        for near, far in zip(cfg[:2], cfg[2:]):
            if near["net"] != far["net"] or near["return"] != far["return"]:
                raise ValueError("Four-port polarity mismatch")
        if cfg[0]["net"] == cfg[1]["net"]:
            raise ValueError("Pair nets must be distinct")
    for i, p in enumerate(cfg):
        if "reference_ohm" in p:
            raise ValueError("Set one shared real wave reference")
        if p["net"] == p["return"]:
            raise ValueError("Shorted port")
        if p["type"] == "msl":
            if set(p) - {
                "type",
                "role",
                "net",
                "return",
                "side",
                "y_mm",
                "width_mm",
                "length_mm",
                "feed_mm",
                "plane_mm",
            }:
                raise ValueError("Unknown microstrip settings")
            side = 0 if i < len(cfg) // 2 else 1
            if (
                p["side"] != ["left", "right"][side]
                or len(zs) != 2
                or s["mesh"]["boundaries"][:2] != ["PML_8"] * 2
                or s["mesh"]["boundaries"][4] != "PEC"
                or grid[2][0] != 0
            ):
                raise ValueError(
                    "MSL requires opposite X ends and a PEC-backed two-layer board"
                )
            if not metal[2, p["return"]].buffer(1e-7).covers(edge) or not edge.equals(
                edge.envelope
            ):
                raise ValueError("MSL needs a continuous rectangular ground plane")
            x = grid[0][-1 if side else 0]
            sign = 1 - 2 * side
            y = p["y_mm"]
            w = p["width_mm"]
            end = p["length_mm"]
            feed = p["feed_mm"]
            plane = p["plane_mm"]
            if not 0 < feed < plane < end <= (grid[0][-1] - grid[0][0]) / 2 or w <= 0:
                raise ValueError("Reversed port or invalid reference plane")
            for v in [feed, plane]:
                if min(abs(k - x - sign * v) for k in grid[0]) > 1e-7:
                    raise ValueError("Port off mesh")
            if (
                plane - feed < 2 * max(np.diff(grid[0])) - 1e-7
                or end - plane < max(np.diff(grid[0])) - 1e-7
            ):
                raise ValueError("Insufficient uniform line around measurement plane")
            if feed <= abs(grid[0][8 if not side else -9] - x):
                raise ValueError("Feed in PML")
            a, b = y - w / 2, y + w / 2
            span = sh.box(x, a, x + sign * end, b)
            strip = metal[1, p["net"]].intersection(
                sh.box(min(x, x + sign * end), -1e6, max(x, x + sign * end), 1e6)
            )
            if (
                span.symmetric_difference(strip).area > 1e-7
                or sum(a <= v <= b for v in grid[1]) < 3
            ):
                raise ValueError("MSL would change the line or is under-resolved")
            ports.append(
                {
                    "type": "msl",
                    "start": [x, a, zs[1]],
                    "stop": [x + sign * end, b, 0],
                    "feed": feed,
                    "plane": plane,
                }
            )
        elif p["type"] == "vertical":
            if set(p) - {"type", "net", "return", "role", "pad", "xy_mm"} or (
                "pad" in p
            ) == ("xy_mm" in p):
                raise ValueError("Specify exactly one vertical port contact")
            x, y = top_pad(g, p) if "pad" in p else p["xy_mm"]
            ref = g["layer_ids"][1]
            start = snap(ref, p["return"], x, y)
            stop = snap(1, p["net"], x, y)
            ports.append({"type": "vertical", "start": start, "stop": stop})
        else:
            raise ValueError("Unsupported port")
    for i, p in enumerate(ports):
        for q in ports[:i]:
            if (
                sh.box(*p["start"][:2], *p["stop"][:2]).intersects(
                    sh.box(*q["start"][:2], *q["stop"][:2])
                )
                or p["start"] == q["start"]
            ):
                raise ValueError("Overlapping ports")
    terminals = set()
    for item in s.get("loads", []):
        for term in item["terminals"]:
            if set(term) != {"pad", "net"} or term["pad"] in terminals:
                raise ValueError("Invalid or repeated load pad")
            terminals.add(term["pad"])
        pts = [snap(1, p["net"], *top_pad(g, p)) for p in item["terminals"]]
        kind = item["model"]
        if not pts or set(item) - {"model", "terminals", "values"}:
            raise ValueError("Invalid component mapping")
        if kind == "open":
            if item.get("values"):
                raise ValueError("Open pads cannot have element values")
            continue
        a, b = pts
        axes = [i for i in range(2) if a[i] != b[i]]
        if len(axes) != 1:
            raise ValueError("Load must span one axis")
        vals = item.get("values", {})
        if kind == "series":
            if (
                not vals
                or set(vals) - {"R", "L", "C"}
                or any(type(v) not in (int, float) or v <= 0 for v in vals.values())
            ):
                raise ValueError("Invalid series values")
        elif kind != "short" or vals:
            raise ValueError("Unsupported load")
        a, b = load_gap(a, b, axes[0], grid, item["terminals"], metal)
        axis = axes[0]
        load = {"axis": axis, "start": a, "stop": b, "values": vals}
        if vals.keys() == {"R", "L"}:
            # openEMS #241: avoid the second-order series RL recurrence in 0.37.
            # RF studies fix the physical junction. Otherwise use the first free edge.
            line = grid[axis]
            i, j = line.index(a[axis]), line.index(b[axis])
            if abs(i - j) < 2:
                raise ValueError("Resolve at least two free edges for a series RL load")
            joint = a.copy()
            joint[axis] = line[i + (1 if i < j else -1)]
            if "rf" in s["mesh"]:
                joint[axis] = min(line, key=lambda v: abs(v - (a[axis] + b[axis]) / 2))
                if abs(joint[axis] - (a[axis] + b[axis]) / 2) > 1e-6:
                    raise ValueError("Missing physical series RL midpoint")
            if any(
                layer == 1 and shape.covers(sh.Point(*joint[:2]))
                for (layer, _), shape in metal.items()
            ):
                raise ValueError("Series RL junction intersects copper")
            load["sections"] = [
                {"start": a, "stop": joint, "values": {"R": vals["R"]}},
                {"start": joint, "stop": b, "values": {"L": vals["L"]}},
            ]
        loads.append(load)
    if all(p["type"] == "msl" for p in ports):
        if len(cfg) == 2 and cfg[0]["net"] != cfg[1]["net"] and not loads:
            raise ValueError("Different signal nets require an explicit load")
        if len({p["return"] for p in cfg}) != 1:
            raise ValueError("Inconsistent reference conductors")
        checked = set()
        for i, p in enumerate(cfg):
            conductor = metal[1, p["net"]]
            if not isinstance(conductor, sh.Polygon):
                raise ValueError("Disconnected feed")  # noqa: TRY004 - disconnected copper is a geometry error
            if p["net"] not in checked:
                check_strip(conductor, grid)
                checked.add(p["net"])
            # Require a resolvable gap between independent traces.
            for other in cfg[:i]:
                if (
                    p["net"] != other["net"]
                    and conductor.distance(metal[1, other["net"]])
                    < max(max(np.diff(q)) for q in grid[:2]) - 1e-7
                ):
                    raise ValueError("Unresolved gap between feed lines")
    model["exploratory"] = bool(
        g["pads"]
        or g["holes"]
        or s.get("loads")
        or mode == "single"
        or any(p["type"] != "msl" for p in cfg)
    )
    expected_metal = {(1, p["net"]) for p in cfg} | {(2, p["return"]) for p in cfg}
    if set(metal) != expected_metal:
        model["exploratory"] = True
    if model["exploratory"]:
        model["assumptions"].append(
            "Exploratory model: inspect discretized vias, open pads, omitted devices and estimated loads"
        )
    model.update(ports=ports, loads=loads)
