# PCB inspection acceptance record

**2026-12-26 · Active.** All 16 SDK and workflow items have software checks. None of the process profiles in this run is a supplier specification. The [remaining gates](#remaining-gates) separate missing inputs from decisions and bench work. This record supersedes the pending list in the [first run](evidence.md). Its T, L, F and O identifiers and dependency versions still apply.

## Reverse review

The review covered all 49 changed paths against the 16 plan entries. It used an isolated checkout of the PCB changes, including only the PCB hunk of the bundled Skill. Installer work was left out. The 29-file source and test manifest `verified.sha256` has SHA-256 `2dcfbc15197348bb57d48a18886d72a664a29d2a5edb3ef8da4fd0adb028c160`. The external run is `reverse.p4R5Uc` under the continuation directory. The results below supersede the earlier software counts.

Run the nine focused suites with the installed SDK and film dependencies from the repository root.

```sh
python -IB -m pytest -q -p no:cacheprovider \
    tests/test_{access_review,artwork,dfm,inspection_copper,installed_inspection,pcb,quality_inspection,refill_session,route_checks}.py
```

The tests at `7d11761` exposed 15 failures on the original implementation in `5979adc`, with 148 passing. After the fixes and two further controls, 165 passed. Three additional negative tests used copies of the closed native export. They independently removed a fit decision, moved a mask flash and added a closed interior cut. Each changed archive had an updated file inventory and receipt. Previously all three reached measurement, where unrelated findings could obscure invalid inputs. All now fail input validation with the expected cause.

| ID | Evidence checked after review |
| --- | --- |
| A1 | Reject mixed legacy bounds and physical drill records. Both real controls reproduced their manifests. The mirror failed geometry with valid hashes. |
| A2 | The original and reversed branch each retained one physical open end with the expected source IDs. The native DRC count was zero in both cases. |
| A3 | Seven actual design failures blocked capture before desktop access. Each isolated copper key and an incomplete old receipt blocked export. No rejected case created a production directory. |
| A4 | Require a complete, valid assembly plan before measuring. The 0.05 mm section disappeared on the filled control. The alternate threshold changed only the intended decision. |
| A5 | An empty plating selection and compensation consuming the entire diameter stay unresolved. Independent reads confirmed both hole counts and inner ring minima. |
| A6 | Compare both masks and the complete profile in both directions. Reject displaced openings and extra cutouts. A polygon cannot substitute for a score line. |
| A7 | Keep unknown rule changes, undeclared selector regions and changed region boundaries unresolved. Equivalent layer order remains quiet. Replayed single, double and contradicted native assignments. |
| A8 | Confirmed the repeated run and actual via contacts against line records and registered copper. |
| B1 | Reject nonfinite contact rotations and offsets. Nominal clearance on 104 face requests still leaves hardware fit open. |
| B2 | Reject invalid drawing poses and axes. Only a nonblank reason can exclude a specific edge. |
| B3 | Count a spoke only when it reaches the land. A copper stub ending short of the land no longer counts. Both independent area checks remained inside tolerance. |
| B4 | Require physical supply continuity even where a centerline crosses a cutout. Retained four independent return distances and four unresolved supply legs on F. |
| C1 | Bind probe results to the board geometry and terminal identities. Record the supplied variant and reject negative obstacle heights. |
| C2 | Check variant and board identity on probe reuse. Require the link’s own distinct pins and match project digests for assembly review. The two populations still distinguished nine accessible from nine blocked paths. |
| C3 | Missing placement coordinates, angle or side produce an unresolved pose. Existing revision, pin and hidden-mark controls still discriminate. |
| C4 | Check incident signal traces against their selected reference nets, layers and copper regions. Verify fitted cable endpoints and filter pins. Rechecked all four transitions and the perimeter independently. |

The two export controls each contained four files plus the manifest, nine Gerber archive members, 54 native BOM references and 50 SMT placements. Both passed `ecr export --verify` and matched the earlier manifests byte for byte. Gerbonara warned about G90 after the header. Independent Excellon measurements confirmed the tool and slot coordinates. The four-layer strict delivery guard remained in effect. These were offline replays of the inventories below. No new Pro save, operator approval or physical measurement is claimed.

The code and tests at `4fd75248619ab2f68463f1ca07311ccaba81341b` passed `bash tools/qualify.sh "$T" "$F"` in `easyeda-qualification.mTIdM01x`. Both manifests passed native parity. Installed tests passed for the SDK (1,189 tests and six subtests), Cruncher (123 tests) and both optional packages. All 45 Rust tests, generated contracts, package checks and CLI documentation checks passed. The review used the actual wheels. A preliminary attempt started before the workflow environment had installed Gerbonara. It was discarded and repeated with the complete environment.

## Reproduction

These earlier runs provide the original controls and native inputs.

- Base `a4b602a8926d3fc3e5bcaa92006c0eb2e74cbc13`, branch `pcb-inspection` before the reverse review. The SHA-256 of the 29-file implementation and test manifest `deliver.sha256` is `72f61b9f6b940220b993c769aa0420a7eeb3226cb500def925cd75c1624fcba5`. It excludes documentation and unrelated installer changes.
- External run `inspection.oymkWC/continuation.mT7Nhd` contains seed and final inventories, native session identities, raw saves, reports, scripts, timing samples, protected-scope comparisons and the local visual review. The tables use SHA-256 prefixes. No commercial project or receipt belongs in Git.
- Run [verification](verification.md) against the two pinned manifest copies. `bash tools/qualify.sh "$T" "$F"` exited 0 in `easyeda-qualification.0yS8DZlF`. The SDK wheel passed 1,167 tests and six subtests, Cruncher 123 and Rust 45. Contracts, parity, optional installations and documentation passed. After adding ten more test cases, rerunning the installed SDK suite with `python -IB -m pytest -c /dev/null -p no:cacheprovider -q -rs tests` passed 1,177 tests and six subtests. The wheel sources were unchanged. The documentation check then passed 75 documents, 769 links and 212 CLI examples.
- Use the installed interpreters. For each native variation start with a new T copy, verify the directory and target identity, apply only the fixture delta, pin the new seed, copy it again and call the [independent refill procedure](verification.md#exercise-the-live-entry-point). Capture films only after a clean reopen. Recheck source and session inventories. Use `inspection.inspect_process` and the [other calls](../../../../docs/sdk/pcb-inspection.md) on closed projects. A repeated test case always uses another directory.
- The focused suites are [copper](../../../../tests/test_inspection_copper.py), [scanner](../../../../tests/test_route_checks.py), [manufacturing](../../../../tests/test_dfm.py), [saved rules](../../../../tests/test_pcb.py), [routing and mechanics](../../../../tests/test_quality_inspection.py) and [access and EMC](../../../../tests/test_access_review.py). They consolidate fixtures across the file lists in the original plan. The existing suites remain regression controls. Public imports stay in the SDK. Geometry helpers live in `_routes.py`, `_assembly_geometry.py`, `_access.py` and `dfm.py`.

## Native cases

Each row passed the original protected-record and independent reopen checks in Pro 4.1.128 HALF_OFFLINE. Exit 3 indicates a design rejection. The other rows had zero PCB DRC errors and returned 0. Native warnings remain visible.

| Case | Final project | Check | Films | Observation |
| --- | --- | --- | --- | --- |
| refill2 | `a8a0bab8a89c` | `45da70c7d925` | `8de15c08020a` | T layout with fresh copper |
| refillaxis | `c4ce55a6f413` | `bc5359fa9e8a` | `07a3406e0e1b` | Oblique slot |
| legsolo | `29a4f3a097e2` | `811a3d992a0f` | withheld | Exit 3, DRC 0, open end |
| legdup | `262d47f5b2c8` | `0cf6df692be0` | withheld | Exit 3, DRC 0, same end after reversal |
| shortground | `4d627efce03d` | `07a3ba8dc716` | withheld | Exit 3, DRC 1, short and open end |
| broken | `d62e0179b044` | `c2b9caf174b4` | withheld | Exit 3, DRC 2, disconnect and open end |
| point | `09db7305d493` | `2a8bd29b0d61` | withheld | Exit 3, DRC 2, point contact, disconnect and open ends |
| islandclosed | `43f1d4d43155` | `93de8acb6009` | withheld | Exit 3, DRC 1, isolated fill and disconnect |
| drill | `21a2d26002f1` | `f5899bbc23bb` | withheld | Exit 3, DRC 1, trace inside drill |
| refillgap | `103dd749713a` | `ad75882d388f` | `6576860b60f1` | Added same-net gap |
| refillgapsolid | `4b1c3cdab274` | `3bed22dc0569` | `bdf7daeb00e4` | Filled control |
| ruleidentified | `f2fa43c76d2b` | `777f6e5b6806` | unused | One net override |
| ruleextraverified | `f842318d5627` | `2701085a54ea` | unused | Two net overrides |
| ruleone | `b2184135a8a4` | `65033af94942` | unused | Saved selector disagrees with native net assignment |
| ruleextra | `889fc9989520` | `9902b856d66d` | unused | Two saved selectors disagree with native assignments |
| refillomit | `f4087fe97f44` | `e8d8c586ce72` | `d540c4854b74` | Connector omitted in schematic and PCB BOM |

Earlier attempts at the open branch and island changed a protected line ending. An earlier short changed the display order of DRC violations. All three were rejected. Fresh cases corrected the seed serialization or selected a different short. The checks were left intact. A variant applied to the wrong native BOM was also rejected before generating the second variant on its own copy.

## Findings by item

### A1

The independent Excellon reader found four G85 slots and an axis angle of 86.999997° on the modified slot. Both T and the oblique control passed inspection with warnings, creation and `ecr export --verify`. Repeat manifests were identical. A new sealed diagnostic bundle exchanged only the two X coordinates of that axis. The extents stayed identical. Export rejected the identified slot on geometry. Stale file hashes remain a separate negative case. Each accepted package had four hashed files and nine archive members. Independent CSV comparison found 54 BOM references and 50 top-side SMT placements, matching rotations and sides within 0.000361 mm center error.

### A2

The synthetic 5.08 mm trunk retained a single open tip at (2.54, 2.54) mm with split or unsplit runs, reversed or shorter copies and different widths. The two-layer scanner keeps unsupported multilayer scans partial. On the real T copies the live scan, reopened summary and drilled findings agreed on one tip to 0.000001 mm. Pro retained both source IDs. Adding a continuation moved the actual open tip. No trace was removed by the checker.

### A3

Every negative native case above failed film capture preflight before desktop access. A separate sealed evidence replay isolated all six keys on an otherwise valid film bundle. Inspection returned 1 for each positive finding and 2 for missing point-contact evidence. Export rejected every case and published nothing. The replay tests consumer policy independently of the real design failures. See the [operator decisions and recovery](evidence.md#operator-review-before-merge).

### A4

The ordered clear-flash fixture reproduced a 0.05 mm slit with an independent electrical minimum of 1.55 mm. Tests also check rounded vias with a separate pair rule, unidentified nets, merged collinear edges, small islands, sharp tips, necks and exceptions with reasons. Project intent, including deliberate tapers and thermal spokes, needs an explicit attribution and disposition.

Two 0.16 mm tracks on the controlled export were 0.21 mm apart on center. Direct Gerber records and measured sections both gave a 0.05 mm gap. The added section disappeared after filling it. Changing only the diagnostic minimum from 0.065 to 0.045 mm changed the count from four to three and changed the profile digest. Repeating on refill2 without the injected feature independently reproduced three sections in two areas, one at 0.01 mm and two at 0.03 mm. Adjacent sections may describe the same opening. Review the local overlay and supplier limits before calling these defects. Boundary sampling cannot certify every curved neck.

### A5

Independent Excellon parsing counted 166 physical holes on T and 183 on F without double counting the via file. Exhaustive centerline-to-centerline distances less the radii gave 0.341802 and 0.410000 mm minima, within 0.0002 mm of the swept measurements. The minimum retained rings on T and F measured 0.050444 and 0.109927 mm. Circular aperture and tool sizes independently gave 0.0505 and 0.1100 mm. F also matched on layers 15 and 16 across 350 evaluated rings. Synthetic offsets, missing lands, removed rings, drill crossings and exact ratio boundaries remain separate controls.

### A6

On F the 1.27 mm pitch and two 1.2016 mm apertures independently gave a 0.0684 mm dam on each face. The outline ordinate and a 1.80 mm oblong flash gave 0.316 mm edge clearance. The same section satisfied the 0.20 mm diagnostic mill rule and failed the 0.50 mm score rule. The synthetic 0.30 mm case also flips at 0.40 mm. Spatial queries retain failing, marginal, outside and nearest section witnesses. Actual panel breaks require the panel drawing.

### A7

Both SDK and Cruncher reads matched on the selected networks. The native net table confirmed one and then two assignments. The first override relaxed 0.16 mm to 0.15 mm despite clean DRC. An exact approval covered only its matching delta. Reusing it on a new digest failed both changes. A fresh approval covering one network still left the second failure. The alternate serialized selector in ruleone appeared active in saved data while Pro assigned the default. An exact exception still left the comparison incomplete. Missing, conflicting or ambiguous assignments require investigation. Native corroboration covers base spacing, track and via assignments. Supply known overlapping region sets explicitly.

### A8

The known repeated interval measured 0.141421 mm along both native centerlines. Registered top copper covered its inner envelope. A selected through via matched its stored center and contacted both outer layers. Synthetic removal of an exact copy preserved metal. Removing the sole bridge disconnected the terminals. Review cycles and possible stitching by function before modifying routes.

### B1

Orbit reproduced four nominal witnesses on each face at 1.272302 and 0.142332 mm. The new T review reconciled 104 face requests. Tests cover the 5 mm hex, limited and full rotation, swept washers, slot motion, permitted connections, neighboring signals, exposed copper, ambiguous holes and missing heights. Nominal distances cannot establish a hardware fit.

### B2

A dimensioned synthetic body rotated from parallel to perpendicular while preserving 2.50 mm clearance. Tests cover the 2.49 and 2.51 mm controls, bottom transforms, curved boundaries, tangent ties, edge-specific approvals, overhang, estimated outlines, DNP parts and missing axes. Real MLCC identity and panel geometry are still needed.

### B3

T supplied one through terminal on both faces and four passive pairs. Read supported native copper defaults only for matching pours. Applying a GND-style solid expectation to supply lands without a local matching pour would produce four false failures. The corrected diagnostic uses a contour gap alone for those lands. The through terminal was solid on both sides. Independent Gerber component measurements after subtracting the drilled sweeps and land gave 3.221938 and 4.463782 mm² in 1.5 mm radius windows. Absolute differences from SDK measurements were 0.000378 and 0.001729 mm², inside the 0.005 mm² allowance. Four and three actual spokes, mixed layers, conflicting overrides, saved mil units, width and area ratios remain synthetic controls. Treat high-current and exposed-pad intent as project inputs.

### B4

On the bound F snapshot, raw LINE and VIA records and inner film contact confirmed four first exits at 0.80, 0.80, 0.70 and 0.80 mm. All four supply legs remained incomplete because the distributed copper has no unique explicit path. The nearer alternate, plane split and tied exits were checked synthetically. A new multilayer refill and physical alternate are outstanding.

### C1

Under an explicit open-access hypothesis the T masks yielded 36 candidate pairs. The closest measured 0.80 mm, with both tolerance-expanded tips inside the corresponding opening. This excludes any assertion about fitted height. A separate test with the connected return on the wrong face rejected a closer unconnected ground. Fitted and absent obstacles, tenting, insufficient annular space and simultaneous shank conflicts have software coverage.

### C2

Using 285 schematic connections, checked three roles in each of three separate diagnostic modes. The populated T variant had nine reachable paths. The controlled DNP variant blocked all nine. The BOM changed from 54 to 53 references and placement rows from 58 to 57. Both retained 27 non-SMT paste targets for review. The cases still reported three missing firmware or boot-state inputs each. These test variants and three role selections do not specify a complete programming interface.

### C3

The independent package check in A1 covers poses, side and rotation. Synthetic tests cover physical marks, hidden and ambiguous shapes, a reversed cathode, blank legend, mirror, supplier offset, wraparound, pin and revision mismatch and omitted parts. The available SMT control has no bottom-side placement. The supplier drawing and preview remain necessary.

### C4

Both inner films and independent via coordinates confirmed the four selected transitions of a differential pair. Nearest qualified return distances were 1.449357, 0.965280, 2.190006 and 1.090011 mm. A separate dot-product projection onto the 225.790116 mm outline gave 28.731894 and 197.058222 mm intervals in a diagnostic 2 mm band. The synthetic 40 mm perimeter retained 8, 14 and 18 mm intervals after moving the origin. The T cable path and connector return connected, with cable configuration unresolved. The complete switch loop, omitted filter and split return cases are synthetic. No inference about emissions follows.

## Individual performance

Each row shows batch median and range in milliseconds, then peak RSS in MiB. Ratios show median time and maximum RSS. Each process used the same Python and locked dependencies as the [original run](evidence.md#performance). The benchmark harness used one warm-up and seven retained alternating samples on each side. All equal-work digests matched. No capacity or speedup claim follows from small differences.

### Existing calls on T

The archived base and installed candidate ran the same calls. Use the [original run](evidence.md#performance) for Cu, Rt, Fm and R. The D and I checks below used the final wheel and the archived trunk environment. Use `strictbench` and `bound-inventory` in the review run to inspect raw samples. R covers saved lookups. Only the optional revision comparison changed. A6 also uses the C1 mask workload. After the geometry change, the C4 control was repeated on the continuation wheel. Earlier raw runs are named `base<ID>` and `post-C4`.

| ID | Work per repeat | Budget | Repeats | Base | Candidate | Ratios |
| --- | --- | --- | --- | --- | --- | --- |
| D | Strict artwork and verified manufacturing members | P2 | 1 | 1906.99 [1796.70, 1933.15] / 243.9 | 2113.77 [1997.24, 2138.27] / 236.3 | 1.108 / 0.969 |
| I | Bound inspection, drill counts and film receipt | P2 | 1 | 2651.41 [2641.56, 2692.87] / 249.7 | 2359.72 [2324.97, 2588.61] / 266.6 | 0.890 / 1.068 |
| A5 | Both drill files and manufacturing minima | P2 | 1 | 524.00 [522.10, 526.25] / 127.8 | 525.86 [522.66, 527.66] / 126.9 | 1.004 / 0.993 |
| A8 | Routing profile, 313 segments | P1 | 250 | 741.57 [736.59, 745.15] / 130.0 | 740.64 [736.35, 757.20] / 126.6 | 0.999 / 0.974 |
| B1 | Build feature index and query face | P1 | 90 | 767.78 [755.62, 791.27] / 130.9 | 762.87 [758.18, 777.34] / 126.2 | 0.994 / 0.964 |
| B2 | Edge review of 1,166 features | P1 | 16 | 775.13 [769.16, 785.94] / 131.0 | 774.98 [771.32, 777.78] / 126.6 | 1.000 / 0.966 |
| B3 | 882 conductors and GND union | P2 | 3 | 342.39 [339.82, 344.88] / 131.9 | 339.87 [337.87, 353.27] / 127.7 | 0.993 / 0.968 |
| B4 | Bypass distances and explicit trace path | P1 | 920 | 813.68 [804.89, 830.53] / 130.7 | 840.42 [812.48, 856.38] / 128.2 | 1.033 / 0.981 |
| C1 | Both mask images and index queries | P2 | 6 | 258.05 [256.77, 264.27] / 130.7 | 259.82 [256.56, 263.69] / 125.9 | 1.007 / 0.964 |
| C2 | 285 connections and 61 fit decisions | P1 | 1400 | 691.39 [678.69, 716.41] / 107.6 | 689.15 [670.56, 716.27] / 102.4 | 0.997 / 0.952 |
| C4 | Reference details for 31 traces | P2 | 3 | 350.99 [328.16, 354.55] / 128.9 | 350.17 [327.18, 353.35] / 125.4 | 0.998 / 0.973 |

### Enabled checks

Run the installed candidate in both harness slots separately at each size. Compare the retained B samples between sizes. The script checks result counts inside every repetition. Each group has fixed local density. N is 16 except for A7, which uses 32. The limits are 3.0 for time and 2.5 for memory. Each raw run is `timed<ID>16` or `timed<ID>32`, including the A7 pair with doubled fixture sizes.

| ID | Checked result per group | Repeats | N | 2N | Ratios |
| --- | --- | --- | --- | --- | --- |
| A4 | Slit and neck | 5 | 59.98 [58.64, 61.01] / 45.0 | 120.35 [118.23, 120.74] / 46.5 | 2.007 / 1.033 |
| A5 | Slot ratio and mixed drill pair | 15 | 79.11 [78.88, 83.47] / 44.0 | 156.89 [156.53, 157.92] / 45.7 | 1.983 / 1.038 |
| A6 | Four two-sided mask pairs and one score section | 35 | 78.99 [77.12, 79.50] / 44.1 | 151.13 [149.14, 152.40] / 45.5 | 1.913 / 1.032 |
| A7 | Effective class member and limit | 42 | 41.20 [38.02, 43.44] / 24.2 | 70.80 [67.79, 77.01] / 24.8 | 1.718 / 1.022 |
| A8 | T junction, overlap and via | 5 | 77.34 [76.34, 77.86] / 45.0 | 151.70 [150.68, 153.95] / 46.9 | 1.962 / 1.041 |
| B1 | Mounting request and local copper | 15 | 51.95 [51.22, 52.38] / 44.2 | 118.37 [117.49, 121.02] / 45.8 | 2.278 / 1.035 |
| B2 | Body and segmented edge | 240 | 65.63 [64.61, 68.10] / 43.9 | 128.79 [125.70, 129.93] / 44.4 | 1.962 / 1.013 |
| B3 | Solid pad and fill | 5 | 64.81 [63.98, 67.52] / 44.6 | 125.66 [123.83, 126.06] / 46.1 | 1.939 / 1.034 |
| B4 | Load and first return | 5 | 64.37 [63.91, 65.02] / 44.5 | 126.97 [126.01, 128.50] / 46.2 | 1.973 / 1.038 |
| C1 | Reachable probe pair | 5 | 68.77 [67.15, 70.17] / 44.8 | 134.34 [133.48, 135.66] / 46.5 | 1.953 / 1.036 |
| C2 | Device, mode and pin | 5 | 56.99 [56.56, 57.49] / 44.5 | 110.66 [110.49, 115.94] / 46.1 | 1.942 / 1.035 |
| C3 | Visible mark and two poses | 35 | 58.00 [57.26, 59.81] / 43.4 | 141.83 [132.86, 155.35] / 44.7 | 2.445 / 1.029 |
| C4 | Two sweeps, one transition and one perimeter | 6 | 187.12 [182.00, 196.00] / 45.3 | 395.29 [376.95, 420.54] / 47.5 | 2.113 / 1.049 |

The review reran all 13 scaling pairs. For A7 and C4 use `checked<ID>16` and `checked<ID>32` from the last wheel. The other workloads use `timed<ID>16` and `timed<ID>32` from the first review wheel. Their measured operations were unchanged in the final fixes. The original C4 timing control was noisy at 2N and its result check counted a nearest via even if the transition was unresolved. The corrected workload uses 1 mm traces reaching their reference copper and counts only measured transitions. Both sizes passed with six repetitions per sample.

A preliminary C4 run grew from 0.126 to 0.538 seconds. Each selected signal rebuilt every drilled fragment. Reusing the audit fragments indexed by net lowered the measured growth to 2.120. Coverage, missing length, reference IDs and gap witnesses were checked against the single-signal API. A6 indexes nearby copper at each edge instead of emitting a Cartesian product. B2 indexes the segments of each named edge and preserves tangent ties.

## Remaining gates

### Blocked by inputs or compatibility

- **B4 and the four-layer repeat**. F had a matching closed inventory when the native attempt started. The Pro save rewrote embedded symbol coordinates, axis metadata and library headers. The reader rejected conflicting library definitions before a verified independent reopen. A later attempt stopped before copying because the original registered source path was no longer available. The archived F inventory still matched. Retain the earlier bound films for offline measurements only. A newly authorized, inventoried, Pro-compatible four-layer project is needed to repeat the refill and alternate connection. Never reuse the rejected candidate.
- **A4–A6**. Obtain an applicable process revision, stack, compensation, panel geometry and exceptions before classifying the diagnostic sections. The direct file measurements establish geometry only.
- **B1–B3**. Bind dimensioned mounting hardware, body outlines, verified MLCC axes, panel breaks, intended hand-soldered terminals, thermal overrides and permitted exceptions. Repeat the geometry checks for both faces and each fitted variant. The measured through terminal has no verified hand-solder designation.
- **C1–C4**. Supply actual obstacle heights, fixture and case geometry, approved variant and mode specifications, firmware and boot-state evidence, supplier drawings and CPL offsets, a bottom-side assembly, factory preview, switch-state path and actual cable and filter configuration. A physical cable arrangement and component transfer model cannot be inferred from copper.

### Human review

- **A1–A3**. Obtain operator review of the [control, rejection and recovery table](evidence.md#operator-review-before-merge). Inspect the correct and mirrored axes, confirm the open branch and both source identities, and review recapture for old receipts. Record the review before merge.
- **A4–A8**. Inspect the two areas in the local gap overlay, verify actual process and rule exceptions, and determine whether overlaps, stitches or return branches are intentional. Review the manufacturing layers in the chosen factory CAM viewer.
- **B1–C4**. Confirm part identity, orientation, abnormal paste, thermal intent, recovery requirements, return regions and cable models with the relevant designer. Review the supplier preview and sign off the batch evidence.

### Physical verification

- Check worst-case hardware, both face clearances, connectors, panel separation, probe seating and cable insertion on the assembled board and in its enclosure.
- Check solderability, pad imbalance and actual bypass behavior where required. Validate first programming, updates and recovery on the intended hardware with separate authorization. No device was flashed or erased.
- Validate switching behavior, signal integrity and EMC under the specified load, cables and enclosure in the lab. Geometry does not establish performance or compliance.

Keep this directory active until the applicable gates have evidence. No result authorizes manufacture, deployment, merge or publication.
