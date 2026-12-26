# Query projects, manage sessions and generate output

Check the environment per the [entry guide](../SKILL.md). Run only the steps needed for the current task and keep output outside the project. Below, `BOARD_UUID` denotes the Board UUID in the saved manifest, `BOARD` the Board name in the desktop project tree and `PCB` the board's PCB UUID.

## Start with saved files

Select a board with `native-index` first. Avoid relying on display names to disambiguate multiple boards. Supply the actual reference with `REF` and point `REVIEW` to a fresh directory.

```sh
ecr pcb inspect --path "$MANIFEST" --board "$BOARD_UUID" --refs "$REF"
ecr pcb focus --path "$MANIFEST" --board "$BOARD_UUID" --refs "$REF"
ecr design --path "$MANIFEST" --board "$BOARD_UUID" --out "$REVIEW"
```

Offline location returns objects and positions only. Check embedded libraries and models with `ecr health` and trace rules with `ecr pcb rules`. For missing drawings, 3D models or fonts, read diagnostics first. Distribute project materials from review packages only within the authorized scope.

Treat `part.step|/path/to/library` as an external reference. `EXTERNAL_MODEL` leaves availability unverified even after relinking. Only `MISSING_MODEL` indicates a missing project-relative file. For `UNVERIFIED_MODEL`, review the saved key. Never follow a library path from a project automatically. Confirm availability separately with authorized native readback on a copy.

## Locate a desktop session

Use Pro only when editor state is needed. For local checks and exports, verify `HALF_OFFLINE` on the dedicated session. A global mode reading alone cannot verify a session on Pro 4.1.140. On legacy clients with only a shared mode, require a connected `HALF_OFFLINE` bridge. To inspect an existing window, list sessions, select one and inspect its project tree. Run the second command only to open a closed copy. Assign the returned `session` to `SESSION`.

```sh
easyeda-powertoys project sessions
easyeda-powertoys project open "$COPY_PATH"
easyeda-powertoys project inspect --session "$SESSION"
```

`COPY_PATH` accepts a local packaged `.eprj2` project or folder manifest. Set `PROJECT`, `BOARD` and `PCB` from the project UUID, Board name and PCB UUID on one branch. Identical window titles can belong to different projects. Reading the PCB may switch the active document. Prefer a dedicated session.

```sh
easyeda-powertoys snapshot --session "$SESSION" --project "$PROJECT" \
	--board "$BOARD" --pcb "$PCB" --out before.json
easyeda-powertoys pcb check-dangling --session "$SESSION" --project "$PROJECT" \
	--board "$BOARD" --pcb "$PCB"
```

- Without `--out`, snapshots go to stdout. When supplying a path, read components, pad net assignments, rules and origin from the file. In each section `read` indicates a successful read, `empty` confirms an empty set and `error` or `unsupported` indicates missing evidence. Partial snapshots can still be written with exit code 3. Only complete snapshots have usable digests.
- `x` and `y` use mils relative to the data origin. A known canvas origin also provides `x_nm` and `y_nm` in nm with Y up. Angles use degrees. Convert before passing values to `Design`, which uses mm and Y down.
- Two-layer dangling checks recognize same-net straight traces, supported pad shapes, through vias and cached pours. Look up full trace lengths in mm and endpoint coordinates in mils by layer, net and line ID. Exit code 3 indicates findings or incomplete coverage. Confirm intended trace ends before any removal. Never delete copper automatically.

When finished, run `easyeda-powertoys project close --session "$SESSION"` only for sessions you opened. In scripts, import `Client`, `EasyEDAError` and `skill_path` from `easyeda_powertoys`. The same `Client(client_path)` provides `doctor(native_only=True)`, `open_project`, `inspect_project`, `snapshot` and `close_project`.

For a bounded headless script, use `with Client(client_path).task() as task:` and perform all opens, reads and closes through `task`. Keep one client per task. The scope releases its own verified headless sessions on exit, including exceptions and cancellation. Standalone `project open` and `project close` span commands and leave the server running.

On macOS, a task may gracefully stop its own isolated Pro server after checking the launch directory, socket, process, windows and session history. It leaves existing servers running. If a check fails or another participant appears, leave the service alone. Never infer ownership from an empty session list or issue a global stop.

## Use an ecr managed window

`ecr session-check` checks opening, reading and closing with a temporary copy under an existing local working directory. To retain a session, use `desktop launch` and a fresh directory `COPY_DIR`. The following operations require a verified local copy.

```sh
ecr session-check --client "$CLIENT" --work-dir "$WORK" --path "$MANIFEST" --board "$BOARD_UUID"
ecr desktop launch --client "$CLIENT" --path "$MANIFEST" --board "$BOARD_UUID" --copy "$COPY_DIR"
```

Set `COPY_MANIFEST` and `SESSION` to the new copy manifest and returned session. Check tab, path, digest and unsaved state before reading or locating. Selection, zoom and clearing change the UI. Use them only when needed.

```sh
ecr desktop live --client "$CLIENT" --session "$SESSION" --path "$COPY_MANIFEST" --board "$BOARD_UUID"
ecr pcb focus --live --client "$CLIENT" --session "$SESSION" --path "$COPY_MANIFEST" --board "$BOARD_UUID" --refs "$REF"
ecr desktop stop --client "$CLIENT" --session "$SESSION" --path "$COPY_MANIFEST" --board "$BOARD_UUID"
```

Sessions run in the background by default. Add `--visible` at launch when a visible window is necessary. Stopping releases only the binding and leaves the window open. Adding `--clear` to location clears the selection only if it still matches the target exactly. Stop on session identity, focus or content changes and record session and copy paths. Confirm GUI effects by observation even when commands succeed.

`ecr desktop running` lists Bridge sessions. Preference queries cover only the saved PCB. There is no independent daemon or distributable editor plugin. Plugin installation and removal report unsupported operations.

## Move locally and check distances

Confirm fixed components, movable components and physical pads first. Before proposing moves, [confirm the layout rules](layout-rules.md) and capture the baseline on the selected copy. The following `task.json` requires measuring R1.1 to J1.2 and permits moving R1.

```json
{"schema_version":1,"movable":["R1"],"fixed":["J1"],"pad_pairs":[{"from":{"designator":"R1","pad":"1"},"to":{"designator":"J1","pad":"2"}}]}
```

Add `"require_holes": true` for full hole coverage. Set `"repour_moved_layers": true` before baseline capture if movement affects copper openings. Capture a separate placement snapshot in a dedicated copy session.

```sh
easyeda-powertoys layout snapshot --session "$SESSION" --project "$PROJECT" --board "$BOARD" \
	--pcb "$PCB" --task task.json --out layout-before.json
```

Write the snapshot digest and measured original placement to `moves.json`. Example coordinates use native mils and angles use degrees. Replace sample values and digest with actual readings.

```json
{"baseline_digest":"sha256:…","moves":[{"designator":"R1","expected":{"x":100,"y":-160,"rotation":0},"pose":{"x":150,"y":-160,"rotation":0}}]}
```

```sh
easyeda-powertoys layout place --against layout-before.json --task task.json --changes moves.json --preview
easyeda-powertoys layout render-snapshot layout-before.json --side top --out before.svg
```

Preview and snapshot plotting work offline. Check differences, conflicts and missing geometry. Connected copper stays in place during moves. Follow [trace removal and reconnection](native-design.md).

Once writes are authorized, close the source session opened by the tool. Replace `--preview` with `--apply "$DEST"`. Specify a fresh `.eprj2` file for packaged projects or a fresh directory for folder projects. Open the result from `artifacts.project` and recheck session and target. Retain the reopened snapshot and verify fixed components, distances, repours and native DRC. On retries with identical results, check for duplicate writes.

```sh
easyeda-powertoys layout check --session "$SESSION" --project "$PROJECT" --board "$BOARD" \
	--pcb "$PCB" --task task.json --against layout-before.json
easyeda-powertoys layout render --session "$SESSION" --project "$PROJECT" --board "$BOARD" \
	--pcb "$PCB" --side top --out after.svg
```

To inspect actual artwork, install `easyeda-powertoys[films]` and add `--native-films` to the drawing command. Export both sides separately for baseline and reopened versions. Check native layer names, primitive counts, digests, silkscreen and holes.

## Build a single-sheet circuit

Run `easyeda-powertoys lib inspect --session "$SESSION" --lcsc C2286` when authorized to query component libraries. Verify device, symbol, footprint, pin numbers and polarity. Offline, rely on saved data only and identify unchecked items. This example includes a three-pin header, resistor and LED. Header pin 3 connects to the anode net.

Use `easyeda-powertoys lib inspect --session "$SESSION" --lcsc C1525` to read the official device. Each match includes `properties`, `model_3d` and `missing_source`. Inspect the original manufacturer, supplier, parameters and model transform before choosing a revision.

`circuit build` uses the native device and checks effective schematic and PCB properties again after reopening. `circuit check` also checks existing circuits. A `PROPERTY_CONFLICT` identifies the reference, stage, field and expected and observed values. For an intentional change, add `"property_overrides": {"Value": "22nF"}` to that component's specification. Both documents must already agree with the declared value. This option never edits the device. A missing source field provides no evidence for a binding. Check model availability separately in Pro.

```sh
EXAMPLES=$(python -c 'from importlib.resources import files; print(files("easyeda_powertoys").joinpath("examples"))')
easyeda-powertoys circuit create --name led-demo
```

Choose a unique new project name. Check the path and project, board, schematic, sheet and PCB identities returned by `create`. Use a closed independent blank project. Read the example first, fix the connectivity specification to match actual requirements and use that specification for both commands.

```sh
easyeda-powertoys circuit build --path "$MANIFEST" --project "$PROJECT" --board "$BOARD" \
	--schematic "$SCH" --page "$PAGE" --pcb "$PCB" --spec "$EXAMPLES/led.json"
easyeda-powertoys circuit check --path "$MANIFEST" --project "$PROJECT" --board "$BOARD" \
	--schematic "$SCH" --page "$PAGE" --pcb "$PCB" --spec "$EXAMPLES/led.json"
```

Verify reopened `verification.observed`, schematic pins and physical pads. Rebuilding an already matched project should return `already_matched` with zero imports.

A reversed or nested trace cannot close an exposed collinear endpoint. Compare the owned-session scan with `CopperBoard.audit_findings()` on reopened copper. Retain every source ID. Use `quality.route_inventory` to review intervals and contacted via layers before proposing an edit.
