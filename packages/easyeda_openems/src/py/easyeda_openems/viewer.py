"""Render sampled field magnitudes without loading any native solver bindings."""

import base64
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .artifacts import stage
from .results import read_run


def view(folder, out, drive=1):
    run, case, m = read_run(folder)
    heights = m["settings"].get("field_heights_mm", [])
    if not heights or not 1 <= drive <= len(m["ports"]):
        raise ValueError("No fields for this drive")
    full_x, full_y = m["grid"][:2]
    boundaries = m["settings"].get("mesh", {}).get("boundaries", [None] * 6)

    def interior(axis):
        low, high = boundaries[axis * 2 : axis * 2 + 2]
        return slice(8 if low == "PML_8" else None, -8 if high == "PML_8" else None)

    # Absorbing layers are numerical boundaries. Never use them as field peaks.
    sx, sy = interior(0), interior(1)
    x, y = full_x[sx], full_y[sy]
    freq = m["settings"]["analysis"]["frequencies_hz"]
    fields = []
    scales = {}
    for kind in "EH":
        for k, h in enumerate(heights):
            a = np.load(
                folder / f"drive-{drive}" / f"{kind}{k}.npy", allow_pickle=False
            )
            if (
                a.shape != (len(freq), 3, len(full_x), len(full_y))
                or not np.isfinite(a).all()
            ):
                raise ValueError("Field shape or samples invalid")
            for f, values in zip(freq, a[:, :, sx, sy]):
                amp = np.linalg.norm(values, axis=0).T[::-1].astype("<f4")
                peak = float(amp.max())
                scales[kind] = max(scales.get(kind, 0), peak)
                fields.append(
                    {
                        "kind": kind,
                        "h": h,
                        "hz": f,
                        "values": base64.b64encode(amp.tobytes()).decode(),
                    }
                )
    if min(scales.values()) <= 0:
        raise ValueError("Empty field map")
    board = case["geometry"]
    status = (
        "REJECTED"
        if run["results"]["failures"]
        else "EXPLORATORY"
        if m["exploratory"]
        else "SCREENED"
    )
    data = {
        "x": x,
        "y": y[::-1],
        "scales": scales,
        "fields": fields,
        "edge": board["edge"],
        "metal": [v["shape"] for v in board["metal"] if v["layer"] == 1],
        "status": status,
        "drive": drive,
        "failures": run["results"]["failures"],
    }
    template = Path(__file__).with_name("fields.html").read_text()
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace(
        "<", "\\u003c"
    )
    with stage(out, folder) as dest:
        (dest / "index.html").write_text(template.replace("__DATA__", payload))
        a = np.load(folder / f"drive-{drive}" / "E0.npy", allow_pickle=False)
        amp = np.linalg.norm(a[0, :, sx, sy], axis=0).T[::-1]
        db = 20 * np.log10(np.maximum(1e-3, amp / scales["E"]))
        palette = np.array(
            [[7, 16, 39], [19, 75, 161], [11, 174, 188], [243, 211, 100], [255, 83, 54]]
        )
        pixels = np.stack(
            [np.interp(db, [-60, -45, -30, -15, 0], c) for c in palette.T], axis=2
        )
        width = 960
        height = int(np.clip(width * (y[-1] - y[0]) / (x[-1] - x[0]), 120, 1600))
        xx = (
            np.interp(np.linspace(x[0], x[-1], width), x, np.arange(len(x)))
            .round()
            .astype(int)
        )
        yy = (
            np.interp(np.linspace(y[0], y[-1], height), y, np.arange(len(y)))
            .round()
            .astype(int)
        )
        image = Image.new("RGB", (width, height + 66), "#071027")
        image.paste(Image.fromarray(pixels[np.ix_(yy, xx)].astype(np.uint8)), (0, 55))
        pen = ImageDraw.Draw(image)
        pen.text(
            (15, 9),
            f"{status}   |E|   {freq[0]:g} Hz   +{heights[0]} mm above top PEC   |   drive {drive}",
            fill="white",
        )
        pen.text(
            (15, 28),
            "Relative to peak across this drive's E maps outside PML   -60 to 0 dB   |   simulation only",
            fill="white",
        )
        image.save(dest / "preview.png")
