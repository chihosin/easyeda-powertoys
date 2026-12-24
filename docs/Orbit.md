# Orbit · From copper to a thermal model

[Documentation](README.md) · [Example source](../examples/orbit.py) · [Installation](GettingStarted.md)

Orbit is a synthetic two-layer board, 40.64 mm across. Each of the 24 channels runs from a central footprint through a resistor to a return ring on the back. Nine vias connect the center pad to the bottom copper. The board has no schematic or component models. It is an offline test fixture, unsuitable for fabrication.

![Orbit shown as two copper layers, the top of the bare board and a temperature map](images/orbit.png)

## Inspect the copper

Run the [quick start](../README.md#quick-start) first. Keep the terminal open so that `$OUT` points to the temporary directory. Open the SVG files in a browser and zoom in.

- **copper.svg** shows top copper in orange and bottom copper in blue. Follow one orange trace out to the edge. The hole at the end connects to the blue ring.
- **board.svg** adds solder mask and silkscreen. Find R6 and R7 next to the upper-right mounting hole.

The script reads the saved records through the SDK, renders the layers and checks copper connectivity. It should report 73 pads, 152 track segments, 33 vias, zero shorts, zero disconnected nets and zero open ends. These checks cover the saved geometry. They cannot establish that a schematic matches or that a factory can build the design.

The [managed installation](GettingStarted.md#managed-installation) includes Cruncher. Linux ARM64 supports the drawing and fabrication steps but lacks the Gmsh wheel needed for mesh solving. Run each export once with a fresh destination.

The following commands use Bash. In PowerShell set `$MANIFEST = "$OUT\orbit\source\orbit.eprj3"` instead of the first assignment and enter each multi-line command on a single line without the trailing backslashes.

```sh
MANIFEST="$OUT/orbit/source/orbit.eprj3"
easyeda-powertoys native-index --path "$MANIFEST" --board b --net CH06
```

The result connects U1 pin 6 to R6 pin 1. The resistor’s other pin connects to the return ring.

## Rotate the board

```sh
ecr glb "$MANIFEST" --texture-ppi 1016 --html -o "$OUT/model"
```

Open `$OUT/model/orbit.html` in a WebGL 2 browser. Drag to rotate and scroll to zoom. Choose **Bottom** to inspect the return ring. The viewer shows the bare PCB because the fixture supplies no component models.

![The exported GLB in Cruncher's HTML viewer with the board tilted to reveal its edge and mounting holes](images/viewer.png)

## Check fabrication files

```sh
ecr fab "$MANIFEST" -o "$OUT/films"
ecr fab "$MANIFEST" -o "$OUT/films" --verify
```

Compare the top copper file `gerbers/orbit.GTL` with the orange paths in the drawing. Plated vias and non-plated mounting holes have separate drill files. The second command checks the files against a fresh calculation. See [fabrication checks](Fabrication.md) for the separate native verification steps.

## Which part gets hottest?

This example assigns **0.45 W** to U1 and **0.18 W each** to R6 and R7. It assumes 22 °C ambient air and a uniform convection coefficient of 8 W/(m²·K). These are illustrative heat losses, independent of any electrical simulation.

```sh
easyeda-kitherm "$MANIFEST" --out "$OUT/thermal" --solve mesh \
    --power U1=0.45 --power R6=0.18 --power R7=0.18 --ambient-c 22 --h 8
```

![Top-surface temperature in the Orbit simulation. R6 peaks at 108.1 °C, R7 at 107.9 °C and U1 at 70.4 °C.](images/thermal.png)

In this run **R6 reached 108.1 °C**, even though U1 dissipated more power. U1 has a large center pad and nine vias. R6 and R7 sit close together on smaller pads.

Open `$OUT/thermal/thermal_sim/baseline/results.json`. Check `power_in_W` and `heat_out_W` against the 0.81 W input, then compare the peaks in `sources`. The figure above plots the computed top surface with a faint copper overlay for orientation. The solver writes the field and results. The annotated plots on this page are illustrations made from those data.

## What if the hot channels are farther apart?

Keep the layout, total power and cooling conditions fixed. Switch the second 0.18 W load from R7 to R19 across the board.

```sh
easyeda-kitherm "$MANIFEST" --out "$OUT/separated" --solve mesh \
    --power U1=0.45 --power R6=0.18 --power R19=0.18 --ambient-c 22 --h 8
```

![Both simulations use the same temperature scale. Adjacent loads peak at 108.1 °C and separated loads at 92.6 °C.](images/compare.png)

The predicted peak dropped from **108.1 °C to 92.6 °C** in this run. In both cases the model dissipated 0.81 W. Only the active channels changed. Compare `T_max_C` in the two results files to check your run.

These are simulated temperatures. Component bodies use pad envelopes, cooling is simplified and this example has no enclosure or measured calibration. Review the [model assumptions](../packages/easyeda_kitherm/README.md#interpretation-limits) before applying this workflow to hardware.
