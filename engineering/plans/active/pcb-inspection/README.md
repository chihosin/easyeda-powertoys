# PCB inspection implementation plan

Catch fabrication errors, hidden open ends, and inaccessible connections before a board order. Give the reviewer a location, measured value, rule source, and unresolved assumptions for each finding.

**Status** · Active on `pcb-inspection` over `a4b602a8926d3fc3e5bcaa92006c0eb2e74cbc13`, SDK 0.5.1. All 16 items have software implementations and individual performance evidence. Read the [reverse review](acceptance.md#reverse-review), [current acceptance record](acceptance.md), [outstanding inputs, human review and physical checks](acceptance.md#remaining-gates), [initial evidence](evidence.md) and [SDK usage](../../../../docs/sdk/pcb-inspection.md). The four-layer native refill remains blocked. No PR has been opened.

## Landing order and dependencies

Land A1 through A8, B1 through B4, then C1 through C4. Each row links to one implementation checklist. The dependency column lists direct technical prerequisites. The implementation shares a branch for integration testing. If split for review, recheck shared files against each new base. Batch order sets priority even where work is independent.

| ID | Deliverable | Depends on | Main files | Review before merge |
| --- | --- | --- | --- | --- |
| [A1](batch-1.md#a1-match-drill-operations-by-shape-and-direction) | Match actual drill and slot geometry | main | `artwork.py`, `delivery.py` | Yes |
| [A2](batch-1.md#a2-keep-duplicate-traces-from-hiding-open-ends) | Detect open ends hidden by overlaps | main | `copper.py`, `dangling.py` | Yes |
| [A3](batch-1.md#a3-align-copper-decisions-across-inspection-and-delivery) | Apply the same copper failures at each decision | A2 | `copper.py`, `native.py`, `inspection.py`, `delivery.py`, Cruncher `official.py` | Yes |
| [A4](batch-1.md#a4-find-same-net-slits-and-narrow-copper-in-final-artwork) | Measure same-net gaps and narrow copper on films | main | `artwork.py`, `dfm.py`, `inspection.py` | SDK |
| [A5](batch-1.md#a5-check-plated-slots-hole-spacing-and-annular-rings) | Check plated slots, hole clearances, and annular rings | A1, A4 | `dfm.py`, `artwork.py` | SDK |
| [A6](batch-1.md#a6-measure-clearance-on-the-mask-legend-and-finished-profile) | Check mask, legend, and finished edges | A4 | `dfm.py`, `artwork.py`, `geometry.py` | SDK |
| [A7](batch-1.md#a7-compare-the-effective-rules-of-two-revisions) | Audit effective rule changes against a baseline | main | `pcb_rules.py`, `pcb.py` | SDK |
| [A8](batch-1.md#a8-inventory-redundant-routes-and-via-connections) | Locate redundant copper and suspect vias | A2 | `copper.py`, `quality.py` | SDK |
| [B1](batch-2.md#b1-measure-fastener-clearance-on-both-faces) | Check hardware on both faces | A1, A6 | `geometry.py`, `quality.py` | SDK |
| [B2](batch-2.md#b2-check-fitted-bodies-and-ceramic-capacitor-orientation-near-board-edges) | Check bodies and ceramic capacitors near break lines | A6 | `geometry.py`, `quality.py` | SDK |
| [B3](batch-2.md#b3-inspect-thermal-reliefs-and-local-copper-imbalance-after-refill) | Inspect actual thermal reliefs and pad imbalance | A4 | `electrical.py`, `quality.py` | SDK |
| [B4](batch-2.md#b4-find-the-first-reachable-return-via-for-each-bypass-capacitor) | Trace bypass supply and reachable return paths | A8 | `measurements.py`, `quality.py` | SDK |
| [C1](batch-3.md#c1-locate-usable-probe-points-and-accessible-ground-returns) | Verify probe and ground access | A8, B1, B2 | `geometry.py`, `inspection.py` | SDK |
| [C2](batch-3.md#c2-check-initial-programming-normal-updates-and-recovery-separately) | Check programming and recovery for each fitted variant | C1, A8 | `inspection.py`, `assembly.py` | SDK |
| [C3](batch-3.md#c3-compare-real-orientation-marks-with-the-fitted-part-and-placement-file) | Verify visible polarity marks and placement rotation | B2 | `artwork.py`, `delivery.py` | SDK |
| [C4](batch-3.md#c4-locate-missing-return-transitions-and-other-emc-risks) | Review return transitions, stitching, loops, and cables | B4, A6 | `measurements.py`, `quality.py` | SDK |

For **Yes**, show the operator the original result, the new decision, and the recovery procedure before merge. **SDK** rows add callable checks and worked examples. If a change also affects an existing interaction, require the same review. Keep merge and publication separate from engineering acceptance.

## Work through a change

1. Read the [verification procedure](verification.md). Check the dependency and file boxes against the current tree. Choose an independent expected result and freeze the performance control on the base revision.
2. Add the failing fixture and its passing control. For a new check, record what the closest existing API can and cannot establish.
3. Implement the smallest change in the listed files. Update the linked example and bundled Skill reference in the same change.
4. Run the unit, live, and performance checks separately. Keep an unavailable check open. Record the blocker and continue independent work.
5. Mark a change complete only after all its checks and any required review. Append the evidence reference to that section. Record the revision, command, input digest, expected and observed results, and remaining limits. Keep full runs outside Git.
6. At each batch boundary, run the [batch acceptance checks](verification.md#batch-acceptance). Move this directory to `engineering/plans/completed/` after the final evidence review.

## Implementation boundaries

- Follow the [architecture](../../../../ARCHITECTURE.md) and [maintenance priorities](../../../../CONTRIBUTING.md#pcb-maintenance). File names refer to the [Python SDK](../../../../src/py/easyeda_powertoys) unless qualified. Shared helpers live in `_assessment.py`, `_routes.py`, `_assembly_geometry.py` and `_access.py`. Cruncher paths start in [its Python package](../../../../packages/easyeda_cruncher/src/py/easyeda_cruncher).
- Keep reusable geometry, parsing, measurement, and classification in the SDK. Keep board-specific thresholds, exceptions, fitted alternatives, ranking, and fixture dimensions in external project scripts. Never import Cruncher into the SDK.
- Use the existing CLI for A1 through A3. Add optional Python checks for the other rows. Run those checks explicitly in a project review before calling `ecr export`. The export command cannot certify a process profile it never received. Do not add a new CLI, rewrite a board, select a router, or extend Rust feature scope.
- The plan preserves existing receipt formats, the shared index, and CLI syntax. Keep additional measurements in Python results. If a wire protocol must change, first revise [main.tsp](../../../../src/tsp/main.tsp), then follow the [contract workflow](../../../../contracts/README.md). Check readers, diagnostics, cleanup, and compatibility. Never hand-edit generated files.
- Each file box includes its named tests. For public behavior, also update [examples/README.md](../../../../examples/README.md) and the specified [Skill references](../../../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references). Add a small synthetic Python recipe under `examples/` when the existing examples cannot demonstrate the call. Test that recipe against the wheel. Keep the Skill entry point synchronized when discovery changes.

## Run the checks in a project

Use a project script to select checks. Use the following Python calls to divide the work. Validate references and input digests once per run. Reuse the same physical board, fitted variant, and decoded films. Keep each measurement callable without a CLI or network connection.

| ID | SDK entry point | Project supplies | Result to inspect |
| --- | --- | --- | --- |
| A4, A5, A6 | `inspection.inspect_process` | Bound check, project, films, variant, and selected process rules | Per-rule coverage and every violating location |
| A7 | `pcb_rules.compare_rules` | Two board revisions and approved exceptions | Definitions, effective values, affected nets, and changed scope |
| A8 | `quality.route_inventory` | Drilled board and selected nets | Intervals, branch endpoints, loops, and via contacts |
| B1 | `quality.mounting_clearance` | Holes, contact envelopes, tolerances, and allowed nets | Worst clearance and exposure on each face |
| B2 | `quality.body_clearance` | Fitted outlines, ceramic part data, and break lines | Body distances, orientations, and exceptions |
| B3 | `quality.pad_connections` | Lands, pours, rules, and measurement windows | Spoke geometry and paired thermal evidence |
| B4 | `quality.bypass_paths` | Load assignments, reference layers, and loop definitions | Explicit lengths, first local returns, and unknown paths |
| C1 | `inspection.probe_access` | Probe and fixture geometry, target nets, and readings | Reachable contact pairs and uncovered requirements |
| C2 | `inspection.programming_paths` | Identified devices, modes, fitted links, and access assumptions | Pin paths and missing conditions per mode |
| C3 | `delivery.orientation_review` | Fitted part evidence, drawings, placements, and films | Visible marks, orientation differences, and unknown offsets |
| C4 | `quality.emc_review` | Fast paths, reference transitions, exclusions, loops, and cables | Located risks and outstanding bench work |

Before ordering, reconcile all requested results with the [verification rules](verification.md#evaluate-a-finding). Bind the decision to the reviewed project, process, and variant digests. A changed input invalidates dependent results. Stop the project delivery workflow on a hard violation or missing required evidence. Leave design acceptance to the reviewer.

## Review coverage

Use the [original post](https://x.com/Michaelskywal/status/2136121216729510228) and [14 questions](https://x.com/i/article/2136111784561942528) as a coverage checklist. Treat the article's examples as test ideas. Select process limits for the actual order. For a JLCPCB order, check the [rigid PCB capabilities](https://jlcpcb.com/capabilities/pcb-capabilities) and [assembly terms](https://jlcpcb.com/help/article/terms-and-conditions-of-jlcpcb-assembly-service) separately. Record the selected service and date. Resolve contradictory limits with the supplier before treating them as requirements.

| Question | Owner and acceptance evidence |
| --- | --- |
| 1. IC consolidation | Project review before placement. Compare the exact parts, price at the target quantity, stock date, electrical limits, and common failure modes. Record the decision or missing data. |
| 2. Probe points | C1 reports accessible signals, local grounds, and expected readings. |
| 3. Programming | C2 checks first load, updates, and recovery separately. |
| 4. DNP options | C2 checks fitted paths. B3 and C3 check physical effects. For each optional fit, record purpose, initial value, and datasheet limits. Reconcile BOM, placement, and paste. |
| 5. Factory limits | A1 and A4 through A6 inspect production files and process constraints. |
| 6. Polarity | C3 compares fitted parts, legend, and placement data. |
| 7. Edge stress | B2 locates component bodies and records orientation. |
| 8. Solderability | B3 measures actual spokes and asymmetry. |
| 9. Bypass paths | B4 separates proximity, reachable paths, and unknown loop geometry. |
| 10. Hardware | B1 checks both faces and worst-case tolerances. |
| 11. Residual copper | A2 and A8 separate open ends, duplicate objects, and review candidates. A3 aligns failure decisions. |
| 12. EMC | C4 covers return discontinuities, perimeter gaps, switching loops, and cable paths. |
| 13. Rule history | A7 lists affected nets and approved changes. |
| 14. Independent review | At each batch close, compare with independent inputs. Turn confirmed misses into regression fixtures. Check datasheet pinouts, limits, and credible fault states separately. No blind agent trials without an explicit request. |

IC selection, electrical safety of alternate populations, enclosure fit, and regulatory compliance require engineering evidence beyond board geometry. Track missing decisions alongside the software results.
