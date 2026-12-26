# Batch 1. Correct copper checks and inspect fabrication files

Use the [dependency table](README.md#landing-order-and-dependencies) and [verification procedure](verification.md) for every change. The dimensions below define synthetic fixtures. Factory limits belong to the selected process.

Checked boxes record the software result. The [acceptance record](acceptance.md) maps the original file lists to the consolidated fixtures and shared SDK helpers. Live rows use independent geometry readings as specified in the verification procedure. Outstanding supplier decisions and physical checks remain [separate gates](acceptance.md#remaining-gates).

## A1. Match drill operations by shape and direction

[Current evidence](acceptance.md#a1) · [Initial run](evidence.md#a1)

- [x] **Base** · Branch from `main`. Freeze a working round-hole export and an oblique slot that the current bounding-box comparison accepts after mirroring.
- [x] **Files** · Change [artwork.py](../../../../src/py/easyeda_powertoys/artwork.py) and [delivery.py](../../../../src/py/easyeda_powertoys/delivery.py). Reuse [fab/films.py](../../../../src/py/easyeda_powertoys/fab/films.py) for expected axes. Update `docs/Fabrication.md` and `production.md` in the Skill.
- [x] **Build** · Decode Excellon hits and routed straight slots into kind, plating, tool diameter, one center or two axis endpoints, and source ID. Normalize units, origin, and Y direction once. Obtain expected axes from native records or transformed pad paths independently. Include board cutouts, footprint holes, and vias. Keep the via subset separate.
- [x] **Match** · Within each kind and plating group, find a one-to-one match under the current 0.003 mm registration tolerance. Compare both endpoint orders and diameter. Use compatible pairs and resolve competing matches before consuming a hit. Preserve multiplicity. Reject ambiguous source attribution where it affects the decision. Retain legacy bounds for display and legacy callers. Never use bounds alone for strict slot acceptance. Report unsupported routes explicitly.
- [x] **Unit** · Extend `tests/test_artwork.py`, `tests/test_native_films.py`, `tests/test_fab_files.py`, and `tests/test_eprj3.py`. Use a 0.60 mm tool and G85 endpoints (1, 1) and (2, 2). Swap endpoints, then mirror to (1, 2) and (2, 1). Test inch conversion, 0.10 mm translation, changed tool, changed plating, duplicate or missing hits, a circle with equal bounds, and two nearby slots where greedy matching fails.
- [x] **Live** · Run `delivery.review` and `ecr export --verify` on an authorized two-layer slot example. Compare axes against an independent Excellon viewer. Exercise the mirror through a separately constructed synthetic bundle with valid bindings. Test a tampered ZIP separately so a digest rejection cannot satisfy the geometry test. The automated cross-check used an independent file reader. Factory viewer review remains open.
- [x] **Performance** · Measure trunk `delivery.review` first on the same accepted mixed drill archive. Apply P2 to elapsed time and peak RSS. Check drill and slot counts.
- [x] **Accept** · Endpoint order and record order preserve the result. The mirror fails despite identical 1.60 mm square bounds. Wrong tool, plating, displacement, or multiplicity rejects the package. Diagnostics identify the source and observed operation. Verify no partial publication.
- [ ] **Review** · Show the operator the accepted control and newly rejected mirrored slot before merge.

## A2. Keep duplicate traces from hiding open ends

[Current evidence](acceptance.md#a2) · [Initial run](evidence.md#a2)

- [x] **Base** · Branch from `main`. Reproduce the conflict between `CopperBoard.audit()` and `scan_dangling()` on the same two-layer geometry.
- [x] **Files** · Update [copper.py](../../../../src/py/easyeda_powertoys/copper.py) and [dangling.py](../../../../src/py/easyeda_powertoys/dangling.py). Check `routing.py` callers. Update `docs/NativeDesign.md` and the Skill's `operations.md`.
- [x] **Build** · Group same-net, same-layer collinear runs by their projected intervals. For each endpoint, require a distinct outgoing branch, continuation beyond the end, land, actual fill, or plated wall. A coincident run pointing back along the incoming ray supplies no continuation. Retain all original IDs, widths, and existing coordinate tolerances. Keep the planar union and drilled connectivity unchanged. Share the interval predicate without adding a geometry dependency to the lightweight scanner.
- [x] **Unit** · Extend `tests/test_route_checks.py` and `tests/sdk_parity/conductors/test_sdk11_copper.py`. Join two pads with a 5.08 mm trunk and add a 2.54 mm open T branch at its midpoint. Reverse-copy the branch. Also cover partial overlap, different widths, split runs, an unsplit trunk, a real continuation, a pad end, a via, a poured void, wrong net, wrong layer, and a multilayer case.
- [x] **Live** · On two independent Pro copies with and without the duplicate, compare the [owned-session scan](../../../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/operations.md), `audit_findings()`, and reopened `native-check`. Inspect retained source IDs. If Pro removes the duplicate, record that normalization and keep the native duplicate case open.
- [x] **Performance** · Measure trunk `CopperBoard.audit` first on Orbit and a routed board with overlapping runs outside the defect case. Apply P1 to elapsed time and peak RSS. Preserve physical object counts.
- [x] **Accept** · Both scans identify one physical open end at (2.54, 2.54) mm before and after duplication, subject to the documented coordinate transform. Both IDs remain traceable. A real continuation clears that endpoint. No new shorts or opens appear on the unchanged control. Keep unsupported multilayer scans partial.
- [ ] **Review** · Show the changed failure and control to the operator. Confirm that the checker never deletes traces.

## A3. Align copper decisions across inspection and delivery

[Current evidence](acceptance.md#a3) · [Initial run](evidence.md#a3)

- [x] **Base** · Wait for A2. Inventory every consumer of `audit()` and `summary.geometry`. Distinguish diagnostic readers, preflight previews, and release checks.
- [x] **Files** · Use `copper.py`, [native.py](../../../../src/py/easyeda_powertoys/native.py), [inspection.py](../../../../src/py/easyeda_powertoys/inspection.py), `delivery.py`, and Cruncher [official.py](../../../../packages/easyeda_cruncher/src/py/easyeda_cruncher/official.py). Check `production.py` and `pcb_check.py` callers. Update `docs/NativeDesign.md`, `docs/Fabrication.md`, and Skill `production.md`.
- [x] **Build** · Have one SDK function classify `shorts`, `disconnected`, `open_ends`, `isolated_fills`, `point_contacts`, and `inside_drill`. Return failing keys and absent or malformed evidence separately. Use it in `check_project`, `inspection.measure`, `checked_artwork`, and the optional official comparison. Preserve advisory-only status for official diagnostics.
- [x] **Revalidate** · When a saved receipt authorizes export or refill verification, recompute the six checks on the bound readback and disk geometry. Cover `export_native`, `verify_refill_bundle`, and strict packaging. A legacy passing summary can predate A2. Require fresh evidence on material discrepancies. Leave `read_check` usable for diagnosis of failed receipts. Preserve ERC, connection, native DRC, session, and file checks independently.
- [x] **Unit** · Extend `tests/test_installed_inspection.py`, `tests/test_refill_session.py`, `tests/test_native_design.py`, Cruncher `tests/test_official.py`, and a new Cruncher `tests/test_production.py`. Isolate each key. Place a 0.10 mm long, 0.05 mm wide trace entirely in a 0.30 mm via drill. Join two touching corners elsewhere with real copper to isolate point contact. Include missing keys, an old sealed positive, tampering, warnings only, and a clean control.
- [x] **Live** · Compare native check, inspection, native film capture, and export on the same approved control. Use independent saved negative examples for individual entry points. Record any earlier Pro rejection. Do not bypass it. Show that rejected checks cannot produce a new production directory.
- [x] **Performance** · Measure trunk bound inspection and strict artwork review first on the clean control. Apply P2 to each operation's elapsed time and peak RSS. Check all six values and the film inventory.
- [x] **Accept** · Every proven copper defect blocks acceptance regardless of caller. Failed design checks return 3. Inspection with complete evidence returns 1 for a failure. Incomplete evidence cannot authorize export. A valid warning-only control keeps its existing status. Diagnostics identify the failing keys.
- [ ] **Review** · Obtain operator review of the six conditions, compatibility with old receipts, and any newly required recapture before merge.

## A4. Find same-net slits and narrow copper in final artwork

[Current evidence](acceptance.md#a4) · [Initial run](evidence.md#a4)

- [x] **Base** · Branch from `main`. Preserve the electrical scope of [check_spacing](../../../../src/py/easyeda_powertoys/route_checks.py). A manufacturing gap can exist within one connected polygon.
- [x] **Files** · Add `dfm.py`. Use `artwork.py`, `delivery.py`, and `inspection.py` for the bound input. Update `docs/Fabrication.md` and Skill `production.md`.
- [x] **Build** · Add a Python `inspect_process` entry point for a verified project, check, films, fitted variant, and explicit process profile. Reuse `verify_bundle` and physical layer mapping. Validate profile identity, vendor, service, source URL, revision or retrieval date, layer roles, copper weights, finish, mask, routing method, object pairs, applicable limits, and exceptions. Resolve rules only for matched scopes. Report conflicts and unknown scopes. Keep profiles external and offline during inspection.
- [x] **Measure** · Read pre-drill dark and clear Gerber operations in order. Spatially index boundary segments on each layer, including nonadjacent edges of one ring and interior rings. Find opposing boundaries with a positive free-space interval. Confirm that the open segment between witnesses is void. Exclude adjacent corner edges and fully filled gaps. Merge duplicate samples along a single defect. Map both sides to design features after registration. Keep unidentified gaps separate from confirmed same-net gaps.
- [x] **Measure copper** · Invert the section test for a narrow conducting neck. Locate small detached fragments and acute residual tips using supplied area, width, and angle criteria. Record local width, extent, area, and tip position as applicable. Distinguish intentional taper, thermal spoke, and isolated fill. Do not infer a short or open from these measurements.
- [x] **Unit** · Add `tests/test_dfm.py`. Extend `tests/test_artwork.py` and `tests/sdk_parity/rules/test_spacing.py`. Run a 0.20 mm trace through (1, 1), (5, 1), (5, 1.25), and (1, 1.25) in mm. Put 0.20 mm diameter lands at both ends and one on a different net at (1, 3). Set the test minimum to 0.25 mm. Test two runs, a joined U, a filled U, a clear-polarity reopening, a narrow neck, an island, a sharp corner, rounded ends, and inner copper. Include a via pair with a separate rule, unknown net mapping, and no applicable profile.
- [x] **Live** · Run the installed SDK on fresh two-layer and four-layer exports. Independently measure a cross section in a Gerber viewer and resolve its object IDs on the PCB. Swap the process profile only. Confirm changed classification with unchanged geometry and distinct profile identity. The automated cross-check used an independent file reader. Factory viewer review remains open.
- [x] **Performance** · Measure trunk `delivery.review` first. Apply P2 to the unchanged film path. For the enabled check, double repeated slit and neck regions under the [scaling limits](verification.md#compare-performance). Verify witness counts.
- [x] **Accept** · The U reports a 0.05 mm gap at x = 3 mm between y = 1.10 and 1.15 mm. The filled control has no slit. The electrical example still measures 1.55 mm to the other net. A known neck and fragment each produce one located finding. Missing attribution cannot produce a same-net pass.

## A5. Check plated slots, hole spacing, and annular rings

[Current evidence](acceptance.md#a5) · [Initial run](evidence.md#a5)

- [x] **Base** · Wait for A1 and A4. Reuse the matched drill operations and selected process rules.
- [x] **Files** · Extend `dfm.py` and `artwork.py`. Compare with [measurements.py](../../../../src/py/easyeda_powertoys/measurements.py). Update `docs/Fabrication.md` and Skill `production.md`.
- [x] **Build** · Compute overall straight slot length as axis length plus cutter diameter. Keep tool dimensions, finished size, and uncertainty distinct. Apply the selected plating, layer, width, and length-to-width rules. Test round and slotted holes using their swept boundaries. Exclude the duplicate via file from physical counts. Preserve unplated and plated classifications.
- [x] **Measure** · Report all below-limit hole pairs and applicable hole-to-copper distances on each layer. Measure retained rings around drill sweeps against the intended per-layer land and actual film coverage. Exclude the hole's own allowed land from foreign copper clearance. Avoid crediting a merged plane as an enlarged land. Distinguish unused inner lands from missing required rings.
- [x] **Unit** · Extend `tests/test_dfm.py` and `tests/test_stackup.py`. With a synthetic ratio minimum of 2, test 0.60 × 0.90 mm and 0.60 × 1.20 mm plated slots. Rotate both. Cover offset drills, two identical holes, crossing slots, plated versus unplated rules, absent rings, removed inner lands, a pad hole versus a via, and unknown tool compensation.
- [x] **Live** · On an authorized export compare the tool table, slot endpoints, closest hole pair, and worst retained ring with an independent CAM measurement. Repeat an example with an inner layer.
- [x] **Performance** · Measure trunk drill reading and `manufacturing_gaps` first under P2. Double constant-density hole groups for the enabled check. Verify number of physical operations and measured layers.
- [x] **Accept** · The 1.5 ratio fails and exact 2 passes the ratio check at every orientation. A geometrically correct but too-short slot still fails DFM. Each ring or gap violation names its operation, layer, measured margin, and rule. Round holes never receive a slot ratio.

## A6. Measure clearance on the mask, legend, and finished profile

[Current evidence](acceptance.md#a6) · [Initial run](evidence.md#a6)

- [x] **Base** · Wait for A4. Retain independent film polarity, registration, and inner-layer order checks.
- [x] **Files** · Extend `dfm.py`, `artwork.py`, and [geometry.py](../../../../src/py/easyeda_powertoys/geometry.py). Update `docs/Fabrication.md` and Skill `production.md`.
- [x] **Build** · Map actual solder mask openings to physical lands with local pad IDs. Find shared windows and the minimum remaining mask between windows. Measure opening-to-neighboring-track gaps and legend distances to both lands and openings independently. Preserve the existing zero-overlap test. Treat merged windows according to the explicit process exception.
- [x] **Measure edges** · Reconstruct the finished perimeter and internal cuts from the profile and applicable routing data. Split sections by the supplied milling, scoring, or tab process. Measure complete copper envelopes on each layer before clipping them to the board. Include edge crossings and internal slots. Record unresolved cuts if the panel drawing or process mapping is absent.
- [x] **Unit** · Extend `tests/test_dfm.py`, `tests/test_artwork.py`, and `tests/test_planning_geometry.py`. Cover shared apertures, duplicate pin numbers, a non-overlapping legend below the minimum, mirrored bottom graphics, an internal cutout, an arc, and copper outside the board. Use test limits of 0.20 mm for routing and 0.40 mm for scoring with a 0.30 mm gap.
- [x] **Live** · Cross-check one top and bottom mask witness and one internal or perimeter edge in a CAM viewer. Reclassify the same edge as scored in an independent test profile. Verify that only the applicable edge decisions change. The automated cross-check used an independent file reader. Factory viewer review remains open.
- [x] **Performance** · Measure trunk film and mask review first under P2. Double repeated windows and profile sections for the enabled check. Verify counts on both faces.
- [x] **Accept** · The 0.30 mm gap passes the routing rule and fails the scoring rule. Report a too-close but disjoint legend and a missing mask dam with coordinates. A missing score-line definition leaves the requested scoring check incomplete.

## A7. Compare the effective rules of two revisions

[Current evidence](acceptance.md#a7) · [Initial run](evidence.md#a7)

- [x] **Base** · Branch from `main`. Keep [profile import approval](../../../../src/py/easyeda_powertoys/layout_rules.py) and same-run `verify_reopen` intact.
- [x] **Files** · Extend [pcb_rules.py](../../../../src/py/easyeda_powertoys/pcb_rules.py) and `pcb.py`. Update `docs/PCB.md` and Skill `layout-rules.md`.
- [x] **Build** · Add a read-only `compare_rules` call over two identified saved boards. Bind the approved baseline digest separately from the final digest. Reject unrelated identities. Include optionally bound native rule sets for corroboration. Compare definition edits, selector scope, precedence, enablement, class members, differential polarity, equal-length groups, and affected regions.
- [x] **Resolve** · Evaluate the union of affected networks, peers, layers, and regions in both revisions. Compare effective spacing, widths, drills, via diameter, length, and pair limits with original values and normalized units. Preserve rule sources and raw unknown fields. Report changed definitions with no effective change separately. Flag removed limits, newly excluded objects, and ambiguous precedence. Bind accepted exceptions to baseline, scope, exact old and new values, and reason.
- [x] **Unit** · Extend `tests/test_pcb.py`, `tests/sdk_parity/rules/test_rules.py`, and `tests/test_layout_rules.py`. Cover a class relaxation from 0.20 to 0.15 mm, a changed member with identical defaults, a priority swap, disabled checks, equivalent units, reordered records, region-only and pair-only overrides, stale approval, and changed PCB identity.
- [x] **Live** · Compare two authorized copies with one known override. Read the affected nets independently through `PCB.rules`, `ecr pcb rules`, and native rule readback. Repeat with the exact approved exception, then change one net outside the approved scope.
- [x] **Performance** · Measure trunk `PCB.rules` first for the same fixed selection under P1. Double the number of independent class members and selectors for the enabled comparison. Verify affected-net counts.
- [x] **Accept** · Every changed net has before and after evidence. Unapproved relaxation fails the project rule policy even with clean DRC. Unresolved precedence remains incomplete. A scoped approval covers only its exact change. Equivalent reordering is quiet. The comparison never imports or writes rules.

## A8. Inventory redundant routes and via connections

[Current evidence](acceptance.md#a8) · [Initial run](evidence.md#a8)

- [x] **Base** · Wait for A2. Reuse normalized intervals and keep duplicate IDs available.
- [x] **Files** · Extend `copper.py` and [quality.py](../../../../src/py/easyeda_powertoys/quality.py). Update `docs/NativeDesign.md` and Skill `quality.md`.
- [x] **Build** · Expose the drilled fragment connections used by the audit, with layer-specific contacts and plated-wall transitions. Split logical edges at real junctions. Preserve parent IDs and geometric intervals. Identify exact duplicates, partial overlaps, contained narrower tracks, terminal-free branches, and alternate paths in a cycle. Report overlap length and affected area.
- [x] **Classify** · Count via contacts to other copper on each retained layer. Exclude the via's own ring and barrel from that count. Distinguish an unused via, one-sided connection, and intentional stitching. Keep power sharing, shields, test stubs, and loops as review candidates unless an explicit requirement rules them out. Never issue automatic deletions.
- [x] **Unit** · Extend `tests/sdk_parity/conductors/test_sdk11_copper.py` and `tests/sdk_parity/metrics/test_quality.py`. Cover reversed and nested runs, a T junction, a cycle with and without a load, a Kelvin branch, overlapping different nets, a via touching one plane, and a through via joining two planes. Check drilled breaks and same-coordinate tracks on separate layers.
- [x] **Live** · Run the public inventory on a routed copy. Overlay one repeated run and one via on the reopened copper. Compare the selected objects against native IDs. Use a separate synthetic comparison to show that removing a duplicate leaves the union unchanged while removing the only connection changes connectivity.
- [x] **Performance** · Measure trunk `audit` and `routing_profile` first under P1. Double independent junction and via groups for the enabled inventory. Count all input IDs and physical connections.
- [x] **Accept** · Report each repeated interval once with all source IDs. A legitimate T junction stays clean. The two-plane via remains connected. One-sided vias identify the contacted layers. Existing short and open findings remain visible. The project inventory is unchanged.

Close with [batch A acceptance](verification.md#batch-acceptance).
