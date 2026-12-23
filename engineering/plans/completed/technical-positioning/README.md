# EasyEDA PowerToys migration and refactoring plan

**Completed on 2026-12-22.** All four changes are on `main`. The installed SDK and bundled Skill match the phase 4 wheel. See [PCB maintenance](../../../../CONTRIBUTING.md#pcb-maintenance) for ongoing work. Public distribution remains on hold.

| Phase | Deliverable | Completion check |
| --- | --- | --- |
| [1. Rename](https://github.com/chihosin/easyeda-powertoys/commit/7736b9d25968c03ab4a287c597430ef4762e6a49) | One repository, Python SDK, CLI and bundled Skill under the new name | A clean install and the global tool resolve the same SDK. Existing scripts pass after the documented import change. |
| [2. Consolidate verification](https://github.com/chihosin/easyeda-powertoys/commit/c2e560cf2569fb47f75ad07b04d81b1a9b8b6363) | Shared native checks for the SDK and Cruncher | The same inputs produce equivalent acceptance decisions, including failures, on copies verified in Pro. |
| [3. Integrate the official Skill](https://github.com/chihosin/easyeda-powertoys/commit/11f06efabcb31126e7c0304c9561324867a39056) | An optional way to create drafts and collect independent diagnostics | A draft can be inspected, a broken connection is detected and missing copper blocks acceptance. |
| [4. Integrate Wavenumber](https://github.com/chihosin/easyeda-powertoys/commit/fba4c5ce7a21ece7391b455e619bf39bec864ab3) | An optional way to inspect cached supplier parts and model references | An exact match can be reviewed. Ambiguous or stale input cannot change a project. |

## Naming decision

| Surface | Before phase 1 | Current |
| --- | --- | --- |
| Display name | EasyEDA Monkey | EasyEDA PowerToys |
| GitHub repository | `chihosin/easyeda_monkey` | `chihosin/easyeda-powertoys` |
| Checkout directory | `easyeda_monkey` | `easyeda-powertoys` |
| Python distribution and Skill ID | `easyeda-monkey` | `easyeda-powertoys` |
| Python package and module runner | `easyeda_monkey` | `easyeda_powertoys` and `python -m easyeda_powertoys` |
| Primary console command | `easyeda_monkey` | `easyeda-powertoys` |

Keep the existing design classes, method signatures and downstream commands `ecr`, `easyeda-cruncher`, `easyeda-cruncher-cli` and `easyeda-kitherm`. Migrate imports explicitly, for example `from easyeda_powertoys import EasyEDADesign`. Leave the old Python namespace to Wavenumber. Keep the old wheel in a separate environment for scripts awaiting migration.

## Technical positioning

**Decision** · Keep the Python SDK as the maintenance priority for designing, inspecting and verifying changes to existing EasyEDA Pro boards. Use Pro for native execution. Adopt external tools at the points where their inputs and outputs match a real project need. Keep the default saved-project path usable without Node, a running client, network access or a parts account.

**Scope** · The [four-project review and controlled experiments](evidence.md) describe the pre-migration baseline. The migration deferred formal distribution, release automation and [openEMS](../easyeda-openems/README.md) to separate work. Preserve local wheel qualification, existing tests and KiTherm support. No new blind trials are planned.

## Choose the tool by task

| Task | Use directly | Responsibility retained here |
| --- | --- | --- |
| Look up an LCSC part without a Pro session | [Wavenumber CLI](https://github.com/wavenumber-eng/easyeda_monkey/blob/ba26d9fd8a19107190fb4f53de23274bddc21bcc/README.md) in an isolated environment for cached provider responses, symbol, footprint and model references | Confirm the exact supplier part, variant, pin numbers, pad map, units and model transform before binding. Use [Pro library inspection](../../../../src/py/easyeda_powertoys/circuit.py) and [embedded definitions](../../../../src/py/easyeda_powertoys/library.py) for project identity. |
| Start a new schematic or small board from requirements | [Official Skill](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/README.md) for intake, recipes, generators, explicit placements and tracks, layout review and offline diagnostics | Admit output only as a fresh draft. Run the import checks below. Keep the existing native circuit path for supported jobs, including real system-library bindings. |
| Read, edit or migrate an existing design | [Pro format reference](https://github.com/easyeda/easyeda-client-cli/blob/5452c638fca802ea29e27277479a56d869feb10a/easyeda-format.md) and installed `doc format` for field semantics | [Lossless edits](../../../../src/py/easyeda_powertoys/transaction.py), [project index](../../../../src/py/easyeda_powertoys/eprj3.py), [sheet instance graph](../../../../src/py/easyeda_powertoys/schematic_graph.py), library relinking, UUID selection, original bytes outside scope, stale-input rejection and [script compatibility](../../../../docs/sdk/support.md). |
| Control Pro and obtain native results | [Desktop CLI](https://github.com/easyeda/easyeda-client-cli/blob/5452c638fca802ea29e27277479a56d869feb10a/easyeda-cli.md) for discovery, validation, sessions and `invoke`. Use documented editor operations for library lookup, save, refill, ERC, DRC and export. | [Session ownership](../../../../src/py/easyeda_powertoys/client.py), [narrow JavaScript calls](../../../../src/py/easyeda_powertoys/bridge), explicit document selection, copy isolation, cleanup, readback and [receipt verification](../../../../src/py/easyeda_powertoys/native.py). |
| Compare placements or try a simple signal | [Official candidate tools](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/lib/pcb-model.js) for supported draft models, service declarations, order, corridor estimates and meanders | Use [local planning](../../../../src/py/easyeda_powertoys/planning) for changes against existing physical obstacles, via budgets, different layers, paired offsets, pour boundaries, return reservations and stitching. Keep board coordinates, constraints and ranking in project scripts. |
| Check the result | Official lint, net checks, layout review and pad checks as independent diagnostics. Use Pro on a verified copy for editor behavior. | [Conductor graph](../../../../src/py/easyeda_powertoys/copper.py), [spacing and route checks](../../../../src/py/easyeda_powertoys/route_checks.py), [reference coverage](../../../../src/py/easyeda_powertoys/geometry.py), [quality measurements](../../../../src/py/easyeda_powertoys/quality.py), post-drill connectivity and mismatch triage. |
| Deliver or simulate | Native manufacturing exports and the external KiTherm solver | [Film readback](../../../../src/py/easyeda_powertoys/artwork.py), [revision and delivery bindings](../../../../src/py/easyeda_powertoys/delivery.py), [Cruncher workflows](../../../../packages/easyeda_cruncher/README.md) and the [KiTherm adapter](../../../../packages/easyeda_kitherm/README.md). Keep thermal assumptions and approximations visible. |

For lookup alone, use Wavenumber. For a first draft alone, try the official Skill. For a simple editor operation, use Pro directly on an authorized copy. The reason to maintain this SDK is the remaining workflow, especially the ability to compare changes against the same project revision and check the actual resulting copper and files.

## Boundaries worth enforcing

- **One project model.** Import a complete folder through `Project.read`. Keep `EasyEDAProject`, `EasyEDADesign` and `EasyEDAPcb` as public entry points. Do not reconstruct existing projects from the Skill's generator JSON. Keep record order, unknown fields, opaque files and repeated sheet instances. Use the existing TypeSpec process if a shared protocol actually changes.
- **One native owner.** Route writes through `Client` on fresh HALF_OFFLINE copies. Bind the original and candidate digests, absolute path, project, owned session, Board, PCB and permitted changes. Abort on mismatch and release only acquired sessions. Keep the external router opt-in. Avoid an additional MCP transport, session manager or general-purpose script runner.
- **Separate design intent from observed state.** Keep draft diagnostics, saved geometry, refilled and reopened state, and exported films distinguishable. Compare connectivity by terminal membership with instance identity. Resolve aliases before counting a mismatch. Keep an unsupported check, missing evidence, an error and an acknowledged warning distinct.
- **One-way dependencies.** The SDK must never import a workflow, solver or upstream Node project. Keep Python Cruncher at P1 for repeated review, assembly and delivery. Freeze the P2 Rust feature set. Maintain current static contracts and regression comparisons without a Python/Rust subprocess bridge or automatic parity work.

## How to handle upstream changes

Use released commands or a pinned checkout before considering a source port. Keep an external command optional whenever the SDK already reads the same project offline. Record the executable version separately from the documentation revision. Check installed command help and editor API availability before using a new operation. If the client lacks a required operation, keep saved-state analysis available and stop the affected native step.

Prefer small synthetic upstream reproducers for the segmented outline, rotated pad and generated-file discrepancies. Keep board data private. Avoid maintaining a fork to compensate for one fixture. On a version change, rerun the controls and compare actual findings, input digests, supported cases and failure behavior. Retire local logic only when the replacement meets the same contract and existing callers pass. Preserve independent checks where both paths could share a failure, especially declared versus actual copper.

## Implementation sequence

Each phase has a separate commit. The records below describe the checks and limitations at that revision. Project files, logs and receipts remain outside Git.

### 1. Rename the project and migrate installations

- [x] Record Git identity, refs, worktrees, uncommitted changes, tool locations and the current Skill link. Confirm the destination is free before changing either path. At `e2380ff`, 286 of 460 tracked files mention the old name. Classify references by purpose. Preserve upstream attribution, frozen evidence and external package names.
- [x] Migrate the [SDK packaging](../../../../pyproject.toml), Python sources and resources, CLI, [bundled Skill](../../../../src/py/easyeda_powertoys/skills/easyeda-powertoys/SKILL.md), both downstream dependencies, workspace sources, lockfiles, CI, artifact checks, tests and examples together. Align internal Rust crate and TypeSpec package names without changing features. Regenerate affected outputs from their sources.
- [x] Keep existing [export schema IDs](../../../../src/py/easyeda_powertoys/design_json.py), protocols and receipt readers compatible. Handle the [session state directory](../../../../src/py/easyeda_powertoys/client.py) and `EASYEDA_MONKEY_STATE_DIR` explicitly. Reject conflicting overrides. Never transfer session ownership or close a session during migration.
- [x] Build and test wheels before switching installations. Rename the existing GitHub repository in place, preserve history and visibility, update the checkout directory, remotes and development paths, then rebuild the local environment and replace the global tool and Codex Skill link. Leave unrelated tools and archived repositories intact.
- [x] Extend the [installation probe](../../../../tests/install_probe.py) to verify the distribution, module origin, design objects, CLI, resources and Skill from outside the checkout. Test both downstream wheels, the example project, migrated scripts and an isolated Wavenumber install. Compare Git identity and refs before and after. If verification fails, restore the prior installation and links from the recorded baseline.

#### Phase 1 verification

The repository was renamed in place from `e2380ff`. Its GitHub ID, public visibility, default branch and refs matched across the rename. The [migration guide](../../../../docs/GettingStarted.md#migrating-existing-scripts) covers imports and session storage. The old default state directory was left untouched.

- The locked workspace, clean wheels and global SDK ran the LED check and resolved the same Simcom A7680C Shield RF terminals. The installed SDK matched all 127 packaged files, including nine Skill files. Codex discovered the enabled Skill inside and outside the checkout.
- Compared with the previous installation, all 129 exports and 1,934 API records matched after accounting for the module rename and source locations. The pinned Wavenumber parser worked alone and alongside PowerToys in disposable environments. Its cached C21190 result was identical in both.
- Full qualification passed with a digest-checked copy of the Simcom A7680C Shield project, including Python and Rust index comparisons, installed downstream packages, generated contracts and documentation. The separate Rust copper run passed 13 tests.
- A script migrated by changing imports alone reproduced the archived P8 native and delivery results byte for byte. The KiTherm conversion matched after updating the SDK version field name. The four archived ERC warnings and the drill reader's G90 warnings remain. Pro was online, so this run used saved evidence only. Fresh desktop checks remain part of phase 2.

### 2. Consolidate verification without changing acceptance

- [x] Map existing callers of [`validate_source`](../../../../src/py/easyeda_powertoys/native.py), [candidate writes](../../../../src/py/easyeda_powertoys/transaction.py), [PCB saves](../../../../src/py/easyeda_powertoys/pcb.py), [library relinks](../../../../src/py/easyeda_powertoys/library.py) and [workflow checks](../../../../packages/easyeda_cruncher/src/py/easyeda_cruncher/pcb_check.py). Share stream iteration, structured format diagnostics and error handling. Preserve the distinction between files changed in a transaction and all streams checked for admission. Validate all streams before native writes to an imported draft.
- [x] Compare `native.verify_candidate` and Cruncher's `check_copy` on the same saved-state fixtures. Factor only shared identity, refill coverage, reopen stability and DRC result checks into the SDK. Keep candidate permissions, receipt format, read-only behavior, warning policy, destination publication and cleanup explicit for each caller.
- [x] Gate with [safe edits](../../../../tests/test_safe_edits.py), [native checks](../../../../tests/test_native_design.py), [refill tests](../../../../tests/test_refill_session.py), [delivery contracts](../../../../tests/test_delivery_contract.py) and installed SDK plus workflow tests. Reproduce an inner format failure with exit zero, missing fill, stale input, switched PCB, unrelated session, partial rebuild, failed reopen and changed film. Require no original mutation and no success receipt for a failed stage.
- [x] Run the [desktop checklist](../../../../tests/desktop/DELIVERY_ACCEPTANCE.md) on separate copies and compare old and new decisions, artifact identities, cleanup and native call counts. Keep stricter checks when paths differ. Avoid additional native launches for offline queries.

#### Phase 2 verification

Phase 2 shipped to main in [c2e560c](https://github.com/chihosin/easyeda-powertoys/commit/c2e560cf2569fb47f75ad07b04d81b1a9b8b6363) as SDK and Cruncher `0.5.0.dev5`. The user installation and linked Skill matched the SDK wheel outside the checkout. Dependency checks, Skill discovery, the LED example and verification of a saved refill bundle passed. The comparison below used the `0.5.0.dev4` pair from `7736b9d`. The new workflow depends on the new SDK checks. The original 129 SDK exports and all 119 public call signatures defined in the affected modules matched. The SDK surface gained `EasyEDAError.diagnostics` and the version constant changed.

- `native.validate_sources` checks every project stream. Drawing transactions and legacy candidates without a profile still validate their selected members. The high-level SDK reuses the staged validation bound to the candidate digest. Direct repours validate the supplied copy before opening it. Cruncher repeats validation if the saved digest changes.
- `bash tools/qualify.sh "$MANIFEST"` passed with a digest-checked copy of the Simcom A7680C Shield project, including installed SDK and workflow tests, offline launch guards, Python and Rust index comparisons, KiTherm and documentation. Pro 4.1.128 validated four streams without errors or warnings. A malformed PCB returned eleven inner errors despite command success. No editor session was opened for these format checks.
- Replay used archived P8 reports and simulated client calls. Twelve of thirteen paired cases matched, including the successful receipt and published file hashes. Only the old workflow accepted a negative rebuild count. Both paths now require positive integers for the exact pour layers. Five additional cases covered missing copper, an occupied target and changed bytes after saving. Failures left originals intact and produced no success receipt or published copy. The delivery report matched byte for byte. A changed Gerber archive was rejected. Four ERC warnings and the drill reader's G90 warnings remain.

#### Phase 2 desktop verification

Pro was ONLINE during consolidation, so the planned desktop comparison ran afterwards against both retained wheel pairs. JLCEDA Pro 4.1.128 and the matching Bridge ran in HALF_OFFLINE mode on four independent copies of the archived Simcom A7680C Shield revision P8. The SDK harness marked the existing fills for repour in memory. Each candidate had an empty edit preview and the same input digest. The workflow used `check_copy(refill=True)`. All ten headless sessions closed. The original folder digest and existing user session were unchanged.

| Operation per copy | dev4 Pro CLI calls | dev5 Pro CLI calls | Sessions per version |
| --- | ---: | ---: | ---: |
| SDK repour and independent reopen | 51 | 51 | 2 |
| SDK native manufacturing export | 16 | 16 | 1 |
| Cruncher repour, reopen and publish | 74 | 81 | 2 |

Counts exclude the harness's own mode and session probes. Cruncher added four format checks before opening and rechecked the Bridge, session and mode before writing. Both versions validated the four streams after the saved digest changed. A malformed draft with eleven inner errors and exit code zero stopped before opening in dev5. Cruncher retained diagnostics and published nothing.

- All four runs rebuilt three top and two bottom pours. The five area differences on reopen matched the archived values exactly, including a maximum of approximately `1.61e-14` mm². Board, PCB, both pages, 61 components, 293 pads, 285 numbered pins and 73 vias matched. PCB DRC found zero violations. The four existing `ATTRMATCHCODE` ERC warnings matched by page and primitive.
- Verify each receipt against its own files before comparing copies. Pro assigned new project and fill IDs and updated save metadata. The two SDK exports matched the archived BOM and placement bytes. All 17 archive members matched after accounting for time headers and resolving Gerber aperture selections to their definitions. Both `inspect_design` runs with saved reports and independent artwork checks returned `warnings` with no failures or missing evidence. Using the archived JetBrains Mono Bold face and the 0.85 IoU example from the SDK guide, the minimum over 83 labels was 0.952. The new reader rejected a modified Gerber archive.
- Four BOM groups still lack supplier codes. Preserve the existing DNP, manual assembly and mechanical exclusions. This regression covers software and desktop behavior only. Physical testing and production approval remain separate.

### 3. Integrate the official Skill for drafts and diagnostics

- [x] Provide an opt-in Cruncher workflow and Skill instructions around the official commands. Generate drafts in a new directory, read them through the SDK and apply phase 2 admission checks before any native write. A draft with unresolved format errors remains available for inspection only.
- [x] Replay the [offline controls](evidence.md#repeat-the-offline-controls) against the migrated SDK. Require a pinned revision, declared units, supported geometry, explicit rules and finite run limits. Capture complete output, command status and input digest. Treat malformed, truncated or skipped output as incomplete.
- [x] In the Skill, separate new drafts from existing-board edits. Keep upstream launch, autofix, save and route commands outside the managed write path. Verify an untouched generated draft, a broken net, a declared pour without filled copper, segmented outlines, rotated pads, mirrored footprints, NPTH holes, slots and repeated sheets. Keep discrepancies visible by rule, object and layer.
- [x] Promote a diagnostic to a blocking rule only after a minimal positive and negative case, matching project rules and independent confirmation from native or manufacturing data. Recheck when the client or upstream revision changes. If results disagree, retain the local decision and flag the conflict for adjudication. Disable the adapter without changing SDK behavior.

#### Phase 3 verification

The [Cruncher adapter](../../../../packages/easyeda_cruncher/src/py/easyeda_cruncher/official.py) and [bundled instructions](../../../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/official.md) shipped to main in [11f06ef](https://github.com/chihosin/easyeda-powertoys/commit/11f06efabcb31126e7c0304c9561324867a39056) as `0.5.0.dev6`. The installed SDK matched all 128 wheel files including ten Skill files. Dependency checks, the LED example and Codex discovery inside and outside the checkout passed. The SDK code and native admission path are unchanged. Use the pinned Skill 2.2.13 at `93c2598e19ca433f833a32ad727aaaf3543c37ac`, Node 26.15.1 and optional JLCEDA Pro 4.1.128 format checks. No upstream finding was promoted to a blocking rule.

- `bash tools/qualify.sh` passed, including installed SDK and workflow tests, package inspection and offline launch guards. After finding the missing pad coverage below, the rebuilt workflow wheel passed all five [adapter tests](../../../../packages/easyeda_cruncher/tests/test_official.py) and replay of the captured reports. Source digests remained unchanged. No editor session was opened.
- Use `ecr official draft` with the unmodified resistor example and `ecr official diagnose` on the two [LINK variants](evidence.md#repeat-the-offline-controls). Scores were 100, 88 and 100. Saved copper was connected, disconnected and missing respectively. All three had five PCB and one schematic format errors in Pro. Raising the minimum width to 11 mil on a fresh draft produced the same four D002 errors in build and standalone DRC.
- Move one resistor to layer 2 on a disposable copy and set a pad angle to 90 degrees in both copies of the embedded footprint. The report identified both transforms by object and layer. The SDK rejected inconsistent copies of the footprint.
- Use the [repeated sheet fixture](../../../../tests/test_schematic.py) with folder metadata, distinct page titles and the upstream folder layout. The SDK resolved two instances with separate LOCAL groups. Upstream padcheck exited zero after checking zero pads against eight saved PAD_NET records. The adapter now marks this incomplete. The minimal fixture lacks physical geometry for an independent copper verdict.
- A digest-checked copy of the archived Simcom A7680C Shield revision P8 reproduced the [saved-board comparison](evidence.md#existing-board-and-independent-checks). Four Pro streams validated and saved copper passed. The adapter preserved all 1,232 upstream DRC findings and 519 pad errors, flagged the 22-piece outline, rotations, NPTH holes, slots and pours, and exposed two disputed D004 nets. Neither those reports nor the existing native warnings were waived. Keep raw evidence and board files outside Git.

### 4. Integrate Wavenumber for optional part intake

- [x] Provide a read-only part comparison through Cruncher and the bundled Skill. Consume isolated `fetch-part` or `download-part` output as data. Compare the supplier ID, variant, pins, pads and model transform with the selected embedded definition and available Pro library evidence. Keep relinking a separate, explicit operation.
- [x] Start with the cached C21190 fixture. Record upstream revision, provider ID, raw response digest, retrieval time, model digests and usage permissions outside the project. Require explicit refresh. Keep network access optional.
- [x] Test missing models, stale cache, changed variants, swapped pads and a conflicting embedded definition. Stop before any relink if identity or mapping is ambiguous. Retain the original definition and verify the destination independently. Do not build a second catalog or vendor the parser.

#### Phase 4 verification

Use the [parts workflow](../../../../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/parts.md) with the local `0.5.0.dev7` wheels. The [isolated worker](../../../../packages/easyeda_cruncher/src/py/easyeda_cruncher/wavenumber.py) checks all 18 Python sources from Wavenumber 2026.9.11 at `ba26d9fd8a19107190fb4f53de23274bddc21bcc`. The [comparison](../../../../packages/easyeda_cruncher/src/py/easyeda_cruncher/parts_compare.py) requires no provider installation or network connection. Relinking remains outside both commands.

- Full local qualification passed. The base SDK and workflow kept 129 public SDK exports with no upstream parser installed. The installed official adapter ran all six checks independently. The installed part adapter imported cached C21190 data from Wavenumber's `download-part --model-format none` with an empty search path. An HTTP fixture exercised the explicit refresh path through the real provider CLI and produced identical parsed data. No live supplier request or CAD model download was made.
- JLCEDA Pro 4.1.128 returned one library match for C21190 on a new digest-checked HALF_OFFLINE copy. The headless session was released and the initial sessions and directory digests were unchanged. For the [resistor control](evidence.md#repeat-the-offline-controls), the supplier, Pro and embedded definition agreed on both named pins and both numbered lands. The device and symbol sources differed. The draft lacked the specific supplier and variant. The comparison reported a conflict.
- The cached sample lacks a reliable retrieval timestamp and includes a 3D reference without verified model files. Preserve the two-coordinate provider origin alongside the parsed result. Require an independently verified transform pair before reporting a match. Physical model fit remains unverified.
- The [synthetic controls](../../../../packages/easyeda_cruncher/tests/test_parts.py) cover a full match, cache tampering and staleness, absent models, ambiguous and missing identities, multiple symbol units, changed variants, swapped pads, transform differences and unsafe outputs. Run those controls after changing provider versions or comparison logic. Retain snapshots, raw reports and model files outside Git.

#### Installation verification

The user-level `0.5.0.dev7` SDK matched all 129 packaged files, including 11 Skill files. The existing extras and dependency versions remained unchanged. The dependency check and LED example passed outside the checkout. Codex discovered the same enabled Skill inside and outside the checkout. The development environment uses the matching Cruncher version. Wavenumber remains in its own environment.

## Stop and resume criteria

Use the [maintenance and regression guidance](../../../../CONTRIBUTING.md) for future board tasks. Keep desktop checks on fresh HALF_OFFLINE copies. A native DRC count alone cannot settle a fabrication rule, return path, impedance, temperature or RF question.

Revisit formal distribution when a real external installation needs it and both package identity and clean installation have been settled. The subsequent [openEMS study](../easyeda-openems/evidence.md) records the stackup, ports, reference results and solver budgets. Neither activity is a dependency of this plan.
