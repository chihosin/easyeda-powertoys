# Inspect libraries, extract assets and preview relinking

Read symbols, footprints, devices and binary assets from the [project manifest](native.md). Check consumers and revisions before relinking. Verify field ownership individually because instances can override device defaults.

```python
from os import environ
from pathlib import Path
from easyeda_powertoys import Project
from easyeda_powertoys.library import Library, load_bundle, relink

project = Project.read(environ["MANIFEST"])
library = Library(project)
print(library.health(require_embedded=True))
directory = Path(environ["LIBRARY_DIR"])
library.extract(directory, include_models=True)
print(load_bundle(directory)["project_sha256"])
edit = relink(project, directory, expected_digest=project.digest)
print(edit.preview())
```

`health()` lists sources, UUIDs, original revisions and usage sites. `require_embedded=True` checks model portability. Library IDs and transforms alone cannot recover meshes. `include_unused=False` hides unused objects.

### Interpret model evidence

`Library.health()` checks the exact saved `3D Model` key against the project inventory. It preserves the key and transform.

| Model status | What the saved project establishes |
| --- | --- |
| `project_file` | A supported relative file is in the inventory. `sha256` identifies its bytes. |
| `missing` | The inventory lacks the named project-relative model file. See `MISSING_MODEL`. |
| `external` | A reference such as `socket.step\|/opt/library` depends on an external location. `EXTERNAL_MODEL` reports `availability` as `unverified`. |
| `unverified` or `invalid` | The reference cannot be interpreted reliably. See `UNVERIFIED_MODEL`. |
| `library_reference` or `unspecified` | The device supplies a library ID or has no model key. Neither proves a mesh is available. |

Health checks and extraction never follow external paths. Old schema-1 archives retain their recorded diagnostics when loaded. Run a fresh health check on the project to update the assessment.

## Extraction and reuse

Choose a new directory outside the project for `LIBRARY_DIR`. `extract` publishes once after validation. `library.json` records native documents under `objects/`, optional local `models/` model files and SHA-256 digests. The tool never downloads external files or library URLs. Review source metadata before distribution. Repeating identical inputs verifies existing files without duplicating objects. Conflicts, ambiguous definitions, missing bindings and corrupt objects block publication.

`relink` requires equivalent revisions for all mappings. `preview()` lists mappings and `updates()` returns pending members. Targets retain local ticket history. Resolve unmatched source IDs, geometry changes, ambiguous revisions and renamed module symbols first. `write_copy(destination, client=client)` writes only a new copy. Use the [Python workflow](../packages/easyeda_cruncher/README.md) to check actual bindings, pins, model transforms and DRC in Pro. Native STEP embedding remains unverified. See [3D models](SOLID.md) for external OBJ files.

## Command-line review

```sh
.venv/bin/ecr health --path "$MANIFEST" --require-embedded
.venv/bin/ecr lib-extract --path "$MANIFEST" --include-models -o "$LIBRARY_DIR"
.venv/bin/ecr project-lib --path "$MANIFEST" --library "$LIBRARY_DIR" --relink-dry-run
cargo run --locked --release -p easyeda-powertoys-core --example library -- "$MANIFEST"
```

Rust `Project::library()` and `Project::library_object(uuid)` provide read-only queries. The example lists the revision index. Python handles relinking and publication.
