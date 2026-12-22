# Match schematic instance pins to physical pads

Use the [project index](native.md) to identify the manifest and Board UUID. Export them as `MANIFEST` and `BOARD`. Instance paths distinguish repeated sheet names and reused children.

```python
from os import environ
from easyeda_powertoys import Project
from easyeda_powertoys.schematic import Schematic
from easyeda_powertoys.schematic_graph import connection_key

project = Project.read(environ["MANIFEST"])
circuit = Schematic(project, environ["BOARD"])
for path, page in circuit.pages.items():
    print(path, page.document.uuid, list(page.components))
graph = circuit.graph()
print(graph["diagnostics"])
groups = connection_key(graph)
```

`connection_key` rejects unresolved diagnostics. It compares connectivity groups independently of generated net names. Before PCB synchronization use `circuit.graph(include_pcb=False)`, which gives `pcb` equal to `None`. For Pro comparison pass the `report` object from the same project's receipt to `easyeda_powertoys.schematic_graph.compare_netlist(graph, report)` and examine each `differences`. Check revision identity separately for older reports without digests. Electrical grouping still requires [physical copper checks](Stackup.md).

## Paths and connectivity

- Root paths use `SCH_$PAGE` and nested paths use `SCH_$PAGE~BLOCK_$CHILD`. Each segment identifies a document or module instance. Module symbols have `META.docType` set to 17. The child schematic's `.ecfg` stores a symbol definition. A child may own a separate Board. Select it explicitly when inspecting the template netlist.
- Without saved instance overrides, `binding.source_uid` retains template component IDs. Expanded references include the parent module reference, as in `J1$U1`. Pro may generate new IDs. The comparator first matches qualified references and symbol and device UUIDs.
- Pin coordinates use document-origin units of 0.01 inch with Y up. Pin definitions, numbers, instances, wires, no-connect markers, labels and pads each retain file, document UUID, line, type and native ID.
- The compiler merges coincident wire ends, pins, shorting symbols and in-scope labels. Expansion matches parent module pin names to child ports. `UNIVERSAL` controls cross-sheet and hierarchical connections and multiple names per wire. By default ordinary labels are sheet-local and net identifiers span a Board. Explicit `Global Net Name` applies within the board.
- Each isolated pin marked `NO_CONNECT=yes` appears separately. Bus members, wires and entries are recorded independently. Never infer connections from entry order. PCB grouping uses component ID and pin number and retains every physical pad sharing that number.

## Variables and property edits

`circuit.variables()` lists title blocks, variable sources and unresolved text per sheet. It recognizes standalone `@Name` and inline `${Name}`. Saved frame properties take precedence. Missing and cyclic references produce diagnostics. Set `INSTANCE` and `REF` to the target instance path and reference before previewing.

```python
edit = circuit.edit(expected_digest=project.digest)
edit.properties([environ["REF"]], instance=environ["INSTANCE"], visible={"Description": False})
print(edit.preview())
```

Choose existing properties. `values` sets values, `visible` controls visibility, `delete` removes optional properties and `expected` checks prior values. Edits reject locks, ambiguous references, protected identity or connection fields and shared template changes without independent overrides. `.eins` supports recognized instance property streams only. Unknown override structures block compilation.

`edit.updates()` rechecks the digest and returns changed files. `edit.write_copy(destination, client=client)` checks format, property readback and connectivity groups before publishing a copy. See the [workflow CLI](../packages/easyeda_cruncher/README.md) for Pro DRC and independent reopening.

## Read-only Rust comparison

```sh
cargo run --locked --release -p easyeda-powertoys-core --example schematic_graph -- "$MANIFEST" "$BOARD"
cargo run --locked --release -p easyeda-powertoys-core --example schematic_graph -- "$MANIFEST" "$BOARD" --schematic-only
```

The commands use `Project::schematic` and `Project::schematic_only` respectively. The example prints JSON before calling `checked_groups()`. Check the exit code.
