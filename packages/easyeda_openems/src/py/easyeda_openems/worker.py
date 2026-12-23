"""Run by absolute path in the explicitly selected openEMS Python installation."""

import json
import platform
import sys
from pathlib import Path

import CSXCAD
import numpy as np
import openEMS


def build(model, drive):
    cs = CSXCAD.ContinuousStructure()
    mesh = cs.GetGrid()
    mesh.SetDeltaUnit(0.001)
    materials = model["materials"]
    dielectric = [
        cs.AddMaterial("substrate" + str(i), epsilon=e, kappa=k)
        for i, (e, k) in enumerate(
            zip(materials["epsilon_r"], materials["dielectric_S_m"])
        )
    ]
    air = (
        cs.AddMaterial("bore", epsilon=1)
        if any(b["kind"] == "air" for b in model["solids"])
        else None
    )
    cu = cs.AddMetal("copper")
    for body in model["solids"]:
        kind = body["kind"]
        priority = {"dielectric": 1, "sheet": 10, "wall": 11, "air": 12}[kind]
        material = (
            dielectric[body["index"]]
            if kind == "dielectric"
            else air
            if kind == "air"
            else cu
        )
        z = body["z"]
        for points in body["polygons"]:
            xy = np.transpose(points)
            a, b = xy.min(axis=1), xy.max(axis=1)
            if len(points) == 4 and all(
                x in (a[0], b[0]) and y in (a[1], b[1]) for x, y in points
            ):
                material.AddBox([*a, z], [*b, z + body["depth"]], priority=priority)
            elif body["depth"]:
                material.AddLinPoly(xy, 2, z, body["depth"], priority=priority)
            else:
                material.AddPolygon(xy, 2, z, priority=priority)
    if drive < 0:
        for axis in range(2):
            values = [
                pt[axis] for poly in model["solids"][0]["polygons"] for pt in poly
            ]
            mesh.AddLine(axis, np.array([min(values), max(values)]))
        mesh.AddLine(2, np.array(sorted(model["layers"].values())))
        cs.Write2XML("geometry.xml")
        return
    cfg = model["settings"]
    a = cfg["analysis"]
    freq = np.asarray(a["frequencies_hz"], float)
    fd = openEMS.openEMS(NrTS=a["steps"], EndCriteria=a["end_ratio"])
    fd.SetGaussExcite((freq[0] + freq[-1]) / 2, 0.6 * freq[-1])
    fd.SetBoundaryCond(cfg["mesh"]["boundaries"])
    fd.SetCSX(cs)
    for i, axis in enumerate(model["grid"]):
        mesh.AddLine(i, np.array(axis))
    for i, item in enumerate(model["loads"]):
        for j, part in enumerate(item.get("sections", [item])):
            prop = (
                cs.AddLumpedElement(
                    f"load{i}_{j}",
                    ny=item["axis"],
                    caps=True,
                    LEtype=int(len(part["values"]) > 1),
                    **part["values"],
                )
                if part["values"]
                else cu
            )
            prop.AddBox(part["start"], part["stop"], priority=15)
    ports = []
    for i, p in enumerate(model["ports"]):
        opts = {"excite": int(i == drive), "priority": 20}
        if p["type"] == "msl":
            port = fd.AddMSLPort(
                i + 1,
                cu,
                p["start"],
                p["stop"],
                "x",
                "z",
                FeedShift=p["feed"],
                MeasPlaneShift=p["plane"],
                **opts,
            )
        else:
            port = fd.AddLumpedPort(
                i + 1, a["reference_ohm"], p["start"], p["stop"], "z", **opts
            )
        ports.append(port)
    heights = cfg.get("field_heights_mm", [])
    if heights:
        import h5py

        x, y, _ = model["grid"]
        for k, h in enumerate(heights):
            z = max(model["layers"].values()) + h
            for j, name in enumerate("EH"):
                dump = cs.AddDump(
                    name + str(k),
                    dump_type=10 + j,
                    dump_mode=1,
                    file_type=1,
                    frequency=freq.tolist(),
                )
                dump.AddBox([x[0], y[0], z], [x[-1], y[-1], z])
    fd.Write2XML("model.xml")
    fd.Run(
        str(Path.cwd()),
        numThreads=cfg["mesh"].get("threads", 1),
        verbose=2,
        dump_statistics=True,
    )
    data = {}
    for i, port in enumerate(ports):
        if model["ports"][i]["type"] == "msl":
            port.CalcPort(".", freq)
            data[f"Z{i}"] = port.Z_ref
        port.CalcPort(".", freq, ref_impedance=a["reference_ohm"])
        data[f"a{i}"] = port.uf_inc
        data[f"b{i}"] = port.uf_ref
    np.savez("waves.npz", **data)
    for k, h in enumerate(heights):
        for name in "EH":
            with h5py.File(name + str(k) + ".h5") as f:
                for axis, expected in zip(
                    "xyz", [*model["grid"][:2], [max(model["layers"].values()) + h]]
                ):
                    if not np.allclose(
                        f["Mesh/" + axis][:] * 1000, expected, atol=1e-5
                    ):
                        raise ValueError("Field grid mismatch")
                fields = f["FieldData/FD"]
                if not np.allclose(fields.attrs["frequency"], freq):
                    raise ValueError("Field frequencies differ")
                arr = np.stack([fields[f"f{i}"][:, :, :, 0] for i in range(len(freq))])
                if arr.shape[1:] != (3, len(x), len(y)) or not np.isfinite(arr).all():
                    raise ValueError("Missing fields")
                np.save(name + str(k) + ".npy", arr)
    versions = {
        "python": platform.python_version(),
        "openEMS": openEMS.__version__,
        "CSXCAD": CSXCAD.__version__,
        "numpy": np.__version__,
    }
    if heights:
        versions["h5py"] = h5py.__version__
    Path("versions.json").write_text(json.dumps(versions))


if __name__ == "__main__":
    build(json.loads(Path(sys.argv[1]).read_bytes()), int(sys.argv[2]))
