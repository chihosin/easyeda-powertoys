# Batch 2. Check assembly geometry and bypass paths

Follow the [landing order](README.md#landing-order-and-dependencies) and [verification procedure](verification.md). Use the actual fitted variant. A DNP decision removes the component body from clearance checks. Its pads, copper, holes, and any paste windows remain physical evidence.

Checked boxes record the software result. The [acceptance record](acceptance.md) maps the original file lists to the consolidated fixtures and shared SDK helpers. Live rows use independent geometry readings as specified in the verification procedure. Outstanding supplier decisions and physical checks remain [separate gates](acceptance.md#remaining-gates).

## B1. Measure fastener clearance on both faces

[Current evidence](acceptance.md#b1) · [Initial run](evidence.md#b1)

- [x] **Base** · Wait for A1 and A6. Reuse confirmed drill axes and finished outer and inner boundaries. Support round openings represented as board cutouts as well as pad holes.
- [x] **Files** · Extend [geometry.py](../../../../src/py/easyeda_powertoys/geometry.py) and [quality.py](../../../../src/py/easyeda_powertoys/quality.py). Update `docs/PCB.md` and Skill `pcb-design.md`.
- [x] **Build** · Take explicit mounting locations, side, head, washer and standoff sections, dimensions, rotation range, position tolerance, and permitted contact nets. Associate a location with one hole ID or a confirmed cutout contour. Report ambiguous holes. Form the worst-case footprint of each contact face over the allowed translations and rotations. Include hex corners and possible travel along slots. Preserve the central void of a washer where guaranteed.
- [x] **Measure** · Query `FeatureIndex` for nearby objects, then intersect the envelope with drilled outer-layer copper and actual mask openings. Report distance, overlap area, nearest points, layer, object ID, net, and whether copper is exposed. Separate allowed chassis connections, covered copper, exposed conflicts, and unknown exposure. Never assume electrical insulation from mask alone. Report unavailable height data separately.
- [x] **Unit** · Extend `tests/test_planning_geometry.py` and add `tests/test_mounting.py`. Use a hexagon 5 mm across flats. Place a signal edge at radius 2.85 mm. Test a corner facing the signal, a fixed flat, unknown rotation, an offset washer, slotted travel, top versus bottom hardware, and an allowed chassis land next to a signal. Include missing mask data and duplicate hole identities.
- [ ] **Live** · Run `python -IB examples/orbit.py "$OUT/orbit"` with a fresh path. Use `orbit/source/orbit.eprj3` below `OUT`. Independently measure the four circular openings. Then verify one authorized hardware stack against its dimension drawing and the registered outer films. Overlay the worst-case envelope on both sides.
- [x] **Performance** · Measure trunk `FeatureIndex.from_board` plus `query` first under P1. Double mounting locations and corresponding local geometry for the enabled check. Count evaluated sides and hardware pieces.
- [x] **Accept** · The hex corner radius is `5 / sqrt(3)` mm. Only rotations that reach the signal cause overlap. A permitted land never hides an adjacent conflicting net. Orbit reproduces nominal rim-to-copper distances of 1.2723 mm on top and 0.1423 mm below within 0.001 mm. Without a hardware specification, Orbit yields distances only.

## B2. Check fitted bodies and ceramic capacitor orientation near board edges

[Current evidence](acceptance.md#b2) · [Initial run](evidence.md#b2)

- [x] **Base** · Wait for A6. Use identified profile sections and supplied depaneling lines. Keep component stress checks separate from copper-to-edge rules.
- [x] **Files** · Use `geometry.py` and `quality.py`. Reuse transforms from `design.py` and fitted parts from [assembly.py](../../../../src/py/easyeda_powertoys/assembly.py). Update `docs/PCB.md` and Skill `quality.md`.
- [x] **Build** · Examine every fitted component, including fixed and unmoved parts. Accept verified body polygons or an explicit package drawing with a datum. Transform the outline and long axis once for rotation and side. Label courtyards or footprint bounds as estimates. Never infer body acceptance from the anchor, pads, or silk alone.
- [x] **Measure** · Find the closest points on each applicable routed edge, score, or breakaway tab. Record actual body clearance and overhang. Classify multilayer ceramic capacitors using confirmed part data. Compute the acute angle between the long axis and the local tangent. For corners keep both candidates. Record missing part type, ambiguous axis, and unknown panel boundaries. Apply documented exceptions per reference, side, and edge.
- [x] **Unit** · Extend `tests/test_design_planning.py` and `tests/test_planning_geometry.py`. Use a 2.50 mm test threshold with body gaps of 2.49, 2.50, and 2.51 mm and an anchor farther inland. Test parallel, perpendicular, square, mirrored, rotated, and missing outlines. Include a curved boundary, a corner, a DNP capacitor, and an edge connector whose exception covers only one edge.
- [ ] **Live** · Compare the installed result with a dimensioned assembly drawing. Inspect an edge connector and a confirmed ceramic capacitor on a panel drawing. Rotate only the capacitor in a separate fixture while preserving its nearest body gap. Verify the angle change independently.
- [x] **Performance** · Measure trunk `geometry.edge_conflicts` first under P1 using fixed envelopes. Double the fitted bodies and nearby edge sections for the enabled check. Reconcile classified, omitted, and unknown references.
- [x] **Accept** · The first gap violates the minimum and the next two satisfy it. Parallel and perpendicular axes report 0° and 90°. Score orientation is advisory unless a sourced rule specifies otherwise. An approved connector exception leaves all other edges and copper checks active. Missing body evidence remains incomplete.

## B3. Inspect thermal reliefs and local copper imbalance after refill

[Current evidence](acceptance.md#b3) · [Initial run](evidence.md#b3)

- [x] **Base** · Wait for A4. Use the registered pre-drill film and matching post-drill copper. Require the selected soldering process and component population.
- [x] **Files** · Extend [electrical.py](../../../../src/py/easyeda_powertoys/electrical.py) and `quality.py`. Read pad overrides handled by `land_edit.py` without invoking edits. Update `docs/NativeDesign.md` and Skill `quality.md`.
- [x] **Build** · Resolve zone and plane defaults, layer-specific settings, and pad overrides separately. For each relevant land, examine connected metal in a band outside the true pad contour. Use the intended thermal gap and geometric precision to place multiple offset contours. Track continuous connections through the band into the correct fill. Separate traces from spoke candidates using source records. Measure actual spoke count, narrowest width, and clear sectors.
- [x] **Classify** · Report solid, relieved, isolated, or ambiguous attachment per pad and layer. Track vias, exposed pads, and high-current exceptions separately. For a fitted two-terminal passive, compare connected copper area in identical local windows after subtracting the land and holes. Include track widths, nearby connected via counts, and connected plane layers. Return both areas and `abs(a - b) / (a + b)` when the denominator is positive. Leave window size, ranking, and review thresholds to the project.
- [x] **Unit** · Extend `tests/test_pour_rules.py`, `tests/test_land_edit.py`, and `tests/sdk_parity/metrics/test_quality.py`. Include a four-spoke pad, a missing spoke, a trace across the clearance, solid copper, a plated pad with different internal layers, and conflicting defaults. Compare equal windows, a 3-to-1 area ratio, zero area, a DNP part, and unrelated copper inside the window.
- [ ] **Live** · Repour and reopen a copy with a hand-soldered through pin, a deliberate solid connection, and a small passive. Trace each attachment on its Gerber layer. Compare two independent window area measurements and record the area tolerance before the run.
- [x] **Performance** · Measure trunk `CopperBoard.conductors` and `measurements.metal` first under P2. Double separated pad and pour groups for the enabled check. Verify layer and terminal counts.
- [x] **Accept** · Four actual spokes become three after the controlled removal. The intended rule alone cannot establish four. Equal areas give 0 and the 3-to-1 fixture gives 0.5. Zero total area remains unresolved. Separate proven connection violations from tombstoning risk. Never claim a solder temperature, yield, or reflow prediction.

## B4. Find the first reachable return via for each bypass capacitor

[Current evidence](acceptance.md#b4) · [Initial run](evidence.md#b4)

- [x] **Base** · Wait for A8. Reuse per-layer drilled contacts and wall transitions. Keep the existing `quality.decoupling` center-distance fields and behavior available.
- [x] **Files** · Extend [measurements.py](../../../../src/py/easyeda_powertoys/measurements.py) and `quality.py`. Update `docs/Stackup.md` and Skill `quality.md`.
- [x] **Build** · Take explicit assignments of supply domain, load pin, capacitor terminals, return net, and target reference layer. Accept local pad IDs for repeated pins. Verify fit, polarity of the assignment, net membership, and stackup. Return one row per assignment. Report unassigned loads and ambiguous alternatives without selecting the nearest capacitor automatically.
- [x] **Trace** · Use `path_details` for the explicit supply path. Starting at the capacitor ground land, stay on its physical layer until the first transition. Traverse connected traces and pads. Rank reachable vias by explicit routed length. Record ties, pad links, layer changes, retained rings, and contact with the intended connected reference. Distinguish same-layer plane contact, distributed plane paths, and no connection. A contact through a remote plane cannot prove a local exit.
- [x] **Measure** · Keep nearest Euclidean distance, first reachable via, and route length separate. If the project supplies a complete ordered loop including the return to the load, report its projected polygon area and projection plane. Reject self-intersections or missing segments for the area calculation. Keep unmeasurable lengths and areas out of numeric rankings. Provide the underlying values for project sorting.
- [x] **Unit** · Extend `tests/sdk_parity/metrics/test_quality.py` and `tests/sdk_parity/metrics/test_sdk11_metrics.py`. Put the ground pad at (2, 2), a nearby via at (2.5, 2), and a via reached by a vertical trace at (2, 5). Both join the same bottom plane. Test a nearer connected via, a wrong plane, an unused inner ring, a split reference, a plane-only path, two equal exits, and a 2 × 3 mm rectangular loop.
- [ ] **Live** · On a repoured multilayer copy, follow one load and capacitor through each physical layer to the intended plane. Compare the first via and explicit length against an independently marked route. Repeat with a known alternate connection. Verify that unresolved plane travel is visible.
- [x] **Performance** · Measure trunk `decoupling` and `path_details` first under P1. Double independent load groups for the enabled check. Include graph construction and every requested result. Check evaluated assignments against input.
- [x] **Accept** · The nearest via stays 0.50 mm away. The first local transition is 3.00 mm along the specified trace. A directly connected nearer control changes that transition. The complete loop reports 6 mm². An unknown return gives no loop area or inferred inductance. Each reachable exit has layer and object evidence.

Close with [batch B acceptance](verification.md#batch-acceptance).
