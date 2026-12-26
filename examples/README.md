# Runnable examples

[Installation](../docs/GettingStarted.md) · [Documentation](../docs/README.md)

| Example | What you need | Result |
| --- | --- | --- |
| [Orbit](../docs/Orbit.md) | Python SDK with the design extra | Draw a PCB and check its copper. Optionally export 3D and simulate heat |
| [LED circuit](#check-the-led-circuit) | Base SDK | Check pin assignments before layout |
| [Review a saved project](#inspect-a-saved-project) | A saved project and Cruncher | Inspect references, nets and drawings |
| [Layout rules](#reuse-layout-rules-before-placement) | Project copies and Pro | Preview a rule transfer before placement |
| [Mounting holes](#pair-a-mounting-hole) | A PCB-only mounting hole and its pinless library part | Preview a matching schematic symbol |
| [Schematic to pad](#trace-schematic-terminals-to-board-pads) | A board with a linked schematic | Follow one named signal |

## Inspect a project in one headless task

Use a fresh local project copy. Pass the path to its manifest as the only argument. The task owns only the headless sessions it opens.

```python
import sys
from easyeda_powertoys import Client

with Client().task() as task:
    opened = task.open_project(sys.argv[1])
    print(task.inspect_project(opened["session"]))
```

The scope rechecks receipts and closes the remaining task sessions on exit. Use the same task client for all operations. A client outside this scope and the separate `project open` and `project close` commands retain their existing lifetimes. On Pro 4.1.140, [native checks and film exports](../docs/NativeDesign.md) request and verify their own `HALF_OFFLINE` sessions even when the global mode is `ONLINE`. Older clients with only a shared mode require a connected `HALF_OFFLINE` bridge.

On macOS, a cold start can use a private socket. Only a verified, idle server launched for that task is eligible for graceful shutdown. An existing server, a window, a foreign session or an inconclusive probe prevents shutdown. Other platforms retain the service. Pro has no atomic stop-if-idle command. Keep the private endpoint exclusive to the task.

## Check the LED circuit

Activate the Python environment at the project root per the [installation guide](../docs/GettingStarted.md#local-installation). The first command reads two local inputs without opening Pro.

```sh
python examples/check_led.py
```

The [circuit specification](led.json) uses device, symbol and footprint revision IDs and logical pins. An anchor locates each symbol. The [board constraints](led-board.json) use mils and define the outline, mounting holes, locked J1, keepouts, top ground pour and multilayer guard trace. The script matches references, supplier numbers and pin numbers. It expects three components, seven pins and three nets named VCC, GND and LED_A. Any mismatch fails the check. It performs no online component lookup or project edits.

Use `easyeda-powertoys lib inspect --session "$SESSION" --lcsc C1525` to read the official device. Each match includes `properties`, `model_3d` and `missing_source`. Inspect the original manufacturer, supplier, parameters and model transform before choosing a revision.

`circuit build` uses the native device and checks effective schematic and PCB properties again after reopening. `circuit check` also checks existing circuits. A `PROPERTY_CONFLICT` identifies the reference, stage, field and expected and observed values. For an intentional change, add `"property_overrides": {"Value": "22nF"}` to that component's specification. Both documents must already agree with the declared value. On a blank sheet, a conflicting override stops the build before placement. This option never edits the device. A missing source field provides no evidence for a binding. Check model availability separately in Pro.

## Inspect a saved project

To run the remaining examples on a saved single-board folder project, set MANIFEST to the manifest path. Choose a fresh output directory outside the project.

```sh
python examples/inspect_project.py "$MANIFEST"
bash examples/review.sh "$MANIFEST" "$OUT/review"
```

The first command prints the project summary. Append `--net` for an exact net name. For multiple boards, also supply `--board` and a UUID. The review package reads local files and produces drawings, clickable references and diagnostics. Existing directories are rejected. See [manufacturing notes](../docs/Fabrication.md) to compare copper, drills and production files.

## Pair a mounting hole

Use the [mounting hole workflow](../docs/NativeDesign.md#pair-a-pcb-mounting-hole-with-the-schematic) to select the page and a free anchor. Set DIGEST and PAGE from the saved project index. This preview leaves the original project untouched.

```python
import os
from pathlib import Path

from easyeda_powertoys.mounting import pair_mounting_holes

preview = pair_mounting_holes(
    Path(os.environ["MANIFEST"]),
    expected_digest=os.environ["DIGEST"],
    sheet=os.environ["PAGE"],
    placements={"H1": (320, 580)},
)
print(preview["holes"])
```

To create a checked copy, pass the same arguments plus `destination=Path("paired")` and `client=Client()` from `easyeda_powertoys`. Review the returned status and native receipt before using the new manifest.

## Reuse layout rules before placement

With the design extra installed and a matching local Pro client, [layout_rules.py](layout_rules.py) exports ordinary defaults from an authorized project, previews differences against an unrouted target, and applies the confirmed review to a fresh copy. Keep PROFILE outside project directories. Use a fresh file for export or skip export when a personal file is available.

```sh
python examples/layout_rules.py "$DONOR" --export "$PROFILE"
python examples/layout_rules.py "$MANIFEST" --profile "$PROFILE"
```

Run `python examples/layout_rules.py "$MANIFEST"` for a read-only preview. Pro can report individual rules in mm or mil. If the default copper rule repeats identical rows, check `copper_rule_layers` for the original layer IDs. Missing coverage or differing fields block the preview. Import still requires all-layer defaults. For a 5 mil minimum, 10 mil default and 6 mil clearance, check `current.track_min_mil`, `current.track_mil` and `current.track_clearance_mil` for 5, 10 and 6.

Review the proposed dimensions in mil, stackup, exceptions and [confirmation checklist](../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/layout-rules.md) with the user. After approval, supply the preview's `review_id` as REVIEW_ID. Choose an unused directory with an existing parent.

```sh
python examples/layout_rules.py "$MANIFEST" --profile "$PROFILE" --approve "$REVIEW_ID" --out "$OUT"
```

Use the returned manifest and verified digest as the placement baseline. Import preserves the source. Rule verification is separate from fabrication checks and final DRC.

## Trace schematic terminals to board pads

Run `python examples/inspect_project.py "$MANIFEST" --connections RF_MAIN` to inspect the RF net. On an earlier revision of the Simcom A7680C Shield, it returns C13.1, R10.1 and U2.32. Instance paths distinguish reused sheets. Each terminal retains all physical pads. `local_id` distinguishes pads with identical numbers. Missing matches return `None`. Multiple matches raise `AmbiguousLookupError` with provenance in `sources`. The example exits with nonzero status for unknown nets.

```python
from easyeda_powertoys import EasyEDADesign

design = EasyEDADesign.from_file(manifest)
net = design.get_net("RF_MAIN")
for link in design.connections():
    if link.net is net:
        print(link.terminal.designator, link.terminal.pin, link.pcb_net_name)
        for pad in link.pads:
            print(pad.number, pad.local_id, pad.center, pad.shape.value)
```

`pad.center` uses board coordinates. `at_x` and `at_y` use footprint-local coordinates. Units are mm with Y down and positive angles counterclockwise in degrees. `pad.at_angle` gives board orientation with bottom mirroring already applied. Layer aliases include F.Cu, B.Cu and In1.Cu. `layer_ids` preserves native numbers and physical order. Common `shape.value` values include circle, rect, roundrect, oval and custom. Native noncircular ellipses retain ELLIPSE and both dimensions. Net numbers are local to the current board snapshot. Resolve them again by provenance and name across projects. `pcb_net_name` is None for logical terminals without board components. Unassigned board nets use an empty string. Trace collections match by net name. Verify copper connectivity separately.

Install `easyeda-powertoys[design]` for geometry queries. Use `pad.land(1)` and `pad.opening_on(1)` for nominal top copper and openings. `pad.opening` retains the legacy envelope. Two Gerber trials on Pro 4.1.128 showed noncircular ellipses rendered as circles using width as diameter, and corner diameters calculated as percentages of the shorter side. Use `film_land(1)` and `film_opening_on(1)` for artwork predictions on that version. Source geometry rejects nominal corner radii exceeding half the shorter side. Check final shapes against native artwork. `zone.native_contours` holds cached centerline contours. `filled_polygons` expands closed shapes using saved pour precision. See `fill_strokes` for stroke-only records. Saved caches can be stale.

## Review copper, slots and probe access

With the SDK design and films extras installed, run the [inspection recipe](pcb_inspection.py) from the repository root.

```sh
python -IB examples/pcb_inspection.py
python -IB examples/pcb_inspection.py --bundle "$MANIFEST" "$CHECK" "$FILMS" "$PROFILE" "$VARIANT"
```

The first run uses synthetic geometry. It reports a 0.05 mm slit, a via 0.50 mm away and a reachable exit 3.00 mm along a trace. For the second run supply the saved manifest, check JSON, native film directory, process JSON and named assembly option JSON. See [the SDK guide](../docs/sdk/pcb-inspection.md) for the input fields and decision boundaries. Keep all five inputs outside the checkout.
