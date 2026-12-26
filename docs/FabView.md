# Draw PCBs from saved records

`FabView` converts one board's native records to fabrication geometry. Set `MANIFEST` and `BOARD` following the [index guide](native.md). Select by UUID for multiple boards. Unsaved content requires an editor snapshot or native films.

```python
from os import environ
from easyeda_powertoys import Project
from easyeda_powertoys.fab import FabView
from easyeda_powertoys.fab.svg import write_svg_board

view = FabView.from_project(Project.read(environ["MANIFEST"]), environ["BOARD"])
print(view.diagnostics)
image = write_svg_board(view, ["BOARD_SUBSTRATE", "BOTTOM", "SOLDERMASK_FILM_BOTTOM",
                               "BOT_SILK", "DRILLS", "SLOTS"], mirror=True)
```

Rust uses `easyeda_powertoys_fab::FabView::from_project(&project, board)` and `easyeda_powertoys_svg::write_svg_board(&view, &layers, &options)`. Both implementations return SVG strings for the caller to save. Give the standalone CLI a fresh directory outside the project.

```sh
BIN=target/release/easyeda-cruncher-cli
"$BIN" pcb-svg "$MANIFEST" --board "$BOARD" --layers TOP,BOTTOM,DRILLS -o out/layers
"$BIN" toon "$MANIFEST" --board "$BOARD" --theme green -o out/views
"$BIN" vdoc "$MANIFEST" --board "$BOARD" --layers all -o out/drawings
```

## Layers and coordinates

`view.layers` maps keys to primitive lists. Each primitive includes source ID, kind, compound path, stroke width in mm, fill flag, net, pin, optional plating state and label. Footprint primitives form `REF/ID` from the reference and local ID. Vertices store document coordinates in mm and signed counterclockwise sweep from the preceding vertex. Zero means a straight segment.

Document Y points down. Rendering subtracts the canvas origin once and rounds to six decimals. `data-origin-nm` stores the native Y-up canvas origin in nm. Bottom views mirror about the frame center after footprint transforms.

In a PCB path `["R", x, y, width, height, angle, radius]`, the top-left corner stays at `(x, y)` during rotation. Positive angles run counterclockwise in native coordinates. The path radius uses mil. This also applies to rectangles inside footprint graphics.

For a rectangular **pad**, Pro expresses the corner diameter as a percentage of the shorter side. A 24 × 12 mil pad with `radius=15` has a corner diameter of 1.8 mil and a radius of 0.9 mil. The SDK retains 15 in `pad.native_radius` and sets `pad.roundrect_rratio` to 0.075. Pro 4.1.128 Gerbers confirm this interpretation. Check the exported artwork when qualifying other versions.

| Key | Contents |
|---|---|
| `TOP`, `BOTTOM`, `INNER_N` | Pre-drill copper. N is the native layer ID. SVG subtracts holes and slots by default |
| `TOP_SOLDER_MASK`, `BOT_SOLDER_MASK` | Positive mask openings. Expanding rectangles rounds their corners. Pro 4.1.128 strokes zero-width mask polygons at 10 mil |
| `SOLDERMASK_FILM_TOP`, `SOLDERMASK_FILM_BOTTOM` | Solder mask left after subtracting openings from the substrate |
| `TOP_PASTE_MASK`, `BOT_PASTE_MASK` | Stencil apertures and explicit filled graphics |
| `TOP_SILK`, `BOT_SILK`, `TOP_ASSEMBLY`, `BOT_ASSEMBLY` | Native graphics and stroke lettering |
| `BOARD_SUBSTRATE`, `BOARD_OUTLINE`, `BOARD_CUTOUTS` | Even-odd substrate fill, outline and internal cutouts. Each view supports one contiguous board |
| `DRILLS`, `SLOTS` | Round and slotted holes, including unplated holes |

Solid `POURED` contours use 10 mil units with edges stroked at the saved pour precision. Missing fills produce diagnostics. Check stale fills, connectivity and inner-layer spans with [native refill and stackup readback](Stackup.md). Unknown via spans, rotated polygon pads and unsupported apertures are rejected. Rust requires pads to belong to instances.

## Fonts, virtual layers and evidence

Built-in fonts include Newstroke and Newstroke Mono. The default mapping uses Newstroke, whose metrics and shapes differ from Pro defaults. Missing fonts, unknown code points, knockout text and unsupported images produce diagnostics. Never approve silk clearance from substitute glyphs. See the [font notice](../src/py/easyeda_powertoys/fab/NOTICE.txt).

`easyeda_powertoys.fab.virtual.virtual_view` generates `CUTOUTS` and eight two-sided layer families named `PIN1`, `DIODES`, `CAPACITORS`, `INDUCTORS`, `RESISTORS`, `ASSEMBLY_OUTLINES`, `ASSEMBLY_DESIGNATORS` and `PAD_LABELS` with suffix `_TOP` or `_BOTTOM`. Use [fabrication export](Fabrication.md) to write Gerber or IPC documentation layers.

With the `films` extra, `easyeda_powertoys.native_films.read_native_films(archive_bytes, side)` returns SVG and evidence including the native ZIP digest offline. Native checks reject empty required layers. Saved views can display boards with empty layers. Rendering a partial snapshot leaves evidence gaps. The legacy layout command requires complete capture and matching digests and returns 3 for incomplete drill evidence.
