# Two-layer design and independent verification in Pro

Start with a complete, closed, local single-board `.eprj3` project. Keep placement constraints, net roles, search bounds, exceptions and acceptance thresholds in project scripts. Save input digests and parameters per run. The [planning recipes](../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/planning.md) produce independent Design candidates using joint discrete placement, multilayer A*, differential trunks and escapes, return protection and power regions. After refill, run [application checks](sdk/application-check.md) on complete routes, courtyards, copper and films. Native design needs no external router. Archive checks and legacy routing jobs retain separate workflows.

Install `easyeda-powertoys[design,films]` for Python 3.12 through 3.14. See the [root instructions](../README.md) for source development. Use the matching desktop bridge and `HALF_OFFLINE` mode with Pro. Format observations here cover the 4.1.128 series. See the [bundled Skill](../src/py/easyeda_powertoys/skills/easyeda-powertoys/SKILL.md) and [iteration example](../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/native-design.md).

## 1. Freeze the baseline

Before placement, [confirm or import the user's layout rules](../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/layout-rules.md). The [profile example](../examples/README.md#reuse-layout-rules-before-placement) compares defaults in mil and verifies the selected rules on a fresh copy. Use that copy as the baseline for subsequent searches.

`MANIFEST` points to the manifest. This read-only example hashes the manifest, PCB, footprints, schematics and configuration together. Record board and PCB identities before choosing movable references, editable nets and primitives.

```python
from os import environ
from easyeda_powertoys import Project
from easyeda_powertoys.design import Design, outline
from easyeda_powertoys.copper import CopperBoard

project = Project.read(environ["MANIFEST"])
pcb = project.board().pcb
docs = project.streams[pcb.atoms[0].path].documents()
board = Design(docs)
print(project.digest, pcb.uuid, len(board.parts), len(board.pads()))
print(outline(board.doc))
planned = CopperBoard.plan_geometry(board)
```

`native.read_documents` reads native record streams directly. `Design` provides queries including `attrs`, `nets`, `pose`, `pads` and `keepouts`. `native.examine` captures Pro sheets, rules, board and stackup. Check pin and pad groups with `native.compare_connections`, then review NC, DNP, differential polarity and length groups separately. For display-only changes use the [NET.retLine preview](native.md).

### Coordinate conventions and limits

- Design APIs use document-relative mm, Y down and counterclockwise angles. Raw Pro coordinates usually use mils with Y up. Native fill contours use 0.01 inch units. Convert the origin first for canvas-relative snapshots.
- Coverage includes both sides, copper layers 1 and 2, polygonal, elliptical, oblong and square-cornered rectangular pads, round through vias, slots, straight and curved outlines, polygonal keepouts, straight and arc tracks and solid pours. Pads have their own local rotations.
- Verify blind and buried vias, offset pad stacks, arbitrary copper text and graphics, hatched pours and missing geometry separately. Opening envelopes use the larger explicit mask expansion across both sides, defaulting to zero. Measure each side on actual films. Pad spacing alone cannot establish body clearance.

## 2. Build candidates in memory

Restart each candidate from the original records. Never share mutable documents across candidates. After edits to routing, outline, parts or pours, old fills cannot establish new plane coverage.

| Operation | API and conditions |
|---|---|
| Place parts | On an unrouted input, solve the pose with `pose_for_pad(ref, pin, target, angle)` and call `place(poses, movable=...)`. Ambiguous pads are rejected. Remove associated copper before `flip` or `relocate`. Preserve fixed parts |
| Edit silk | `silkscreen` edits visible ATTR or STRING by primitive ID. `fabrication.silk_path` edits board or footprint-local POLY. Preserve layer and mirroring |
| Adjust fabrication | Confirm native format and units. `fabrication.process_value` edits an existing scalar by type, ID, key or index path and expected old value. `edit_pad` handles size, symmetric mask and paste expansion, direct connections, thermal relief, isolation and spokes. `paste_contours` handles selected zero-width paste outlines |
| Route and pour | `trace` accepts points in mm and physical `REF.PIN` and checks net and layer ownership. `arc` creates arcs. Retain IDs from `trace`, `via`, `pour` and `prohibit` |
| Limit removal | Supply exact IDs and `allowed_nets` to `remove_routes` and `remove_areas`. Keepout removal also requires `allowed_keepouts` |
| Preflight | `CopperBoard.plan_geometry` covers pads, tracks, vias and boundaries before refill. `geometry.stroke` and `envelope` provide lines and swept areas |

## 3. Publish a copy, refill and reopen

Inspect `candidate.changes(before, after)` first. Call `candidate.save_candidate(client, manifest, destination, board, expected_digest=project.digest, movable=..., footprint_refs=..., process_ids=...)` with the baseline digest and a new sibling destination. Specify fabrication primitives with `(kind, native_id)`. List all consumers when modifying shared footprints. The function rechecks source constraints, synchronizes matching embedded libraries and validates changed files. The candidate gets a new manifest name. Originals and existing candidates remain intact.

For a board-level `Design` with active pour boundaries, use a fresh directory for native verification. This also handles orphaned POURED records left before you added the first boundary.

```python
from easyeda_powertoys.candidate import save_candidate
from easyeda_powertoys.native import verify_refill_bundle

with client.task() as task:
    path = save_candidate(
        task, manifest, destination, board,
        expected_digest=project.digest, repour=True,
    )
receipt = verify_refill_bundle(destination, expected_digest=project.digest)
```

The default save rejects stale copper. With `repour=True`, the SDK clears cached fills only in the staged copy, checks geometry and rebuilds copper in `project/`. On Pro 4.1.140 it verifies the owned `HALF_OFFLINE` session for the save and a separate one for readback. The desktop can stay `ONLINE`. Legacy clients need a connected `HALF_OFFLINE` bridge. An unverified session blocks the success receipt. Check `failure.json` if staging has started.

Call `native.examine(client, manifest, repour=True)` on the controlled copy. Refill layers containing zones in physical order and save. Close and reread from disk before running these commands independently. Point `MANIFEST` to the candidate manifest and `CLIENT` to Pro. Choose a new file `CHECK` and directory `FILMS` outside the project.

```sh
.venv/bin/easyeda-powertoys --client "$CLIENT" doctor --native-only
.venv/bin/easyeda-powertoys --client "$CLIENT" native-check --path "$MANIFEST" --out "$CHECK"
.venv/bin/easyeda-powertoys --client "$CLIENT" native-films --path "$MANIFEST" --against "$CHECK" --out "$FILMS"
```

Read the diagnostic separately. `doctor --native-only` exits 1 for `disconnected` or `version_mismatch`, reports `mode: null` and skips mode and API queries that could start a service. Stop on a version mismatch. When disconnected on Pro 4.1.140, run the required one-shot check directly. Do not poll Pro to verify shutdown.

Use a closed local copy. On Pro with `open --mode` and `mode query --session` (tested on 4.1.140), `native-check` and `native-films` each request a new headless `HALF_OFFLINE` session. The SDK checks the live session ID, path, ownership and mode before and after the native operation. The global mode shown by `doctor` can remain `ONLINE`. Neither command switches modes or reuses an existing project window.

A wrong or unverifiable session mode stops the operation with `INVALID_MODE`. A project, Board or PCB that differs from the check receipt gives `TARGET_MISMATCH`. Never switch the global mode to retry. On legacy Pro with only a shared mode (including 4.1.128), the bridge must already be connected in `HALF_OFFLINE`. Other editing commands keep their own preflight requirements.

`native-check` returns 3 for failed design checks. Review ERC warnings on every sheet even on exit 0. Export only against a current passing receipt. `CopperBoard.from_report` checks actual copper against disk. `copper.reopen_delta` compares sessions, design identity, rules, native results and symmetric difference area per fill. Use old readings without digests only for geometry studies. Recapture before formal export.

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

## 4. Measure physical connections

- `measurements.trace_path` splits crossings, T-junctions and vias and includes links to pad centers and caller-specified via lengths. Missing explicit paths return `None`. `geometry.path_traces` selects planar physical subsegments, excluding virtual links and barrels. Stop if width is ambiguous.
- `geometry.track_details` reports length, direction, short segments and endpoint angles. `parallel_sections` returns same-layer projection intervals and edge gaps. Merge overlapping intervals per layer before summing. Arc approximations have maximum chord error 0.000254 mm. Recheck marginal clearances.
- `geometry.features` exposes pad, track, via, drill, mask and fill envelopes. Filter by kind, layer and net. `conflicts` computes nearest points, distance and overlap. `measurements.metal` subtracts holes from merged metal. `geometry.reference_coverage` returns missing polygons, swept area and uncovered centerlines. Record exclusions explicitly. See [reference layer checks](Stackup.md).
- `CopperBoard.audit` reports shorts, opens, unsupported endpoints and islands. The 0.003 mm endpoint tolerance can hide short same-net remnants inside pads or planes. Nearest spacing searches stop at 0.5 mm. Use `measurements.manufacturing_gaps` for minimum hole, opening, edge and via-drill-to-opening gaps.

## 5. Compare native films

`native.export_native` captures the raw Gerber and drill ZIP, BOM and placement CSV. `delivery.verify_bundle` checks project, inspection and original files. `delivery.review` measures differences using DNP and mechanical sets. Digests detect revision mismatches and accidental edits. Anyone with write access to all evidence can recompute them.

Align fabrication origins first. Raw solid-fill contours represent boundary stroke centerlines. `CopperBoard.actual_pours` restores half the saved pour precision on either side, including voids. Explicit lines use their own width. Without a precision argument `poured_shapes` uses raw contours only. Include unnumbered pads in pre-drill copper. Inspect excess and missing copper separately with 0.003 mm registration tolerance.

`artwork.film_geometry` processes dark and clear shapes in order and returns board coordinates in mm with Y down for both faces. Gerber rectangle macros use counterclockwise Y-up angles. Gerbonara supplies radians. Rotate about each rectangle center, compose polarities, then reflect the whole image once in Y. Mirror separately for bottom viewing. Default arc error is 0.001 mm. `drill_geometry` reads drill and slot extents. `aperture_map` checks shared openings, missing and excess areas. Keep parser warnings such as drill header G90 placement and verify units and origin. Check cutouts, tenting, silk over openings, shared stencil apertures and fitted parts separately. Raw capture ignores variants. See [verified fabrication packages](Fabrication.md).

## Diagnose repeated copper

`CopperBoard.audit_findings()` groups coincident open endpoints by net, layer and location. Its object list retains duplicate primitive IDs. A second line pointing back over the incoming line supplies no exit. An outgoing branch, connected land, plated wall or filled copper can close the endpoint. The lightweight session scan retains its own native tolerance and unsupported-layer diagnostics.

Use `quality.route_inventory(board, nets=...)` to review overlapping intervals, terminal branches, cycles and via contacts. Check the original net connections before considering edits. The inventory never deletes objects. [Inspection and production](Fabrication.md#inspect-an-order-against-a-process-profile) apply the same six physical failure categories.

Inspection reports receipt evidence under `native.copper.*` and fresh geometry under `copper.*`. A missing receipt key keeps the review incomplete even when a fresh measurement is clear. A proven failure in either source takes precedence. Capture a new native check and matching films after correcting the cause.
