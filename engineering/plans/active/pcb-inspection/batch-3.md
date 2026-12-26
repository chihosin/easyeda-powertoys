# Batch 3. Verify access, orientation, and EMC evidence

Use the [dependency table](README.md#landing-order-and-dependencies) and [verification procedure](verification.md). Keep the product assumptions in a project script. Run each check against the specified assembly population and enclosure state. Record which conclusions still require a bench, production preview, or emissions test.

Checked boxes record the software result. The [acceptance record](acceptance.md) maps the original file lists to the consolidated fixtures and shared SDK helpers. Live rows use independent geometry readings as specified in the verification procedure. Outstanding supplier decisions and physical checks remain [separate gates](acceptance.md#remaining-gates).

## C1. Locate usable probe points and accessible ground returns

[Current evidence](acceptance.md#c1) · [Initial run](evidence.md#c1)

- [x] **Base** · Wait for A8, B1, and B2. Use drilled connectivity, registered openings, and the fitted component and hardware envelopes.
- [x] **Files** · Extend [geometry.py](../../../../src/py/easyeda_powertoys/geometry.py) and [inspection.py](../../../../src/py/easyeda_powertoys/inspection.py). Update `docs/PCB.md` and Skill `pcb-design.md`.
- [x] **Build** · Accept required signal and rail identities, purpose, allowed sides, probe tip and shank sizes, placement tolerance, minimum clear contact, return net, and maximum ground distance. Preserve project-supplied expected readings and operating conditions. Treat unknown readings as missing data.
- [x] **Measure** · Intersect exposed mask windows with connected, drilled metal. Subtract holes, installed bodies, hardware, and inaccessible areas. Shrink each remaining contact patch by the tip radius and alignment allowance. Check approach clearance for the shaft. Flag missing height or enclosure evidence. Include bare pads and qualified exposed vias regardless of reference prefix.
- [x] **Pair** · Require an electrically connected, reachable ground contact on the allowed face. Check both probe bodies together. Report candidate coordinates, usable area, return distance, conflicting objects, and one reason for each uncovered target. Keep shared pads and one physical contact serving multiple roles visible.
- [x] **Unit** · Add `tests/test_probe_access.py` and extend `tests/test_artwork.py`. Include an exposed pad, a tented via, an annulus too small for the tip, a fitted obstruction, a DNP alternative, an unreachable return on the other face, an isolated ground island, a shared opening, and a shaft collision despite adequate tip area.
- [ ] **Live** · Overlay results on both mask and assembly views of a reviewed copy. Verify one probe pair with an independent fixture drawing or physical probe. Change one population or enclosure condition. Confirm access changes without modifying the copper or test requirements.
- [x] **Performance** · Measure trunk mask extraction and `FeatureIndex.query` first under P2. Double target groups with fixed local probe density for the enabled check. Verify the requested target and candidate counts.
- [x] **Accept** · Every required net has a feasible signal and return pair, a proven obstruction, or an explicit evidence gap. Coordinates fall inside the permitted region. The tented via and isolated ground never satisfy coverage. Reports distinguish geometric access from physical test completion.

## C2. Check initial programming, normal updates, and recovery separately

[Current evidence](acceptance.md#c2) · [Initial run](evidence.md#c2)

- [x] **Base** · Wait for C1 and A8. Preserve sheet occurrences, physical pad IDs, and fitted alternatives. Reuse [connection lookup](../../../../examples/inspect_project.py) and existing assembly decisions.
- [x] **Files** · Extend `inspection.py`. Use [assembly.py](../../../../src/py/easyeda_powertoys/assembly.py), `EasyEDADesign.connections`, and `delivery.variant_review`. Update `docs/Assembly.md` and Skill `pcb-design.md`.
- [x] **Build** · Accept one project-defined requirement per device, mode, and variant. Include required pins, supply and ground, reset, boot straps, allowed access methods, enclosure state, and alternate paths. Explicitly identify alternatives that satisfy the same role. Keep expected logic states and firmware assumptions separate from observed routing.
- [x] **Trace** · Resolve schematic terminals to pads and drilled components. Cross a part only through an explicitly modeled fitted link or allowed switch state. Preserve both sides of DNP jumpers. Validate access through C1 or a declared connector with insertion clearance. Distinguish a physically present cable route from a functioning update mechanism.
- [x] **Reconcile** · Use `apply_variant`, `bom_rows`, `placement_rows`, and `variant_review` for each option. Confirm DNP omissions, manual parts, and non-SMT paste. Record an option's purpose, suggested initial value, and sourced limits in the project. Recalculate stated totals such as parallel capacitance only where the topology and values are known.
- [x] **Unit** · Add `tests/test_programming_paths.py`. Extend `tests/sdk_parity/test_sdk06_connections.py`, `tests/test_assembly.py`, and `tests/test_installed_inspection.py`. Model first-load debug pads, an enclosed USB update, and a boot strap reachable during reset. Omit a zero-ohm link, swap two pads, remove ground, repeat a sheet, hide the button, and add an optional capacitor above a supplied total limit.
- [ ] **Live** · On two approved variants compare the pin and link inventory with the schematic, BOM, placement file, paste map, and fixture drawing. Exercise open and closed enclosure assumptions. Record any existing independent programming evidence. No flashing, update interruption, or device erase is part of this software check.
- [x] **Performance** · Measure trunk `connections` and `apply_variant` first under P1. Double independent device and mode groups. Count unique device, variant, mode, and required pin combinations.
- [x] **Accept** · Removing the fitted link breaks only the modes that need it. A normal update cannot cover a missing recovery path. A closed-case obstruction is reported by reference and role. Missing firmware or boot-state proof remains unresolved. Optional population conflicts appear beside the affected variant.

## C3. Compare real orientation marks with the fitted part and placement file

[Current evidence](acceptance.md#c3) · [Initial run](evidence.md#c3)

- [x] **Base** · Wait for B2 and its mask and legend inputs. Use verified body geometry. Keep [virtual markers](../../../../src/py/easyeda_powertoys/fab/virtual.py) separate from ink present in the exported film.
- [x] **Files** · Extend [artwork.py](../../../../src/py/easyeda_powertoys/artwork.py) and [delivery.py](../../../../src/py/easyeda_powertoys/delivery.py). Check `assembly_tables.py` for current coordinate conventions. Update `docs/Assembly.md` and Skill `production.md`.
- [x] **Build** · Require the exact part and package, role of the marked terminal, drawing revision, permitted marker regions or templates, and any supplier zero-angle correction. Cover pin 1 on ICs and connectors, cathodes on LEDs and diodes, and positive terminals on polarized capacitors. Keep electrical consequence and risk ranking project-specific.
- [x] **Measure** · Transform the expected marker region and body to the physical viewing side. Locate qualifying marks in the real legend. Check clearance from openings and remaining visibility outside the fitted body. Compare the reference, side, center, pin direction, and normalized angle with native placements and the target CPL. Retain supplier offsets separately. Never infer polarity from an arbitrary nearby dot.
- [x] **Unit** · Extend `tests/test_artwork.py`, `tests/test_manufacturing.py`, and `tests/test_assembly.py`. Cover a visible dot, hidden mark, reversed cathode, two plausible dots, artwork with only a virtual mark, 180° symmetric misplacement, 90° vendor offset, 360° equivalence, mirrored bottom placement, missing reference data, and a DNP device.
- [ ] **Live** · Compare an asymmetric part on each side with the vendor drawing, native film, and independently parsed CPL. Review an available factory preview locally. Record missing preview entries and supplier orientation uncertainty. Do not upload files or submit an order.
- [x] **Performance** · Measure trunk `delivery.review` first under P2. Double independent fitted marker regions for the enabled check. Verify examined references and separate face counts.
- [x] **Accept** · Report wrong, hidden, missing, and ambiguous marks separately. A known offset resolves only the matching part and revision. A symmetric body cannot hide a reversed pin assignment. A visible virtual marker alone never passes. Keep factory preview confirmation separate from software evidence.

## C4. Locate missing return transitions and other EMC risks

[Current evidence](acceptance.md#c4) · [Initial run](evidence.md#c4)

- [x] **Base** · Wait for B4 and A6. Use verified layer order, actual return connectivity, and boundary sections. Select fast signals, reference nets, switching states, and external ports in the project.
- [x] **Files** · Extend [measurements.py](../../../../src/py/easyeda_powertoys/measurements.py) and [quality.py](../../../../src/py/easyeda_powertoys/quality.py). Reuse `geometry.reference_details` and `reference_obstacles`. Update `docs/Stackup.md` and Skill `quality.md`.
- [x] **Build** · For each selected trace, retain existing full-width coverage and gap locations. At every layer change, identify the incident reference conductors. Search for a reachable stitching via that connects both intended regions. Report the signal via, reference layers, nearest valid return distance, rejected candidates, and reason. A change of reference net requires an explicit transfer path. Missing component models leave that path unresolved.
- [x] **Perimeter** · Project qualifying ground vias within a supplied edge band onto ordered perimeter segments. Measure arc distance, including the last-to-first interval. Handle disjoint perimeters, corners, and duplicate projections. Split at declared exclusions such as antenna keepouts. Treat each remaining open interval's endpoints as boundaries. With no eligible via, report the full eligible length. Never propose a via inside an excluded region.
- [x] **Loops and cables** · For each switching state, use B4's ordered loop measurement. For every declared cable pin, trace the fitted protection or filter chain and its return to the connector. Identify bypasses and omitted filters. Keep ranking and acceptable topology in the project. Preserve unknown switch states, cable configuration, and common-mode assumptions.
- [x] **Unit** · Extend `tests/test_stackup.py`, `tests/test_planning_geometry.py`, and `tests/sdk_parity/metrics/test_quality.py`. Include a connected and an isolated stitching via, a plane split, a different reference net, a 40 mm closed perimeter with projected positions at 2, 10, and 24 mm, a no-via edge, an exclusion across the origin, a complete switching loop, and a DNP cable filter.
- [ ] **Live** · Trace one fast pair and both return transitions on registered multilayer artwork. Compare the largest eligible perimeter interval against an independent perimeter measurement. Trace one cable and one switch state with the schematic and actual BOM. Record the cable and operating conditions needed for a later bench test.
- [x] **Performance** · Measure trunk `reference_details` first under P2. Double independent signal changes and perimeter sections. Include reference indexing and the full sweep. Verify the numbers of signals, transitions, intervals, and ports consumed.
- [x] **Accept** · The perimeter fixture gives intervals of 8, 14, and 18 mm. Results survive a shifted perimeter origin. An isolated or wrong-layer via cannot satisfy the return requirement. Every selected transition, eligible interval, switch state, and cable has evidence or an explicit gap. Reports never infer EMC compliance.

Close with [batch C and final acceptance](verification.md#batch-acceptance).
