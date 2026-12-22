# Agent guide

Choose the scope from the [support contract](support.md). Check local objects, coordinates and save boundaries in the bundled Skill's [candidate and fabrication guide](../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/production.md). Write read-only review reports outside the project.

## Identify the object passed to your script

|Argument|Source|Operations|Result|
|---|---|---|---|
|EasyEDADesign|Load a manifest or read EasyEDAPcb.design|connections, fork, preview, pcb.authorize|Project-wide schematic and board links and candidates|
|EasyEDAPcb|Project pcb entry point|footprints, segments, fab, verify_copy|Objects bound to one board|
|Design|Use read_documents on the selected epcb2 and construct Design|pose, pad, attached, reconnected, via_keepouts|Board records and local geometry candidates|
|CopperBoard|from_project with matching receipt or saved cache only|audit, route and reference copper measurements|See evidence for physical copper sources|

`EasyEDAPcb.design` identifies the whole project. Resolve the PCB member path in the manifest before reading attached primitives. Select the correct board explicitly in multi-board projects. File order is unreliable.

```python
from easyeda_powertoys import Project
from easyeda_powertoys.design import Design


def inspect_placement(manifest, board_id, ref):
    project = Project.read(manifest)
    member = project.board(board_id).pcb.atoms[0].path
    plan = Design(project.streams[member].documents())
    owner, component, definition = plan.parts[ref]
    label = plan.attrs[owner]["Designator"]
    return {
        "source": project.digest,
        "owner": owner,
        "pose_mm_deg": plan.pose(ref),
        "layer": component["layerId"],
        "locked": component["locked"],
        "visible": label["valueVisible"],
        "definition_records": len(definition),
        "incident_ids": sorted(plan.attached(ref)),
    }
```

`plan.parts[ref]` contains the board component ID, component record body and embedded footprint records in that order. Each record has a header and body. Use these for verification. Never modify raw dictionaries directly. Check all consumers of shared footprints first.

Native points in `plan.doc` usually use mils with Y up. For ordinary LINE and ATTR coordinates multiply raw x by 0.0254 and raw y by -0.0254 for board coordinates. POURED uses a different scale. Read it with CopperBoard. High-level pad.center and plan.pose already use board coordinates.

## Submit candidate evidence

1. Record input directory digest, board UUID, variant, fixed parts, DNP and editable references, nets and primitives. Evaluate DNP, locks and fixed status independently.
2. Keep a baseline per candidate. Use the new Design returned by reconnected. Verify each track's net, layer, width, far end and new pad center. Check moving reference labels for owner, font and orientation. Recheck sibling candidates and the original.
3. Deliver repeatable functions and machine-readable diffs. Identify Design or EasyEDADesign inputs and whether each function mutates or forks. Write only allowlisted changes to an independent copy.
4. Label runs without Pro as preview only. With authorization and host access, follow [native operations](../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/native-design.md) for a real refill and a check receipt from a separate session. Verify the checked revision before [film review](application-check.md). Keep sources, coordinates and reproduction commands for every failure.

## Check before placement and during routing

Build `geometry.FeatureIndex.from_design(plan)` from a board Design. Use `query(region, layer, clearance=mm)` to find touching or nearby features. region is a Shapely geometry in board coordinates. Rebuild after each edit. `route_checks.check_plan_spacing(plan, minimum_mm)` locates same-layer trace, via and pad conflicts, including parts parked off-board. Check keepouts, overhang and drills separately. After saving, use `FeatureIndex.from_board(board)` for actual fill envelopes and run [integrated checks](application-check.md). Plans alone cannot establish physical copper.

Use `geometry.edge_conflicts(items, edge, clearance=mm)` with full envelopes for notches, internal cutouts and edge clearance. Select items by primitive type via `geometry.plan_features(plan)`. Get edge from `CopperBoard.plan_geometry(plan).edge`. Compare two board Designs read from disk with `candidate.compare_saved(original, final)`, reporting host document revisions separately. Keep using `candidate.changes` before saving.

Use `geometry.npth_conflicts(plan, minimum_mm)` to locate unplated hole conflicts with tracks, vias and pads per layer. Identify unnumbered holes on one part by ref and local_id. distance uses mm. Apply the board's hole-to-copper rule independently of trace spacing. Always report contact. Check hole spacing, plating, actual fills and native DRC separately.

### Confirm native fabrication rules first

Read rules from the verified native-check/2 receipt for an independent baseline copy. report is the inner payload. Refill readings lack the outer envelope. Check units and radius versus diameter conventions for each source.

```python
from easyeda_powertoys import electrical, route_checks, geometry


def plan_checks(plan, receipt, net):
    rules = receipt["report"]["ruleSet"]
    sizes = electrical.route_sizes(rules, net)
    spacing = electrical.spacing_table(rules, net)["mm"]
    return sizes, route_checks.plan_size_conflicts(plan, rules), spacing["Track"]["Hole"]
```

Look up min, default and max per net for width_mm, diameter_mm and drill_mm. Use native object names for Safe Spacing values in mm. Missing cells provide no limit. The example drill clearance applies only to traces on that net. Use one board-wide threshold only if every object shares it. If region, layer, net pair, class or units are unresolved, return to native checks. Verify annular rings, hole spacing, zones and fabrication output separately.

### Native summaries, receipts and readings

```python
from easyeda_powertoys import Project, native, pcb


def check_saved_copy(client, path, before, saved, output):
    summary, code = native.check_project(client, path, output)
    final = Project.read(path)
    receipt = native.read_check(output, final)
    report = receipt["report"]
    delta = pcb.verify_refill(before, final, saved, report)
    return code, summary, report["drc"], delta
```

before is the Project read before refill, saved the raw refill response and output a fresh file path outside the project. check_project returns only a summary. read_check verifies the complete receipt digest and project identity. Use failure receipts for diagnosis. Exit 3 indicates failure. Pass the full receipt as evidence to CopperBoard.from_project. Use the inner report with compare_connections, verify_refill and verify_reopen.

### Assembly envelopes

Confirm the assembly boundary layer name and number. For a single closed POLY, `geometry.courtyard(plan, ref, layer_id)` returns a Feature transformed for actual pose and bottom mirroring. The envelope uses the stroke centerline and layers identifies the assembly side. Never infer body shape from pads. Obtain separate mechanical evidence for segmented, missing, multiple or open contours.

```python
from easyeda_powertoys import geometry
from easyeda_powertoys.copper import CopperBoard


def assembly_clearance(plan, layer_id, margin_mm):
    parts = [geometry.courtyard(plan, ref, layer_id) for ref in plan.parts]
    index = geometry.FeatureIndex(parts, plan.layers, "plan")
    pairs = [(a.name, b.name, a.geometry.distance(b.geometry))
             for a in parts
             for b in index.query(a.geometry, a.layers[0], clearance=margin_mm)
             if a.name < b.name]
    return pairs, geometry.edge_conflicts(parts, CopperBoard.plan_geometry(plan).edge)
```

Compare connector overhangs individually against baseline. Check height, enclosure, insertion and rework clearance separately.

### Power traces meeting inside one pad

If `measurements.path_details` reports no_explicit_path, check physical copper and native DRC for an open. When two explicit centerlines end at different points on the same pad, specify an intermediate terminal and call `measurements.path_through_pad(board, start, end, through=intermediate)`. All three terminals are string pairs (reference, pin). board needs physical copper evidence and a stackup.

Search both legs separately. Remove virtual links to the intermediate pad center. Count a straight bridge only when one post-drill copper piece covers it on the same layer. With status estimated, legs_mm gives both lengths, bridge_mm the internal span and estimated their sum in mm. Repeated nodes, missing legs, layer changes or void crossings return unresolved with a reason. This estimate cannot determine current distribution, prove connectivity or qualify differential matching.
