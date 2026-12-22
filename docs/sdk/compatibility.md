# Rechecking Python SDK compatibility

`tools/sdk_parity` captures public interfaces in two isolated Python environments. Keep upstream sources, historical scripts, real projects and run records local. The SDK runs without the reference package.

## Freeze reference behavior

Set `K` and `E` to the virtual environment directories, `SCOPE` to the CSV under review and `K0` through `K4` to absolute paths to the original scripts. Save results in a new external directory `OUT`.

```sh
T=tools/sdk_parity
"$K/bin/python" -IB "$T/surface.py" snapshot kicad_monkey > "$OUT/upstream.json"
"$K/bin/python" -IB "$T/calls.py" "$SCOPE" > "$OUT/calls.json"
"$E/bin/python" -IB "$T/surface.py" snapshot easyeda_powertoys > "$OUT/current.json"
"$E/bin/python" -IB "$T/surface_matrix.py" "$OUT/upstream.json" "$SCOPE" \
  "$K0" "$K1" "$K2" "$K3" "$K4" > "$OUT/matrix.json"
"$E/bin/python" -IB "$T/surface.py" diff "$OUT/upstream.json" "$OUT/current.json" \
  --matrix "$OUT/matrix.json" > "$OUT/differences.json"
```

`diff` exits with 1 for differences or 2 if collection is blocked. Omit `--matrix` to compare two versions of one package. Keep old snapshots. Review changed script lines and object types before updating inputs.

The matrix records targets. A preserves calls, B maps entry points, C uses native semantics and D retains differences. Structural comparisons cannot establish equivalent units, ordering, identity, exceptions or side effects. `calls.py` constructs preliminary A/B objects upstream and exercises lookup, conversion and SVG parsing. Its evidence covers only the behaviors in the script.

## Replay historical scripts

`MANIFEST` points to an external frozen manifest. Run only reviewed originals because the listed Python scripts run with your privileges. Use a fresh directory for each run.

```sh
"$E/bin/python" -IB "$T/replay.py" "$MANIFEST" "$K" "$OUT/replay"
```

`precondition` indicates reproduction of an expected failure. Count a migration only when input assumptions hold and results are correct. K1 checks cross sections of the longest RF trace and ground copper above and below it. K2 depends on pad-local coordinates and board angles. Across routing revisions, directly compare only stable identities and connectivity. Check geometry against each revision's own fabrication artwork.

## Measure net reads

Use two SDK environments with identical dependencies. Point `BASE` to the frozen environment and `PROJECT` to the copy manifest.

```sh
"$E/bin/python" -IB "$T/benchmark.py" "$BASE" "$E" "$T/net_ownership.py" \
  "$PROJECT" "$OUT/ownership" --level P1 --repeats 6
```

Both sides read the entire project and serialize physical nets, pad membership and copper records with net fields. B also collects a project summary. Warm up each side once, then alternate launches for seven process pairs. Keep every output, interpreter, elapsed time and peak process memory reading. If batches are too short or control variability exceeds the limit, retain the run, adjust batch size and repeat.

## Check semantics before migration

Choose an entry point from the [four Python recipes](../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/sdk.md). List each import, project lookup and output directory in the old script before editing. KiCad single-file saves, generated net names, library paths and native CLI behavior require explicit mapping to EasyEDA. Verify with sheet instances, terminal multisets and current fabrication artwork.

Reuse geometric assertions for RF cross sections. Cross-format layout extraction also requires checking anonymous net names and coordinate systems. Port importer S-expressions, board-specific component assertions, pcbnew solvers and kicad-cli workflows individually. Saved candidates, offline copper geometry, native rechecks and electrical tests on finished boards provide separate evidence. Identically named public symbols can differ in constructor arguments, members and side effects.

## Find migration notes by object

Check entry points and limitations for [PCB and report net names](mac-board.md), [projects and board associations](mac-project.md), [footprints and pads](mac-foot.md), [schematics and netlists](mac-schematic.md) and [manufacturing output](mac-fab.md).

## Design quality check compatibility

| Interface | Compatibility with earlier releases | Evidence |
| --- | --- | --- |
| `PCB.rules(net=..., peer=...)` comparison results | Adds deviations from defaults while retaining native registration status and length findings | Synthetic projects with unregistered, registered and conflicting rules |
| `inspection.inspect_design` and the matching module command | Optional differential geometry thresholds preserve report scope and exit behavior when omitted | [Installed package checks](application-check.md) |
| Differential, power, decoupling and trace measurements in `quality` | Native extensions reuse `CopperBoard` without claiming equivalent upstream APIs | `tests/sdk_parity/metrics/test_quality.py` |
| `quality.placement_group` and `quality.compare_candidates` | Explicit component selection, comparison direction and evidence preserve missing and incomparable items | `tests/sdk_parity/metrics/test_comparison.py` |

These extensions leave upstream mappings and coverage unchanged.

`Design.add_silk_text` and both board-level `silkscreen` calls accept an optional native `mirror` argument. Omitting new arguments preserves prior behavior. Existing attribute text cannot be explicitly flipped. Pass `add_silk_text(..., font_path=ttf)` at creation to check single-line, centered glyphs in a static monospaced Regular or Bold TrueType font and set family and weight from the font. Native mirroring then defaults to false and can be overridden. Font files and paths stay outside the project. Strict artwork checks accept a local monospaced TrueType font and a glyph intersection-over-union threshold. There is no automatic font lookup. `copper.reopen_delta` adds detailed DRC differences and still reports `drc.violations` when the raw list changes.
