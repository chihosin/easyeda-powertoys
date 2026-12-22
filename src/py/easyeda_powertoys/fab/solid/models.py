"""Closed, triangulated OBJ assets bound to an exact native model revision."""

import fnmatch
import hashlib
import math
import re
from collections import Counter
from pathlib import Path

from ...eprj3 import decode


def _vec(value, positive=False):
    if len(value) != 3 or any(
        type(v) not in (float, int)
        or not math.isfinite(v)
        or abs(v) > 1e6
        or positive
        and v <= 0
        for v in value
    ):
        raise ValueError("Invalid model vector")
    return value


def _rotate(x, y, angle):
    t = math.radians(angle)
    c, s = math.cos(t), math.sin(t)
    return c * x - s * y, s * x + c * y


def place(vertex, pose, height, spec):
    """Scale, rotate X then Y then Z, offset, flip about X on back, rotate footprint."""
    x, y, z = (
        v * s
        for v, s in zip(vertex, _vec(spec.get("scale", [1, 1, 1]), True), strict=True)
    )
    rx, ry, rz = _vec(spec.get("rotation_deg", [0, 0, 0]))
    y, z = _rotate(y, z, rx)
    z, x = _rotate(z, x, ry)
    x, y = _rotate(x, y, rz)
    dx, dy, dz = _vec(spec.get("offset_mm", [0, 0, 0]))
    sign = 1 if pose.side == "top" else -1
    x, y = _rotate(x + dx, (y + dy) * sign, pose.angle)
    return tuple(
        _vec(
            (
                pose.ref_x_mm + x,
                pose.ref_y_mm + y,
                (height if sign > 0 else 0) + sign * (z + dz),
            )
        )
    )


def parse_obj(source):
    vertices = []
    triangles = []

    def shell():
        edges = Counter()
        volume = 0
        for face in triangles:
            a, b, c = (vertices[i] for i in face)
            cross = tuple(
                (b[i] - a[i]) * (c[j] - a[j]) - (b[j] - a[j]) * (c[i] - a[i])
                for i, j in [(1, 2), (2, 0), (0, 1)]
            )
            if math.hypot(*cross) < 1e-14:
                raise ValueError("Collapsed triangle")
            volume += sum(p * q for p, q in zip(a, cross))
            edges.update(zip(face, face[1:] + face[:1]))
        if volume <= 0 or any(
            n != 1 or edges[b, a] != 1 for (a, b), n in edges.items()
        ):
            raise ValueError("Expected a closed oriented OBJ solid per object")
        return [[tuple(vertices[i] for i in t)] for t in triangles]

    for line in source.decode("utf8").splitlines():
        tokens = line.partition("#")[0].split()
        if not tokens:
            continue
        cmd, *data = tokens
        if cmd == "o" and triangles:
            yield shell()
            triangles = []
        elif cmd == "v":
            vertices.append(tuple(_vec([float(n) for n in data])))
        elif cmd == "f":
            indices = tuple(int(n.split("/")[0]) - 1 for n in data)
            if len(indices) != 3 or min(indices) < 0 or max(indices) >= len(vertices):
                raise ValueError("Expected indexed OBJ triangles")
            triangles.append(indices)
        elif cmd not in {"o", "g", "vn", "vt", "s", "mtllib", "usemtl"}:
            raise ValueError("Unsupported OBJ record")
    if not triangles:
        raise ValueError("No OBJ mesh")
    yield shell()


def components(parts, height, models, options):
    cache = {}
    assets = decode(Path(models).read_text(encoding="utf8")) if models else {}
    if not isinstance(assets, dict):
        raise TypeError("Expected a model map")
    groups = []
    rows = []
    for part in parts:
        pose = part.placement
        f = part.fields
        key = f.get("3D Model", "")
        row = {
            "designator": part.ref,
            "side": pose.side,
            "angle": pose.angle,
            "anchor_mm": [pose.ref_x_mm, pose.ref_y_mm],
            "model": key,
            "footprint": f.get("Footprint", ""),
            "value": f.get("Comment", ""),
            "model_name": f.get("3D Model Title", ""),
        }
        rows.append(row)
        if part.fit == "dnp":
            row["status"] = "dnp"
        elif not options.component_models:
            row["status"] = "disabled"
        elif any(
            fnmatch.fnmatchcase(part.ref.lower(), pat.lower())
            for pat in options.exclude_component_models
        ):
            row["status"] = "excluded"
        elif not key:
            row["status"] = "unspecified"
        elif options.embedded_only:
            row["status"] = "not_embedded"
        elif key not in assets:
            row["status"] = "unresolved"
        else:
            spec = assets[key]
            if (
                not isinstance(spec, dict)
                or not {"file", "sha256"} <= spec.keys()
                or spec.keys()
                - {
                    "file",
                    "sha256",
                    "transform",
                    "offset_mm",
                    "scale",
                    "rotation_deg",
                    "color",
                }
                or spec.get("transform", "") != f.get("3D Model Transform", "")
            ):
                raise ValueError(f"Stale or invalid binding for {part.ref}")
            name = spec["file"]
            color = spec.get("color", "#475263")
            if not (
                isinstance(name, str)
                and re.fullmatch(r"[\w.-]+\.[oO][bB][jJ]", name)
                and isinstance(color, str)
                and re.fullmatch("#[a-fA-F0-9]{6}", color)
            ):
                raise ValueError(f"Invalid OBJ filename or color for {part.ref}")
            if key not in cache:
                path = Path(models).parent / name
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"Expected a regular local OBJ for {part.ref}")
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != spec["sha256"]:
                    raise ValueError(f"Stale OBJ digest for {part.ref}")
                cache[key] = list(parse_obj(data))
            shells = [
                [[[place(v, pose, height, spec) for v in face[0]]] for face in shell]
                for shell in cache[key]
            ]
            groups.append((part.ref, color, 1, shells))
            row.update(status="placed", binding=spec)
    if options.require_models:
        missing = [
            f"{r['designator']} ({r['status']}, {r['model'] or 'no model ID'})"
            for r in rows
            if r["status"] in {"unspecified", "unresolved", "not_embedded"}
        ]
        if missing:
            raise ValueError("Unresolved component models: " + ", ".join(missing))
    return rows, groups
