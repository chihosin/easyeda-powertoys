"""Binary glTF 2.0. Vertex coordinates are metres, right handed, +Y up."""

import io
import itertools
import json
import math
import struct

from shapely import constrained_delaunay_triangles, remove_repeated_points, transform
from shapely.geometry.polygon import orient


def _glb_contour(poly):
    def metres(xy):
        return (xy * 0.001).astype("float32").astype("float64") * 1000

    rounded = remove_repeated_points(transform(poly, metres))
    if not rounded.is_valid or len(rounded.interiors) != len(poly.interiors):
        raise ValueError("Layer collapses at GLB precision")
    return rounded


def _triangles(layer):
    for original in layer.polygons:
        poly = _glb_contour(original)
        for tri in constrained_delaunay_triangles(poly).geoms:
            loop = list(orient(tri).exterior.coords)[:-1]
            yield [(x, y, layer.top) for x, y in loop], 1
            yield [(x, y, layer.bottom) for x, y in reversed(loop)], -1
        for ring in [poly.exterior, *poly.interiors]:
            pts = list(ring.coords)
            for (x, y), (u, v) in itertools.pairwise(pts):
                a, b, c, d = (
                    (x, y, layer.bottom),
                    (u, v, layer.bottom),
                    (u, v, layer.top),
                    (x, y, layer.top),
                )
                yield [a, b, c], 0
                yield [a, c, d], 0


def _texture(layers, prefix, bounds, w, h):
    from PIL import Image, ImageDraw

    x0, y0, x1, y1 = bounds
    canvas = Image.new("RGB", (w, h), "#A98D59")
    for layer in layers:
        if layer.name not in {
            "TOP" if prefix == "TOP" else "BOTTOM",
            prefix + "_MASK",
            prefix + "_SILK",
        }:
            continue
        mask = Image.new("L", (w, h))
        painter = ImageDraw.Draw(mask)
        for poly in layer.polygons:
            for i, ring in enumerate([poly.exterior, *poly.interiors]):
                painter.polygon(
                    [
                        ((x - x0) * w / (x1 - x0), (y1 - y) * h / (y1 - y0))
                        for x, y in ring.coords
                    ],
                    0 if i else round(layer.opacity * 255),
                )
        canvas.paste(layer.color, (0, 0, w, h), mask)
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def write_glb(layout, groups, manifest):
    o = layout.opt
    textured = o.surface_mode == "texture"
    tree = {
        "asset": {"version": "2.0", "generator": "EasyEDA PowerToys"},
        "scene": 0,
        "scenes": [{"nodes": []}],
        "nodes": [],
        "meshes": [],
        "materials": [],
        "bufferViews": [],
        "accessors": [],
    }
    blob = bytearray()

    def add(key, value):
        items = tree.setdefault(key, [])
        items.append(value)
        return len(items) - 1

    def buffer(data):
        blob.extend(b"\0" * (-len(blob) % 4))
        index = add(
            "bufferViews",
            {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)},
        )
        blob.extend(data)
        return index

    def attr(vectors, n):
        fmt = struct.Struct("<" + "f" * n)
        buf = b"".join(fmt.pack(*p) for p in vectors)
        obj = {
            "bufferView": buffer(buf),
            "componentType": 5126,
            "count": len(vectors),
            "type": f"VEC{n}",
        }
        tree["bufferViews"][obj["bufferView"]]["target"] = 34962
        if n == 3:
            dim = list(zip(*fmt.iter_unpack(buf)))
            obj.update(min=list(map(min, dim)), max=list(map(max, dim)))
        return add("accessors", obj)

    def primitive(vertices, color, opacity=1.0, texture=None):
        attrs = {
            "POSITION": attr(
                [(x * 0.001, z * 0.001, -y * 0.001) for x, y, z in vertices], 3
            )
        }
        pbr = {"metallicFactor": 0.05, "roughnessFactor": 0.74}
        if texture is not None:
            attrs["TEXCOORD_0"] = attr(
                [((x - x0) / (x1 - x0), (y1 - y) / (y1 - y0)) for x, y, z in vertices],
                2,
            )
            pbr["baseColorTexture"] = {"index": texture}
        else:
            pbr["baseColorFactor"] = [
                *(int(c) / 255 for c in bytes.fromhex(color[1:])),
                opacity,
            ]
        mat = add(
            "materials",
            {
                "pbrMetallicRoughness": pbr,
                "alphaMode": "BLEND" if opacity < 1 else "OPAQUE",
            },
        )
        return {"attributes": attrs, "material": mat}

    def node(name, primitives, **extra):
        fields = {"occurrence": name}
        if o.metadata == "component":
            fields.update(extra)
        mesh = add("meshes", {"name": name, "primitives": primitives})
        index = add("nodes", {"name": name, "mesh": mesh, "extras": fields})
        tree["scenes"][0]["nodes"].append(index)

    if textured:
        bounds = layout.board.bounds
        x0, y0, x1, y1 = bounds
        ppm = min(o.texture_ppm, o.texture_max_size / max(x1 - x0, y1 - y0))
        w, h = [
            max(1, min(o.texture_max_size, math.ceil(d * ppm)))
            for d in (x1 - x0, y1 - y0)
        ]
        manifest["texture_px"] = [w, h]
        for prefix in ["TOP", "BOT"]:
            image = add(
                "images",
                {
                    "bufferView": buffer(_texture(layout.layers, prefix, bounds, w, h)),
                    "mimeType": "image/png",
                },
            )
            add("textures", {"source": image})
    for layer in layout.layers:
        if textured and layer.name in {
            "TOP",
            "BOTTOM",
            "TOP_MASK",
            "BOT_MASK",
            "TOP_SILK",
            "BOT_SILK",
        }:
            continue
        buckets = {}
        for tri, face in _triangles(layer):
            if textured and layer.name == "Board" and face:
                z = manifest["height_mm"] if face == 1 else 0.0
                tri = [(x, y, z) for x, y, _ in tri]
                key = 0 if face == 1 else 1
            else:
                if textured and layer.name == "Board":
                    tri = [
                        (x, y, manifest["height_mm"] if z == layer.top else 0.0)
                        for x, y, z in tri
                    ]
                key = None
            buckets.setdefault(key, []).extend(tri)
        node(
            layer.name,
            [primitive(v, layer.color, layer.opacity, k) for k, v in buckets.items()],
            kind="board",
        )
    rows = {r["designator"]: r for r in manifest["components"]}
    for name, color, opacity, shells in groups:
        vertices = [p for shell in shells for face in shell for p in face[0]]
        node(
            name,
            [primitive(vertices, color)],
            kind="component",
            **{k: v for k, v in rows[name].items() if k != "binding"},
        )
    manifest.update(
        surface_mode=o.surface_mode, metadata=o.metadata, backend="glTF-2.0"
    )
    tree["buffers"] = [{"byteLength": len(blob)}]
    data = json.dumps(
        tree, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    data += b" " * (-len(data) % 4)
    blob.extend(b"\0" * (-len(blob) % 4))
    return (
        struct.pack(
            "<4sIII4s", b"glTF", 2, 28 + len(data) + len(blob), len(data), b"JSON"
        )
        + data
        + struct.pack("<I4s", len(blob), b"BIN\0")
        + blob
    )
