# Verify each PCB inspection change

Use this procedure with the [landing order](README.md#landing-order-and-dependencies). All PR checklists use the same evidence rules. The performance labels P1 and P2 below belong to the benchmark script. Product priorities remain unchanged.

## Establish the baseline

1. Record `git rev-parse HEAD`, local changes, Python, SDK, Cruncher, Shapely, Gerbonara, and Pro versions as applicable. Check module locations. Use the base of the proposed change after its dependencies land.
2. Before the first edit, run the named tests and exercise the current user entry point. Freeze a passing control and an independent expected failure. Use exact synthetic coordinates and dimensions from the checklist. Never compute an expectation with the function under test.
3. Before opening an external project, hash its entire directory with `Project.read(manifest)` and record `digest` and `files`. Work on a fresh verified copy. Keep the original, external inputs, outputs, hardware specs, and logs outside the checkout. Bind each input to its own revision.
4. Use a known two-layer through-hole example for the normal delivery path. Also use a four-layer board with known layer order, actual fills, and through vias for layer-sensitive checks. Keep unsupported stacks, stale fills, and missing process data as separate negative cases.
5. For each fixture, record the expected references, physical pad IDs, nets, layers, coordinates, comparison direction, units, and numeric tolerance before the run. Use mm, mm², and degrees. Map canvas origins, bottom transforms, and physical layer order explicitly. Confirm orientation with an asymmetric feature.

The planning probes used synthetic geometry and the [Orbit fixture](../../../../examples/orbit.py). Their expected values appear in the relevant checklists. The [evidence ledger](evidence.md) records which cases have run on the SDK, installed wheels, and Pro. Factory acceptance remains open.

## Evaluate a finding

Keep current results readable. New Python checks return the requested scope, evaluated objects, findings, unresolved items, and evidence source. Use stable ordering by check, physical layer, object identity, and position. Retain repeated pin numbers with local IDs and sheet instance paths.

| Evidence | Record |
| --- | --- |
| Identity | Project digest, board and PCB IDs, variant, input and profile digests, and available native check and film hashes |
| Location | Check code, affected nets and object IDs, reference and pad ID when applicable, layer or side, witness points or bounds in board mm |
| Decision | Actual value, units, comparator, threshold, precision, rule source and revision, severity, and the reason for any exception |
| Coverage | Requested, evaluated, excluded, and unresolved counts, with reasons. Represent missing evidence explicitly. |

Use the existing [inspection status rules](../../../../src/py/easyeda_powertoys/inspection.py). For optional SDK checks, report proven violations, advisory risks, incomplete measurements, and verified measurements separately. Never label an empty selection or an unsupported case as a successful check. A reviewer can exclude an item only with a scoped reason. Preserve its evidence.

For hard minima, reject a proven value below the limit. Accept equality when exact. For maxima reverse the comparison. When geometric uncertainty crosses a limit, refine the measurement or report it as unresolved. Test both sides of every boundary. Keep registration tolerance separate from manufacturing tolerances. Reject negative dimensions, nonfinite values, contradictory definitions, and wrong units before classification.

Never infer a release decision from an empty failure list. Preserve critical failures when another measurement lacks evidence. Report raw geometry separately from project decisions.

## Run the targeted checks

Run from the repository root with the development environment active. Replace the test paths with those named in the PR. Keep SDK and Cruncher test invocations separate. Run A1 and the workflow smoke test separately. Use the new production tests once A3 lands.

```sh
python -IB -m pytest -q -p no:cacheprovider tests/test_artwork.py tests/test_native_films.py tests/test_fab_files.py tests/test_eprj3.py
python -IB -m pytest -q -p no:cacheprovider packages/easyeda_cruncher/tests/test_fab_cli.py
```

Run every new fixture as well. Verify the failure before the fix and the expected result afterward. Compare actual object IDs, coordinates, values, counts, and failure categories. Reverse object order and repeat. Reject stale digests and swapped evidence. Verify the input inventory again on success and failure.

For public SDK changes, run [the wheel checks](../../../../tests/wheel.sh). For a workflow dependency, also run [both wheels together](../../../../packages/easyeda_cruncher/tests/wheel.sh). Use the matching installed interpreters for the live check. Confirm imports resolve outside the source checkout. Include the updated Skill and run the worked example. Use full qualification once when it covers the same build and inputs.

```sh
RUN="$(mktemp -d)"
bash tests/wheel.sh "$RUN/sdk"
bash packages/easyeda_cruncher/tests/wheel.sh "$PWD" "$RUN/workflow"
```

## Exercise the live entry point

For Python-only changes, run the installed SDK on the specified saved project or bound export with a separate project script. Record the actual report and a second measurement from a drawing, independent file reader, path inventory, or datasheet. A mock or the synthetic unit case alone cannot close the live box.

For native checks follow the [desktop checklist](../../../../tests/desktop/DELIVERY_ACCEPTANCE.md). Use the [copy and reopen procedure](../../../../docs/NativeDesign.md). Run `easyeda-powertoys --client "$CLIENT" doctor --native-only` first. Confirm `HALF_OFFLINE`, executable, path, project, owned session, Board, PCB, and digest. Stop on mismatch. Never use an online project, the original, or a user window. Release only sessions the tool acquired.

1. Prepare a fresh copy for each case. Where copper changed, repour, save, close, and reopen in an independent session. Record both session IDs and the raw save report. Confirm permitted differences with `pcb.verify_refill`. Use the closed final copy for the commands below.
2. Set `CLIENT` to the checked executable and `MANIFEST` to the verified copy. Choose a new external output directory. If `verify_copy` already produced the corresponding reopened receipt, use that receipt as `CHECK` instead of running another check.
3. Inspect the check result before requesting films. Expect exit 3 for failed design checks. Keep that receipt. Stop the normal export sequence for that case. For a passing check, review ERC warnings, verify session and project identity, and then export.

```sh
OUT="$(mktemp -d)"
CHECK="$OUT/check.json"
FILMS="$OUT/films"
easyeda-powertoys --client "$CLIENT" native-check --path "$MANIFEST" --out "$CHECK"
```

For a clean control without assembly exclusions, run the following commands. Supply `--saved` with the matching raw repour report when verifying the independent reopen. For other variants, also supply `--variant` and the actual repeated `--dnp` and `--mechanical` arguments.

```sh
easyeda-powertoys --client "$CLIENT" native-films --path "$MANIFEST" --against "$CHECK" --out "$FILMS"
python -IB -m easyeda_powertoys.inspection "$MANIFEST" "$CHECK" "$FILMS" > "$OUT/inspection.json"
```

Expect exit 1 for failed inspection, 2 for incomplete evidence, and 0 for measured results or warnings. Check the JSON status and diagnostic lists as well as the exit code. Separately test invalid arguments. Review the real Gerber, drill, BOM, and placement files against the expected objects. Use `--artwork` only on the supported two-layer path.

For a reviewed two-layer control, set `PLAN` to the complete external assembly plan and `VARIANT` to its name. Use a new output directory. Exercise [production packaging](../../../../docs/Fabrication.md#pro-capture-and-verified-production-packages) and verification separately.

```sh
ecr export --path "$MANIFEST" --against "$CHECK" --films "$FILMS" --plan "$PLAN" --variant "$VARIANT" -o "$OUT/production"
ecr export --path "$MANIFEST" --against "$CHECK" --films "$FILMS" --plan "$PLAN" --variant "$VARIANT" -o "$OUT/production" --verify
```

Check member hashes, drill counts, BOM coverage, placement centers, rotations, and sides independently. Repeat against a stale or conflicting input in a separate directory. Expect rejection without a new package or changes to prior files. A four-layer board can use [multilayer inspection](../../../../docs/Stackup.md). Confirm that strict packaging still rejects it. Recheck original digests and unrelated sessions after each run.

## Compare performance

Use [benchmark.py](../../../../tools/sdk_parity/benchmark.py) and its [budget tests](../../../../tests/sdk_parity/test_sdk00_benchmark.py). The following are existing harness budgets applied as proposed acceptance limits. They are not measured performance.

| Level | Fail if candidate median time exceeds | Fail if maximum RSS exceeds | Workload |
| --- | --- | --- | --- |
| P1 | 1.15 times base | 1.20 times base | Existing user operations with equal results. Each batch must last at least 0.5 seconds. |
| P2 | 1.20 times base | 1.25 times base | Existing film or project review workloads with equal results. |

1. Measure the named unchanged operation on trunk first. Use identical locked dependencies, hardware, options, fixture bytes, and output fields. For a behavior fix, use a clean control for timing. Measure the corrected negative case separately.
2. For a new API without a trunk equivalent, benchmark its named existing operation with the new check disabled. Also measure the enabled check on the candidate. Use the same input at N and 2N independent repeated regions or requests with fixed local density. Fail if median elapsed time exceeds 3 times the N value or peak RSS exceeds 2.5 times the N value. These proposed scaling limits flag superlinear growth. Do not present them as trunk comparisons.
3. Place the workload outside the repository. Its `prepare(path, side)` returns a zero-argument callable. Time the named operation inside the callable. Materialize results and include checked counts and stable output in the returned JSON. Exclude volatile paths and timestamps only. Match digests across equivalent operations. For different scales, assert expected work and results separately for each size.
4. Set `BASE` and `CANDIDATE` to isolated environment directories. Set `WORKLOAD` to the script, `INPUT` to the fixed fixture, and `PERF` to a fresh output path. Set `LEVEL` from the PR and calibrate `REPEATS` on trunk. Keep the repeat count fixed. Run the documented comparison.

```sh
python -IB tools/sdk_parity/benchmark.py "$BASE" "$CANDIDATE" "$WORKLOAD" "$INPUT" "$PERF" --level "$LEVEL" --repeats "$REPEATS"
```

The harness warms both sides and keeps seven alternating samples per side. For the scaling check use the same sampling order, with separate size results. Measure each scale with the same candidate environment in both slots and a separate output path. Compare the retained candidate samples across the two runs. Record median, range, maximum RSS, counts, errors, and the end-to-end user operation. Reject output drift, skipped work, retries, or errors. If the control is noisy or the effect falls within the spread, keep the comparison inconclusive. Profile a separate run to identify the limiting work before claiming a performance change.

## Batch acceptance

The [current record](acceptance.md) separates the automated results below from the full batch gates. Keep each combined gate open until its outstanding inputs, review and applicable physical checks are recorded.

- [x] **A software** · Slot, open-tip and six-key rejection matrix, bound process checks, scoped native rule comparison and installed export verification.
- [x] **B software** · Orbit, controlled drawing fixtures, reopened T attachments and independent window areas, plus four trace and via measurements on bound F films.
- [x] **C software** · Probe geometry, two controlled populations, CPL reconciliation, mark fixtures, return transitions and an independent perimeter calculation.
- [x] **Regression** · Full qualification, installed SDK rerun, individual baselines and enabled scaling measurements.

Use the [reverse review](acceptance.md#reverse-review) and the [per-item measurements](acceptance.md#findings-by-item) for current results. Leave these gates open until the outstanding checks are complete.

- [ ] **A** · Match the accepted slot and reject the mirror. Reproduce the duplicate, the masked drill trace, and same-net gap with controls. Review process limits and rule differences independently. Verify the SDK and Cruncher wheels, Pro checks, two-layer export, and four-layer diagnostics. Record operator review for A1, A2, and A3.
- [ ] **B** · Repeat one hardware and one capacitor case on both faces. Compare against dimension drawings and post-refill copper. Verify each bypass path with an independent layer trace. Separate soldering risk from measured thermal behavior.
- [ ] **C** · Review one complete assembly variant and one changed population. Account for all requested probes, boot modes, visible marks, and return transitions. List unresolved enclosure, firmware, and laboratory checks separately.
- [ ] **Final** · Use `bash tools/qualify.sh` at the root for full offline regression, including both wheels and documentation. Append verified copy manifest paths for applicable real inputs. Reuse unchanged evidence. Repeat affected native checks on fresh copies. Record exact blockers and independent engineering review. Build, delivery, and publication remain separate decisions.

For each change, append a single evidence line with its ID, revision, fixture digest, external run identifier, test result, live result, performance ratios, review state, and open risks. Keep any failed attempts that explain a changed decision. Do not commit private paths or board data.
