# Projects, sheet instances and schematic properties

The [Python workflow](README.md) provides these commands. Rust `design` can generate [review drawings and connectivity indexes](Design.md). Use Python for project creation, instance edits and comparison with Pro netlists.

## Create a project

Connect to a [HALF_OFFLINE workstation](Desktop.md) and choose an unused name for a blank project. Pro creates a Board, schematic, sheet and PCB and returns their identities.

```sh
ecr project create --name LedReview --client "$PRO"
```

Alternatively, copy a saved template offline. Set `ROOT` to an existing parent outside the project and `SHA` to the template directory digest. Output goes to `$ROOT/LedCopy/LedCopy.eprj3`. The copy preserves document UUIDs and the run record indicates `native_reopen=false`.

```sh
ecr project create --name LedCopy --template "$PROJECT" --digest "$SHA" --dir "$ROOT"
```

## Reuse title block settings

`ecr project create --emit-config create.jsonc` creates an example configuration outside the project. Supplying only `name` requires no title block. Editing titles or text variables requires an editable title block on every sheet.

```json
{
  "schema": "easyeda.project-create.v1",
  "name": "LedPilot",
  "company": "Example",
  "revision": "A",
  "date": "2026-12-15",
  "comments": ["Review", "Prototype"],
  "text_variables": {"Build": "42"}
}
```

```sh
ecr project create --config create.jsonc --template "$PROJECT" --digest "$SHA" --dir "$ROOT"
```

Names start with an ASCII letter or digit and may then include underscores and hyphens. Metadata, up to four comments and variable values must be strings. Omitted fields retain existing values. `company` and `revision` correspond to `CompanyName` and `Revision` and leave original frame names `Comp` and `Rev` unchanged.

Configuration accepts UTF-8 JSONC, line and block comments and trailing commas. Unknown keys, duplicate keys and duplicate variables such as `Build` and `@Build` raise errors. Configuration mode still requires an explicit template, digest and parent directory and excludes client, name and metadata options.

## Trace connections and instances

```sh
ecr project vars --path "$PROJECT" --board "$BOARD"
ecr sch graph --path "$PROJECT" --board "$BOARD"
ecr sch graph --path "$PROJECT" --board "$BOARD" --against "$CHECK"
```

Find instance paths and variable definition sources in `instances`. Graph results list pin groups, buses, coordinates and PCB mappings. `CHECK` must be a [native-check report](../../docs/native.md) matching the current project digest. Unresolved diagnostics, stale reports or netlist differences fail the command. `--out FILE` saves a new report. For modules awaiting placement on the parent board, skip pad checks with `--schematic-only` and query by the module's own Board UUID.

## Preview and publish

Copy the target path from `instances[].instance` to `INSTANCE`. Single-quote literal paths containing dollar signs. Replace R1 with an actual reference on that instance.

```sh
ecr sch props --path "$PROJECT" --instance "$INSTANCE" --refs R1 --hide Description
ecr project vars --path "$PROJECT" --instance "$INSTANCE" --title rev=2 --dry-run
```

Edit variables or properties with `--set KEY=VALUE` or `--delete KEY`. `sch props` can check old values with `--expected KEY=OLD`. Assign preview `baseline` to `SHA`, append `--digest "$SHA" --apply sch-copy --client "$PRO"` to the original command and remove `--dry-run`. Publication requires one Board and one PCB. The tool checks a baseline copy, opens the candidate copy twice and compares DRC and Pro pin groups. On failure, inspect the retained working directory and session first. See [PCB operations](PCB.md) for bidirectional property synchronization.
