# Read EPRJ3 projects and toggle net display

Run from the [repository root](../README.md). Point `MANIFEST` to the saved `.eprj3` manifest. Keep PCB, schematic, configuration and assets alongside it. Copy the full folder to retain all documents. Queries reflect disk state and exclude unsaved editor changes.

```sh
uv sync --locked --python 3.12 --all-packages --all-extras
cargo build --locked --release --bin easyeda-cruncher-cli
BIN=target/release/easyeda-cruncher-cli
"$BIN" --build-info
"$BIN" native-index --path "$MANIFEST"
```

## Select a board and query a net

Read `sha256` and Board UUID from the summary. Set `BOARD` to that UUID and `NET` to the original net name. Queries require one unambiguous board linked to exactly one PCB. Omit `--board` on single-board projects. Rust runs independently without Python or Pro.

```sh
"$BIN" native-index --path "$MANIFEST" --board "$BOARD" --net "$NET"
.venv/bin/easyeda-powertoys native-index --path "$MANIFEST" --board "$BOARD" --net "$NET"
.venv/bin/python -IB tests/native_parity.py "$BIN" "$MANIFEST"
```

Both entry points follow the [index contract](../contracts/README.md). Success returns 0. Project or file errors return 1 with JSON and usage errors return 2. The digest covers every file. `settings` preserves raw net fields. `pins` lists every physical pad per pin. `copper` lists addresses matching `netName`. Verify continuity against [copper, drills and layer connections](Stackup.md).

## Preview edits in Python

The example uses exported `MANIFEST` and `NET`. Check the current value and record address first. `Project.edit` accepts only boolean `NET.retLine` in single-board, single-PCB projects. Preview leaves the source untouched.

```python
from os import environ
from easyeda_powertoys import Project

project = Project.read(environ["MANIFEST"])
pcb = project.board().pcb
name = environ["NET"]
print(pcb.connections(name))
record = pcb.net(name)
old = record.body["retLine"]
edit = project.edit(expected_digest=project.digest)
edit.set(record, "retLine", expected=old, value=not old)
print(edit.preview())
```

`edit.updates()` returns changed file bytes. Pass a `Client` instance to `edit.write_copy(destination, client=client)` for official format validation. Writing a copy and verifying it by reopening in Pro are separate steps. See the [workflow CLI](../packages/easyeda_cruncher/README.md) for automated verification.

## Write a separate copy in Rust

Close the target project. Set `DIGEST` to the directory digest. Express the current value as `EXPECTED=on` for true or `EXPECTED=off` for false. `--expected` specifies the original value to invert. Run the first command and check source address, old value and new value before running the second.

```sh
"$BIN" native-display --path "$MANIFEST" --net "$NET" --digest "$DIGEST" --expected "$EXPECTED"
"$BIN" native-display --path "$MANIFEST" --net "$NET" --digest "$DIGEST" --expected "$EXPECTED" --apply "$NEW_DIR"
```

Offline publication supports macOS and Linux only. `NEW_DIR` must be a new path outside the project under an existing parent, without `..`. The program rechecks source, change scope and copy, rejecting stale digests, mismatched old values, duplicate identities and links. `manifest` returns the absolute copy manifest path with the original filename.

To undo, read the copy's digest and current value and toggle into another new directory. Validate format with official tooling and reopen the copy in Pro before acceptance. Rust `Project::edit_display(name, digest, expected, value)` supports `preview()`, `updates()` and `write_copy(destination)`. Passing identical old and new values explicitly yields no updates and a byte-identical copy.

## Source records and query limits

Python `Project.streams` stores streams by relative path. `Stream.encode()` preserves unchanged bytes, deletion markers and line endings. Document UUID, type, native ID and line number identify each record. Rust `Project::document(uuid)?.of(kind)` returns active records and locations. Unknown fields can survive unchanged. Verify geometry and rule interpretation separately.

See [PCB checks](PCB.md), [schematic connectivity](Schematic.md), [libraries and revisions](Library.md) and [native design](NativeDesign.md).
