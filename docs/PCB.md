# Query PCBs, check rules and preview edits

Use `easyeda-powertoys[design]` for physical geometry. Get the manifest, board UUID, reference and net from the [project index](native.md) and export them as `MANIFEST`, `BOARD`, `REF` and `NET`.

```python
from os import environ
from easyeda_powertoys import Project
from easyeda_powertoys.pcb import PCB

project = Project.read(environ["MANIFEST"])
pcb = PCB(project, environ["BOARD"])
ref, net = environ["REF"], environ["NET"]
snapshot = pcb.inspect(refs=[ref], nets=[net], layers=[1])
rules = pcb.rules(net=net)
print(snapshot, rules)
```

## Trace a query to its source

Disk queries report `live` as false and `is_dirty` as null. Verify project SHA-256, Board and PCB UUIDs. Each source address includes relative filename, document UUID, line, type and native ID. Board instances own properties and pad assignments. Footprint definitions own geometry.

Filter instances by reference and physical pads and board objects by net and layer. Repeated pin numbers retain all matching pads. Inspect definition and assignment addresses, transformed centers, per-layer lands and hole boundaries. Basic queries model outer pads and through holes. Match `POUR` zone boundaries to `POURED` fill caches by native ID. See [stackup and through holes](Stackup.md) for multilayer connectivity.

Coordinates use document-relative mm, Y down and counterclockwise angles. Raw coordinates use mils with Y up. The display canvas origin leaves document coordinates unchanged. Bottom footprints reflect local Y before rotation. Text mirroring has its own flag.

## Rule scope

Pass intersecting region IDs or names to `pcb.rules(net=..., peer=..., regions=...)`. The smallest `ruleOrder` selects the definition with its source. `unresolved` lists equal-priority conflicts, unknown selectors, missing targets and time-based tolerances. Empty `limits_mm` provides definitions only and cannot establish compliance.

In Pro 4.1.128, stored minimum track width 5.905511811023622 corresponds to 0.15 mm. Convert width, spacing and length at 0.0254 mm per unit. Double stored via radii for diameter. Raw values and display units remain available.

Lengths sum straight and arc centerlines on both outer layers, including branches. They exclude pads, delay, vertical via travel and plane shortcuts. Differential gaps cover same-layer parallel straight segments only. Undeclared pairs can be measured but lack a compliance verdict. Compare length groups by planar range or deviation from a specified target. Run native DRC separately.

## Before editing

- `pcb.props([ref], expected_digest=project.digest, set_props=values)` supports `delete`, `show`, `hide` and expected values `expected`. Use `None` to require an absent property. Library links, identity and assembly controls are protected. Duplicate keys, stale values, locks and conflicting actions fail.
- `pcb.place_silk([ref], expected_digest=project.digest, offset_mm=(0, -0.1))` moves visible references. Optional `angle` sets an absolute angle. Preserve font, mirror and layer. `preview()` shows actions in native field names and units.
- Edit single-board projects only. `updates()` rechecks the digest and returns file bytes. `write_copy(destination, client=client)` validates format and writes a new copy. The [workflow CLI](../packages/easyeda_cruncher/README.md) handles reopening and DRC comparison.
- PCB-only edits can break schematic synchronization. Use `easyeda_powertoys.linked.linked_properties(project, refs, expected_digest=project.digest, set_props=values)` for shared properties. Require unique UID and reference matches on both sides. Set, delete and check previous values while each document controls visibility. Inspect `actions` and `schematic_actions` in the preview.

## Rust queries

```sh
cargo run --locked --release -p easyeda-powertoys-core --example saved_design -- "$MANIFEST" "$BOARD"
```

`Project::pcb(board)` returns poses, pads, slots, holes, layers, objects and properties. `Pcb::pads(reference, net, layer)` combines filters. `Pcb::preview_silk(reference, digest, offset_mm, angle_deg)` checks digests and component, layer and record locks for in-memory preview only. `Project::rules(board, net, peer, regions)` returns rules and measurements. See [native design](NativeDesign.md) for candidates and actual fills.

## Compare saved rules

Call `before.compare_rules(after, baseline=approved_digest, final=current_digest)` on two saved PCB views of the same Board and PCB. Keep both folders intact. Inspect `definitions` for raw edits, `failed` for changed effective rules and memberships, and `unresolved` for uncertain selectors. An unused rule edit can change the first list alone. A project approval copies the exact `approval` dictionary from a reviewed finding and adds a nonempty `reason`. Supply the resulting list as `approvals`. A new digest or value invalidates that approval. Supply two bound check paths as `native_checks` to retain native rule sets for comparison. The method never imports rules.
