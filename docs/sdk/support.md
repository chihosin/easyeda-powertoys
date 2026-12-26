# Python SDK support contract

Applies to EPRJ3 projects on macOS. Install `easyeda-powertoys[design,films,production,solid,typeface]` on Python 3.12. Locate the [bundled guide](../../src/py/easyeda_powertoys/skills/easyeda-powertoys/SKILL.md) with `easyeda-powertoys skill path` first. Python handles reads and geometry. Repours, native checks and Pro exports require the local client and Bridge.

## Estimate migration effort

|Support level|Scope|Call constraints|
|---|---|---|
|Direct compatibility|Standalone geometry values, collections and verified member calls|Check signature, units, owner and errors. Matching structure alone cannot establish equivalence for every input.|
|Entry point migration|Project loading, historical sections, layout queries and verified collect snippets|Change at most five entry statements across import aliases, paths, constructor arguments and copy destinations. Compare the body and output individually.|
|Workflow migration|Programs using pcbnew, KiCad file generation and rule writes|Preserve coordinates, topology, process requirements and original assertions. Record changed functions, coverage gaps and new evidence separately.|
|Native alternative|EPRJ3 component ownership, naming, process selection, native repours and manufacturing|Bind board, sheets, isolated session and manufacturing records to the project digest.|
|Host limitation|Via prohibition flags, keepout names, independent built-in glyph widths and similar settings|Keep design intent. Compare reopened records and actual copper. API declarations alone provide no measurement.|
|Unimplemented or unverified|Private parser protocols, unverified primitive writes and processes|Keep upstream steps where no supported entry point exists. Identify missing inputs for evidence gaps.|

The [interface matrix](api.csv) lists upstream and target names, category, structural status, paired observations and limits. A compares original calls, B maps entry points, C uses native semantics and D makes no same-name guarantee. C alternatives indicate where to look. Verify capabilities against guides and run records. Extensions do not count toward upstream totals. Run [compatibility checks](compatibility.md) on updates and retain differences, unpaired observations and counterexamples.

## From reading to writing a copy

1. Locate a unique board and schematic through the [project entry point](mac-project.md). Check instances and pins against [sheets and libraries](mac-schematic.md). Distinguish instances, library definitions and board coordinates using [footprints and pads](mac-foot.md).
2. Select naming and property views per [board objects](mac-board.md). Retain raw IDs. Design coordinates use mm and Y down. Native records usually use mils and Y up. Never convert a point twice.
3. Separate fixed components, assembly decisions and editable IDs. Fork from one revision per the [four recipes](../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/sdk.md). Check candidate isolation, stationary components, unchanged nets, rotations and flips. Variant filtering must preserve copper.
4. Validate candidates with the [reconnection and differential examples](../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/production.md). For thermal relief or connector geometry, follow [batch pad editing](land-edit.md) to verify users and definitions on the PCB and sheets.
5. Use `pcb.verify_copy` for high-level candidates. For board-level candidates use `candidate.save_candidate`, `native.examine(repour=True)`, `native.check_refill_identity`, `native.check_project` and `pcb.verify_refill`. Supply the original digest and exact authorization scope when staging, then the staged digest when repouring. Write only to fresh HALF_OFFLINE directories. On failure preserve evidence, discard stale handles and fork again from the last trusted revision.
6. Generate artifacts via [manufacturing interfaces](mac-fab.md) and run the [acceptance tools](application-check.md). Review DRC, per-sheet ERC, board netlist, drills, copper differences and silkscreen. Record unresolved paths, reference copper gaps and production limits.

Use `native.validate_sources(client, project)` for a read-only format check of all streams, including configuration. It returns Pro reports keyed by relative path. A rejected stream raises `EasyEDAError` with code `INVALID_SOURCE`. An incomplete success report raises `INVALID_RESPONSE`. For inner format failures, `error.diagnostics` contains the path and raw result. An outer command failure can lack these details.

## Migrating overlapping pours and silkscreen

`design.pour_orders(priorities)` ranks the entire priority set in reverse order with equal ranks for ties. Native `Design.pour` and bound `Zone.priority` use Pro order, with smaller values poured first. Supply priorities for all overlapping regions. Never reverse imported Pro order again. Check actual copper per ID after repouring because DRC alone can miss empty regions.

`electrical.pour_rules(report["ruleSet"], net)` resolves one all-layer rule into clearances by object type in mm and connection styles for single-layer and multilayer pads. Handle regions, combined rules and ambiguity separately. Pass pour precision, clearance and island policy separately. Pad overrides control thermal relief. Measure spokes on the final same-net copper.

`Design.prohibit` supports positive border widths and locking. Pro 4.1.128 normalizes names to PROHIBIT and reads borders as 0.2 mil. Legacy zero widths cause source differences. Live tests lost VIA flags on top, bottom and multilayer keepouts after reopening. Preserve original prohibitions, call `Design.via_keepouts(clearance=0)` and check via contact using outer diameter. Saves involving region, routing, placement or footprint changes reject detected via conflicts. Reopened files alone cannot recover discarded prohibitions. Never infer blind or buried via spans without evidence.

`Design.add_silk_text` writes built-in font STRING records with bottom mirroring. height and stroke use mm. There is no separate glyph width argument. Preserve text, position, layer, orientation and font for existing branding, glyphs and fixed items. Verify silkscreen artwork separately.

When moving from project entry points to board geometry, consult the [agent guide](agent.md) for object types, coordinates and candidate return values.

## Two-layer design check extensions

The installed package provides these checks independently of upstream member counts. Project scripts choose component groups, routes, permissions, thresholds and candidate rankings. See [board calls](agent.md) and [native evidence checks](application-check.md).

|Entry point|Input|Interpretation limits|
|---|---|---|
|geometry.FeatureIndex.from_design, plan_features|Board-level Design|Pads, traces, holes, vias and mask openings before pours. Rebuild after edits.|
|geometry.edge_conflicts, geometry.npth_conflicts, route_checks.check_plan_spacing|Selected objects and outline, or board-level Design|Check edges, non-plated holes and same-layer copper separately in mm. Check keepouts and repours separately.|
|geometry.FeatureIndex.from_board, reference_obstacles|CopperBoard and matching reference_details|Locates poured copper and holes. Cannot determine impedance or current.|
|candidate.compare_saved|Board-level Design before and after saving|Lists client, document version and update time separately. Write guards remain intact.|
|pcb.verify_reopen, inspection.inspect_design|Saved revision, repour and reopen readings, native artwork|Verifies session and pours. Pass saved and artwork=True for full two-layer review. Production approval remains separate.|

### Using process rules during planning

`electrical.spacing_table`, `electrical.route_sizes` and `route_checks.plan_size_conflicts` accept unambiguous all-layer Pro rules in mm or mil. Each rule declares its own unit. Electrical checks return lengths in mm. Layout profiles use mil. See the [process rule example](agent.md). `pcb.verify_refill` and `pcb.verify_reopen` require the inner report. Passing the entire inspection record prevents revalidation.
