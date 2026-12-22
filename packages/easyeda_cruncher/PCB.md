# Inspect PCBs and edit copies

Obtain `PROJECT`, `BOARD` and `SHA` from the [workflow guide](README.md). Add `--board "$BOARD"` for multiboard queries. Edits target single-board projects. Always use the same starting digest for preview and publication.

## Inspect components, layers and rules

```sh
ecr pcb inspect --path "$PROJECT" --refs R1 --layers 1 --nets GND
ecr pcb focus --path "$PROJECT" --refs R1
ecr pcb rules --path "$PROJECT" --net GND
```

`inspect` returns actual pads, model references, instance properties and board graphics. References are case-insensitive. Net names require exact matches. Repeat `--refs`, `--layers` and `--nets` or separate values with commas. Document coordinates use mm, positive right and down. Raw records retain native units.

For overlapping regions, pass each intersection region separately with `--region`. Review `effective`, `definitions` and `unresolved` together. Missing or conflicting evidence prevents a compliance decision. Add `--peer` to compare another net's planar length on outer layers and parallel straight segments. Run full board checks in Pro.

## Preview silkscreen and properties

Set `REF` to an unlocked component with a visible silkscreen reference. Hidden references cannot move directly. `--offset-mm` specifies relative displacement. Use `--offset-mm=-0.1,0` for a negative first number. `--angle` sets the absolute angle, positive counterclockwise. Existing mirror flags stay unchanged.

```sh
ecr pcb place-silk "$PROJECT" --refs "$REF" --digest "$SHA" --offset-mm 0,-0.1 --angle 90
ecr pcb props "$PROJECT" --refs R1 --digest "$SHA" --expected Designator=R1 --hide Designator
ecr pcb props "$PROJECT" --refs R1 --digest "$SHA" --sync-schematic --set ReviewTag=reviewed
```

`--expected KEY=OLD` checks old values for every target. Apply individual changes with `--set KEY=VALUE`, `--delete KEY`, `--show KEY` and `--hide KEY`. New properties default to hidden. Identity, assembly flags and library bindings are protected. One-sided edits may cause netlist discrepancies.

`--sync-schematic` sets or deletes properties on both sides. PCB and schematic components must match one-to-one by UID and reference. Check returned `actions` and `schematic_actions`. Edit visibility separately. With [managed selection](Desktop.md), `pcb props` can also obtain targets from the current selection.

## Verify in a fresh copy

Set `PRO` per the [workstation guide](Desktop.md). Start each command from the same closed original and write to a different fresh directory.

```sh
ecr pcb place-silk "$PROJECT" --refs "$REF" --digest "$SHA" --offset-mm 0,-0.1 --angle 90 --apply silk-copy --client "$PRO"
ecr pcb rules "$PROJECT" --digest "$SHA" --run-drc --apply checked-copy --client "$PRO"
ecr pcb rules "$PROJECT" --digest "$SHA" --refill-zones --apply refilled-copy --client "$PRO"
```

Property and reference edits check rules, DRC and two independent readbacks against an unchanged copy. No changes means no publication.

`--refill-zones` checks every source stream before opening the copy and requires a positive rebuild count for each layer with pours. If saving changes the project, Cruncher validates its streams again. Both check modes require a stable independent reopen, matching connections and a passing DRC with rule groups. Verify `verification.project_sha256` and `verification.sessions`. On failure, inspect the returned working directory for lingering sessions. See [virtual layers](Virtual.md) for graphics cleanup.

## Toggle ratsnest visibility

Read the net's `settings.retLine`. If true, preview hiding it with `--expected on`. If false, preview showing it with `off`.

```sh
ecr native-index --path "$PROJECT" --net GND
ecr native-display --path "$PROJECT" --digest "$SHA" --net GND --expected on
```

Append `--client "$PRO" --apply display-copy` to publish with Python. Use a single-board, two-layer project with an associated schematic. Check nets, settings, traces and reopened copper, then read DRC and ERC counts separately. Rust `native-display --apply` generates an offline copy without Pro readback. Python provides the remaining `pcb` subcommands.
