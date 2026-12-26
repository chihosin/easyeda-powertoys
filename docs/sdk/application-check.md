# Offline review of saved projects, native receipts and films

Install easyeda-powertoys[design,films]. Supply the manifest, the `native-check/2` file matching the films and the film directory containing `receipt.json`. Redirect stdout outside the project to preserve its digest. This read-only command needs no editor connection.

```sh
python -IB -m easyeda_powertoys.inspection "$MANIFEST" "$CHECK" "$FILMS" > "$OUT/report.json"
```

List every reference excluded from the BOM. Repeat `--dnp` for each DNP and `--mechanical` for each mechanical part. The references, signals, layers and thresholds below illustrate one two-layer board.

```sh
python -IB -m easyeda_powertoys.inspection "$MANIFEST" "$CHECK" "$FILMS" \
  --dnp C13 --dnp J2 --dnp R11 \
  --mechanical H1 --mechanical H2 --mechanical H3 --mechanical H4 \
  --pair U8.A6 U2.25 U8.A7 U2.26 --tolerance-mm 0.1 \
  --signal USB_DP --signal USB_DM --signal RF_MAIN \
  --reference-net GND --reference-layer 1:2 --reference-layer 2:1 \
  > "$OUT/report.json"
```

## Interpret results

| Field | Interpretation |
|---|---|
| `native` | Checks receipt digest, PCB, sheets, schematic and board pin groups, DRC and per-sheet ERC. `erc` retains warnings. |
| `copper` | Recomputes shorts, disconnections, dangling ends, islands, point contacts and conductors inside drills from bound native copper. `minimum` gives spacing in mm, layer, objects and closest points. Only `--minimum-gap-mm` enables minimum spacing enforcement. |
| `pad_notches` | Compare pad and trace outlines in `preview` with `exposed` copper after vias and fills. Any exposed notch triggers a single `routing.pad_notches` warning by default. Compare with the independent Gerber findings in `films.layers[side].pad_notches`. |
| `films` | `delivery.review` checks project and file digests, assembly tables, drills and layer copper coverage. Missing or extra copper, omitted primitives, silk over mask openings and missing or shared stencil apertures fail. Missing supplier codes produce separate warnings. |
| `pair` | Supply four `REF.PIN` values in positive start, positive end, negative start, negative end order. Compare estimated length difference including pad links and layer changes. Missing explicit routes prevent a verdict. |
| `reference` | Checks reference copper under every trace of each specified net. Map each routing layer to a native layer ID with `--reference-layer SIGNAL_LAYER:REFERENCE_LAYER`. Gaps under the full trace width fail. `missing_length` gives uncovered centerline length in mm and `missing_area` gives uncovered area in mm². |

Exit 1 indicates failures. Exit 2 means missing evidence or argument errors. The parser writes syntax errors to stderr. Exit 0 means measurement completed. Still review `warnings` and film parser warnings on stderr. When failures and missing evidence coexist, exit 1 takes precedence and JSON retains `failed`, `missing` and `diagnostics`.

`approval` always stays null. Geometric coverage cannot establish return impedance, connectivity between copper islands or differential impedance. Before production follow [fabrication verification](../Fabrication.md) for outline, process layers, assembly choices and native warnings.

## Check in Python

```python
from easyeda_powertoys.inspection import inspect_design

report = inspect_design(manifest, check, films, minimum_gap_mm=0.2)
print(report["status"], report["failed"], report["missing"], report["warnings"])
```

Pass reference lists as dnp and mechanical. Supply four REF.PIN strings for pair with tolerance_mm. Use signals with reference_net and reference_layers, a dictionary mapping integer signal layer IDs to integer reference layer IDs. Retain both failures and missing evidence.

## Prove an independent reopen

Supply the original JSON saved by `examine(..., repour=True)` during the first refill with `--saved "$SAVED"`, or pass `saved=Path(saved_path)` to `inspect_design`. Checks cover refill layers, both sessions, rules, sheets, PCB and saved fill contours. A missing initial receipt or reused session fails this check. Omitting the option leaves reopening unverified.

`reopen.sessions` records both sessions. If the pre-refill project is available, use `pcb.verify_refill(before, final, saved, reopened["report"])` to verify unrelated records stayed intact. The first two arguments are Project objects and the last two parsed dictionaries.

## Verify two-layer artwork and reference ground gaps

Use `--artwork` or `artwork=True` for independent outline, mask and paste geometry comparisons. artwork_sha256 identifies the native files checked. This requires complete native inspection and two-layer evidence. Keep strict failures and use `delivery.review` for layer diagnosis. Without this option only routine film readback runs.

With a reference net, reference_obstacles lists foreign-net primitives and holes directly overlapping gaps by signal and routing layer. Each entry gives the reference layer in layer and overlap in area. Openings, clearance, overhang and missing planes may leave no overlapping conductor. Always check reference coverage even with an empty list.

### Compare the assembly plan

Continue supplying `--dnp` and `--mechanical` per reference. Add `--variant factory.json` or Python `variant=Path("factory.json")`. Cover every reference using the apply_variant format in [Assembly](../Assembly.md). Mark mechanical parts manual and specify them separately. Native BOM exclusion differences, stale codes and conflicting nonempty codes block acceptance.

`variant.groups` separates SMT, manual, DNP and mechanical parts. `missing_both` lists codes missing on both sides and `supplier_differences` those missing on one side. `non_smt_paste` lists paste apertures on numbered single-layer pads outside SMT. Confirm masking with the factory. Check custom paste graphics, unnumbered holes and mounting slots separately. Native files stay unchanged. The plan never fills export omissions.

With a complete plan, inspection treats numbered single-layer pads on declared DNP and mechanical parts as intentional omissions. For example, use `--variant factory.json --dnp R2 --mechanical TP1`. Each side's `stencil.omitted` lists these targets. Paste on them appears in `unexpected` and fails inspection. Missing apertures on fitted pads and shared windows still fail. Without a plan, all targets require paste.

### Locate silk problems after strict checks

Check actual films even with zero native DRC violations. Strict mode withholds passing output for copper, paste or silk opening conflicts. Read `film_conflicts` by side. For silk over mask openings, `silk_mask_hits` retains board bounds, an interior point xy and area_mm2 for each intersection. Calling `delivery.checked_artwork` directly exposes the same details in `delivery.ArtworkConflict.conflicts`. Standard `delivery.review` also returns locations on affected sides. Use positions to find text or graphics without inferring reference ownership. After edits, refill, reopen, export and recheck a fresh copy.

## Check differential geometry after length matching

Add `--pair-geometry 0.30 0.20 0.01 0.75` to a command with `--pair` and `--tolerance-mm`, or pass `pair_geometry=(0.30, 0.20, 0.01, 0.75)` to `inspect_design`. In order, specify each track's target width, copper edge gap, shared absolute tolerance in mm and minimum qualifying trunk fraction. Set these from project requirements independently of board and net names. Omitting them keeps the existing scope.

`pair.geometry` measures parallel same-layer intervals along both endpoint paths. Both widths and the edge gap must qualify. Merge overlapping projections per segment in traversal order. Divide the shorter qualifying length by the longer explicit planar length. Exclude untraversed branches, virtual pad links and via barrels from this fraction. End-to-end skew still includes pad links and layer changes. Arcs use chords. Continuous deviations can span corners. Start and end distances in `outside` follow a to b on each segment. Missing `pair.geometry` evidence goes to missing and inadequate coverage to failed. Matching lengths cannot override either result. For reference projection specify all signal nets separately.

### Diagnose verified copper

```python
from easyeda_powertoys.quality import decoupling, rail_profile, route_profile, routing_profile

def review_paths(board, supply, source, load, cap, ground, reference, minimum_width, short):
    return {
        "supply": rail_profile(board, supply, minimum_width_mm=minimum_width),
        "path": route_profile(board, source, load, minimum_width_mm=minimum_width),
        "bypass": decoupling(board, load, cap, ground, reference=reference),
        "routing": routing_profile(board.traces, shorter_than=short),
    }
```

Get `board` from `CopperBoard.from_project(project, evidence=proof)`. Each endpoint is a reference and pin string pair. `source` and `load` share a power net. `cap` and `ground` are supply and return terminals on the same decoupling capacitor. Supply `minimum_width_mm` only for explicit thresholds. Otherwise narrow_mm stays empty. If the shortest explicit path is missing, check intermediate pads, planes and connected components and keep no_explicit_path. Detour ratio divides planar length including pad access by straight distance. Square count sums segment length divided by width, excluding pads, barrels and parallel planes. Merge fill per layer and subtract holes. Verify nearest return via connectivity separately. Check `quality.routing_profile(traces, shorter_than=0)["acute_junctions"]` before repour and after reopening. The profile keeps `acute` for scripts that measure only two-way bends. The inspection report combines all degrees in `acute` and warns on findings if no limit was requested.

Each finding identifies the net, layer, location in mm, degree, angle, trace indexes and primitive IDs. The calculation uses trace centerlines, including T-junctions on unsplit runs and same-net crossings. A four-way diagonal crossing has two acute pairs. A 90° branch is legal. Coincident runs can produce a zero-degree pair. Review the physical copper near pads and pours separately, since the junction count cannot establish an exposed copper notch.

When both nets resolve to the same differential rule, `PCB.rules(net=..., peer=...)` gives `comparison.width_deviations` and parallel-segment `delta_from_default_mm`. These outer-layer deviations from defaults include branches and distant parallels. Unregistered pairs receive no DRC verdict on that basis. Unresolved defaults stay null. Geometry reports cannot establish impedance, voltage drop, temperature rise or production approval.

## Check acute notches where traces meet pads

A 135° bend inside a rectangular pad can leave a 45° gap along its edge. Check both the route and the copper outline on each layer. Use a candidate `design` for planning and a `board` bound to the reopened native check for acceptance.

```python
from easyeda_powertoys import quality
from easyeda_powertoys.copper import CopperBoard

preview = quality.pad_notches(CopperBoard.plan_geometry(design))
print(preview["preview"])  # A plan has exposed=None.
final = quality.pad_notches(board, angle_tolerance_deg=0.01, match_tolerance_mm=1e-6)
for hit in final["exposed"]:
    print(hit["ref"], hit["pin"], hit["xy"], hit["angle"], hit["primitive_ids"])
```

The preview combines pad lands and full-width tracks with round caps on each named net. Both passes respect board cutouts and pad drills. The exposed pass adds via lands, via drills and actual fill contours. A thermal clearance can leave the notch exposed inside the pour boundary. Try extending the perpendicular entry past the pad edge, then recheck clearances and reference coverage.

Each hit includes the layer, net, footprint reference, pin, local pad ID, position in board mm, empty angle in degrees, adjacent outline segment lengths (`pad_edge_mm`, `track_edge_mm`) and trace IDs. Curved edges use local tangents when the source chords resolve an arc. The position and lengths still describe polygon vertices and chords. Routed arcs use the SDK's segmented tracks.

For a registered, polarity-resolved Gerber copper image in board mm, use `quality.artwork_pad_notches(board, layer, image, match_tolerance_mm=0.0015)`. The film supplies the pre-drill outline. The design supplies the pad and track identities. Unassigned nets and ambiguous edge matches are skipped. Treat film findings as an independent cross-check. Both functions exclude angles within `angle_tolerance_deg` of 0° or 90°. Matching distances and angular slack control numerical comparisons only.

## Verify custom glyphs and bottom-side reading direction

Install `design,films,typeface`. Use any of the nine saved anchors, including `LEFT_BOTTOM`. Unsupported silk text or `IMAGE` objects fail strict review and prevent an `artwork_sha256` result. Check `film_conflicts.silk.unsupported` for the object ID, physical side and reason. Inspect `films.silk.labels` for measured text and `films.layers` for copper, mask and stencil results, including missing fitted apertures. For anchored board-level STRING records sharing a static monospaced TrueType font, add `--artwork --silk-font "$TTF" --minimum-silk-iou 0.85` together. The Python parameter is `artwork=True, silk_font=path, minimum_silk_iou=0.85`. Set a minimum intersection-over-union ratio for string outlines. The example checks geometry and gives no fabrication guarantee.

Check font family, weight and each glyph against the specified file. Build expected outlines at saved sizes, positions and angles. For physical bottom viewing rotate about the anchor then reflect X. Clip actual silk Gerber to each target box expanded by 0.02 mm and measure ink-to-target intersection over union. Never shift, rescale, choose the better mirror or substitute local fonts for film data. Nearby ink can lower the score. Include directional marks because symmetric glyphs may hide mirroring. The report retains font SHA-256, object boxes, areas and ratios. Find objects below threshold in `film_conflicts.silk`. Outline, mask, paste, drill, copper and silk opening checks still apply.

Coverage requires upright, positive, single-line board STRING records in one font. Footprint text, attributes, native defaults, mixed fonts and substitutions fall outside this guarantee. Retain failures for font mismatches or missing glyphs. Omitting the font keeps previous behavior. Downstream publication requires explicit opt-in. Verify wording, component association, minimum stroke and post-assembly visibility separately.

## Group placement and candidate comparison

`easyeda_powertoys.quality.placement_group(poses, axis="x")` takes at least two references mapped to `(x_mm, y_mm, angle_deg)`. Sort by increasing selected axis. Results include pitch, maximum perpendicular offset, spans on both axes, farthest origin distance and orientation counts preserving polarity. Use comparable origins and specify grouping, side and direction. Measurements exclude body envelopes, silk, assembly gaps and electrical relationships.

`quality.compare_candidates` compares saved candidates with identical inputs, endpoints, units and precision. Declare every hard failure, required evidence gap and metric per row. Never infer acceptance from null values. These sample numbers illustrate geometric tradeoffs only.

```python
from easyeda_powertoys.quality import compare_candidates

rows = {
    "one": dict(metrics={"mm": 9, "parallel": 0.65}, failed=[], missing=[]),
    "two": dict(metrics={"mm": 11, "parallel": 0.79}, failed=[], missing=[]),
    "three": dict(metrics={"mm": 8, "parallel": 0.90}, failed=[], missing=["refill"]),
}
review = compare_candidates(rows, minimize=["mm"], maximize=["parallel"])
assert review["frontier"] == ["one", "two"]
assert "three" in review["excluded"]
```

List competing objectives separately. Rows with failures, missing evidence or absent or nonfinite requested metrics enter `excluded`. Among the rest, a row enters `dominated_by` only if another candidate matches or improves every metric and improves at least one. Retain ties. Excluding every row yields an empty frontier. Quantize measurement noise consistently before comparing. This API leaves input validation, warning resolution and manufacturing approval to the reviewer.

## Candidate rejection criteria

The CLI and `inspection.inspect_design` share optional parameters. Combine them with the four-endpoint skew check above. Evaluate rail conditions separately and specify each net-layer combination once. Define thresholds before comparing candidates.

| CLI | Python parameter | Failure and evidence |
| --- | --- | --- |
| `--maximum-pair-mm L` | `maximum_pair_mm=L` | `pair.length` checks `pair.longer_mm` including layer changes and pad connections. Requires four endpoints and a skew limit |
| `--maximum-acute N` | `maximum_acute=N` | `routing.acute` limits the number of same-net, same-layer angle pairs below 90° at bends, branches and crossings |
| `--maximum-pad-notches N` | `maximum_pad_notches=N` | `routing.pad_notches` fails above N exposed pad-to-track gaps below 90°. Use 0 to reject any. Preview and Gerber findings remain advisory. |
| `--courtyard-layer ID --minimum-courtyard-mm D` | `courtyard_layer=ID, minimum_courtyard_mm=D` | `courtyard.spacing` checks closest same-side courtyards and all conflicts. Require one closed POLY per footprint. Contact counts as conflict |
| `--minimum-rail-mm2 NET LAYER AREA` | `minimum_rail_mm2=[(net, layer, area)]` | `rail.NET.LAYER` checks actual fill union in mm² on the specified net and layer after subtracting drills. Existing net and layer without fill count as zero |

Without a routing limit, findings remain warnings. Unknown nets or layers, unresolved routes and missing courtyards enter `missing`. Explicit nets and reference layers are still required to check return paths. See [local planning](../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/planning.md) for the full workflow.
