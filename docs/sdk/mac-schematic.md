# Migrating schematic, symbol library and netlist scripts

## Standalone objects

Create an in-memory sheet with `EasyEDASchematic()`. Edit sheet lists, standalone symbols and wires directly. Graphics use millimeters. Placed symbols use `lib_name` to look up local definitions before searching by `lib_id`. Hierarchy traversal follows sheet order and skips unloaded children.

```python
from easyeda_powertoys import (
    EasyEDASchematic, LibSubSymbol, LibSymbol, SchSymbol, SchWire, SymRectangle,
)

page = EasyEDASchematic()
body = LibSubSymbol("R_1", rectangles=[SymRectangle(-2, -1, 2, 1)])
page.add_object(LibSymbol("Device:R", subsymbols=[body]))
part = page.add_object(SchSymbol("Device:R", at_x=20, at_y=10))
reference = part.upsert_property("Reference", "R1")
reference.at_x, reference.at_y = 20, 7
page.add_object(SchWire([(10, 10), (18, 10)]))
assert page.get_symbol_by_reference("R1") is part
assert reference.id == 0
svg = page.to_svg()
```

Standalone `SchSymbol.upsert_property` returns `SymProperty`. Standard property IDs range from 0 to 4. Custom IDs start at 5 or one above the current maximum, whichever is greater. Rewriting a property preserves its object and ID. Sheet `iter_properties()` traverses library definitions and placed objects, which can share field names.

`EasyEDASymbolLib(symbols=[...])` accepts standalone symbol definitions. Record library provenance with `version`, `generator` and `generator_version`, which default to `None`. These arguments cannot override native provenance in saved projects. Preview individual units with `symbol_to_svg` or export to a fresh directory with `to_svg`. Derived symbols without bodies resolve parents within the same library. Missing or circular references raise errors. Standalone previews use browser text and geometric outlines without KiCad fonts, themes or full sheet frames. Native project sheets use [schematic plotting](../Schematic.md) and saved project coordinates.

## Reading saved projects

```python
from easyeda_powertoys import EasyEDADesign

design = EasyEDADesign.from_file(manifest)
for placement in design.schematic_instances():
    page = placement.view
    print(placement.sheet_instance_path, page.source_path, len(page.symbols))
for net in design.to_netlist().nets:
    print(net.name, [(t.designator, t.pin) for t in net.terminals])
```

- File-backed sheets subclass `EasyEDASchematic` and depend on native provenance and instance paths. Check types with `isinstance`. Bound sheet and symbol geometry, list replacement and library revisions are protected. Build a candidate with `design.fork()` and the target instance's property editors, then review changes with `updates()`. Native properties use record identities and reject KiCad property IDs.
- Standalone netlists return the first matching net or component in order. When several logical objects share a project alias or reference, `AmbiguousLookupError.sources` preserves provenance. Netlist metadata names `easyeda_powertoys` as the generator.
- Unsaved native dimensions, field positions and port directions may be `None`. Library pin `native_type` and `native_shape` preserve raw tokens. Read `electrical_type` and `graphic_style` for determinable enum values. Power pins without declared directions remain unknown.
- Batch library reads log and skip missing inputs. Parse errors in existing projects propagate. Same-named symbols from different projects retain separate provenance. Disambiguate with [Library](../Library.md) and revision when names alone are insufficient.
- `split_to_directory` splits one complete saved library into native SYMBOL streams and an index with digests. It rejects standalone objects without revisions and overwrites of existing revisions. Standalone objects cannot emit KiCad S-expressions or write new topology into Pro projects.
