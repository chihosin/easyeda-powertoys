# Migrating PCB scripts to EasyEDA Pro projects

Load the full board from the .eprj3 manifest in a separate project directory. Names default to saved PCB net names. Select a naming convention at load time for legacy reports that rely on anonymous net names.

```python
from easyeda_powertoys import EasyEDAPcb as KiCadPcb

board = KiCadPcb.from_file("copy/design.eprj3", net_names="kicad")
for track in board.segments:
    print((track.start_x, track.start_y), (track.end_x, track.end_y), board.resolve_net_name(track.net))
```

This option changes only the report text from resolve_net_name. It chooses names for automatically named physical nets using schematic pin names, numbers, components and NC status. Incomplete sheet-to-board associations and name collisions raise errors. net_table, traces and edits retain native identifiers. Path prefixes require the original KiCad sheet path. For flat projects, see [collect_inputs](../../examples/collect_inputs.py) to extract references, UUIDs and pin groups from current sheet components and definition bindings. Pro instance IDs have no leading slash.

## Safe edits

`EasyEDAPcb.new(paper="A4")` creates an independent Pro project with two copper layers. The project owns bound collections. Assignment cannot replace their views. Isolate candidates with fork. Save board properties separately from geometry, project and schematic edits. The example assumes client is connected to a dedicated HALF_OFFLINE session and board comes from a separate copy.

```python
board.upsert_property("title", "Demo Board")
board.upsert_property("Batch", "r1")
board.paper = "A3"
print(board.design.preview())
receipt = board.save_copy(
    "approved-copy",
    client=client,
    expected_digest=board.design.version,
    allow_board_properties={"title", "Batch", ("setting", "paper")},
)
```

By default, title and description go into native META. Board names must also match the filename and manifest. Verify persisted records because the client may omit descriptions. Other custom properties, paper settings, title blocks, drill legends, additional drawings and assembly plans live under easyeda_monkey.boards in the manifest, keyed by board UUID. These support SDK round trips. Editor display and production use are unverified. Manage additional graphics with add_object and remove_object. For native assembly graphics, use `board.bake_virtual_layers({"layers": ["PIN1_TOP"]})`, inspect preview, call write_copy in a new directory and verify readback with easyeda_powertoys.fab.bake.verify_drawing.

## Custom properties only

If older scripts treat `title` as ordinary keys, pass `property_scope="custom"` to the constructor, `new()` or `from_file()`. In this mode, `properties` and all board property accessors bypass native META. Forks inherit the mode. Specify it again when reopening a project.

```python
board = KiCadPcb.new(property_scope="custom")
field = board.upsert_property("title", "batch/alpha")
assert list(board.iter_properties()) == [field]
assert board.set_property_value("title", "batch/beta")
assert field.value == "batch/beta"
```

Custom `title` and `description` values go into a separate `custom_meta` field in the manifest, preserving the native board name and filename. When saving these keys via `save_copy`, authorize the field with `("setting", "custom_meta")`. Both modes share other custom keys and authorize them by name. Reopening lists ordinary keys first, followed by keys in `custom_meta`.

## Inspection limits

- Pro PASTE rules define absolute expansion. Return a zero ratio only when the absence of a proportional term is certain. Read copies of TEARDROP records with teardrops(). legacy_teardrops raises an error if the KiCad generation mode cannot be determined.
- Negative layer regions use saved LAYER_FILL data. Check native repours and the actual layer stack. Diagnostic mode reports defects and omits solid pour regions with zero precision. Never use diagnostic views for manufacturing or connectivity assertions. Normal manufacturing exports reject incomplete data.
- Freely constructed upstream value objects support analysis and rendering. Confirm project-bound objects through controlled edits, separate saves, repours and native checks. Check the project directory hash, schematic and board terminal groups, DRC and ERC independently.

## Instance paths and trace reports

Flat projects matching components by root path can use `EasyEDAPcb.from_file(path, instance_paths="absolute")`. Both footprint.path and footprint.placement.path then contain a slash followed by the native Unique ID. Empty IDs stay empty. Existing hierarchy separators make the mapping ambiguous and cause an error. Read the original ID with footprint.native_instance_id. Schematic-to-board connectivity and assembly checks use original IDs.

`board.get_bounds()` and `Arc.get_bounds()` use the same polygon sampling and can underestimate end caps. For arc bounds including full round caps, use `board.physical_bounds()` or `Arc.physical_bounds()`. Both board queries include standalone pads and holes and retain all footprints when filtering layers. Only visible graphic attributes contribute to footprint bounds. Long hidden descriptions do not enlarge the board bounds. Graphic text uses Pro glyphs and strokes. Both results require separate manufacturing checks.

The cubic Bézier command `C` in `POLY` can appear as `board.gr_curves` or a footprint's `fp_curves`. Mixed paths follow `source.part_index` marker order. `CARC` denotes a circular arc. Bézier fills, fabrication output and native writeback remain unverified. Unsupported standalone ellipses, elliptical arcs and text boxes raise errors when reading graphics. Inspect raw records in `board.unknown_elements`.

When adding keepouts with `board.add_object()`, `Zone` accepts `name` and `locked`. Locked keepouts cannot be deleted directly. Names and locks have passed SDK copy readback and still need verification in Pro.
