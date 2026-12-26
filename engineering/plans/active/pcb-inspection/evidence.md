# PCB inspection implementation evidence

**2026-12-26 · First run.** The [continuation](acceptance.md) supersedes earlier pending actions, counts and limits where applicable. All 16 checks have an implementation path. Project acceptance remains open. Read the [SDK recipes](../../../../docs/sdk/pcb-inspection.md) and [verification procedure](verification.md) before using these results. A diagnostic profile, a reproducible package and permission to manufacture are separate decisions.

## Reproduce this revision

The identifiers below apply to every item. Full inventories, project copies, captures, scripts and samples stay outside Git.

- **Revision** · `pcb-inspection` over `a4b602a8926d3fc3e5bcaa92006c0eb2e74cbc13`. The working tree is uncommitted. The SHA-256 of the 27-file manifest `source.sha256` is `3cc6280d555aafd35b143de4933378799c57cdddb812326e122d24632cd82ff1`. Its test entries identify synthetic fixtures S (`990d17863341`). Existing managed-install edits were present at baseline.
- **Run** · `inspection.oymkWC`. Python 3.12.13, SDK and Cruncher 0.5.1, Shapely 2.2.0, Gerbonara 1.6.3, Pro 4.1.128.eafc08c8 in HALF_OFFLINE mode. The existing development environment reported older SDK metadata. Use isolated wheels for version-sensitive workflow checks.
- **Checks** · Follow [targeted checks](verification.md#run-the-targeted-checks) and [native commands](verification.md#exercise-the-live-entry-point). Reproduce the full run with `bash tools/qualify.sh "$TWO_LAYER_MANIFEST" "$FOUR_LAYER_MANIFEST"` using verified copies T and F. For a new run use fresh output paths. The external scripts `check2.sh`, `check4.sh`, `accepted.sh` and `negatives.py` record exact inspection options and rejection cases. Use `process.py`, `physical.py`, `independent.py` and `optimized-witnesses.py` for separate measurements.
- **Scope** · A1 through A3 affect existing decisions. A4 through C4 are opt-in. No CLI syntax, shared protocol or Rust scope changed. Keep the process, hardware, drawing and variant decisions in project scripts. Some planned file edits became calls to existing SDK readers. The shared helpers hold the new calculations. The [example](../../../../examples/pcb_inspection.py) exercises the installed public API.

## Bound controls

Each hash is a SHA-256 prefix. Full hashes and every source file are in the run inventories. PTH includes the via subset. All three copies have 285 numbered pins, zero native PCB DRC errors, four straight 0.60 mm G85 slots and no missing or failed entries in their installed inspection reports. Retain all warnings.

| Input | Project / check / films | Physical layers | Components | PTH / NPTH / vias | Result |
| --- | --- | --- | --- | --- | --- |
| F · live1 | `27bd9851ed7d` / `33c31636c016` / `50d8bb6d7db7` | 1, 15, 16, 2 | 57 | 175 / 8 / 131 | 4 warnings. Strict release rejected pending physical inner-layer review. |
| L · live2 | `fcb1a5d786a7` / `761db3921a58` / `59785264d325` | 1, 2 | 61 | 138 / 8 / 94 | 8 warnings. SDK artwork with supplied font. |
| T · live3 | `d06f96dccd50` / `eb4f7258f9f7` / `bf5aea167626` | 1, 2 | 61 | 158 / 8 / 114 | 8 warnings. Export and verification succeeded. |
| O · Orbit | `fd0f12448257` | 1, 2 | Synthetic | Four rim witnesses per face | Hardware and audit control. |

The native sessions checked fresh copies of unchanged saved projects. No board edits or new pours were made. Check and film receipts were reused for offline runs only after matching the inventories. Original and copy files, Board, PCB, client mode and session lists were rechecked. One earlier candidate stopped at a missing copper land. A digest mismatch disqualified another input. Neither qualified for packaging.

Retain native ERC and supplier warnings, acute routing and variant paste and supplier discrepancies where present. L required JetBrains Mono Bold and the archived 0.85 silk overlap setting. Its default Cruncher export rejected the missing font. T provided a separate compatible control. The manifest for T was byte-identical on repeat with package seal `b203ed90d240`. The raw Excellon reader reported G90 syntax warnings. Independent tool and endpoint readings agreed.

## Verification by item

All rows inherit the revision, S, run and installed test results above. The linked test modules contain the new reproductions. Each metric code points to the [performance table](#performance). A measured result covers only the named fixture. Unchecked boxes in the three checklists include partial coverage and remaining test combinations. A1 through A3 need operator review. All other rows still need independent engineering review.

### A1

**A1 · S, L, T · D, Fm.** [Drill tests](../../../../tests/test_artwork.py) cover reversed endpoints, an equal-bounds oblique mirror, inch units, multiplicity, shifted hits, plating, tool diameter and competing matches. Straight axes and diameter must match within 0.003 mm. Independent parsing confirmed the real vertical slots. A re-sealed rotated slot failed on geometry. A separate stale ZIP failed on its hash. Still needed are a bound oblique mirror case, CAM viewer comparison and operator review.

### A2

**A2 · S, O, L · Cu, Rt.** [Copper tests](../../../../tests/test_inspection_copper.py) keep the physical open end at (2.54, 2.54) mm through reversed and partial duplicates. The drilled audit retains contributors. A second reproduction found duplicate reports for unequal runs sharing a tip. The [native scanner regression](../../../../tests/test_route_checks.py) now requires one representative record regardless of input order. L supplied an actual repeated interval. Compare a deliberately duplicated branch with its clean control in two independent Pro sessions, including any native normalization. Check the remaining scanner matrix.

### A3

**A3 · S, T · D, I, Cu.** [Inspection](../../../../tests/test_installed_inspection.py), [refill](../../../../tests/test_refill_session.py), [official diagnostics](../../../../packages/easyeda_cruncher/tests/test_official.py) and [publication cleanup](../../../../packages/easyeda_cruncher/tests/test_production.py) exercise the shared policy. Individual malformed keys, a trace inside a drill and a corner contact despite another connection have regression coverage. T passed the native and installed path. Missing and failing sealed evidence blocked packaging. Ordinary inspection of a re-sealed historical example missing point contacts returned 2 and identified `native.copper.point_contacts`. Positive inside-drill evidence returned 1 and identified `native.copper.inside_drill`. Capture separate native negatives for each defect.

### A4

**A4 · S, L, F · Fm, X.** [DFM tests](../../../../tests/test_dfm.py) locate the 0.05 mm intra-polygon slit, filled control, neck and residue. Verified the film registration and selected process checks on L and F. The synthetic profiles covered slots, hole gaps, bottom mask dams and milled edges on every copper layer. They did not establish a real same-net slit. Verify curved and tapered sections, intent, scope conflicts, duplicate witnesses and independent CAM measurements before relying on full coverage.

### A5

**A5 · S, L, F · Fm, X.** [Slot and annulus tests](../../../../tests/test_dfm.py) separate geometry from length limits. A ratio of 1.5 fails the example minimum of 2 and equality passes. An overlapping plane cannot enlarge an intended ring. Both archives gave two slots at 2.8333 and two at 2.3333. Confirm the closest pair, tool compensation, retained inner lands and worst annulus independently. Check the remaining crossing and mixed-plating cases.

### A6

**A6 · S, L, F · Fm, X.** [Opening and edge tests](../../../../tests/test_dfm.py) preserve local pad IDs and distinguish a 0.30 mm gap against milling and scoring minima of 0.20 and 0.40 mm. L produced 229 rows over 5 rules. F produced 402 over 7. Ten bottom dams measured 0.0684 mm against a synthetic 0.10 mm minimum. Raw D12 and D13 dimensions and the 1.27 mm pitch independently reproduced the gap. Confirm the selected service, both faces, cutouts and panel sections in CAM. This diagnostic is insufficient to reject an order.

### A7

**A7 · S, F, L, T · R, Y.** [Rule tests](../../../../tests/test_pcb.py) detect the 0.20 to 0.15 mm relaxation, scoped approvals, changed membership, priority, disabled checks, unknown members and reordering. An explicit pair used to hide a changed default. A failing regression led to separate default and pair evaluation. A self-comparison on F used bound native rule sets. L and T have 41 networks, zero changed definitions and identical native rule sets. The installed `ecr pcb rules --net GND` matched `PCB.rules` on both revisions. See `versions.log` and `L-T.json`. Compare a real changed override through both readers and Pro. Confirm priority, equivalent units, region combinations and scope before approval.

### A8

**A8 · S, L, F · Cu, X.** [Route tests](../../../../tests/test_quality_inspection.py) cover physical contacts, overlaps and rounding slivers. L had 94 vias, one repeated interval of 0.14142136 mm and two planar cycles. F had 131 vias, zero repeated intervals and two planar cycles. Overlay selected source IDs on reopened copper. Verify remaining branch, loading and cross-layer cases. No automatic deletion is authorized.

### B1

**B1 · S, O, F · X.** [Hardware tests](../../../../tests/test_quality_inspection.py) verify the 5 mm hex radius of 5 / √3 mm, fixed and unknown angles, restricted sweeps and exposure. O reproduced four nominal ties at 1.272302 mm on top and 0.142332 mm below. F gave 104 nominal face requests. Check actual fastener sections, slot travel, allowed chassis contacts, washer offsets, tolerances and installed heights. A mask alone cannot establish insulation.

### B2

**B2 · S · X.** [Body tests](../../../../tests/test_quality_inspection.py) cover the 2.49, 2.50 and 2.51 mm boundaries and the parallel and perpendicular cases. Supply actual installed body polygons or drawing coordinates and both side transforms. Verify a connector and a confirmed MLCC against the panel drawing, including overhang, breaks, marking, exceptions and a changed fit. No dimensioned panel drawing was matched to the controls.

### B3

**B3 · S, F · X.** [Thermal tests](../../../../tests/test_quality_inspection.py) measure four and three actual spokes and normalized local copper imbalance of 0 and 0.5. F supplied eight lands and four pairs using a diagnostic 0.25 mm band. The result requires review. Confirm native override precedence and actual relief settings, compare before and after an independently reopened repour, and obtain process evidence. Area imbalance cannot predict soldering temperature.

### B4

**B4 · S, F · X.** [Bypass tests](../../../../tests/test_quality_inspection.py) distinguish a via 0.50 mm away from the reachable local return 3.00 mm along the path and a 6 mm² projected loop. Independent LINE and VIA records on F confirmed four top-to-inner returns of 0.80, 0.80, 0.70 and 0.80 mm. Distributed supply copper provided no unique explicit supply trace. All four complete paths remain incomplete. Confirm load assignments and loop boundaries independently.

### C1

**C1 · S, F · X.** [Probe tests](../../../../tests/test_access_review.py) cover masks, obstacles, missing readings and a pair that fits only off center. F remained incomplete with unconfirmed reading and enclosure. The search can report unresolved simultaneous access. Verify all contact types, opposite faces, installed obstacles and signal plus return with the actual probe drawing and fixture.

### C2

**C2 · S · X.** [Programming tests](../../../../tests/test_access_review.py) distinguish mode-specific links and fitted states. The caller resolves schematic occurrences to physical terminals. The optional assembly input reconciles BOM, placement and film evidence. Check two real variants, paste, component options, schematic pin identities, firmware and actual boot and recovery paths. T verified packaging only. Independent CSV checks found 54 BOM references including four manual parts, 50 placed SMT parts, four mechanical exclusions and three DNP references.

### C3

**C3 · S, L · X.** [Orientation tests](../../../../tests/test_access_review.py) cover real polygon inputs, wrong and ambiguous marks, bottom reflection and rotation offsets. L verified silk registration only. The 50 top-side placements on T agreed with native sides and rotations. Maximum center deviation was 0.000361 mm. T has no bottom-side placement control. Supply revision-specific templates and normalized supplier placements. Verify actual drawing orientation, visible marks, offset identity, fitted alternatives and factory preview. Virtual markers cannot establish physical visibility.

### C4

**C4 · S, F · X.** [Return tests](../../../../tests/test_access_review.py) cover stitching intervals of 8, 14 and 18 mm, a seam and an isolated reference region. F gave four return distances of 1.44936, 0.96528, 2.19001 and 1.09001 mm for two selected signals. Confirm both reference regions, exclusions, loop assignments, actual filters, cable paths and bench measurements. EMC compliance remains outside this result.

## Operator review before merge

| Decision | Previous risk | Current action and recovery |
| --- | --- | --- |
| A1 | Equal bounding boxes could hide the wrong slot direction. | Inspect the identified endpoints, plating and tool in a CAM viewer. Correct the design or capture and regenerate bound films. |
| A2 | A reverse duplicate could make an open branch appear terminated. | Inspect all contributing IDs at the physical endpoint. Confirm intended continuation or correct the routing in a new authorized copy. The inspection never removes traces. |
| A3 | An older positive summary could omit point contacts or copper inside a drill. | Inspect shorts, disconnected groups, open ends, isolated fills, point contacts and inside-drill objects. Correct proven defects. Re-run native-check and capture fresh films for incomplete or mismatched evidence. Keep original failed receipts for diagnosis. |

T passed creation and independent `ecr export --verify`. In separate copies, all five negative commands exited 1. The stale ZIP, re-sealed changed slot, missing `point_contacts` and positive `inside_drill` created no new package. A changed variant in a disposable package failed verification. The accepted directory remained unchanged. Independent standard-library reads compared the four file hashes, nine Gerber ZIP members and native BOM and CPL tables. See `package-independent.py` and `closed-package.log`. See the external `optimized-negative` cases and `live3/optimized-verify.out`.

## Performance

[Benchmark procedure](verification.md#compare-performance) with one warm-up, seven alternating samples on each side, identical returned digests within each comparison and maximum process RSS. Columns show median milliseconds per batch with range and peak MiB. The ratio is elapsed time followed by peak RSS. A passing budget does not imply a speedup when the ranges overlap.

| Code and workload | Base or N | Candidate or 2N | Ratios |
| --- | --- | --- | --- |
| D · T strict artwork, P2 | 1987.8 [1963.7, 2083.1] / 245.6 | 2168.2 [2154.3, 2319.7] / 235.1 | 1.091 / 0.957 |
| I · T bound inspection, P2 | 2574.6 [2562.8, 2605.0] / 257.9 | 2276.2 [2253.4, 2295.9] / 264.2 | 0.884 / 1.024 |
| Fm · L film review, P2 | 1660.1 [1635.1, 1668.1] / 211.9 | 1567.2 [1554.7, 1609.7] / 228.0 | 0.944 / 1.076 |
| Cu · O audit × 14, P1 | 1061.4 [1055.7, 1072.9] / 47.8 | 681.5 [673.6, 690.1] / 42.2 | 0.642 / 0.885 |
| Rt · L routed audit × 3, P1 | 1618.6 [1550.9, 1651.5] / 133.1 | 1137.1 [1066.3, 1296.7] / 129.0 | 0.703 / 0.969 |
| R · 32 saved rule lookups × 64, P1 | 532.6 [526.9, 535.7] / 26.2 | 527.8 [526.7, 532.8] / 23.8 | 0.991 / 0.908 |
| Y · changed rule scopes, 32 to 64 × 15 | 14.6 [14.4, 14.9] / 24.2 | 24.6 [24.2, 25.0] / 24.7 | 1.689 / 1.017 |
| X · combined optional checks, 16 to 32 × 3 | 260.3 [258.2, 262.0] / 45.2 | 532.6 [524.5, 544.9] / 46.9 | 2.046 / 1.037 |

D initially failed at 1.463 times base. Profiling identified repeated project and copper decoding. Reusing a single verified view retained the six fresh checks and brought D within the 1.20 budget. D, Fm and Cu use the external `optimized-*` samples. Rt, R, Y and X use `pinned-*`. R and Y cover the class and selector fixtures `260b6b8426f0` / `dd2fd639086b` and `fd067ae5cf42` / `9a9f9f40cae2`. Y asserts exactly 32 and 64 changes. X uses `scale.py` (`aff7f627a2f5`) and asserts two process findings and nine other result counts per repeated group.

I uses `closed-bound`. The first experiment (`pinned-bound`) rejected different output digests. The raw maximum drill error changed by up to 0.00000000113 mm because A1 now measures endpoints instead of bounding boxes. Preserve those samples separately. The common comparison checks all six copper results, film receipt and member digests, drill counts and warnings. It makes no equivalence claim for the changed error metric.

X and Y compare candidate sizes only. They pass the 3.0 time and 2.5 memory growth limits. X measures combined work. It cannot rule out a slower individual operation. Keep each unmeasured per-item baseline or enabled workload in the original checklists open.

## First regression and follow-up at that time

The final `bash tools/qualify.sh` run `easyeda-qualification.3CqVw4pI` exited 0. The installed SDK passed 1,150 tests and six subtests. Cruncher passed 123 tests, Rust passed 45 tests, and the contract checks, product parity, native parity on T and F, KiTherm and OpenEMS checks passed. Documentation validation covered 74 pages, 729 links and 212 CLI examples. See `qualify6.log`. Earlier attempts caught a stale Skill in the installed wheel and a missing ledger link during document editing. The full rebuild included both corrections.

The final installed checks used `closed.sh` and `closed-witnesses.py`. The unchanged geometry workloads reuse earlier samples from the same implementation. Raw comparison inputs and the decision log are kept with the external run. The separate pinned external-project corpus and blind agent trials were outside this run.

1. Review A1 through A3 with the operator using the control, defect and recovery table. Keep the deliberately altered native cases separate from the offline rejection tests.
2. Close the remaining synthetic combinations and individual performance cases in the [first](batch-1.md), [second](batch-2.md) and [third](batch-3.md) checklists. Verify the selected fabrication limits and obtain the independent CAM and rule comparisons.
3. Bind approved assembly drawings, process settings, fitted variants and hardware to specific input hashes. Complete the independent refill, fixture, programming, orientation and EMC checks. Retain unresolved items until the evidence exists.
4. Repeat only affected checks after a change. Keep this directory active until the [batch gates](verification.md#batch-acceptance) have evidence and sign-off.
