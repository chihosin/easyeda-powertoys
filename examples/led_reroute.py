"""Preview a local edit on the routed LedLocal board, without opening Pro.

Run with the design extra installed and pass the saved LedLocal.eprj3 path.
The input must have the original bottom tracks em328 and em329.
"""

import argparse
import json
from math import dist
from pathlib import Path

from easyeda_powertoys import EasyEDADesign


def modify(d: EasyEDADesign) -> tuple[set[str], set[tuple[str, str]]]:
    """Move D1 by +10 mil in Y on a clean fork. Return the scope for verify_copy."""
    pcb = d.pcb
    if pcb is None or d.updates():
        raise ValueError("Expected a clean PCB candidate")
    (led,) = [f for f in pcb.footprints if f.get_property_value("Reference") == "D1"]
    (jack,) = [f for f in pcb.footprints if f.get_property_value("Reference") == "J1"]
    if led.layer != "B.Cu" or led.locked or not jack.locked:
        raise ValueError("Expected an unlocked bottom LED and a locked J1")

    routes = {"em328": ("GND", "2"), "em329": ("LED_A", "1")}
    tracks = {s.uuid: s for s in pcb.segments if s.uuid in routes}
    if tracks.keys() != routes.keys():
        raise ValueError("Missing original D1 tracks")
    for uid, (net, pin) in routes.items():
        s = tracks[uid]
        pad = pcb.pad("D1", pin)
        if (
            s.locked
            or s.layer != "B.Cu"
            or s.net.name != net
            or pad.net.name != net
            or dist((s.end_x, s.end_y), pad.center) > 1e-9
        ):
            raise ValueError(f"Expected {uid} to end at D1.{pin} on {net}")

    movable = {"D1"}
    pcb.authorize(
        nets={"GND", "LED_A"}, primitives=routes, movable=movable, fixed={"J1"}
    )
    allowed = {("LINE", uid) for uid in routes}
    try:
        for s in tracks.values():
            if not pcb.remove_object(s):
                raise ValueError(f"Could not detach {s.uuid}")
        pcb.relocate("D1", (led.at_x, led.at_y + 0.254, led.at_angle))
        for uid, (net, pin) in routes.items():
            s = tracks[uid]
            (line,) = pcb.trace(
                net, s.layer, s.width, [(s.start_x, s.start_y), f"D1.{pin}"]
            )
            allowed.add(("LINE", line.uuid))
        for action in d.preview()["actions"]:
            if action["type"] == "ATTR" and action["value"]["parentId"] == led.uuid:
                allowed.add(("ATTR", action["id"]))
    except Exception:
        pcb.discard_geometry()
        raise
    return movable, allowed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    base = EasyEDADesign.from_file(parser.parse_args().manifest)
    candidate = base.fork()
    movable, allowed = modify(candidate)
    print(
        json.dumps(
            {
                "movable": sorted(movable),
                "allow_primitives": sorted(allowed),
                "preview": candidate.preview(),
            },
            indent=2,
        )
    )
