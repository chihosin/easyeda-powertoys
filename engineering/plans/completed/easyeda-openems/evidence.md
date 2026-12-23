# openEMS qualification record

Local work on top of `0c54dfe1e5f4ad52e79de8b67f4c749518400973`, 2026-12-23. The [plan](README.md) records the frozen scope. The seven stages are implemented in the [experimental adapter](../../../../packages/easyeda_openems/README.md). A positive result on a synthetic structure does not qualify an assembled board. Leave the formal PR checkboxes open until the corresponding evidence is attached and reviewed.

## Reproduction

Run `bash tools/qualify.sh` from the root for the solver-free suite and distribution checks. Follow the [live test instructions](../../../../packages/easyeda_openems/README.md#reproduce-the-live-checks) from an installed environment with the solver Python selected separately. The local reference used macOS arm64, Python 3.12, openEMS 0.37.0, CSXCAD 0.7.0, NumPy 2.5.5, h5py 3.16.0 and scikit-rf 2.3.0. The reference structures used one solver thread per drive. The full-board studies below used explicitly budgeted workers. The SDK and solver environments did not share native bindings.

The full local qualification passed, including 64 adapter tests, the SDK, Cruncher, KiTherm and Rust suites. All eight Python artifacts passed `twine check --strict`. The installed four-wheel workflow passed `tools/verify-install.sh`. The installed adapter ran the opt-in checks from outside the checkout. It rebuilt the RF and USB inputs from the same receipt and reproduced the resolved models used in the solves byte for byte. The separate pinned commercial evidence inventory and the hosted release jobs were not run.

The table below identifies synthetic inputs by complete saved-project digest. Configuration changes are separate. Each case also seals its own settings. Keep real project copies, logs, native receipts, models and simulation outputs outside Git.

| Input | SHA-256 |
| --- | --- |
| RL coupon | `c4f6205dddb843133d23da93cf59486e2b7198f91d7484e5c0a2d694be8bd88a` |
| line2 | `5785618489cc2fc7bfdfbf6c01f9dd55275ce68db2b0e6f0adfd9e84edeab33f` |
| stub-base | `0a529e5e78c6d19c73484b7f3cf17693e8110ba8357ddcb226377f1a017b94bc` |
| pair2 | `ec0e65eb09b9fa0c97669e659049501a16a63fcbf10dc4b86e3e091765ce69bb` |
| skew | `61bc07cd7bb2155c5d6474e6e7b1bc38e4b99a8e377dfbec3c57dd0657fdd5be` |
| farpair2 | `95665fc392f27c32af74b06caa9afebeb96c06230b292afbe2a4a5c8ae9df616` |

## EM01 and EM02 · Physical copper and geometry

The installed CLI extracted a two-layer coupon without native bindings. One SDK read and a final directory inventory preserved the input. The strip and ground measured 132 and 1,200 mm². The geometry retained three rectangular primitives before adding ports. An asymmetric synthetic board checked a mirrored bottom contact, an arc, a plated via, a non-plated footprint hole, floating metal and a circular board cut. Incomplete fills and missing thicknesses failed extraction. Tests also cover slots, polygon decomposition, digest changes, blocked output destinations and board selection. A native receipt from another project failed before worker launch.

The Simcom A7680C Shield copy used a matching native receipt with warnings. The four copper elevations in the reopened XML were 0, 0.218, 1.2982 and 1.5162 mm. Independent CSXCAD queries sampled a connector slot and a signal bore at three depths. The bore, plated wall and surrounding dielectric returned their respective materials. On the follow-up grids a separate CSXCAD process reopened the ContinuousStructure element from the FDTD XML. The 183 bores and 175 plated walls each matched the expected material at three depths, giving 1,074 checks per grid.

## EM03 · Two ports

Use the documented coupon at densities 2, 3, 4 and 5. Keep the 1 to 3 GHz sweep at 250 MHz intervals and planes 30 mm apart. The quasi-static estimates were 50 ± 6 Ω and 169 ± 15 ps. The predeclared maximum change in complex S between successive grids was 0.10. Direct box models used the same grids and reference planes.

| Density | Cells reported | Real line impedance at 2 GHz (Ω) | Mean group delay (ps) | Maximum change in complex S21 |
| --- | ---: | ---: | ---: | ---: |
| 2 | 176,418 | 50.21 | 170.26 | — |
| 3 | 569,426 | 48.81 | 178.58 | 0.1564 |
| 4 | 1,319,234 | 49.91 | 176.55 | 0.0384 |
| 5 | 2,541,042 | 49.95 | 172.98 | 0.0670 |

All four energy checks passed. The first refinement failed the complex change limit. The following two passed. Raw probe differences against hand-built boxes were below 0.004 of peak. Widening the trace to 2.8 mm reduced impedance to 41.57 Ω. Moving the output plane to increase separation to 33 mm raised delay to 187.28 ps. A forced 2,200-step cap failed both drives and emitted no Touchstone file.

## EM04 · Shield diagnostics

The Gerber comparison used the same saved PCB bytes. All 175 plated and 8 unplated features matched drill spans and centers within 0.000005 mm. The remaining film slivers beyond a 0.005 mm copper allowance were entirely within 0.0005 mm of hole edges. Do not apply this tolerance automatically to another board.

The feed model used the full board, ideal conductors, nominal lossless substrates, an ideal jumper, nominal inductors and open antenna pads. An independent 30 Ω, 2.2 nH, 4.7 pF series fixture gave peak absolute magnitude differences of 0.051 for S11 and 0.024 for S21 against the circuit estimate, within the preset 0.08. This does not calibrate the fitted parts.

The initial 1,940,436-cell board run reached 13,000 steps with 17 unused primitives and failed the energy, passivity and window checks. The new solver-free preflight blocks this grid because 51 plated walls lack XY node coverage. Setting `mesh.pin_walls` brought the count to zero at 2,298,528 cells. Node sampling alone cannot establish the continuity of a discretized wall.

The pinned grid ran to the 24,000-step cap. The number of unused primitives fell to seven. The peak singular value was 1.457 and the window sensitivity was 0.405. Both exceed the screening limits. The process used a measured maximum resident size of 852,066,304 bytes, above the preflight estimate of 839,414,272 bytes. That run remains rejected. The preflight now budgets solver overhead separately from the complex field arrays. No one-port Touchstone file was exported.

### Full-board follow-up

A matched native receipt with warnings binds all follow-up runs to the same four-layer copy. The private evidence index records source, receipt, settings, case, grid, run and report digests. The model keeps all board copper. No antenna, solder mask, package or enclosure model is present.

- Rejoin only touching fragments from the same sheet when their union has no holes. Rebuilding every net preserved component counts. The total symmetric difference was below 0.0000001 mm². Seven partitions were rejoined for the nominal RF grid and ten for USB. No solver warning was suppressed.
- Trim the lumped-element spans to the free grid edges between terminals. Verify each endpoint. The independent 4.3 nH reactance control had maximum magnitude errors of 0.0607 and 0.0546 or less for reflection and transmission against a series-circuit calculation. The limit was 0.08.
- Sample planar edge midpoints and plated wall nodes. An independent sparse graph found no cross-net connections. It confirmed the five fitted RF links, both USB paths and the selected returns on the nominal grids. Isolated metal elsewhere remains in the field model.
- Extending the run or enlarging the MUR domain alone failed to establish decay. Use six PML faces with 8 absorbing cells and 12 cells of air per side. Increase to 16 air cells for the domain test. Keep the nominal physical margins when changing the maximum in-plane pitch from 0.18 to 0.16 mm. The time-domain stop remains an energy ratio of 0.0001. Removing the final 5% must change complex S by at most 0.04.
- The lossy sensitivity model uses constant conductivity equivalent to an assumed loss tangent of 0.018 at 1.8 GHz. For each dielectric use 2πfε₀εᵣ times that tangent. For the four RF inductors assume Q of 30 at the same frequency and set series resistance to 2πfL/Q. These estimates do not come from supplier measurements. Retain a separate ideal control. The USB model has no populated inductors.

Use the installed CLI steps in the plan with the archived settings and matched receipt. Select six solver threads for the feed and one drive at a time. Use `report` to verify the archived run before `view`. The first nominal run with native series RL reached −40.35 dB, but its uniform 0.16 mm refinement showed late energy growth. Stop that trial and retain the rejected report. The behavior is consistent with [openEMS issue 241](https://github.com/thliebig/openEMS/issues/241). On that same grid at step 38,744 the original energy was rising at −7.04 dB. Assigning the specified R and L to consecutive spans yielded −23.18 dB at the same step. The installed two-pad control checked the new representation against a 1.62 Ω and 4.3 nH series circuit. The maximum absolute magnitude errors were 0.0656 and 0.0583 or less for reflection and transmission, within 0.08.

Each rerun kept the same project, settings, resolved contacts, grid and physical R and L values as the corresponding native trial. The table compares runs with the revised representation only. Check complex S11 at 0.9, 1.8 and 2.6 GHz. Require a maximum absolute change of 0.10 for each perturbation.

| Study | Steps | Stop (dB) | Peak magnitude | Window change | Maximum complex change |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nominal | 67,580 | −40.36 | 0.90343 | 0.00513 | — |
| Larger air domain | 66,054 | −40.27 | 0.90213 | 0.00465 | 0.00308 |
| Finer uniform grid | 71,687 | −40.49 | 0.90043 | 0.00516 | 0.08982 |

All three runs had zero unused primitives. The raw probes and independently reopened Touchstone files agreed within 1e-11. Uniform refinement moved the snapped reference and changed the sampled length of the lumped elements. Its result is close to the preset limit. Changing how the elements are represented on the nominal grid alone moved complex S11 by up to 0.10824 against the original native RL run. Keep this model sensitivity visible. Do not interpret the open-pad values as assembled input match.

The ideal control retained PEC, zero substrate conductivity, pure inductors and open antenna pads, using the same six absorbing faces. It failed at the 115,000-step cap and emitted no Touchstone file. Changing only the cap to 240,000 produced a stop at 212,986 steps (−40.31 dB). Window sensitivity was 0.00201 or less. The maximum |S11| was 1.00036, slightly above unity within the numerical tolerance. The decay check therefore succeeded without adding loss. Neither model establishes the correct losses for the assembled board.

### Spatial sensitivity and interpretation

**The initial in-plane checks failed.** A separate contact-controlled study pinned the excitation and the five component gaps. Each gap spanned 0.4 mm on both grids. Both drives reached their energy targets, at 72,000 steps (−40.06 dB) and 77,216 steps (−40.27 dB). The 0.14 mm local grid triggered a small time step warning. At the three frequencies, complex S11 changed by 0.06732, 0.14911 and 0.26908 relative to the 0.16 mm local grid. Two frequencies exceeded 0.10. Retain these results even though the separate uniform refinement passed.

At a straight 0.31 mm section, two conducting edge samples on one grid occupied approximately 0.295 mm of transverse dual-cell width. Four samples on the other occupied 0.395 mm. These are sampling estimates calculated from adjacent grid intervals. They do not indicate a change to the original artwork.

The next diagnostic placed grid lines on both sides of critical trace centers. The previously variable section occupied an estimated 0.335 mm on each grid. The nested refinement kept every existing line, port location and component section. It added 48 X and 119 Y lines in the feed region. Both runs used eight threads and had small time step warnings. With 4,636,960 and 6,819,456 cells they reached −40.82 and −40.07 dB. The absolute complex differences were 0.04963, 0.06299 and **0.11239**. The 2.6 GHz point still exceeds 0.10. Retain the maps for qualitative inspection only. Quantitative use requires a spatial study resolving the remaining sensitivity, including the dielectric depth, diagonal feed and launch, and independent physical evidence.

### RF refinement with fixed contact sampling

The [RF mesh workflow](../../../../packages/easyeda_openems/README.md#check-rf-mesh-convergence) now checks at least three grids using verified raw runs. For this follow-up the same saved board, matching native receipt, copper, open antenna pads, passive feed model, losses, five fitted links, reference and domain were used throughout. All eight runs used one vertical drive with nine threads and a 300,000-step cap. Each series began with three levels. A fourth level was specified before its solve. Retain the first three, last three and full four-level checks. Require every pair in the selected set, including the endpoints, to stay within 0.10 in absolute complex S11 difference at every sample. Do not use differences in magnitude alone.

Both series pin the port, fitted terminals, gap limits and series junctions, then refine the projected top copper and the dielectric to the next layer. The first series lets the sampling around each contact vary. The second reserves 0.10 mm transverse cells and 0.05 mm immediately above and below the top sheet. All four nonzero impedances retain the same four intervals across each gap. The centerline width estimate on the straight 0.31 mm section was 0.31 mm on the three finest controlled grids.

| Contact sampling | Pitch (mm) | Depth | Cells | Steps | Stop (dB) | Window change |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Variable | 0.125 | 2 | 5,440,680 | 95,277 | −40.27 | 0.00576 |
| Variable | 0.105 | 3 | 6,099,520 | 102,167 | −40.27 | 0.00605 |
| Variable | 0.090 | 4 | 7,503,936 | 94,001 | −40.10 | 0.00573 |
| Variable | 0.070 | 5 | 9,678,870 | 113,475 | −40.07 | 0.00503 |
| Fixed | 0.140 | 3 | 5,555,328 | 90,100 | −40.10 | 0.00479 |
| Fixed | 0.120 | 4 | 6,281,925 | 96,720 | −40.03 | 0.00605 |
| Fixed | 0.100 | 5 | 7,134,400 | 111,097 | −40.78 | 0.00631 |
| Fixed | 0.090 | 6 | 8,161,608 | 131,831 | −40.01 | 0.00590 |

The variable series failed with peaks of 0.25008 for the first three levels, 0.14368 for the last three and 0.27801 overall. The fixed series failed with 0.18341 for depths 3–5 and 0.24170 overall. **Depths 4–6 with fixed sampling passed** at the following three frequencies.

| Depth pair | 0.9 GHz | 1.8 GHz | 2.6 GHz |
| --- | ---: | ---: | ---: |
| 4 to 5 | 0.00491 | 0.02086 | 0.00788 |
| 5 to 6 | 0.00587 | 0.07868 | 0.04584 |
| 4 to 6 | 0.00852 | 0.05879 | 0.04861 |

This establishes a bounded change for the selected grids and contact representation. The differences do not decrease monotonically. The two series at 0.090 mm differ by 0.15537 at 2.6 GHz. Both the dielectric depth and contact sampling differ in that comparison, so it cannot isolate either effect. Keep the maps exploratory. The study provides no broadband bound or assembled antenna prediction.

The final wheel reconstructed all eight models byte for byte from the receipt-bound copy. Independent sparse graphs verified the feed and returns without cross-net shorts. All 8,592 additional XML bore and wall samples matched, and rejoining sheets changed total copper area by less than 4e-14 mm² in symmetric difference per model. All runs reported small time steps but no unused primitives. Independent voltage and current transforms agreed with the reopened Touchstone files within 3e-15. Recomputing the pairwise differences from those files reproduced the convergence reports. Offline Chromium checked all 12 field maps at depth six against the raw arrays. The project digest was unchanged.

For the same projected region and dielectric depths, independent CSXCAD grids before wall pins contained 4,646,780, 5,407,780, 6,618,612 and 8,849,112 cells for variable sampling. The fixed references contained 4,714,762, 5,500,950, 6,412,320 and 7,315,308 cells. The largest ratio was 1.179, below the 1.25 limit. All eight measured peak resident sizes stayed below preflight estimates. The depth-six run peaked at 2,006,368,256 bytes and produced 56,079,256 bytes of HDF5 dumps.

## EM05 · Offline field inspection

Offline Chromium exercised 18 maps on the line and 12 on the rejected board, with top copper toggled. The HTML sizes were 948,337 and 9,472,481 bytes for 4,234,288 and 31,047,488 bytes of raw field arrays respectively. The PNG and sample indexing tests use an asymmetric complex field. A second board run supplied 12 additional maps. All 42 displayed cursor readings agreed with the underlying arrays within 0.0051 dB and 0.000501 mm at the selected point. Relative levels apply only to the selected drive and field type.

The follow-up viewer excludes absorbing cells from both the display and its peak, while preserving the complete arrays. Artificial edge maxima were visible in the first preview. Reopening the updated nominal feed and line offline and switching copper visibility gave 12 and 18 matching cursor samples respectively at the same tolerances. The PNG decoded independently. The installed wheel reproduced the field HTML, PNG and one-port Touchstone byte for byte.

## EM06 · Four ports

The order is near positive, near negative, far positive, far negative. Each tested four-port grid used four independent drives. An independent reader reopened the full matrix and checked the mixed-mode transform. The symmetric coupon stayed below 0.000001 conversion against a 0.04 ceiling. A 3.205 mm physical detour on the negative line gave |Scd21| of 0.1153 at 2 GHz, with maximum absolute error 0.0026 across the sweep against the delay estimate. A separate shifted-plane experiment is excluded from the trace-length result.

At 5 and 7 mm spacing, direct two-line models agreed within 0.000002 complex error across the complete matrix. Peak near-end coupling fell from 0.0450 to 0.0229 and far-end coupling from 0.0765 to 0.0428. These results describe the coupons only.

A bare Shield experiment selected the module D+/D− pads and the corresponding USB-C orientation A contacts, with the adjacent ground layer as reference. All four drives reached the 6,200-step cap. The original board mesh had unused primitives and is blocked by the new preflight. The report rejected the sweep and withheld its Touchstone file. Its failure remains part of the record.

The complete board rerun used a 0.181 mm maximum in-plane pitch, wall pins, six PML faces, five threads per worker and `run --jobs 4 --timeout 10800`. The workers shared a 10 GB memory budget. The four drives reached the original energy target before the 240,000-step limit. Each used 4,029,600 cells. The per-worker estimate was 1,648,029,696 bytes. The recorded maximum resident size of 1,126,334,464 bytes is a process peak. Aggregate simultaneous RSS was not measured.

| Port | Contact | Steps | Stop (dB) |
| --- | --- | ---: | ---: |
| 1 | Module D+ | 150,890 | −40.01 |
| 2 | Module D− | 117,083 | −40.01 |
| 3 | USB-C A6 | 151,654 | −40.63 |
| 4 | USB-C A7 | 115,746 | −40.13 |

Independent raw-probe reduction and scikit-rf readback agreed within 1e-11 across all 16 single-ended terms at 1, 2 and 3 GHz. Independent mixed-mode conversion agreed within 1e-12 for Sdd11, Sdd21 and Scd21. The largest singular value was 0.99218, reciprocity error 0.00105 and matrix window change 0.00109. The bare board and 50 Ω test ports omit the cable, transceivers, package and actual terminations. The result remains exploratory. No USB compliance claim is supported.

## EM07 · Layout comparison

The preselected objective minimized peak |S11|. Compare the saved line against the same design with a 7 mm open shunt stub at its center. Use the same ports, reference, band, boundaries and grid policy. Use maximum growth 2.1, omit field dumps, then test both candidates with two refinements (X/Y/Z steps of 1/2.6, 0.20, 0.26 mm and 1/3, 1/6, 0.25 mm), 10 mm upper air and relative permittivity 3.76 as separate variations. Use a 0.10 magnitude refinement limit.

All ten cases passed the numerical screen. The two scores were 0.00625 and 0.42187 with sensitivity estimates 0.04868 and 0.10511. The straight line won on this metric. Self-comparison gave exact zero delta. Missing bounds and overlapping intervals returned inconclusive. Mismatched and rejected inputs failed. Comparison reads saved reports without invoking a solver.

## Performance baselines

Use the [adapter reference](../../../../packages/easyeda_openems/tests/reference.py) for the independent three-box geometry and [installed live checks](../../../../packages/easyeda_openems/tests/live.py) for grid and waveform comparisons. Before each candidate, measure the direct reference with the same input and one solver thread. The figures below count work. The solver checks for decay at runtime intervals, so the final step varies with machine load.

| Stage | Reference | Adapter | Check |
| --- | --- | --- | --- |
| EM01 | One SDK project parse | One parse and one final inventory | No repeated parse |
| EM02 | 3 geometry primitives | 3 geometry primitives | At most 6 before adding ports |
| EM03 | 176,418 cells | 176,418 cells | Ratio 1.00, limit 1.25 |
| EM04 | 3,534,272 cells | 4,178,304 cells | Ratio 1.182, limit 1.25 |
| EM05 | 46,501,215 bytes of geometry and raw arrays | 10,206,402 bytes of HTML | Limit 93,526,718 bytes |
| EM06 | 4 direct excitations | 4 worker launches | One per drive, no retries |
| EM07 | 0 launches for saved reports | 0 during comparison | No solver required |

For EM01, trace `Project.read`, the constructor and the final `inventory` with `sys.setprofile`. For EM03, use the two-port coupon at density 2 without field dumps. On drive 1 the independent reference and adapter worker both used a 0.673 ps step. The reference used 4,800 steps and the adapter used 4,848. The respective peak resident sizes from `/usr/bin/time -l` were 91,029,504 and 91,963,392 bytes. The maximum raw wave difference relative to incident peak was below 0.000001.

For EM04, independently bound the full board with 322 × 343 × 32 grid lines in CSXCAD before adding wall pins. The enlarged box and refined pitch used 5,456,800 and 5,140,224 cells against bounds of 4,633,200 and 4,495,392. The nominal RF worker peaked at 1,310,638,080 resident bytes against a revised estimate of 1,780,341,504. HDF5 dumps occupied 37,713,496 bytes. For EM05, add 37,604,736 raw array bytes to 8,896,479 encoded geometry bytes before applying the limit. For EM06, count four direct solver logs at 5 mm spacing and trace subprocess creation with `sys.addaudithook` on the adapter. With two concurrent workers the observed order was 1, 2, 3, 4. For EM07, keep the hook enabled while reconstructing the saved line and stub reports and reading both sensitivity studies. The comparison selected the straight line without launching a subprocess.

## Operator review

All seven local performance checks passed. The private evidence bundle contains the successful and rejected reports, field previews, original probes, component and return checks, independent solver logs and distribution checks. The initial material audit covered 12 full-board excitation XML files. All 12,888 bore and wall checks matched. The original project digest remained unchanged.

On 2026-12-23 the operator reviewed the local acceptance page and accepted all five items for the experimental feature set. EM01 and EM02 required independent checks only. Their extraction, material occupancy and geometry results are recorded above.

| Stage | Decision and supporting check |
| --- | --- |
| EM03 | Accepted the screened two-port line and the rejected step-capped run. Replaying both from raw probes produced a Touchstone file only for the screened line. |
| EM04 | Accepted the open feed, stated omissions and [limited convergence result](#rf-refinement-with-fixed-contact-sampling), including the failed controls. |
| EM05 | Accepted the interactive viewer and previews. Offline replay checked 18 reference and 12 Shield cursor readings against raw samples. |
| EM06 | Accepted the USB mapping, polarity and mixed-mode interpretation. Ports 1–4 are U2.25, U2.26, U8.A6 and U8.A7. Each pair is ordered D+ then D−. |
| EM07 | Accepted the reference-line decision and the inconclusive comparison without sensitivity studies. Equal inputs with complete studies gave zero delta and overlapping intervals. A rejected input produced no decision file. |

Independent replay checked the 5 and 7 mm spacings with all four reference planes at 15 mm. Exchanging the two lines at both ends changed the complex matrices by less than 2.3e-7. The negative control with one plane at 17 mm is ineligible for this symmetry check. The constant-conductivity model implies loss tangents of 0.036, 0.018 and 0.01246 at 0.9, 1.8 and 2.6 GHz. These follow from σ/(2πfε₀εᵣ) and describe the assumed model only.

Keep real board inputs, reports and raw data in the private evidence bundle. Preserve the [PR evidence requirements](README.md#pr-evidence-checklist) at integration. A validated antenna termination, component loss models and independent measurements are required for assembled-board claims. See the [distribution handoff](../../active/first-distribution/README.md#handoff) for the remaining publication steps.
