# Verify managed copies in Pro

These commands belong to the [Python workflow](README.md) only. Close the saved source project before starting. Locate the Pro executable with `ecr desktop installs` and assign its path to `PRO`. Confirm that the client and Bridge are connected, versions match and the session is in `HALF_OFFLINE`. Use the same `--board UUID` for project-specific commands on multiboard projects.

## Check reopening only

Point `WORK` to an existing working directory outside the project.

```sh
ecr desktop running --client "$PRO"
ecr desktop prefs --path "$PROJECT"
ecr session-check --client "$PRO" --work-dir "$WORK" --path "$PROJECT"
```

`session-check` opens a fresh headless copy, checks Board, PCB and sheet identities, then closes its own session. If Pro omits the Board UUID, the board name, PCB and complete set of sheet UUIDs must match. Success removes the temporary copy. On failure, confirm session closure and locate the retained directory in the error message. This command skips saves, repours and DRC.

## Keep a copy and locate objects

`NEW_DIR` must be a new directory outside the project. Startup verifies the new session, window, path and document identities without taking over existing windows.

```sh
ecr desktop launch --client "$PRO" --path "$PROJECT" --copy "$NEW_DIR" --visible
```

Assign the returned `session`, copy manifest `path` and `digest` to `SESSION`, `COPY` and `SHA` respectively. Omit `--visible` for a headless copy. Both modes retain copy files.

```sh
ecr desktop live --client "$PRO" --session "$SESSION" --path "$COPY"
ecr pcb focus --path "$COPY" --client "$PRO" --session "$SESSION" --refs R1
ecr pcb inspect --path "$COPY" --client "$PRO" --session "$SESSION" --live --selection
ecr pcb focus --path "$COPY" --client "$PRO" --session "$SESSION" --refs R1 --clear
```

`pcb focus` supports multiple references. Use `--net GND` and `--nets` to select nets and associated components, lines, arcs and vias. Repeat net names or separate them with commas. Without a session, results use document millimeters. Editor zoom uses native mils. The current selection must be empty or match the requested set. `--clear` clears only that set after centering.

## Define the read scope

`--live` requires the copy path, `--client` and `--session` together. It verifies the managed session, file digest, current PCB tab and source before reading the saved copy. Target switches, disconnects, version mismatches and changes to files or PCB content block reads. Source digests ignore regenerated DOCHEAD fields `client`, `version` and `updateTime`. Other tabs may contain unsaved changes, so `is_dirty` is `null`.

- Supported commands include `health`, `pcb inspect`, `pcb rules`, `pcb props`, `pcb place-silk`, `variant edit`, `bom`, `pnp`, `jlc`, `design`, `megamaid`, `fab`, `pcb-svg`, `vdoc` and `toon`.
- Only `pcb inspect` and `pcb props` accept `--selection`. With `--refs`, use the intersection. An empty selection yields an empty query and edits return `EMPTY_SELECTION`. A selection change stops publication. [Property edits](PCB.md) still require the original digest and a new destination. Visible window bindings cannot authorize native writes or `Client.close_project`.

## Release bindings and troubleshoot

```sh
ecr plugin status --client "$PRO" --session "$SESSION" --path "$COPY"
ecr desktop stop --client "$PRO" --session "$SESSION" --path "$COPY"
```

Visible windows return `released`. The user manages the window after release. Headless sessions return `closed`. For ambiguous responses, keep the credentials and check with `desktop running` and `desktop live`. The tool never forces process termination.

`desktop running` lists sessions. `desktop prefs` reads only the saved canvas and PREFERENCE. User preferences and model search paths remain unknown. `daemon status` and `plugin status` can check the built-in Bridge with `--client` alone. Managed queries also list registered extension names, UUIDs and versions. Enablement is unknown. `plugin list-targets` lists installation locations and an empty standalone extension target. `plugin install` and `plugin uninstall` return `UNSUPPORTED_METHOD`. There is no additional daemon or global stop command.
