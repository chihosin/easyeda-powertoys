# Generate and clean up virtual documentation layers

Generate assembly markers from a [saved project](README.md). Python and Rust `vdoc` both accept alias `virtual-doc`. Preview counts and sources per layer before writing to a fresh directory outside the project.

```sh
ecr virtual-doc "$PROJECT" --outlines-only --dry-run --json
ecr vdoc --path "$PROJECT" --layers all -o drawings
ecr vdoc "$PROJECT" --layers PIN1_TOP --layers DIODES_BOTTOM -o markers
```

Without explicit input, the current directory must contain exactly one `.eprj3`. Select a board with `--board UUID`. Here `--doc` accepts a PCB filename or unique stem such as `PCB1.epcb2` or `PCB1`. Standard output is JSON. Add `--json` for source IDs per layer. Preview publishes no files. After export, check the project digest and diagnostics in `vdoc.json`. Open `layers/*.svg` for graphics in document millimeters. The view looks down from the top and bottom text is mirrored.

## Select graphics from 17 layers

`CUTOUTS` represents internal cutouts and slots. Append `_TOP` or `_BOTTOM` to each of the eight categories below.

| Layer prefix | Position or selection rule |
| --- | --- |
| `PIN1` | Defaults to a circle centered on pad 1 |
| `DIODES` | Locate the cathode by symbol pin name and number and place a bar at that end |
| `CAPACITORS` | Mark the positive terminal with a plus when unambiguous |
| `INDUCTORS`, `RESISTORS` | Draw a coil or polyline between two pad centers |
| `ASSEMBLY_OUTLINES` | Axis-aligned bounds of pads, assembly graphics and silkscreen |
| `ASSEMBLY_DESIGNATORS`, `PAD_LABELS` | Newstroke references and pad labels |

All layers are included by default. Repeat `--layers` or separate values with commas. `--outlines-only` and `--fab-only` select only assembly outlines on both sides. Load [external plans](Assembly.md) with `--plan`. Select among multiple plans with `--variant NAME` or use `basis` for the original state. Omitted parts have no markers. Combine these layers in [assembly illustrations](PCB-SVG.md) as needed.

```sh
ecr vdoc "$PROJECT" --init-config --config drawing.jsonc
ecr vdoc "$PROJECT" --config drawing.jsonc --dry-run
```

Create templates only outside the project. The default name is `vdoc.jsonc`. Read priority is explicit configuration, then `<stem>.vdoc.jsonc` and `vdoc.jsonc` beside the manifest. Configuration uses `easyeda.vdoc.v1` and supports a `layers` array and `polarity` mapping. Matching command-line arguments take precedence.

Ambiguous diode polarity omits directional graphics and produces diagnostics. Check component data first, then use `--polarity FILE` to map references to cathode or positive pin numbers, for example `{"D1":"2"}`. Never infer the cathode from pin 1 alone.

`--filter` matches case-sensitive embedded footprint titles and supports `*` and `?`. It applies only to external output. All matching instances must be fitted. Board cutouts remain. For a unique match, `--ref D1` temporarily changes classification while retaining the reference. `--pin1-pad` changes the marked pad. Two-terminal diodes accept `--cathode-pad` or `--anode-pad`, capacitors `--positive-pad` or `--negative-pad`. The opposite terminal must be unique. Conflicting settings fail.

## Write and clean up with Python only

Set `PRO` and starting digest `SHA` per the [managed workstation guide](Desktop.md). Writes use only enabled, unlocked assembly layers 9 and 10. Cutout legends never machine slots. Footprint writeback requires exactly one instance of that footprint on a single board. `--library` extracts the local library from the updated copy. Online library edits and arbitrary destination layer mappings are unavailable.

```sh
ecr vdoc "$PROJECT" --client "$PRO" --digest "$SHA" --write-board -o board-views
ecr vdoc "$PROJECT" --client "$PRO" --digest "$SHA" --footprint D1 --library -o local-footprint
```

Publication requires passing format, Pro reopen, DRC, connectivity and graphics readback checks. Bottom closed contours may reverse. Verify coordinates, arc angles and line widths. Assign the new manifest path in `board-views/project/` to `COPY` and `result` from `board-views/vdoc.json` to `RESULT`.

```sh
ecr pcb clean --path "$COPY" --receipt board-views/vdoc.json --dry-run
ecr pcb clean --path "$COPY" --receipt board-views/vdoc.json --client "$PRO" --digest "$RESULT" --apply cleaned
```

Remove only tool-generated objects whose IDs and graphics match the run record. Stale records are rejected. To replace markers, clean the copy first and regenerate from the cleaned project.
