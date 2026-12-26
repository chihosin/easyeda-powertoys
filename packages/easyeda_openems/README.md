# EasyEDA to openEMS

Inspect a saved EasyEDA Pro board, export its electromagnetic geometry and run transmission-line experiments with [openEMS](https://docs.openems.de/en/latest/). The adapter is experimental. It reads a project copy without opening the editor. Installation, extraction and report review work without a solver.

[Explore the Simcom A7680C Shield study](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#rf-feed-and-usb) · [Check mesh convergence](#check-rf-mesh-convergence) · [Compare layouts](#four-ports-and-layout-comparisons)

![Simulated electric field above an open RF feed at three frequencies on the same relative scale](https://raw.githubusercontent.com/chihosin/easyeda-powertoys/main/docs/images/a7680c-shield-field.png)

The views above use one feed excitation with open antenna pads. For a first run, use the synthetic line below. The SDK and adapter can prepare it on a machine without the native solver.

Install the SDK and adapter wheels from the same [GitHub Release](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#install-from-github-releases) or use the checkout below. If you already installed both wheels, start the example at `OUT=`.

## Try a reference line

From a [source checkout](https://github.com/chihosin/easyeda-powertoys), use Python 3.12 and uv. The commands below generate a synthetic two-layer project, freeze its copper and settings and inspect the grid. They never launch a solver.

```sh
uv sync --locked --python 3.12 --all-packages
source .venv/bin/activate
OUT="$(mktemp -d)"
easyeda-openems coupon --out "$OUT/line"
easyeda-openems prepare --path "$OUT/line/source/line.eprj3" --board b \
    --settings "$OUT/line/settings.json" --out "$OUT/case"
easyeda-openems preflight --case "$OUT/case/case.json" --out "$OUT/grid"
```

The example uses an ideal 2.2 mm wide strip on a 1 mm dielectric with relative permittivity 3.66. The board is 60 × 20 mm. A 50 Ω wave reference and two measurement planes 30 mm apart let you compare the extracted characteristic impedance and transmission delay against a nominal 50 Ω line.

With a managed installation of v0.5.1 or later, [register or build the solver](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#optional-native-tools) using `easyeda-powertoys install openems`. On Windows, register a separately installed solver with `easyeda-powertoys install openems --python PATH`. You can then omit `--python "$SOLVER_PYTHON"` from the commands below. An explicit interpreter always takes precedence.

For v0.5.0 or a manual installation, set `SOLVER_PYTHON` to the absolute path of a trusted Python executable that imports openEMS, CSXCAD and NumPy. Frequency-domain field maps also require h5py. The tested bindings were openEMS 0.37.0 and CSXCAD 0.7.0. Follow the [upstream installation guide](https://docs.openems.de/en/latest/install/index.html). The wheel contains the adapter and its worker. Install the native libraries separately. The worker needs neither the EasyEDA SDK nor Shapely.

```sh
easyeda-openems geometry --case "$OUT/case/case.json" --python "$SOLVER_PYTHON" --out "$OUT/geometry"
easyeda-openems run --case "$OUT/case/case.json" --python "$SOLVER_PYTHON" --out "$OUT/run"
easyeda-openems report --run "$OUT/run" --out "$OUT/report"
easyeda-openems view --run "$OUT/run" --drive 1 --out "$OUT/fields"
```

Open `fields/index.html` locally. Switch E and H, frequency or height, toggle the top copper and move the cursor to read the nearest sample. A PNG preview shows the first plane. The color scale for each field uses one peak across all frequencies and heights for the selected drive. Both views exclude the absorbing PML cells from the displayed region and peak. The raw arrays preserve the entire grid. Colors cannot establish absolute field strength across runs.

Read `grid/preflight.json` before spending solver time. It lists grid dimensions, port coordinates and unresolved holes. `estimated_bytes` budgets one active worker. `max_jobs` limits concurrent workers under the memory budget and `field_bytes` estimates the raw complex arrays for all drives. A ready grid passes necessary sampling checks. Inspect the actual current return and refine independently to establish numerical convergence.

The geometry command writes a CSXCAD inspection model. The run command writes a complete FDTD XML model for each excitation, raw probes, logs, wave data and optional field data. Each excitation runs in its own directory. The default uses one worker and one thread. Set `mesh.threads` to request 1–64 threads per solver. Pass `run --jobs N` to execute up to N drives concurrently. The aggregate estimate must fit `mesh.max_bytes`. A worker error or timeout cancels the other active drives. The default timeout is 600 seconds per excitation. Choose a fresh destination outside project and input directories for every stage.

## Read the result before using it

Inspect `report/report.json` even after a successful command. A completed diagnostic report can contain a rejected simulation.

- **screened** means the numerical checks passed on this grid. Check spatial convergence separately.
- **exploratory** limits interpretation to an idealized model, for example a vertical port or a board with holes, pads or lumped loads. These reports cannot rank designs.
- **rejected** covers a missing energy stop, step cap, unused primitives, insufficient incident spectrum, excessive residual incidence, window sensitivity, passivity or reciprocity failures. No Touchstone file is produced. A failed worker leaves a separate diagnostics directory.

The offline reader verifies the file hashes and recomputes the frequency-domain waves from the raw probes. The matrix satisfies `B = S A` with a separate drive per column. A and B are incident and outgoing voltage waves at the declared measurement planes with a common real impedance. The solve accounts for residual incidence from inactive ports. Port line impedance is reported separately. The reader stores complex values as real and imaginary pairs. Touchstone uses Hz and RI format.

The screening limits are engineering defaults for the synthetic example. Incident amplitude must stay above 1% of its peak, inactive incidence below 10% of the drive and the incident matrix condition number at most 10. Removing the final 5% of each trace must change S by at most 0.04. Maximum singular value is limited to 1.05 and reciprocity error to 0.025. These tolerances allow numerical error. No result establishes assembled antenna match, efficiency, radiation, compliance or hardware accuracy.

## Use a project copy

Inspect the [saved project](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#inspect-a-board-without-opening-the-editor) for its Board UUID. Set `MANIFEST`, `BOARD`, `SETTINGS` and optionally `CHECK`. A matching native-check/2 receipt on a single-board project binds the repoured copper. Omit the check option to read saved fills. Review any native warnings separately.

```sh
easyeda-openems prepare --path "$MANIFEST" --board "$BOARD" --settings "$SETTINGS" \
    --check "$CHECK" --out "$OUT/design"
```

Use an empty JSON object for geometry inspection in `case.json` or adapt the generated coupon settings. Missing settings stay unresolved until you prepare a new case. The CLI never runs project scripts. A digest detects changes and does not authenticate the author of a file.

- Coordinates are millimeters from the lower left of the board bounding box. X points right, Y up. Subtract the SDK X origin and subtract the SDK Y coordinate from the stored Y origin. Z starts at the bottom copper. The case preserves raw thicknesses and physical layer order. CSXCAD uses PEC sheets, collapses exterior foil thickness and splits internal foil thickness across adjacent gaps. Dielectrics have priority 1, copper 10, plated walls 11 and finished air bores 12. Through slots retain their shape. Solder mask, surface finish and component bodies are omitted.
- Supply `materials` with `source`, `band_hz`, `copper` set to `PEC`, `plating_mm`, and top-to-bottom arrays `epsilon_r` and `dielectric_S_m`. Conductivity is constant in S/m. A loss tangent is not a conductivity. Use the declared frequency range only.
- Set `variant`, `analysis.mode`, positive ascending `frequencies_hz`, common `reference_ohm`, maximum `steps` and `end_ratio` (energy fraction). Mesh steps follow X, Y and Z. Air margins and boundaries follow −X, +X, −Y, +Y, −Z, +Z. Limits include grid growth, cells and estimated memory. The estimate is a preflight check, not an OS memory limit. Field planes must land on grid lines above the top sheet.
- Optional `mesh.pin_walls` inserts grid lines through missing plated walls while keeping the base grid. Optional `x_lines_mm` and `y_lines_mm` in `mesh` pin sorted, distinct interior coordinates. Inspect the new minimum step, growth and resource estimates. Inserting a line may change a snapped port position. A missing bore or plated wall blocks normal runs. Use `run --diagnostic` to inspect a blocked model only. Unresolved holes force rejection even if the solver reports sufficient decay.
- Use the coupon's `msl` port layout for uniform X-directed two-layer lines with continuous bottom ground. The generated microstrip port must coincide with existing metal. Feed and measurement shifts are measured inward from the corresponding X boundary. Reference planes are the measurement planes. No additional de-embedding is applied.
- A vertical port such as `{"type":"vertical","pad":"U2.32","net":"RF_MAIN","return":"GND"}` connects a top pad to the next copper layer. Alternatively use `xy_mm` in solver coordinates. The solver uses the nearest grid node on each conductor. Always inspect the discretized return path before interpreting the fields.
- Map fitted top-side devices in `loads`. An example is `{"model":"series","terminals":[{"pad":"L1.1","net":"RF_MAIN"},{"pad":"L1.2","net":"RF_TUNE"}],"values":{"L":2.2e-9}}`. Series R, L and C use Ω, H and F. Endpoints must align on one grid axis. Use `short` for ideal links and `open` for explicitly omitted branches, without element values. Unlisted components contribute pad copper only. Frequency-dependent vendor models and cropped returns are unsupported.
- Field dumps are frequency-domain HDF5 files with complex vectors in solver excitation units, node interpolation and component order X, Y, Z. Companion NumPy arrays have axes frequency, component, X, Y. The display normalizes magnitude in dB relative to a peak. It does not convert the source excitation to a measured power.

## Diagnosing a rejected board

Start with `preflight.json`. The model keeps physical copper islands. If partitioning a sheet around holes leaves a piece without a sampled electric edge, the mesher joins it to a touching piece on the same sheet only when their union is a simple polygon. Check `merged_slivers`, `drill_issues` and the solver log. Any unused primitive still fails the screen.

Inspect the resolved `loads` in the preflight file and `resolved_loads` in the report. The adapter uses pad centers to identify contacts. It excludes edges already inside the terminal copper from a lumped element's span. A missing gap, intervening conductor or repeated terminal is an error.

Single reactances use the native one-element branch. For a series R and L without C, the adapter avoids the [series inductor precision issue in openEMS 0.37.0](https://github.com/thliebig/openEMS/issues/241). By default it assigns the first free edge from the first terminal to R and the remaining span to L. With `mesh.rf` the junction stays at the gap midpoint as the pitch changes. The two adjacent `sections` share a grid node. Resolve at least two free edges, inspect the junction and check sensitivity to the contact geometry. This approximation retains the specified total R and L. It does not model a package. Compound loads containing C use the native series model.

On grids with resolved drills and vertical ports the adapter samples planar edge midpoints and vertical lines inside plated walls. It rejects contacts without a conductor, bridges between named nets and disconnected contacts on the same net, including returns and fitted loads. This geometric approximation preserves unrelated islands. Recheck the solver model independently, especially around narrow necks, vias and gaps. Use local mesh lines to resolve small features and repeat the checks after changing pitch.

Check `openEMS_run_stats.txt` and the actual energy stop for every drive. A longer time window helps a decaying transient. Persistent late growth calls for an independent boundary test. Keep the board, loads and port coordinates fixed. Place the board, feeds and field planes clear of any absorbing cells except for an intentional microstrip continuation. For a full board with six `PML_8` faces, allow more than eight air cells on every side. Increase the external air domain separately from the board mesh resolution. Use `--timeout` to budget setup and solve time per drive.

Optional `mesh.air_cells_mm` replaces `air_step_mm` with six sequences of positive cell widths, ordered like `air_mm`. Each sequence starts at the board and extends outward. Its sum must equal that side's air margin. Use an empty sequence for a zero margin. Grid growth and wavelength checks still apply. Compare changes to material conductivity or inductor Q as separate physical hypotheses. Keep unverified component losses and open antenna loads explicitly labeled in the assembly variant.

For example, to run all four drives of an already prepared pair concurrently, first verify that `max_jobs` is four. Set `mesh.threads` before preparation to limit the thread count of each worker. Choose a timeout that includes material setup and the full decay window.

```sh
easyeda-openems run --case "$PAIR_CASE/case.json" --python "$SOLVER_PYTHON" \
    --jobs 4 --timeout 10800 --out "$OUT/pair-run"
easyeda-openems report --run "$OUT/pair-run" --out "$OUT/pair-report"
```

## Check RF mesh convergence

For an experiment with vertical ports, add an `rf` object under `mesh`. Select the actual top-layer signal nets along the path, including sections separated by fitted parts. This example assumes a top dielectric with at most two cells in the base mesh.

```json
{"nets":["RF_MAIN","RF_TUNE"],"pitch_mm":0.125,"depth_cells":2}
```

The mesher projects the selected copper and contacts onto X and Y. It pins port and fitted pad centers, gap ends and midpoints. It tries to center long axis-aligned copper edges between samples, giving priority to contacts. `pitch_mm` is the target spacing and must fit both base in-plane step limits. Edge alignment can stretch an interval up to 1.25 times the target within the base limits. Check the actual grid after wall pinning and growth control, especially at bends and narrow gaps. Refinement along any axis extends across the simulation domain.

`depth_cells` divides the top dielectric down to the first reference layer into 1–128 cells. It cannot coarsen the original layer. Set `max_growth` above one. The mesher splits abrupt transitions while retaining the original air sample heights. Review `refinement` in preflight and report output. It records the projected bounds, the number of edge adjustments before wall pinning and the depth. A small time step can make otherwise feasible models expensive.

Point contacts and lumped elements can change their effective cross sections as the mesh changes. To isolate the surrounding grid, optionally set `contact_mm` and `surface_mm` inside `mesh.rf`. The first reserves the neighboring X and Y samples for vertical ports and the transverse samples for fitted elements. It must fit both global in-plane limits and may exceed the target pitch by at most 25% to preserve reserved cells during refinement. It also partitions each half of a fitted gap into equal intervals no longer than that spacing. The second reserves one cell above and one below the top sheet. It requires air above the board and at least two cells in the dielectric. Check preflight for conflicts with manual lines, plated walls or growth limits. The command rejects changes in the internal sampling of nonzero impedances when `contact_mm` is set.

For example, a controlled contact study might reserve 0.10 mm in plane and 0.05 mm vertically, and use pitches of 0.12, 0.10 and 0.09 mm at depths of four, five and six cells. Use dimensions appropriate to the actual geometry. This tests bulk refinement at one contact resolution. Run a separate study to check how the chosen contact resolution affects the result.

Freeze the frequency samples and an absolute complex S tolerance before solving. Prepare, preflight and run at least three levels, for example at 0.125, 0.105 and 0.090 mm with two, three and four cells through the top dielectric. Change only these two settings. Pass the **run directories** in order.

```sh
easyeda-openems convergence --runs "$OUT/base/run" "$OUT/mid/run" "$OUT/fine/run" --limit 0.10 --out "$OUT/spatial"
```

The command verifies each run, recomputes the probe results and rebuilds the model. It requires unchanged sources, solver versions, contacts and load sections, increasing X and Y sample counts within the same bounds, and increasing depth and total cell count. Rejected runs or unmatched studies raise errors. Read `spatial/convergence.json` even on exit code zero. For each pair of zero-based levels it lists the largest absolute **complex difference** across matrix entries at each frequency. The worst pair, including the two endpoints, determines `within_tolerance` or `not_converged`. This measures sensitivity at the chosen samples. Exploratory results remain ineligible for layout ranking. Check the domain and component assumptions separately.

## Four ports and layout comparisons

Generate a pair with `coupon --pair`. The four single-ended ports are near positive, near negative, far positive and far negative. Each line has its own excitation at each end. Mode `pair` emits a single-ended .s4p and mixed Sdd11, Sdd21 and Scd21. Difference and sum waves use a factor of 1/√2. Differential and common references are 2Z and Z/2. Mode `coupled` labels victim-side near-end S21 and far-end S41 with port 1 driven. The [four-port example](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#what-reaches-the-usb-connector) uses an exploratory bare board. USB compliance requires separate testing.

Freeze a comparison rule before evaluating the layouts. For example, save the following as `rule.json`.

```json
{"change":"Add a shunt stub between the ports","metric":"S11","goal":"minimize","mesh_tolerance":0.10}
```

```sh
easyeda-openems compare --left "$LEFT/report.json" --right "$RIGHT/report.json" \
    --rule rule.json --out "$OUT/comparison"
```

The baseline command gives magnitude deltas and an inconclusive decision. For a decision, pass four more report paths to each of `--left-study` and `--right-study` in this order: two progressively finer grids, a larger air domain and a changed dielectric constant. Change only the specified parameter on the same source. A comparison requires matching actual grids, stack, electrical settings and variations across candidates. The two base layouts must have distinct geometry to get a preference. It uses the maximum magnitude for minimization or minimum for maximization. Its sensitivity estimate sums the two refinement changes, domain change, material change and time-window change. Unstable refinements or overlapping intervals leave the outcome inconclusive. The result is a numerical preference for that metric only.

## Reproduce the live checks

From the repository root, keep the installed CLI on PATH and select the same solver interpreter as above. The optional test runs an independent CSXCAD box model, a two-port line, a symmetric pair, a deliberately capped line and a two-pad series RL load. It compares geometry counts, solver grids and raw waves, and checks the offline viewer size. It checks the reference impedance and delay, reopens successful Touchstone files with scikit-rf and verifies rejection of the capped run. The RL fixture checks the split network against the independent series impedance response in a 50 Ω system. Its maximum absolute magnitude error must stay below 0.08 for both reflection and transmission. Temporary solver outputs are removed afterwards.

```sh
uv run --no-project --python 3.12 --with scikit-rf==2.3.0 python -IB packages/easyeda_openems/tests/live.py --python "$SOLVER_PYTHON"
```

See the [qualification record](https://github.com/chihosin/easyeda-powertoys/blob/main/engineering/plans/completed/easyeda-openems/evidence.md) for grid sensitivity and limits on interpretation.
