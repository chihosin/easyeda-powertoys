# Pro project verification record

Keep separate records for each project, assembly plan and delivery revision. Save results in independent directories and retain raw records. Never target online projects, original folders or current user windows for native writes.

| Stage | Record |
| --- | --- |
| Before opening | SDK and workflow versions, wheel digests, Pro path and version, initial global mode, active sessions, full original directory digest and task scope |
| Design inputs | Sheets, PCB, layer order, units, origin, fixed positions, permitted changes, nets, expectations per pin, keepouts, process and assembly lists |
| During operation | Copy path, session ID and verified HALF_OFFLINE mode, project ID, Board and PCB UUIDs, scripts, commands, exit codes, failing examples and whether optional external routing was enabled |
| After saving | Close and independently reopen the copy. Check sheets, electrical checks, pin groups, import differences, coordinates, pads, vias, actual copper, clearance, pour state and DRC. |
| After export | Keep native inspection and manufacturing records, original artwork, drills, BOM and placement coordinates. Reread each layer. Verify polarity, manual assembly, omitted and mechanical parts, missing materials, reruns and rejection of tampering. |
| On exit | Check that the original directory and unrelated sessions are unchanged and dedicated sessions have been released. Separate preview, software verification, engineering acceptance and physical electrical testing. |

Record independent expectations before reading tool output. Repeated regressions on a known project do not qualify as new blind trials. List unknown fields, unverifiable drills, missing models, unsupported layer orders and host interfaces separately. Never grant automatic acceptance on that basis.

See [project operations](../../packages/easyeda_cruncher/Desktop.md), [manufacturing readback](../../docs/Fabrication.md) and the [bundled guide](../../src/py/easyeda_powertoys/skills/easyeda-powertoys/SKILL.md) for tool usage.

## Headless task cleanup

- Record the pre-existing bridge socket and peer PID on macOS. Run a scoped inspection on a fresh copy, then repeat with cancellation. Verify the same service survives even when there were no other sessions. Check unrelated session identities and the source digest again.
- In a separate test environment with Pro closed, test success, startup failure and cancellation. Record the private socket, server PID and final session list. Verify the private server exits gracefully only after the task releases its sessions. Verify the default endpoint never receives a stop.
- In an isolated fixture, introduce a second agent, a visible window or a replacement socket before cleanup. Confirm the service and unrelated sessions survive. Never use a real user window for this test. Record skipped or inconclusive checks separately.

## Native check and export sessions

- Record the global mode without changing it. Use a controlled second session on a different copy. Run `native-check`, then `native-films` on the unchanged closed copy. Verify each new session with `mode query --session` where supported. Verify the film receipt against the check, project and exported bytes.
- Repeat with a mismatched project ID in a separate test receipt. Require rejection without output. After each run, verify the original global mode, project digests and bridge identity. Confirm that the second session still answers and only the task session closed. Use a simulated desktop for modes or windows unavailable in the fixture.

## Bind evidence to the revision

Run native verification separately. Keep save and reopen records, two distinct session IDs, reopened directory digest, artwork record and independent geometry comparison together under one controlled run. See [release checks](../../RELEASING.md) for entry points. Matching design names from another run cannot substitute for same-run evidence.

Compare ERC IDs and terminals sheet by sheet per revision. List DNP, manual and mechanical parts. Record rejection for incomplete stackup or inconsistent trace inventories. For positive four-layer cases also verify physical layer order, signals and reference planes, through vias, differential paths, vertical distances, keepouts and independent exports. Track diagnostic boards, derived projects, originals and electrical tests separately. For format reports with limited details, count by severity from summary.
