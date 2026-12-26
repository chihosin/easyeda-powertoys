# Design quality review from placement to actual copper

For existing project reviews, use the table below to locate risks directly. For independent design, list each supply, signal and return endpoint from the drawings first. Record hard constraints, project defaults, vendor recommendations and unresolved conditions separately in scripts. Give each item a source, measurement endpoints, units, trigger and response. Leave unspecified requirements unknown. Never copy values from unrelated boards.

## Compare routing space before selecting placement

- Start at the load supply pin. Identify supply and ground terminals of decoupling capacitors by power domain. Draw input, output and return paths. Measure the critical capacitor to load pin and ground terminal to return via distances separately. In tight layouts, compare capacitor arrangement, input path and the full supply trunk together. Chip origins alone are insufficient. Same-net capacitors can serve different roles.
- Read rules by actual layer and net. Check design requirements and default differential widths and edge spacing even for unregistered pairs. Reserve at least two trace widths, the pair gap and clearances on both sides. Allow extra space for bends and escapes. Trial-route constrained paths and reserve return areas before ordinary signals. If space is insufficient, change partitioning, rotate components or choose a new route first. Record endpoints, length and reason for every neck-down.
- Separate RF feed, matching branches, antenna and optional branches. Check antenna keepouts, copper planes and return vias. Protect opposite-layer reservations from signals and holes while retaining copper connected to ground. Mark geometric intersections where mechanical, electrical or reference plane constraints conflict.
- Plan supply trunks, branches, parallel vias and dedicated planes together. Inspect search width limits, candidate pour regions and routing priorities. If all options produce narrow traces, correct the generation range first. Verify load, copper thickness, allowed drop and temperature rise before judging current capacity.
- Check group alignment, spacing, polarity and debug access. Reserve space during placement for brand, model, pin and status labels. Verify installed font, weight, orientation and bottom mirroring. List missing fonts, fallback rendering and missing exported glyphs separately.

## Keep the same measurement table for every comparable candidate

| Subject | Evidence to verify on the saved revision | Limits of inference |
| --- | --- | --- |
| Differential pairs | Measure end-to-end skew, same-layer parallel intervals meeting target width and edge spacing on each main path, longest deviation, stubs and transitions separately. Merge duplicate projections per main path and divide the shorter valid length by the longer main path length. Check full-net width and end cap projections separately. | Equal length or parallelism at arbitrary spacing cannot establish impedance, coupling or delay. |
| Power | Record width and length distributions, narrowest points, via drill diameters and poured area per route. Trace plane detours, splits and parallel bypasses to the load. | Total pour area or the narrowest branch cannot identify the main path bottleneck alone. |
| Decoupling and return | Record pins, component sides, distances, transitions and actual connected components. Confirm return vias join planes on both sides. | The nearest via alone cannot establish a low-impedance return. |
| Placement and routing clarity | Overlay at equal scale to check partitioning, escapes, acute angles, collinear fragments, vias and detours. Separate short in-pad segments and real branches from redundant bends. | Short segment counts alone cannot rank candidates. |
| Delivery | Retain separate evidence for independent repour and reopening, terminals and frozen items, copper, DRC, per-sheet ERC, both Gerber sides and drills, paste openings and assembly variants. | Passing DRC leaves artwork, enclosure and electrical validation outstanding. |

Exclude hard constraint failures first. Mark missing evidence as pending. List gains and costs per metric for remaining options. Investigate every metric missed by all candidates at least once. Regenerate from placement or channel reservation when needed. If none qualify, deliver the fullest diagnostics and blocker locations. Never let an aggregate score hide failure.

## Use bundled measurement interfaces

Check deviations from defaults and native registration with `PCB.rules(net=..., peer=...)`. Pass the result of `measurements.differential_pair` to `quality.pair_geometry(pair, width_mm, gap_mm, band_mm, minimum_fraction)`. Supply `inspect_design` with all four endpoints `pair`, skew tolerance `tolerance_mm` and `pair_geometry=(width_mm, gap_mm, band_mm, minimum_fraction)` together to bind agreed thresholds to a saved revision. Without a specified ratio, use results only for diagnostics and state any exploratory thresholds.

Use `quality.rail_profile(board, net)` for the whole net and `quality.route_profile(board, start, end)` for specified endpoints. Both accept agreed `minimum_width_mm`. Preserve unresolved findings when paths cross intermediate pads or planes. Use `quality.decoupling(board, load, capacitor, ground, reference=net)` for the load pin and both capacitor terminals. Supply all three as reference and pin number pairs. Check `quality.routing_profile(board.traces, shorter_than=limit)["acute_junctions"]` for every ray pair below 90° on the same net and layer. The legacy `acute` field covers only two-way bends. Look up the reported `primitive_ids` and `xy` in the layer view. Review pad entries and overlapping runs against the actual copper. Prefer a perpendicular takeoff or a fork with angles of 90°, 135° and 135°. Check clearances and the power path again after any edit. Use only reopened copper board objects for final review.

Check `quality.pad_notches(CopperBoard.plan_geometry(design))["preview"]` for acute gaps where a track meets a pad. A bend inside a land can pass every centerline check. Try extending the perpendicular entry beyond the pad edge, then recheck clearance and reference coverage. After rebuilding pours and reopening, compare `quality.pad_notches(board)["exposed"]` with `report["films"]["layers"][side]["pad_notches"]` from `inspection.inspect_design`. A same-net pour can hide a gap. Thermal relief can leave it open. Inspect the reported layer, pad, position and track IDs.

## Validate one trace and via combination before the first batch

Obtain native `ruleSet` with `native.examine` on a separate baseline copy. Call `electrical.route_sizes(rule_set, net)` for each net class. Use the returned mm limits to check trace width, outer diameter and **drill diameter**. Validate a representative combination before generating the board. Check every object with `route_checks.plan_size_conflicts(design, rule_set)` and `design.via_keepouts()` before saving. Treat unresolved regions or selectors as blockers. Never borrow drill sizes from another board.

If reopening reports only a DRC list difference, use `copper.violation_delta(before["drc"]["violations"], after["drc"]["violations"])` to locate additions, removals and changes in display numbers or order. Keep both raw reports and the strict result. Even if only the order changed, fix actual violations and revalidate. On schematic consistency timeout, check session and baseline digest first. Retry only in a fresh copy. Never bypass consistency checks.

## Read text from the physical viewing side

Prefer `design.add_silk_text(label, xy, layer=4, font_path=ttf)` for new custom fonts. Supply the actual static monospaced Regular or Bold font and a single centered line. The call reads family and weight, checks required glyphs and writes native false when mirroring is omitted. It neither installs nor embeds fonts. Verify host availability and actual exports. Family names alone cannot confirm specific glyphs.

`Design.add_silk_text` and `silkscreen` accept explicit boolean `mirror` for board STRING records. Legacy calls still default native mirror to true for new bottom text. In Pro 4.1.128, tested custom TrueType fonts undergo another flip during bottom export. Combining flips may reverse lettering. Test asymmetric strings at actual angles in a fresh copy. Verify the physical top view and the view after flipping the board over before batch generation. Never reverse existing labels independently or conceal export errors with coordinate transforms.

Use any of the nine saved anchors, including `LEFT_BOTTOM`. Unsupported silk text or `IMAGE` objects fail strict review and prevent an `artwork_sha256` result. Check `film_conflicts.silk.unsupported` for the object ID, physical side and reason. Inspect `films.silk.labels` for measured text and `films.layers` for copper, mask and stencil results, including missing fitted apertures. For anchored board strings in one static monospaced font, pass `--artwork --silk-font "$TTF" --minimum-silk-iou "$LIMIT"` with the actual font and agreed glyph threshold. Compare against real Gerber and inspect `film_conflicts.silk` on failure. Check content, position, orientation on both sides and strokes separately. For required fonts, retain verifiable font identity and licensing provenance. Never claim a pass using substitute glyphs.

## Decide whether to keep an iteration

Select functional groups and expected alignment explicitly. For components on one side sharing a datum, use `quality.placement_group({ref: design.pose(ref) for ref in refs}, axis="x")` to check row misalignment range, pitch, maximum group distance and orientation distribution. Pass `axis="y"` for columns. Different footprint origins, opposite sides and intentional staggering prevent reliable inferences about assembly clearance or quality. Review measurements alongside physical outlines, polarity, escapes and returns.

Freeze endpoints, units, precision and comparison direction. Build one row per candidate with matching `metrics` names, verified `failed` and a list of `missing`. Include every hard constraint and missing evidence item. Track outstanding warnings separately. Call `quality.compare_candidates(rows, minimize=["detour", "return_mm"], maximize=["paired"])`. Inspect `excluded` first, then `dominated_by` and `frontier`. The latter indicates only that no comparable candidate dominates across the supplied metrics. Investigate common weaknesses and record selection reasons and unverified conditions. If results are empty, resolve blockers first.

## Reject candidates under identical conditions

Record thresholds and sources before generating branches per the [local planning recipe](planning.md). Append the following arguments as needed to the inspection command for the reopened project. Unspecified metrics have no default acceptance threshold.

| Argument | Evidence to check |
| --- | --- |
| `--maximum-pair-mm L` | Use with `--pair` and `--tolerance-mm`. Compare the longer complete path. Check coupled intervals separately with `--pair-geometry`. |
| `--maximum-acute N` | Limit all same-net, same-layer acute angle pairs, including branches, crossings and unsplit trunks. Use 0 for a design that excludes acute junctions. Without a limit, findings raise a warning. |
| `--maximum-pad-notches N` | Limit exposed pad-to-track notches independently. Omit for a warning or use 0 to fail on any exposed notch. |
| `--courtyard-layer ID --minimum-courtyard-mm D` | Clearance between closed same-side courtyards on the specified footprint layer. Missing contours mean incomplete evidence. Contact or overlap fails. |
| `--minimum-rail-mm2 NET LAYER AREA` | Repeatable. Check union area of poured copper after hole subtraction independently per net and layer. Layers cannot compensate for each other. |

For returns, also supply `--signal`, `--reference-net` and `--reference-layer` for each signal layer. List copper gap locations and obstacles. Explain warnings individually. Missing evidence, failures and skipped measurements never count as passes.

## Review assembled access

Use `quality.route_inventory` before judging duplicate runs or vias. Follow local connections with `quality.bypass_paths`. Measure fitted hardware on both faces with `quality.mounting_clearance`, package edges with `quality.body_clearance` and actual post-refill reliefs with `quality.pad_connections`. Check explicit fixture requirements with `inspection.probe_access` and each assembled boot mode with `inspection.programming_paths`. Bind probes to the variant and refresh them after layout or fixture changes. Use the link component’s own pins and include the connector and load in the fitted set. Use `quality.emc_review` for reference transitions, perimeter stitching, ordered loops and cables. Retain unknown paths, missing drawings and outstanding bench work. See [inputs and examples](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/sdk/pcb-inspection.md).

Use `electrical.thermal_defaults(rule_set, net, multi=multi, pad=pad_body)` for supported all-layer copper settings and saved pad overrides. Supply the returned list as `defaults` on the corresponding pad request. Verify the layer and region separately. For split return planes, identify the connected region by ID and a board-space `anchor`.
