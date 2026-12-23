"""Rank two local RF edits on an earlier Simcom A7680C Shield revision. Offline screening only."""

import argparse
import json
from math import dist

from easyeda_powertoys import EasyEDADesign
from easyeda_powertoys.candidate import select_candidate

FIXED = {"ANT1", "H1", "H2", "H3", "H4", "J1", "SW1", "U4", "U5", "U8"}
LINES = {"em10277", "em10278"}


def evaluate(d, offset, rng):
    b = d.pcb
    b.authorize(
        nets={"RF_MAIN", "RF_TUNE"}, primitives=LINES, movable={"R10"}, fixed=FIXED
    )
    x, y = b.pad("R10", "1").center
    pose = b.pose_for_pad("R10", "1", (x, y + offset), 270)
    tracks = {s.uuid: s for s in b.segments if s.uuid in LINES}
    a, z = tracks["em10277"], tracks["em10278"]
    if any(s.layer != "F.Cu" or s.locked for s in (a, z)) or (
        a.net.name,
        z.net.name,
    ) != ("RF_MAIN", "RF_TUNE"):
        raise ValueError("Unexpected RF branch")
    for point, ref, pin in (
        ((a.start_x, a.start_y), "C13", "1"),
        ((a.end_x, a.end_y), "R10", "1"),
        ((z.start_x, z.start_y), "R10", "2"),
        ((z.end_x, z.end_y), "L5", "1"),
    ):
        if dist(point, b.pad(ref, pin).center) > 1e-6:
            raise ValueError(f"Expected an endpoint at {ref}.{pin}")
    for s in (a, z):
        if not b.remove_object(s):
            raise ValueError("Missing RF segment")
    b.relocate("R10", pose)
    b.trace(a.net.name, a.layer, a.width, [(a.start_x, a.start_y), "R10.1"])
    b.trace(z.net.name, z.layer, z.width, ["R10.2", (z.end_x, z.end_y)])
    if b.pad("R10", "2").copper.intersects(b.pad("L5", "1").copper):
        return None
    return abs(offset)


def choose(source):
    board = source.pcb
    if (
        board is None
        or source.updates()
        or not LINES <= {s.uuid for s in board.segments}
    ):
        raise ValueError("Expected the saved RF branch from the Simcom A7680C Shield example")
    return select_candidate(source, (1.0, 0.1), evaluate, seed=1101)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    result = choose(EasyEDADesign.from_file(parser.parse_args().manifest))
    with result.design as d:
        print(
            json.dumps(
                {
                    "scores": result.scores,
                    "selected": result.index,
                    "preview": d.preview(),
                },
                indent=2,
            )
        )
