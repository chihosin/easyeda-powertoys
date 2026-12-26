# Native PCB design, reopening and manufacturing verification

Use this workflow on a local `HALF_OFFLINE` single-board folder copy. Placement and routing examples assume two layers. First confirm user goals, permitted reference materials and measurements per [design evidence](pcb-design.md). Independent design excludes third-party routers. For blind trials, agree on inputs, scoring and freeze conditions before starting. Open completed controls only after freezing results.

Use [local planning recipes](planning.md) for constraint-based candidate generation. Derive each option from the same starting point and retain reference, primitive and net lists before and after edits.

## 1. Fix the baseline and edit scope

Before planning a placement, [confirm the rule profile and verify any import](layout-rules.md). After import, set `MANIFEST` to the verified copy and record its new digest. Apply the same rules to every candidate in the comparison.

Use one Pro installation to verify version, session, Board, PCB and every schematic sheet. Keep the original directory unchanged with its digest. Read the manifest on a closed copy and query the specified net. Add `--board "$BOARD_UUID"` for multiboard queries. Write examples require exactly one board and one PCB.

```sh
easyeda-powertoys native-index --path "$MANIFEST"
easyeda-powertoys native-index --path "$MANIFEST" --net "$NET"
```

Record `sha256` from the first index as `DIGEST`. Confirm that the net's `settings.retLine` is true before previewing the change to hide ratsnest lines.

```sh
easyeda-powertoys native-display --path "$MANIFEST" --digest "$DIGEST" --net "$NET" --expected on
```

Append `--apply "$NEW_DIR"` only with authorization and a correct diff. Choose a nonexistent directory outside the project. Investigate mismatched old values, record identities, source digest or format and replan. After reopening, verify visibility, terminal groups and copper. Display changes cannot repair disconnected nets.

- Verify outline, layer order, assembly and mating clearances, holes, slots, keepouts, fixed and movable components and existing copper. Check part numbers, footprints, physical pads sharing pin numbers, NC, DNP and net groups per component.
- Record the baseline on a dedicated copy with `native.examine`. Baseline unconnected nets are allowed. Separate existing issues from new ones and hard constraints from optimization metrics. Write checks and counterexamples first. Record conflicts between factory capabilities and rules as blockers. Never relax rules to pass.
- Keep component groups, topology, layer transitions, obstacles, branch construction, parameter search and scoring in project scripts. Shapely is suitable. Retain inputs, script versions, parameters, units, assumptions, random seeds and tool versions.

## 2. Place components by pad

`Design` uses the document origin, mm, Y down and counterclockwise angles. Native records typically use mils and Y up. Normalized placement snapshots use the canvas origin. Supply the PCB path, reference, physical pin number, target center, angle and movable reference set.

```python
from easyeda_powertoys.design import Design
from easyeda_powertoys.native import read_documents

def place_from_anchor(pcb, ref, pin, target_mm, angle, movable):
    design = Design(read_documents(pcb))
    pose = design.pose_for_pad(ref, pin, target_mm, angle)
    design.place({ref: pose}, movable=movable)
    return design, design.pad(ref, pin).center
```

Sketch critical loops from actual pins. Cover approved relative positions, orientations and branch shapes first. Trial-route critical paths with real pads and available layers. Check opposite-side components, vias and traces cutting reference planes. Record placements, offsets, nearest distances and failure coordinates each round. Measure footprint origins, pad centers and physical boundaries separately. Verify orientation against mechanical data, both board views and silkscreen. Confirm all users before editing shared footprints.

## 3. Remove traces, move and reconnect

Create a fresh directory from the same seed each round. For global adjustments, prefer the unrouted revision. For local edits, follow this sequence.

1. Find relevant traces and holes with `attached(ref)`. Verify native IDs and nets. Remove only authorized primitives using `remove_routes(ids, allowed_nets=...)`. Existing copper stays in place when components move.
2. Adjust with `relocate(ref, pose, movable=...)` or `flip(ref, movable=...)`. Flipping mirrors along the footprint's local X axis and preserves anchor and angle. Verify text, layers, pads and assembly orientation.
3. Add traces with `trace(net, layer, width, points)` using `REF.PIN` or mm coordinates as endpoints. Bare coordinates lack terminal net protection. Add copper arcs with `arc(net, layer, width, start, end, angle)`. Record primitive IDs and recheck old and new positions. Direct `trace` calls accept arbitrary geometry. Check all same-net junctions after each batch and after trace simplification.
4. Manage regions with `remove_areas`, `prohibit` and `pour`. Model routing reservations separately from physical keepouts. Leave reference copper space available for pours. Check pads, traces, vias and outline with `CopperBoard.plan_geometry(design)` before repouring. Verify actual coverage on readback.
5. Verify terminals, NC, extra net attributes, differential polarity and groups in `electrical.electrical`. Supply expected sheets, DNP and positive and negative nets. Determine regions by geometric intersection before supplying `resolve_rule`. If priorities or inter-net rules remain unresolved, keep raw rules and units and withhold a pass.

## 4. Save and reopen independently

In this example `project` is the `Project` read before planning and `plan` is the modified `Design`. Supply paths to `Path`. Use separate fresh directories for candidates and evidence outside the source project. Check each preview `changes` group against authorization. This example allows only listed moves and primitive permissions declared by design methods.

```python
import json
from easyeda_powertoys.candidate import save_candidate
from easyeda_powertoys.copper import CopperBoard, reopen_delta
from easyeda_powertoys import Project
from easyeda_powertoys.native import check_refill_identity, examine, check_project, read_check, read_documents
from easyeda_powertoys.pcb import verify_refill
from easyeda_powertoys.design import Design

from easyeda_powertoys.quality import routing_profile

def check_angles(board):
    if hits := routing_profile(board.traces, shorter_than=0)["acute_junctions"]:
        raise ValueError(f"Review routing angles: {hits}")

def evaluate(client, project, dest, plan, movable, evidence):
    check_angles(CopperBoard.plan_geometry(plan))
    manifest = save_candidate(client, project.manifest, dest, plan, movable=movable,
                              expected_digest=project.digest)
    before = Project.read(manifest)
    saved = examine(client, manifest, repour=True, expected_digest=before.digest)
    evidence.mkdir(parents=True, exist_ok=False)
    (evidence / "saved.json").write_text(json.dumps(saved))
    check_refill_identity(before, saved)
    check = evidence / "reopened.json"
    summary, status = check_project(client, manifest, check)
    final = Project.read(manifest)
    reopened = read_check(check, final)
    verify_refill(before, final, saved, reopened["report"])
    pcb, = (dest / "pcb").glob("*.epcb2")
    design = Design(read_documents(pcb))
    board = CopperBoard.from_report(design, reopened)
    check_angles(board)
    return status, summary, reopen_delta(design, saved, reopened), board
```

Use the original planning `project.digest`. For additional permissions, verify the objects and explicitly pass `footprint_refs`, `process_ids`, `network_ids` or `primitive_ids`. These cover shared footprint users, process settings and layers, nets, and manually edited segments, regions or silkscreen respectively. Record keys include type and native ID. Stop writes on unknown differences.

check_project returns a summary and exit code and writes the full record to check. Read report from the full record only. read_check validates its digest and project binding and can load failed records for diagnosis. Export only after all checks pass.

Review status and summary first. Compare project identity, components, netlist, rules, stackup, DRC and symmetric differences for each copper region across both readings. Check shorts, opens, islands, dangling ends and copper around holes. Identify the source of every ERC warning. Preserve failed candidates and retry only with a fresh copy.

## 5. Check end-to-end paths and returns

This example requires copper layers 1 and 2 only. Supply endpoints as reference and pin number tuples. `via_mm` is equivalent length per via, `reserve_mm` is additional reserved width and `select` selects opposite-side obstacles to check.

```python
from easyeda_powertoys.measurements import trace_path
from easyeda_powertoys.geometry import path_traces, reference_coverage, envelope, features, conflicts

def inspect_path(board, start, end, via_mm, reference, reserve_mm, select):
    route = trace_path(board, start, end, via_length=via_mm)
    if route is None:
        raise ValueError("No explicit conductor path could be traced")
    segments = path_traces(board, route)
    coverage = reference_coverage(board, segments, reference)
    obstacles = [item for item in features(board) if select(item)]
    hits = {layer: conflicts(obstacles, region, 3 - layer)
            for layer, region in envelope(segments, margin=reserve_mm).items()}
    return route, coverage, hits
```

- Record actual endpoints, shared nodes, pad access, planar segments and via equivalents separately. Measure individual pairs on multiterminal nets even with total length available. Find parallel segments with `parallel_sections` and merge overlapping intervals per layer. Equal geometric length cannot establish equal delay.
- `reference_coverage` projects full trace widths and end caps onto actual reference copper. Locate gap polygons and document deliberate exemptions and reasons. Use `features`, `conflicts` and `measurements.metal` to check keepout corners, hole perimeters, necks, islands and voids. Evaluate short in-pad segments, branches and bends separately with `track_details`. Projection cannot establish impedance, return current, temperature rise or RF performance.
- For multilayer through-hole boards, check layer order, dielectrics and barrels with `CopperBoard.from_project(project, board_uuid, evidence=receipt)` first. Supply an explicit `reference_layers` mapping to `reference_coverage`. Avoid two-layer formulas. Conflicting layer order requires independent readback. This workflow excludes blind and buried vias, implicit negative planes and multiboard writes.
- If all candidates miss one requirement, inspect fixed items, generation scope and scoring first. Adjust the earliest influential parameter and recheck other nets. Compare before and after views at identical scales, coordinates and layers. Reject hard constraint failures regardless of total score.

## 6. Verify native artwork and independent output separately

Follow the [main guide](../SKILL.md) to run `native-check` and `native-films` on the selected repoured revision. Use `native-check/2` for inspection records and `native-films/2` for artwork records. Inspection status may be `passed` or `warnings`. The latter requires per-sheet review. Recapture evidence after any input change.

For a PCB-only mounting hole, pass `native-check --path "$MANIFEST" --out "$CHECK" --mechanical H1` or `check_project(client, manifest, check, mechanical=["H1"])`. Repeat the flag for each designator. The physical pads and PCB netlist must have no pin numbers or nets. The receipt records the declarations for repeat checks. Native copper and DRC checks still cover these parts. Declare assembly exclusions separately during film review.

### Pair a PCB mounting hole with the schematic

Pro can still report `Import Changes` when the SDK finds no electrical differences. Inspect the differences in Pro. If a PCB-only mounting hole is missing from the schematic, use its existing device, footprint, designator and Unique ID on both sides. The project must contain a single-part symbol with zero pins and a matching device with `Convert to PCB = yes` and `Add into BOM = no`. All footprint pads must be unnumbered, unconnected, non-plated holes.

Set DIGEST to the index's top-level `sha256` and PAGE to a UUID from `boards[].sheets`. Choose a free symbol anchor on a top-level page without an instance overlay. Coordinates use schematic units of 0.01 inch, Y up. Repeat `--hole REF X Y` for each hole. The command preserves each saved PCB `Channel ID` so Pro can match holes in any input order. Resolve duplicate channel IDs before pairing. Review the preview before applying to a new directory outside the project.

```sh
easyeda-powertoys native-index --path "$MANIFEST"
easyeda-powertoys native-pair-holes --path "$MANIFEST" --digest "$DIGEST" --sheet "$PAGE" --hole H1 320 580
easyeda-powertoys native-pair-holes --path "$MANIFEST" --digest "$DIGEST" --sheet "$PAGE" --hole H1 320 580 --apply "$OUT"
```

Preview runs offline. Apply requires the design extra and HALF_OFFLINE Pro. It changes only the selected schematic file in `project/`, copying missing library definitions from the project. It runs a full native check before publishing the copy and `check.json` together. A failed design check returns exit 3 and keeps the report for diagnosis. If the check passes but Pro reads back a different part binding, the command stops without publishing the copy. Inspect label clearance and resolve any remaining import differences before export. Run subsequent `native-check` commands without `--mechanical H1` for the paired hole. Keep `--mechanical H1` for assembly review.

```python
from easyeda_powertoys import Project
from easyeda_powertoys.delivery import review

def display_preview(manifest, digest, name):
    source = Project.read(manifest)
    edit = source.edit(expected_digest=digest)
    edit.set(source.board().pcb.net(name), "retLine", expected=True, value=False)
    return edit.preview()

def inspect_delivery(manifest, proof, films, dnp, mechanical):
    result = review(manifest, proof, films, dnp=dnp, mechanical=mechanical)
    return result["drills"], result["layers"], result["assembly"]
```

`delivery.verify_bundle` verifies bindings between project, inspection and export. Then inspect manufacturing contents as follows.

1. Compare traces, pads, vias, mask and silkscreen per layer with `artwork.film_geometry`. Use `drill_geometry` for drill diameter, center, slot length and plating class. `CopperBoard.from_report` links solid pours to native `fineness`. Expand outer boundaries by half the line width and shrink internal holes accordingly.
2. Review `copper_missing_mm2` and `copper_extra_mm2` per layer. Calculations include unnumbered pads. Copper registration tolerance is 0.003 mm. Check holes separately. Overlay aligned geometry with `delivery.overlay(before, after)`. Gray indicates shared areas, red removals and blue additions.
3. Merge actual paste apertures first. Use `aperture_map(image, targets)` to check missing and shared openings and area differences. Clipping pad by pad can hide bridges. Verify automatic and manual outline overlap, actual width of zero-width paths, split windows and intended paste reduction. Check silkscreen encroachment on openings.
4. Verify BOM, placement center, origin, side, rotation, part number and exclusions per reference. JLC placement tables use mm. Offline centers use the bounding box of physical pad centers. Compare asymmetric footprints and arbitrary angles against native placement tables.

Standard two-layer projects can use verified native artwork directly without an external job. Supply complete assembly plan JSON to `PLAN`, match `VARIANT` to the plan's `name` and choose a fresh `PRODUCTION` directory outside the project. Decide machine placement, manual installation or omission per reference. Resolve missing parts, exemptions and warnings first.

```sh
ecr export --path "$MANIFEST" --against "$CHECK" --films "$FILMS" \
	--plan "$PLAN" --variant "$VARIANT" --out "$PRODUCTION"
ecr export --path "$MANIFEST" --against "$CHECK" --films "$FILMS" \
	--plan "$PLAN" --variant "$VARIANT" --out "$PRODUCTION" --verify
```

For Pro IPC-2581C, capture with `ecr native-fab` and request `--ipc2581c`. Use fresh directories for each capture method. Multilayer readback is diagnostic only and cannot authorize a two-layer production package.

For independent offline generation, run the commands below. Assign separate fresh directories to each implementation and specify drill options explicitly. Recompute and check outputs independently. Record independent IPC-2581B and Pro Rev C separately. Keep diagnostic output out of production.

```sh
ecr fab --path "$MANIFEST" --board "$BOARD_UUID" --gerbers --drill --out "$PY_FAB"
ecr fab --path "$MANIFEST" --board "$BOARD_UUID" --gerbers --drill --out "$PY_FAB" --verify
easyeda-cruncher-cli fab --path "$MANIFEST" --board "$BOARD_UUID" --gerbers --drill --out "$RS_FAB"
easyeda-cruncher-cli fab --path "$MANIFEST" --board "$BOARD_UUID" --gerbers --drill --out "$RS_FAB" --verify
```

Retain raw readings, scripts, parameters, images and metrics. Rerun from clean inputs and verify design identity, rules, geometry and outputs. Classify results as passed, warning, unverified or blocked. Freeze initial results before opening agreed controls.

## Starting with unplaced components or controlled trace removal

Read the project from a fresh HALF_OFFLINE copy. Use `native.validate_sources(client, project)` to collect Pro's format reports by relative path, including unchanged pages and configuration. Preserve host warnings. On a format failure, inspect `EasyEDAError.diagnostics` for the path and raw result. Stop writing and record the type, ID and field for each missing value. Never guess missing values.

`native.examine(repour=True)` validates all streams before opening the copy. Pass `expected_digest=project.digest` to bind the operation to the reviewed input. Check the saved target and every rebuilt layer with `native.check_refill_identity(project, saved)` before reopening.

Pads parked outside the outline may have no copper after clipping. In this case `check_project` refuses to issue a passing record. Read native DRC and ERC with `native.examine(client, manifest, expected_digest=project.digest)` for the baseline. Repour and reopen independently after placement.

```python
from shapely import Point
from easyeda_powertoys.geometry import FeatureIndex
from easyeda_powertoys.route_checks import check_plan_spacing

def inspect_plan(design, xy_mm, layer, clearance_mm):
    index = FeatureIndex.from_design(design)
    nearby = index.query(Point(*xy_mm), layer, clearance=clearance_mm)
    return nearby, check_plan_spacing(design, clearance_mm)
```

Here design is a board-level Design. Queries preserve input order and include exact contact. Rebuild the index after edits. Holes and mask openings return separately. Check design.keepouts(), via_keepouts() and the outline separately. Planning clearance compares different-net copper envelopes before drilling, clipping and pouring. On real boards use FeatureIndex.from_board(board) to search envelopes including pours and route_checks.check_spacing(board, minimum_mm) to check actual copper after drilling. An unresolved result without comparable objects cannot pass.

## Distinguish changes before and after saving

Use `candidate.changes(base, trial)` before saving. Pro updates the PCB document header on save. Load the original and reopened boards as fresh Design objects and call `candidate.compare_saved(base, reopened_design)`. revision separates changes in client, version and updateTime present on both sides. changes retains primitive, placement, rule and footprint differences. Changes to locked objects or other unauthorized records still raise errors. This comparison grants no write permission and excludes pour caches, schematics and the project manifest. Use `pcb.verify_refill` separately for file protection across repours.

Check outlines with the full trace width. Endpoint-only checks can miss straight segments crossing a notch. The input below is a board-level Design and distances use mm.

```python
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.geometry import edge_conflicts, plan_features

def route_edges(plan, clearance_mm):
    edge = CopperBoard.plan_geometry(plan).edge
    routes = (f for f in plan_features(plan) if f.kind in {"track", "via"})
    return edge_conflicts(routes, edge, clearance=clearance_mm)
```

Results include violation position xy, off-board area outside_mm2 and edge distance distance_mm. Specify factory or project edge clearance explicitly. Internal cutouts participate in the calculation. Check non-plated holes, keepouts, components and actual manufacturing layers separately.

For unplated mounting and connector holes, call
`geometry.npth_conflicts(design, minimum_mm)` with the applicable drill-to-copper
clearance in mm. Use `ref` and `local_id` to distinguish unnumbered holes.
The check covers planned pads, vias and tracks, including contact. Check drilled
pairs, plated holes, actual pours and native DRC separately.

Before routing, use the verified baseline check's `receipt["report"]["ruleSet"]`.
Call `electrical.route_sizes(rules, net)` for track width, via diameter and drill
diameter in mm. Use `electrical.spacing_table(rules, net)["mm"]` for individual
object pairs such as Track and Hole. Missing cells are unresolved. Do not copy
raw board rule fields as diameters. Run `route_checks.plan_size_conflicts(plan, rules)`
before writing. Check spacing and annular rings separately. For independent
reopening, pass `pcb.verify_refill(before, final, saved, receipt["report"])`
with the original pre-repour Project and the raw saved report.

Call geometry.courtyard(plan, ref, layer_id) with the actual project courtyard layer number. Use FeatureIndex for same-side contact and clearance and edge_conflicts for board edges. The interface covers a single closed POLY. Obtain separate mechanical evidence for other footprints. Compare overhanging fixed connectors against originals and retain unresolved mating and 3D constraints.

If power path_details lacks an explicit path, inspect copper and endpoints first. Only for confirmed connectivity inside one pad, estimate separately with measurements.path_through_pad(board, start, end, through=intermediate). Report each segment and the in-pad bridging distance separately. Keep the original unresolved finding. Never use this estimate for differential acceptance.
