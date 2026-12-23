# Four-project technical review

This review supports the [maintenance decisions and implementation record](README.md). The comparison uses three pinned public repositories, the local SDK at the indicated commit and the installed mainland Pro executable. Source inspection, execution, archived evidence and proposals have different scopes.

## Source baseline

| Project and immutable revision | Tracked paths | What the review established |
| --- | ---: | --- |
| [Wavenumber EasyEDA Monkey, ba26d9f](https://github.com/wavenumber-eng/easyeda_monkey/tree/ba26d9fd8a19107190fb4f53de23274bddc21bcc) | 105 | The [Python package](https://github.com/wavenumber-eng/easyeda_monkey/blob/ba26d9fd8a19107190fb4f53de23274bddc21bcc/pyproject.toml) at 2026.9.11 parses EasyEDA/LCSC provider data, including symbols, footprints, pads, SVG paths and 3D references. [Fetch and cache](https://github.com/wavenumber-eng/easyeda_monkey/blob/ba26d9fd8a19107190fb4f53de23274bddc21bcc/src/py/easyeda_monkey/easyeda_api.py) operate by part number. No Pro folder editor or native board verification path was present. |
| [EasyEDA client CLI, 5452c63](https://github.com/easyeda/easyeda-client-cli/tree/5452c638fca802ea29e27277479a56d869feb10a) | 4 | The tracked files are the README, [agent guidance](https://github.com/easyeda/easyeda-client-cli/blob/5452c638fca802ea29e27277479a56d869feb10a/cli-for-ai.md), [command reference](https://github.com/easyeda/easyeda-client-cli/blob/5452c638fca802ea29e27277479a56d869feb10a/easyeda-cli.md) and [format reference](https://github.com/easyeda/easyeda-client-cli/blob/5452c638fca802ea29e27277479a56d869feb10a/easyeda-format.md). The executable and Bridge ship with desktop Pro. A documentation commit cannot pin the installed implementation. |
| [EasyEDA eprj3 Skill, 93c2598](https://github.com/easyeda/easyeda-eprj3-skill/tree/93c2598e19ca433f833a32ad727aaaf3543c37ac) | 162 | Version 2.2.13 includes a Node authoring workflow, [system library resolution](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/lib/cli-lib.js), explicit geometry, [candidate tools](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/test/pcb-tools.js), offline checks and optional client operations. These have different input requirements. |
| [Local EasyEDA Monkey, e2380ff](https://github.com/chihosin/easyeda-powertoys/tree/e2380ff069d08d1ea743a3631081ddabac8b0865) | 460 | SDK 0.5.0.dev4 includes the project and design model, native bridge, guarded edits, geometry, physical checks and delivery evidence. The Python workflow, Rust CLI and thermal adapter have separate entry points. |

Counts come from `git ls-files` at each revision and describe inventory, not code coverage. The review followed the relevant entry points and tests. It did not audit every line of each repository.

## Findings that determine reuse

### Part lookup and package identity

At `e2380ff`, Wavenumber's [published package](https://pypi.org/project/easyeda-monkey/) and the local SDK shared distribution `easyeda-monkey` and import `easyeda_monkey`. The consoles were `easyeda-monkey` upstream and `easyeda_monkey` here. A dry run requesting both source trees under Python 3.12 failed with conflicting URLs for the same package. Distinct console names cannot isolate Python imports. An unqualified install can select the parts parser. See the [migration guide](../../../../docs/GettingStarted.md#migrating-existing-scripts) for current names. Both [Cruncher](../../../../packages/easyeda_cruncher/pyproject.toml) and [KiTherm](../../../../packages/easyeda_kitherm/pyproject.toml) use workspace sources and constrained SDK releases.

An isolated `fetch-part` using the upstream C21190 response fixture returned three symbol shapes, eleven footprint shapes and one model reference. This tested cached parsing only. The cache reads an existing file by ID without a freshness check. The result establishes neither a Pro system-library UUID nor approval of an embedded footprint. Use [`inspect_library`](../../../../src/py/easyeda_powertoys/circuit.py) to compare exact matches and [`Library`](../../../../src/py/easyeda_powertoys/library.py) to inspect what a project actually contains.

### Client execution and admission

The installed JLCEDA Pro version was 4.1.128.eafc08c8. The SDK's [desktop transport](../../../../src/py/easyeda_powertoys/_desktop.py) already unwraps command responses. [`validate_source`](../../../../src/py/easyeda_powertoys/native.py) checks the inner validity and error count. Keep both checks. A successful process and outer `ok` can carry `value.ok=false`.

The [official client wrapper](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/lib/cli.js) can boot an owner process. The [editor commands](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/eda.js) include operations on the first PCB and routes or pours that save by default. The local [client](../../../../src/py/easyeda_powertoys/client.py) tracks project and session ownership. Keep one owner when operating on user projects. Treat the upstream scripts as examples of editor calls, with separate testing before adopting individual calls.

The current desktop reported ONLINE with a disconnected Bridge. Only executable discovery, status and file format checks were exercised here. No mode change, native session, live library binding, refill, export or solver run took place. Native reopen and manufacturing evidence below came from an earlier run tied to the same directory digest.

### What the optional PCB algorithms actually cover

- [Model admission](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/lib/pcb-model.js#L44-L80) requires resolved PCB geometry in mil, rectangular dimensions and top-side placements. It rejects existing pour, fill and region inputs. It uses conservative pad bounds. The model can describe multiple copper layers.
- [Signal search](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/lib/pcb-routing.js#L69-L85) requires a net with exactly two pad endpoints, a reachable common layer and no existing tracks or vias on that net. It excludes declared differential pairs and ground classified as a down power net. Its candidates are incremental against the original DRC. These limits apply to that search. Explicit tracks and vias, [placement comparisons](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/lib/pcb-placement.js), [corridor estimates](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/lib/pcb-relations.js) and client routing are separate features.
- The [local planner](../../../../src/py/easyeda_powertoys/planning/paths.py) supports bounded via search and offsets against a supplied differential spine. [Plane tools](../../../../src/py/easyeda_powertoys/planning/planes.py) create reservations, pour boundaries and stitching proposals. [Coverage](../../../../src/py/easyeda_powertoys/geometry.py) checks reference copper after refill. These are local operations with explicit constraints. Neither test scores nor coverage prove autonomous whole-board quality or electrical performance.
- Keep coordinate conversion at the adapter boundary. Native PCB mil map to board mm as `(0.0254*x, -0.0254*y)`. Preserve side, local pad angle, component pose, physical layer order, drill type and sheet identity separately. A schematic coordinate or a thermal cutout is not interchangeable with a PCB pad.

## Controlled results

**Execution baseline.** Python 3.12 ran 196 Wavenumber foundation tests. Node ran all seven commands in the [default Skill test chain](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/package.json), including 19 PCB tool groups. The local targeted suite passed 195 tests covering project parsing, library handling, planning, pours, route checks, native checks, edits, refill, films, delivery and KiTherm conversion. These were offline suites. Upstream release signoff, private corpora and fresh desktop acceptance were outside this run.

### Generated board and two single-change controls

The unmodified [resistor-link fixture](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/test/fixtures/ai-resistor-link.json) generated two footprints, four pads, four tracks and two vias. Each control used a separate temporary directory. The six Skill commands were `validate`, `netcheck`, `erc`, `drc`, `padcheck` and `lint-layout` with JSON output.

| Input | Official Skill | Local inspection | Installed Pro format check |
| --- | --- | --- | --- |
| Generated fixture | All six pass, DRC 100 | Saved copper connected. KiTherm reads 12.70 × 8.89 mm. | 1 of 3 streams valid |
| Remove the single LINK track | Only DRC rejects, D004, score 88 | One disconnected net | 1 of 3 streams valid |
| Keep the break and add only a LINK pour declaration over both pads | All six pass, DRC 100 | Copper and KiTherm refuse missing actual fill with `CopperEvidenceError` | 1 of 3 streams valid |

On all three, `native-index` and `ecr health` succeeded. The configuration stream passed. Pro reported five required PCB fields missing, one `preferenceConfig` and four `display` occurrences, plus one dangling schematic BLOB reference. Both invalid files returned process status zero. The SDK surfaced both inner failures. The configuration result does not authorize saving the draft. The original draft already had these format issues, so this experiment isolates offline connectivity behavior only.

[Skill D004](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/lib/drc.js#L466-L535) can credit an intersecting declared region. The [local copper reader](../../../../src/py/easyeda_powertoys/copper.py) requires actual copper for zones. A repour could connect the pads or leave a break. Await refill and reopen before deciding. A second synthetic, deliberately incomplete KiTherm unit fixture also indexed successfully while `ecr health` rejected missing META and Pro reported 235 errors. Each command establishes a different property.

### Existing board and independent checks

On a digest-checked copy of the archived Simcom A7680C Shield revision P8, Pro validated all four source streams with zero errors or warnings. Each stream had one informational cross-document reference. The SDK found 293 pads, 304 tracks, 73 vias and five zones. Saved-copper inspection found zero shorts, disconnected nets, open ends or isolated fills. The [archived native receipt](../../../../src/py/easyeda_powertoys/native.py) matched the copy, with zero PCB DRC items, zero connection differences and four schematic ERC warnings. The status remains **warnings**. [Delivery verification](../../../../src/py/easyeda_powertoys/delivery.py) matched the archived evidence and files. The KiTherm conversion resolved 61 footprints with explicit plated-slot approximation enabled.

All six upstream offline commands returned nonzero on this input. DRC reported 1,232 findings, including 1,153 errors. Netcheck reported 111 issues, ERC 106 errors and schematic layout lint four errors. These counts overlap and use different definitions. For example, D002 compares a 0.200 mm trace against 8 mil, or 0.2032 mm. The validator expects a `BOARD_OUTLINE` polygon while this board uses 22 layer-11 `NORMAL` records. Compare terminal groups and rule profiles before classifying schematic or spacing reports. Those reports remain unadjudicated.

The following sensitivity test changed only disposable copies of [`padcheck.js`](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/padcheck.js#L269-L315). Neither the project nor the pinned checkout was edited. The baseline had 293 pads, 125 holes, 73 vias and zero component bodies available to that checker.

| Calculation | Errors | Warnings | Change relative to baseline |
| --- | ---: | ---: | --- |
| Pinned upstream script | 519 | 47 | 366 edge and 125 hole-edge reports dominate |
| Supply the joined `CopperBoard.edge` rings in the checker's coordinates (mm, Y up) | 28 | 47 | Removes the 491 edge reports |
| Use component plus pad rotation for non-polygon lands | 494 | 47 | Removes 24 intra-component reports and changes one pad-to-via error to a warning |
| Apply both substitutions | 3 | 51 | All three errors refer to the same pair of vias |

The [outline code](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/scripts/padcheck.js#L356-L367) chooses the largest individual path and treats others as cutouts. For the joined-outline control use `(x_mm, -y_mm)` from the SDK ring and omit its duplicate endpoint. Feeding KiTherm's nine loops instead produced 16 extra reports because eight non-plated holes became both cutouts and holes. The [thermal adapter](../../../../packages/easyeda_kitherm/src/py/easyeda_kitherm/adapter.py) intentionally subtracts those holes from the dielectric.

For a rotated pad pair, upstream reported zero separation. The SDK land spacing was 0.200 mm and an independent center-to-center cut through the verified top Gerber contained 0.18254 mm of uncovered space. The line cut checks separation along one line only. It does not measure the global minimum. For the pad-to-via case the reported gap changed from 0.130 to 0.180 mm, matching the SDK.

**Open finding.** Two reports compare the same computed hole gap of 0.29999999999998295 mm with 0.300 mm. The remaining 0.060 mm same-net via copper gap is real in the nominal geometry, below the script's 0.100 mm threshold. Check the selected fabricator's same-net and drill rules before disposition. Keep the 51 warnings for review. These controls explain sensitivity, without certifying the board or invalidating all upstream findings.

Large JSON results from two failed checks were truncated at 65,536 bytes when piped on this host. Redirecting stdout to regular files produced parseable complete reports. Capture exit status, stderr and output separately, check JSON structure and totals, and reject incomplete evidence.

## Repeat the offline controls

Use the pinned checkouts above. Set `SKILL_ROOT` to the official Skill checkout and `PARTS_ROOT` to Wavenumber's checkout. Activate this repository's [locked environment](../../../../docs/GettingStarted.md#local-installation) and set `PARTS_PY` to a separate Python 3.12 environment containing the pinned parser and pytest. Run from the SDK root. The temporary directory contains synthetic data only. No editor session or network lookup is required.

```bash
set -eu
work=$(mktemp -d)
mkdir "$work/cache"
cp "$PARTS_ROOT"/tests/L0_foundation/cases/api_responses/C21190__*.json "$work/cache/C21190.json"
"$(dirname "$PARTS_PY")/easyeda-monkey" fetch-part C21190 --cache-dir "$work/cache" --output "$work/part.json"
(cd "$PARTS_ROOT" && "$PARTS_PY" -IB -m pytest -q -c /dev/null -p no:cacheprovider tests/L0_foundation)
(cd "$SKILL_ROOT" && npm test)
python -IB -m pytest -q -p no:cacheprovider tests/test_{eprj3,library,design_planning,planning_geometry,pour_rules,route_checks,native_design,safe_edits,refill_session,native_films,delivery_contract}.py packages/easyeda_kitherm/tests/test_adapter.py
node "$SKILL_ROOT/scripts/build.js" --design "$SKILL_ROOT/test/fixtures/ai-resistor-link.json" --dir "$work/link" --report "$work/build.json"
python -IB - "$work" "$SKILL_ROOT" <<'PY'
import json, shutil, subprocess, sys
from pathlib import Path
from easyeda_powertoys import Project
from easyeda_powertoys.copper import CopperBoard, CopperEvidenceError
from easyeda_powertoys.eprj3 import inventory

work, skill = map(Path, sys.argv[1:])
assert json.loads((work / "part.json").read_text())["found"]
link = work / "link"
broken = shutil.copytree(link, work / "broken")
pcb = next(broken.rglob("*.epcb2"))
lines = pcb.read_bytes().splitlines(keepends=True)
keep = [s for s in lines if not (b'"type":"LINE"' in s and b'"netName":"LINK"' in s)]
assert len(keep) + 1 == len(lines)
pcb.write_bytes(b"".join(keep))
pour = shutil.copytree(broken, work / "pour")
js = """const e = require(process.argv[1]);
console.log(e.pcbPourLine({netName:'LINK', layerId:1,
  path:[['R',159,176,182,52,0,0]], ticketBase:175}).trimEnd());"""
with next(pour.rglob("*.epcb2")).open("ab") as out:
    subprocess.run(["node", "-e", js, skill / "scripts/lib/eprj3.js"], stdout=out, check=True)

for folder in (link, broken, pour):
    before = inventory(folder)
    for command in ("validate", "netcheck", "erc", "drc", "padcheck", "lint-layout"):
        report = work / f"{folder.name}-{command}.json"
        with report.open("wb") as out:
            run = subprocess.run(["node", skill / f"scripts/{command}.js",
                                  "--dir", folder, "--json"], stdout=out)
        result = json.loads(report.read_text())
        assert run.returncode == int(folder == broken and command == "drc")
        if command == "drc":
            assert result["score"] == (88 if folder == broken else 100)
    project = Project.read(next(folder.glob("*.eprj3")))
    try:
        board = CopperBoard.from_project(project)
    except CopperEvidenceError as exc:
        assert folder == pour and "Actual copper" in str(exc)
    else:
        assert folder != pour
        assert len(board.audit()["disconnected"]) == int(folder == broken)
    assert inventory(folder) == before
    print(folder.name, "matched")
PY
```

For installed-client verification, run `native.validate_source(client, project.manifest.parent / member)` for every member of `project.streams`, including configuration. Record inner errors even when the process succeeds. Repeat private-board measurements only with a digest-verified copy and matching receipts supplied outside Git. Follow the [desktop checklist](../../../../tests/desktop/DELIVERY_ACCEPTANCE.md) for any new native evidence.
