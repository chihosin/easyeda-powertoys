# Integrate openEMS with EasyEDA PowerToys

**Technical acceptance completed on 2026-12-23 for the experimental first release.** The seven stages passed their local checks and [performance budgets](evidence.md#performance-baselines). The operator [accepted all five review items](evidence.md#operator-review). The [first distribution plan](../../active/first-distribution/README.md) tracks packaging and publication separately.

The adapter extracts saved EasyEDA copper, launches a separately installed solver and inspects results offline. The [three finest RF grids with fixed contacts](evidence.md#rf-refinement-with-fixed-contact-sampling) passed. Other grids exceeded the limit. The Shield RF and USB studies remain exploratory. Only qualified reference structures were ranked. Assembled antenna performance, USB compliance and a preference between real board layouts are outside this acceptance.

## Implementation

The IDs below group implementation and qualification work. The adapter lives in one workspace package. Mesh sampling and RF refinement are in `mesh.py` and `refine.py`, materials and geometry share `geometry.py`, and each stage validates its own inputs. EM06 shares port and solver code with EM03. EM07 reads archived reports independently of EM05.

| ID | Stage and deliverable | Requires | Files in scope | Operator review before merge |
| --- | --- | --- | --- | --- |
| EM01 | P0. Extract a physical board | None | Package metadata, `adapter.py`, workspace files | No |
| EM02 | P0. Rebuild geometry in CSXCAD | EM01 | `geometry.py`, `worker.py` | No |
| EM03 | P0. Solve a reference line | EM02 | `mesh.py`, `ports.py`, `solver.py`, `worker.py`, `results.py`, `cli.py`, package metadata | Yes, command and report |
| EM04 | P1. Inspect a real RF feed | EM03 | `adapter.py`, `geometry.py`, `mesh.py`, `refine.py`, `ports.py`, `solver.py`, `worker.py`, `results.py`, `convergence.py` | Yes, RF assumptions and warnings |
| EM05 | P1. Inspect fields offline | EM04 | `viewer.py`, `fields.html`, `cli.py`, package metadata | Yes, viewer |
| EM06 | P2. Analyze a differential pair and coupled lines | EM03 | `ports.py`, `worker.py`, `results.py` | Yes, port mapping and report |
| EM07 | P2. Compare qualified candidates | EM04, EM06 | `artifacts.py`, `compare.py`, `cli.py`, usage guide | Yes, comparison decisions |

Use `packages/easyeda_openems/` as the package root and `src/py/easyeda_openems/` beneath it for modules. Each PR owns its package tests and README updates. EM01 may edit root `pyproject.toml`, `README.md`, `ARCHITECTURE.md`, `CONTRIBUTING.md`, `tools/check_docs.py`, `tools/artifacts.py`, and `tools/qualify.sh`. Update `uv.lock`, installed command checks, and distribution checks whenever metadata or entry points change. EM07 may add an example to the [bundled SDK guide](../../../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/sdk.md).

## Decisions and evidence

- Follow the [package boundary](../../../../ARCHITECTURE.md) used by [KiTherm](../../../../packages/easyeda_kitherm/README.md). Read the [physical copper](../../../../docs/Stackup.md) directly. Keep KiCad, KiTherm, Rust, and solver imports out of the SDK.
- The workspace interpreter loaded the SDK and Shapely. The separate solver interpreter loaded openEMS and CSXCAD. Pass a versioned, package-private JSON case to an explicitly selected solver interpreter. Ship a self-contained Python worker with the adapter wheel. Run it by file path with an argument list. It must work without the SDK or Shapely. Run extraction and inspection without native bindings.
- A synthetic board round trip preserved four pads and one trace. A separate XML probe found the grid and properties in CSXCAD output. Only the openEMS export included the FDTD settings. Save the complete model with `FDTD.Write2XML` and retain the case for port reconstruction. Neither probe ran a solve.
- Start with two copper layers, through vias, plated through holes, and unplated cuts. Preserve plated slots on Simcom A7680C Shield. Reject unsupported spans and ambiguous materials. Keep board coordinates, device data, operating limits, and scoring in external project files. Defer radiation patterns, thermal coupling, and compliance claims.

## Case and run contract

| Artifact | Owner | Required content |
| --- | --- | --- |
| `settings.json` | Project | Unit-tagged materials and model sources, assembly variant, port terminals and polarity, loads, band, domain, boundaries, mesh, resource caps, convergence tests, and comparison limits |
| `case.json` | SDK adapter | Schema version, source and settings digests, physical geometry, transforms, port and material bindings, unresolved inputs, and hashes of auxiliary files |
| `run.json` | Solver worker | Case digest, interpreter and library versions, grid, per-excitation XML and raw data hashes, stop evidence, exit codes, numerical checks, and complex results |
| `report.json` | Offline reader | Run digest, SI units, reference planes, solver status, physical assumptions, permitted claims, uncertainty by metric, and reasons for exclusion |

Validate schemas, finite values, units, and digests at each file boundary. Keep relative references within the artifact directory. Pass data only to the worker. Never execute project-supplied scripts. Preserve raw solver probes so an independent reader can reproduce the reported values. Report missing bindings before launching a solve. Use openEMS 0.37.0 and CSXCAD 0.7.0 as the initial test pair. Record the actual NumPy and field reader versions.

Write each stage to a fresh directory outside the source. Resolve aliases, reject existing destinations, stage results, and publish atomically. On timeout, cancellation, or a nonzero exit, stop only the owned worker and its solver processes. Retain labeled diagnostics separately. Test interruption, retry, and a damaged artifact. Never accept partial files as a completed run.

## PR evidence checklist

The checklist below preserves the original review requirements for the submission. The boxes track evidence recorded in a pull request. See the [qualification record](evidence.md) for completed local checks and operator decisions.

Check each box only after recording the revision, command, input digests, observed result, and evidence location in the PR. Keep real boards, fixtures derived from them, logs, and simulation outputs outside Git. Use synthetic boards in tests. Preserve the existing [regression baseline](../../../../CONTRIBUTING.md). Run `bash tools/qualify.sh` for workspace integration and before closing the plan. Keep live solver checks separate and explicit. A skipped solve leaves its live box open.

For each performance check, run the stated reference on current `main` first. When the feature is new, use the independent reference named in the box. Record the baseline before running the candidate. Fix input, versions, hardware, and thread count. Count completed work and reject invalid outputs. The limits below are proposed regression budgets. They make no claim about measured speed or electrical accuracy.

Keep numerical convergence and physical validity separate. Apply the EM03 numerical checks to each excitation in EM03, EM04, and EM06. Failed or incomplete runs can supply diagnostic plots only. Restrict open loads and unverified component models to named exploratory cases. Require independent reference data with stated uncertainty before claiming accuracy on assembled hardware. A missing model or measurement leaves that claim open.

## EM01. Extract a physical board

- [ ] **Base and files.** Start on `main`. Create the EM01 package and workspace files. Preserve existing KiTherm edits. Register the adapter with uv and include its installed wheel in solver-free checks.
- [ ] **Change.** Hash the complete project with `Project.read` before extraction. Select the Board UUID. Use `CopperBoard.from_project` and `Stackup`. For single-board projects use `native.read_check` to bind a supplied `native-check/2` receipt to the project, board, PCB, and pages. Reject failed checks and record warnings and the receipt seal. Reject this receipt mode on multi-board projects. Recheck the source digest before publication.
- [ ] **Result.** Write `case.json` to a fresh external directory. Include source identity, units, axis transform, physical layer order, thicknesses, per-net polygons with holes, drills, plating, and source IDs. Distinguish saved copper from verified Pro readback. Record any missing material or port inputs as unresolved.
- [ ] **Unit.** Reject stale receipts, incomplete fills, missing thicknesses, wrong boards, and output paths inside the source. Test mirrored pads, arcs, annular lands, floating copper, plane voids, board cutouts, and non-plated footprint holes. Record any excluded islands and their effect on field calculations.
- [ ] **Live.** Install the SDK and adapter wheels in a clean environment without openEMS. Extract a synthetic two-layer project. Compare each layer and net with [drilled metal](../../../../src/py/easyeda_powertoys/measurements.py). Also check a hand-dimensioned fixture independent of the SDK. Require matching topology, inverse-transformed geometry within a declared rounding tolerance, and unchanged source bytes.
- [ ] **Perf.** Count full project parses with a Python call trace. Compare with one direct SDK extraction on the same fixture. Fail above one parse per case. Count the final digest separately.

## EM02. Rebuild geometry in CSXCAD

- [ ] **Base and files.** Wait for EM01. Use the EM02 modules and a solver-side test fixture.
- [ ] **Change.** Resolve dielectric constant, loss model, conductivity, and plating thickness from the external case settings. Record frequency range and provenance. Allow ideal conductors only by explicit choice. Reject unresolved geometry or material inputs before geometry export. Decompose polygons with holes on the SDK side. Set the CSXCAD grid unit to 0.001 metres. Preserve board cutouts, pour voids, annular rings, and plated walls.
- [ ] **Result.** Export geometry XML and a layer report. Document the Y-axis conversion, origin, Z datum, layer elevations, and material priorities. Model finished bores and plating separately. Remove air voids from the dielectric. Check actual material occupancy at overlaps. Record each approximation and reject features that would silently disappear.
- [ ] **Materials.** Specify copper as a volume, a sheet, or an explicit perfect conductor. Record solder mask and surface finish assumptions. Distinguish dielectric loss tangent from conductivity. Validate the frequency response of the selected loss model over the band. Restrict single-frequency approximations to their declared range.
- [ ] **Unit.** Cover a slotted hole, an unplated hole, an asymmetric board, and a ground plane with an isolated signal via.
- [ ] **Live.** Reopen XML in a fresh CSXCAD process. Compare layer elevations, cross sections, and connectivity with the fixture. Require an empty drill bore, a continuous plated wall, and no signal-to-ground bridge. Freeze coordinate tolerance before export.
- [ ] **Perf.** Count XML geometry objects on a rectangular coupon. Compare with the equivalent hand-built CSXCAD model on `main`. Fail above twice the reference count. Inspect any decomposition of simple rectangles.

## EM03. Solve a reference transmission line

- [ ] **Base and files.** Wait for EM02. Add the EM03 modules and the proposed `easyeda-openems` entry point.
- [ ] **Change.** Separate `prepare`, `run`, and `report`. Validate explicit port contacts, return conductors, reference planes, impedance, band, boundary conditions, and mesh limits. Estimate cell count and memory before launch. Refuse over-budget runs. Keep failed runs separate from accepted results.
- [ ] **Ports.** Use a uniform feed section for a microstrip port. Account for the conductor that `AddMSLPort` creates. Compare the metal before and after adding ports. Reject a changed gap, extra short, or altered stack. Verify feed direction, measurement plane, and de-embedding with two line lengths. Distinguish the calculated line impedance from the selected wave reference impedance.
- [ ] **Grid.** Resolve copper edges, gaps, plated walls, dielectric interfaces, and port contacts. Check connectivity again on the discretized model. Record the minimum cell, growth limits, stable time step, absorbing layer clearance, air margins, and dump size. Test for boundary reflections separately from spatial refinement.
- [ ] **Installed workflow.** From outside the checkout, exercise the proposed commands below with the installed wheel and a separate solver interpreter. Check that preparation leaves the solver idle and reporting reads saved data without another solve.

```sh
easyeda-openems prepare --path "$MANIFEST" --board "$BOARD" --settings "$SETTINGS" --out "$CASE"
easyeda-openems preflight --case "$CASE/case.json" --out "$GRID"
easyeda-openems run --case "$CASE/case.json" --python "$SOLVER_PYTHON" --out "$RUN"
easyeda-openems report --run "$RUN" --out "$REPORT"
```

- [ ] **Native evidence.** Repeat `prepare` with `--check "$CHECK"` on a single-board copy. Require the same receipt seal in the case. Reject an unrelated receipt before launching the worker.
- [ ] **Result.** Give each excitation its own directory. Save the resolved case, full XML, versions, solver log, stop reason, and complex S parameters. Bind results to case and model digests. Excite each port separately with the others terminated. Write a Touchstone `.s2p` file only for a complete matrix.
- [ ] **Numerical checks.** Freeze frequency samples and tolerances before solving. Require an adequate incident spectrum at each sample. Normalize outgoing waves by the driven incident wave at the declared planes. Verify termination of every inactive port. Record [EndCriteria](https://docs.openems.de/en/latest/python/openEMS/openEMS.html) as an energy ratio. Check the actual stop reason and time-window sensitivity. Reject missing decay evidence, an early step cap, or nonfinite data even on exit code zero.
- [ ] **Unit.** Reject reversed or floating ports, unresolved gaps, invalid frequency samples, missing bindings, and truncated runs. Reopen Touchstone with an independent reader. Verify frequency units, port order, reference impedances, and complex phase with an asymmetric fixture.
- [ ] **Live.** Build a nominal 50 ohm microstrip coupon using the [openEMS microstrip example](https://docs.openems.de/en/latest/python/openEMS/Tutorials/MSL_NotchFilter.html) as a port reference. Omit the stub. Freeze dimensions, band, and expected impedance and delay from an independent transmission-line calculation. Record tolerances and their basis before solving.
- [ ] **Live.** Compare the imported coupon with a hand-built openEMS model at identical reference planes. Check line impedance, group delay from unwrapped transmission phase, complex S11 and S21, reciprocity, and passivity. Use a base grid and two successive refinements. Require the energy target at each level and both refinement deltas within the frozen limits. Perturb the width and verify the predicted impedance shift.
- [ ] **Perf.** Read cell counts from the solver logs at matched resolution. Fail if the imported coupon uses over 1.25 times the hand-built grid. Record timesteps and peak memory for both.
- [ ] **Review.** Show the operator a successful run and a rejected run before merge.

## EM04. Inspect the Simcom A7680C Shield RF feed

- [ ] **Base and files.** Wait for EM03. Use the EM04 modules. Keep the Simcom A7680C Shield case and acceptance limits outside the package.
- [ ] **Change.** Select a saved EasyEDA revision and matching native evidence. Trace the feed from the module through its populated matching network. Include nearby copper, return vias, and ground. Define explicit terminations for every conductor crossing the crop. Reject a cut return path without a validated replacement.
- [ ] **Loads.** Map fitted parts, shorts, and unpopulated branches by pad identity. Retain unpopulated pad copper. Validate a lumped RLC network against a circuit calculation before using it on the feed. Record loss and parasitic assumptions. Reject unsupported vendor models. Require an equivalent circuit or a separately validated multiport calculation for frequency-dependent loads.
- [ ] **Result.** Export complex electric and magnetic field samples with coordinates, heights above a named surface, frequency, units, sample convention, and excitation reference. Record field interpolation on the staggered grid. With open CA-L01 pads, limit the result to qualitative feed inspection. Require a validated load model for assembled input match. Exclude radiation and efficiency claims.
- [ ] **Unit.** Reject stale component mappings and disconnected excitation points. Verify that unknown loads, failed convergence, and estimated losses restrict the claims in the report.
- [ ] **Live.** Compare copper, drill spans, and slots with independently parsed Gerbers and drill exports bound to the same revision. Resolve discrepancies in SDK pad geometry before qualification. Inspect meshed returns and slot walls for opens and shorts. Enlarge the domain and refine the feed mesh separately. Require stable observables within declared limits for quantitative use. Force a step cap and verify that the report excludes the run from ranking.
- [ ] **Perf.** Use an independent, manually bounded CSXCAD grid for the same RF region as the reference on `main`. Fail above 1.25 times its cell count for unchanged geometry and resolution. Record peak memory and field dump bytes.
- [ ] **Review.** Show the operator the modeled feed, omissions, and allowed conclusions.

## EM05. Inspect fields offline

- [ ] **Base and files.** Wait for EM04. Use the EM05 viewer and CLI files.
- [ ] **Change.** Embed board outlines, field samples, and assets in one offline HTML file. Export a standalone PNG preview. Label units, reference level, frequency, height, and convergence state.
- [ ] **Result.** Link the board cursor to the field map. A frequency-specific peak permits relative inspection only. Require a common physical reference for comparisons across frequencies.
- [ ] **Unit.** Check image decoding, sample indexing, axis orientation, and normalization on an asymmetric field.
- [ ] **Live.** Open the report with networking disabled. Switch every frequency and height. Check corresponding board and field positions against raw samples. Reopen the PNG separately. Fail on blank images, missing warnings, or mismatched readings.
- [ ] **Perf.** Measure the combined bytes of uncompressed field arrays and board geometry from EM04 on `main`. Use the same samples in the viewer. Fail if the HTML exceeds twice those bytes plus 512 KiB for scripts and styles.
- [ ] **Review.** Obtain operator review of the offline interaction and preview before merge.

## EM06. Analyze a differential pair and coupled lines

- [ ] **Base and files.** Wait for EM03. Use the EM06 modules and a symmetric four-port coupon.
- [ ] **Change.** Order ports as near positive, near negative, far positive, far negative. Check polarity and return paths. Solve four independent excitations per grid. Use equal real single-ended reference impedances Z. Transform power waves by pairwise difference and sum divided by the square root of two. Record differential reference 2Z and common reference Z/2. Reject unsupported unequal references.
- [ ] **Result.** Export the single-ended matrix as `.s4p`. Label mixed-mode results separately as Sdd11, Sdd21, and Scd21 for forward differential-to-common conversion. Keep USB limits and termination models in the project case. Treat coupling between separate pairs and USB compliance testing as follow-up work.
- [ ] **Crosstalk.** For a separate two-line fixture, use ports 1 and 3 for the aggressor and 2 and 4 for the victim. Drive port 1 with the other ports matched. Report near-end S21 and far-end S41 separately from mixed-mode conversion.
- [ ] **Unit.** Transform a known single-ended matrix independently. Test swapped polarity, missing excitations, and unequal reference impedances.
- [ ] **Live.** Compare the symmetric pair with a known skew added to one trace. Require conversion below the preset upper limit for the symmetric pair. Require the skew response to agree with an independent calculation. Reopen the full matrix in an independent reader and compare the mixed-mode results. Repeat on an EasyEDA USB pair with explicit endpoints before claiming board coverage.
- [ ] **Live.** Compare two coupled-line spacings against an independent coupled-line reference. Freeze the load conditions, frequency band, and absolute complex error tolerance first. Check both victim terminals and the response to exchanging the lines.
- [ ] **Perf.** Count solver launches for four direct excitations on `main` and for the adapter at one mesh density. Fail above four successful launches or on any hidden retry.
- [ ] **Review.** Confirm port order, polarity, and interpretation with the operator.

## EM07. Compare qualified layouts

- [ ] **Base and files.** Wait for EM04 and EM06. Use the EM07 modules and usage guide. Consume saved results without a viewer dependency.
- [ ] **Change.** Compare only qualified results. Verify input hashes and equal frequency samples, loads, materials, port mappings, reference planes, excitation, mesh policies, and normalization. Reject unexplained differences in solver versions or boundary settings. Record intentional design differences. Keep project thresholds and ranking weights outside the SDK.
- [ ] **Result.** Report metric deltas, uncertainty, and exclusions. Estimate sensitivity from mesh, domain, time window, and model variations on both candidates. Freeze the comparison rule before evaluating the layouts. Return an inconclusive decision for missing uncertainty bounds, overlapping intervals, or conflicting metrics without a priority rule. Keep geometric DRC and physical testing separate.
- [ ] **Unit.** Cover identical inputs, a missing frequency, changed loads, mismatched port order, and nonconverged runs.
- [ ] **Live.** Compare a reference with itself, then with a known perturbation from EM03 or EM06. Require zero self-delta and the expected change above uncertainty. Reject an unmatched case and a capped run. Repeat with two eligible EasyEDA candidates before reporting a design preference.
- [ ] **Perf.** Trace solver launches while reading archived reports on `main` and comparing them with EM07. Fail above zero launches.
- [ ] **Review.** Show the operator one supported decision and one inconclusive comparison. Record outstanding evidence before moving the plan to completed work.
