# Review and relink project libraries

Use the [Python workflow](README.md). Point `SOURCE` to the source manifest and `TARGET` to the manifest under review. Keep both project directories intact. The Rust CLI lacks these library operations.

## Inspect bindings and assets first

```sh
ecr health --path "$SOURCE"
ecr health --path "$SOURCE" --fail-on-issues --output health.json
ecr pcb embed-models --path "$TARGET" --dry-run
```

Review `issues`, `same_name`, `assets` and `model_status`. Model references can point to local files, device libraries or inaccessible paths, or be unset. By default, issues are reported only. With `--fail-on-issues`, issues produce exit status 1. `health --require-embedded` tightens model checks. `health --live` requires a [managed session](Desktop.md). `--board` selects the PCB to verify while library inspection covers the entire project.

A saved key such as `socket.step|/opt/library` identifies an external dependency. `EXTERNAL_MODEL` with `availability` set to `unverified` means the offline check did not access the library. This finding can persist after a successful native relink. `MISSING_MODEL` means a supported project-relative file is absent from the inventory. `UNVERIFIED_MODEL` covers ambiguous or unsupported keys. Inspect the [model status table](../../docs/Library.md#interpret-model-evidence) before changing bindings.

## Extract and verify the target project

```sh
ecr lib-extract --path "$SOURCE" --include-models --out library
ecr project-lib --path "$TARGET" --library library --relink-dry-run
```

`library-extract` aliases `lib-extract`. Extraction deduplicates documents and generates `library.json`. `--include-models` includes verified in-project model files. `project-lib --out DIR` also supports extraction and cannot be combined with input argument `--library`. Other entry points include `project-library`, `project-local-lib` and `local-library`.

Relinking allows different project-local UUIDs but requires equivalent source identity, revisions, symbols, footprints, pins, pads and model transforms. Review preview `actions` and assign the target project's `baseline` to `SHA`. Close the source project and configure `PRO` per the [workstation guide](Desktop.md). Publish a fresh directory only for validated changes.

```sh
ecr project-lib --path "$TARGET" --library library --digest "$SHA" --relink-sources --apply replayed --client "$PRO"
```

`pcb embed-models --out DIR` exports separate library and model files only. Supplying `--require-embedded` blocks writes for this command. A [full-board STEP export](../../docs/SOLID.md) cannot establish that every component includes a portable model. See [review archives](Design.md) to back up sources and libraries together.
