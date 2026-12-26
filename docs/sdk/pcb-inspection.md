# PCB inspection recipes

Use Python 3.12 with the SDK design and films extras. Keep all geometry in board millimetres with Y down. Layer 1 is top and 2 is bottom. Read inner IDs in physical order from the bound stackup. Choose physical pad keys such as `J1.1#p4` for repeated pin numbers. A simple `J1.1` must identify one land. Keep project files and decisions outside the checkout.

```python
from easyeda_powertoys import Project, delivery, inspection, quality
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.native import read_check

project = Project.read(manifest)
proof = read_check(check, project)
board = CopperBoard.from_project(project, evidence=proof)
inventory = quality.route_inventory(board)
process = inspection.inspect_process(manifest, check, films, profile=profile, variant=variant)
```

Inspect `failed`, `unresolved`, `advisory`, `excluded` and `evaluated` together. A failed measurement takes priority over incomplete evidence. The inventory returns the underlying physical audit plus intervals and via contacts. Its cycles and overlaps need review. The repeated area is length times redundant width, without end caps. Only the manifest-based process call verifies the native bundle. For the lower-level calls record the project and input hashes alongside the measurements. Use `json.dumps(report, default=inspection.encode, allow_nan=False)` for trace records.

## Compare saved rules

Use `before.compare_rules(after, baseline=old_digest, final=new_digest, native_checks=(old_check, new_check))` on two saved PCB views. Pass `region_sets=[["A", "B"]]` for known region intersections. Native checks corroborate base per-net spacing, track and via assignments. Review peer and region settings independently. An approval consists of the exact returned `approval` mapping and a nonempty `reason`. A stale approval cannot cover a new digest. Conflicting evidence remains unresolved.

## Select process rules

This synthetic profile illustrates field names. Replace the example URL, copper weights, service, materials and every limit. Supply a named assembly plan with a `parts` map covering every reference. `inspect_process` validates each fit decision, records the plan digest and compares the full profile including internal cuts and both masks against the project. Use `variant_review` for BOM and paste discrepancies.

```json
{
  "id": "coupon", "vendor": "fixture", "service": "rigid",
  "source": "https://example.org/fixture", "revision": "A", "units": "mm",
  "finish": "test", "mask": "test", "routing": "mill",
  "layers": {"1": {"role": "outer", "oz": 1}, "2": {"role": "outer", "oz": 1}},
  "rules": [
    {"check": "gap", "minimum": 0.25, "relation": "same", "layer": 1},
    {"check": "slot_ratio", "minimum": 2, "plated": true, "layer": 1},
    {"check": "mask_dam", "minimum": 0.1, "layer": 2},
    {"check": "edge", "minimum": 0.2, "process": "mill", "layer": 1}
  ]
}
```

Each rule selects one physical layer and a minimum. Set `uncertainty` in the rule's units to flag marginal results. The 0.003 mm registration tolerance does not define process uncertainty. Set a realistic error budget for arcs, rounded tools, mask registration and tessellation. For an approved exception give `exceptions` an entry with the exact check, layer, objects and reason. Preserve the underlying result.

| Checks | Measurement and required context |
| --- | --- |
| `gap`, `width` | Opposing sections through void or metal on the pre-drill image. Optional `relation` is `same` or `different`. Optional `pair` lists two feature kinds drawn from pad, via, track and pour. Check unmapped features separately. |
| `area`, `angle` | Polygon area in mm² and convex exterior angle in degrees. Small features and intentional tapers require review. |
| `tool`, `finished`, `slot_ratio`, `hole_gap`, `ring`, `hole_copper` | Optional Boolean `plated`. Use `compensation_mm` for the total diameter reduction. Slot ratio uses overall length divided by tool diameter. A retained ring uses the intersection of the film and intended land. Identify omitted inner lands explicitly with `unused` operation IDs. |
| `mask_dam`, `mask_track`, `legend_mask`, `legend_land` | Inspect actual openings, shared windows and printed legend. Review intentional trace entries separately. |
| `edge` | Use process `mill`, `score` or `tab`. Milling defaults to the registered design perimeter including cuts. Pass other boundaries as `sections={"score": [line]}` with board-space Shapely lines. Check panel drawings independently. |

The section search samples opposing polygon edges. Curved or nonparallel necks may need additional CAM sections. Check the film registration and actual process coverage independently. The enabled checks do not change electrical spacing rules or the default export policy.

## Inspect assembly and access

Use the same physical board, masks and fitted parts throughout. The following calls use external drawings and project inputs. The [synthetic recipe](../../examples/pcb_inspection.py) runs without a project. The [mechanical fixtures](../../tests/test_quality_inspection.py) and [access fixtures](../../tests/test_access_review.py) show complete numeric inputs.

```python
mounts = quality.mounting_clearance(board, hardware, masks=masks)
parts = quality.body_clearance(bodies, edges, minimum=body_gap)
thermal = quality.pad_connections(board, requests, window=radius, pairs=passives)
returns = quality.bypass_paths(board, assignments, fitted=fitted, loads=loads)
access = inspection.probe_access(board, targets, masks=masks, tip=tip, shank=shank,
                                 tolerance=alignment, obstacles=obstacles, enclosure=verified_access,
                                 variant=variant["name"])
modes = inspection.programming_paths(board, requirements, fitted=fitted, links=links,
                                      variant=variant["name"], probes=access, connections=design.connections(),
                                      assembly=(project, variant, reviewed_films))
marks = delivery.orientation_review(mark_specs, legend=legend, masks=masks,
                                    placements=placements, cpl=cpl,
                                    tolerance=center_error, angle_tolerance=rotation_error)
returns_and_cables = quality.emc_review(board, signals=signals, transitions=transitions,
                                        perimeters=perimeters, loops=loops, cables=cables,
                                        fitted=fitted)
```

- Key real legend and mask polygons by outer layer. A hardware section selects a hole or `cutout:0`, a layer, diameter or hex across flats, rotation, travel offsets, positional tolerance, optional inner diameter, height and allowed nets. Without hardware the call measures rims only. Use a fixed rotation in degrees or an increasing pair such as `[-15, 15]` for the permitted range. Unknown rotation sweeps all hex corners. Partial sweeps use outer tangents at most one degree apart. Allow for radial overestimation up to `radius * (1 / cos(0.5°) - 1)` when reviewing marginal contact. Check covered copper as well as exposed metal.
- Use actual body polygons. Supply a board-space axis or transform a drawing with center, layer and angle. For confirmed MLCCs include the long axis. Name each score, tab and routed segment individually. Scope exceptions to reference, face and edge.
- Specify each pad, layer and intended thermal gap. Use `electrical.thermal_defaults(rule_set, net, multi=multi, pad=pad_body)` as `defaults` for supported native all-layer copper rules. The helper converts saved pad gaps and widths from mil to mm. Keep layer-specific and plane rules separate. The spoke count can come from explicit pad settings or ranked zone, plane, layer and pad defaults. The measurement uses three contour offsets. Compare two pads with `pairs=[("R1.1", "R1.2", 1)]`. Zero total copper gives no ratio. Area imbalance is advisory.
- Assign load, supply and ground pins, supply net, reference net and target layer. Set `plane` to the fill ID and `anchor` to an independently verified point when multiple regions exist. Use a closed ordered board-space loop only when independently traced. The area describes the XY projection. It cannot establish inductance.
- Supply probe tip and shaft diameters, alignment allowance, target and return terminals, face choices, expected readings and maximum spacing. Include installed bodies and hardware in the obstacles. Review the candidate pair on the actual fixture. If nearby regions overlap the shaft exclusion and no tested center pair fits, check the unresolved result against the fixture geometry.
- Declare each device and mode separately. Use the current EasyEDADesign and match the requirement’s `instance` to the terminal sheet path. Repeated pad numbers require a local pad ID. Each required role names a pin and alternate access paths. Each fitted link must name two distinct pins on its own reference. Recompute probe results after any board, variant, mask or fixture change. The programming check compares the copper and terminal digest and any supplied variant name. Include firmware and reset-state evidence. Use `CopperBoard.from_project` and supply the result of `delivery.review` from the same project as `reviewed_films`. Keep enclosure operation and programming tests separate.
- Bind each polarity template to the package drawing, revision and marked pin. Supply local template, search region and body. Normalize both native placements and supplier CPL to board coordinates, side, pin and angle first. Preserve the supplier zero correction as `offset`. Review hidden, ambiguous or missing marks on actual films and confirm the factory preview.
- Declare both reference region IDs for transitions. Supply the signal layer mapping so that each incident trace can be checked against its selected plane. Use closed perimeters with exclusions in arc-length coordinates. A wrapping exclusion can cross zero. Include connector and load endpoints in `fitted`. Trace cables through each fitted filter’s own pins and the connector return. A geometric report cannot establish EMC compliance.
