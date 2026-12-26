# Generate PCB candidates locally

Install `easyeda-powertoys[design]`. The functions below accept `easyeda_powertoys.design.Design` built from the selected PCB's native document. Input placements, copper and IDs stay unchanged. Continue with each result's `.design`. Use absolute board coordinates and lengths in mm and native numeric layer IDs. Example values apply only to the example.

## Constraints and sequence

Complete [rule selection and confirmation](layout-rules.md) before generating a pose grid. Use the approved baseline and its effective rules to size channel reservations for `optimize_placement`. Keep assembly courtyard spacing separate from electrical clearance. If a process or rule change affects a reservation, recalculate it and recheck placement feasibility before continuing.

Derive candidates independently from the same digest. Read original rules, outline, fixed components, locks and keepouts first. List IDs and nets authorized for removal. Before moving components, remove only authorized connected traces. Reject moves of footprints with their own keepouts. Budget candidate combinations, search nodes and layer transitions. On search failure, record the cause and retry another placement or channel while preserving clearance and process limits.

1. Specify displacement relative to the current anchor and absolute angle with `pose_grid`. Use `optimize_placement` to minimize weighted pad distances and anchor displacement costs over discrete combinations. Check closed same-side courtyards, board edges, keepouts and reservations. Input order breaks ties. Excess combinations fail before enumeration. Record `original_score`, `score`, `evaluated` and `feasible`. Check package bodies, pad spacing, polarity and assembly separately.
2. Route constrained paths such as differential pairs and RF first, then compute reference layer reservations. Order escape segments in the direction of travel. For a centerline along positive X, the first trace lies on the smaller Y side. Trunk and supplied escape segments share a width. Draw narrow escapes separately and explain why. Abandon branches with failed offsets, crossings, obstacle collisions or excessive specified local skew.
3. `return_corridors` projects all selected segments, branches and end caps at full width plus margin onto explicit reference layers. Recompute after every route change. Merge the resulting layer-indexed polygon snapshot with project keepouts as needed and pass it to `reserved`. Check ground vias and return continuity separately at transitions.
4. `route` runs eight-direction A* between pads and connects the final segment exactly to off-grid endpoints. Per layer, it tries one or two horizontal, vertical or 45° segments, accepting simplification only when obstacle checks pass and combined length and bend cost does not increase. The grid starts at the first pad. Express bend and transition costs as equivalent lengths. Ordinary through-via search requires both `via=ViaSpec(outer_diameter, drill_diameter)` and `max_vias>0`. Check entire segments and all crossed layers. Avoid reservations and foreign copper. Search and simplification reject new acute joins with existing traces on the same net and layer, including joins between grid points. Update candidates after each trace and review duplicates, reversals and short segments. Preserve original VIA rules because the host may drop this flag.
5. `stitch_return` searches eight rays from a reference pad for available via positions and generates short connections. `power_pour` merges trunks and branches of differing widths and clips against board shape, pour exclusions and reservations. Use native pour order, smaller numbers first. Reject split boundaries, holes and loss of same-net anchors. Verify actual clearance, area and connectivity after native repouring.

## Runnable recipe

Supply an example board with relevant routing removed. Below, A and B belong to P, C and D to N, E and F to G. All use pin 1 and top pads. Choose functions, layer order and parameters according to real topology. Never apply example rules directly to production boards.

```python
from easyeda_powertoys import planning as plan
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.quality import pad_notches, routing_profile

def compare(source):
    choices = plan.pose_grid(source, "E", dx=[0, 0.5], dy=[0], angles=[0, 90])
    placed = plan.optimize_placement(
        source, {"E": choices}, movable={"E"}, links=[("E.1", "F.1", 1)],
        courtyard_layer=76, spacing=0.1, edge=0.25, max_combinations=20,
    )
    pair = plan.differential_route(
        placed.design, ("P", "N"), [(3, 4.5), (9, 4.5)],
        layer=1, width=0.2, gap=0.8, clearance=0.1, edge=0.15,
        leads=(["A.1"], ["C.1"]), tails=(["B.1"], ["D.1"]), max_skew=0.2,
    )
    keep = plan.return_corridors(
        pair.design, ["P", "N"], reference_layers={1: 2}, margin=0.25,
    )
    branch = plan.route(
        pair.design, "E.1", "F.1", layers=(1, 2), width=0.2, step=0.25,
        clearance=0.1, edge=0.15, bend_cost=0.2, via_cost=2,
        via=plan.ViaSpec(0.5, 0.25), max_vias=1, max_nodes=5000, reserved=keep,
    )
    stitch = plan.stitch_return(
        branch.design, "E.1", reference="G", layer=1,
        via=plan.ViaSpec(0.5, 0.25), width=0.2, clearance=0.1, edge=0.15,
        step=0.1, steps=12, reserved=keep,
    )
    geometry = CopperBoard.plan_geometry(stitch.design)
    for hit in pad_notches(geometry)["preview"]:
        print("Review pad entry before pouring", hit)
    if hits := routing_profile(geometry.traces, shorter_than=0)["acute_junctions"]:
        raise ValueError(f"Review acute junctions before pouring: {hits}")
    return plan.power_pour(
        stitch.design, "G", 1, [(1.2, ["E.1", "F.1"])],
        name="feed", order=1, fineness=0.1, edge=0.25, reserved=keep,
    )
```

## Save and evaluate

Check `candidate.changes`, `route_checks.check_plan_spacing`, `route_checks.plan_size_conflicts` and `Design.via_keepouts()`. Reservations constrain only new geometry accepting that parameter. Recheck existing copper, thermal reliefs, return detours and native keepouts. Candidate pour `boundary_mm2` measures only the boundary. Differential `skew_mm` measures only the current generated section. Remeasure complete endpoints for final review.

Follow [saving and independent reopening](native-design.md) to obtain copper and artwork evidence for the same project. Apply identical thresholds to every candidate per [acceptance checks](quality.md). Record failures and evidence gaps. Local search alone cannot establish global optimality, correct impedance, current capacity or production readiness.
