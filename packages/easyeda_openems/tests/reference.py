"""Independent box model for the optional live checks. Run in the solver Python."""

import sys
from pathlib import Path

import CSXCAD
import numpy as np
import openEMS


def solve(folder):
    cs = CSXCAD.ContinuousStructure()
    grid = cs.GetGrid()
    grid.SetDeltaUnit(0.001)
    grid.AddLine(0, np.linspace(0, 60, 121))
    grid.AddLine(1, np.linspace(-10, 10, 81))
    grid.AddLine(2, np.r_[np.linspace(0, 1, 4), np.arange(1.5, 8.1, 0.5)])
    cs.AddMaterial("substrate", epsilon=3.66).AddBox(
        [0, -10, 0], [60, 10, 1], priority=1
    )
    cu = cs.AddMetal("foil")
    cu.AddBox([0, -1.1, 1], [60, 1.1, 1], priority=10)
    cu.AddBox([0, -10, 0], [60, 10, 0], priority=10)
    cs.Write2XML(str(folder / "geometry.xml"))
    fd = openEMS.openEMS(NrTS=16000, EndCriteria=1e-5)
    fd.SetCSX(cs)
    fd.SetGaussExcite(2e9, 1.8e9)
    fd.SetBoundaryCond(["PML_8", "PML_8", "MUR", "MUR", "PEC", "MUR"])
    ports = [
        fd.AddMSLPort(
            i + 1,
            cu,
            [a, -1.1, 1],
            [b, 1.1, 0],
            "x",
            "z",
            FeedShift=10,
            MeasPlaneShift=15,
            excite=int(i == 0),
            priority=20,
        )
        for i, (a, b) in enumerate([(0, 20), (60, 40)])
    ]
    fd.Run(str(folder), numThreads=1, dump_statistics=True, verbose=2)
    for port in ports:
        port.CalcPort(str(folder), np.linspace(1e9, 3e9, 9), ref_impedance=50)
    np.save(folder / "waves.npy", np.array([[p.uf_inc, p.uf_ref] for p in ports]))


if __name__ == "__main__":
    solve(Path(sys.argv[1]).resolve())
