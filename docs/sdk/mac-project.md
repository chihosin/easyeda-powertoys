# Creating, editing and reopening projects

Create a single-board draft with [EasyEDAProject](../../src/py/easyeda_powertoys/easyeda_project.py). Let `write_project()` create the project directory under an existing parent. Drafts live in process-managed temporary directories. Reopen the returned `project_file` to keep using saved results.

```python
from pathlib import Path
from easyeda_powertoys import EasyEDAProject, EasyEDADesign

p = EasyEDAProject.create("demo", Path("demo-output"))
p.add_variant("factory", "Assembly catalog entry")
p.set_text_variable("MODEL", "Probe")
main = p.add_schematic(sheet_name="Main", revision="A", company="Example")
board = p.add_pcb()
main.set_title("Rev", "B")
files = p.write_project()

with EasyEDADesign.from_file(files.project_file) as d:
    assert d.pcb.uuid == board.uuid
    assert d.top_schematic.title_block.rev == "B"
    assert d.project.get_variant("factory").description == "Assembly catalog entry"
    assert d.text_variables["MODEL"] == "Probe"
```

## Project and design interfaces

| Upstream name | SDK behavior and migration notes |
|---|---|
| KiCadProject, create, from_file | Direct construction accepts a loaded Project and member paths. Use create for new projects. Open existing projects from a directory manifest or a uniquely traceable member. Pass None for directory in create to supply a new directory later in write_project. |
| project_path, directory, name | Source manifest, source directory and manifest filename stem. Adding or removing draft members switches to a fresh private directory and updates top-level handles. See EasyEDAProjectFiles for output paths. |
| add_pcb, pcb | Creates the first double-sided draft board with copper layers, dielectric and default mask and paste rules. The 1.6 mm stack with 35 µm of copper per side is a starting point. Board SDK metadata stores paper size. Duplicate additions fail. |
| add_schematic, schematic | Adds an independent native root sheet with landscape A0 through A5 paper and up to nine comments. schematic retains the first sheet. Use the return value for new sheets. Multiple roots follow zIndex order. |
| board_design_settings, net_settings | Returns independent copies of native rules and per-net records, or None without a board. These derived properties are read-only. |
| set_path, bus_aliases | Edit JSON metadata via dotted field paths. System identity, configuration, board SDK fields and native topology are protected. Bus aliases come from schematic.bus_aliases. After trimming whitespace, the last duplicate wins. Aliases alone cannot establish connectivity. |
| text_variables, set_text_variable, remove_text_variable | Manifest variables include @Project Name. Use exact_source_text_variables for exact strings. Edit native title block variables with set_variables on the corresponding sheet. |
| variants, iter_variants, get_variant, add_variant, rename_variant, remove_variant | Manage the schematic.variants catalog. Independent list views distinguish absent descriptions from empty strings. Renaming leaves symbols, footprints and external assembly configurations unchanged. Select production assembly separately per the [assembly guide](../Assembly.md). |
| KiCadDesign, project, project_path, pcb_path, schematics | Accepts a project, native path or standalone sheet list. Bound designs derive paths and sheets from the project and reject foreign sheets and manually injected netlist caches. |
| from_file, from_project_file, from_pcb_file, from_schematic_file | The three specialized loaders check file extensions. For multiple boards or PCBs, pass UUIDs via the board and pcb keywords of from_file. |
| add_schematic, remove_schematic | Standalone designs add and remove by identity. New drafts can detach and reattach the same unedited sheet at the end. Saved projects reject direct hierarchy edits. |
| iter_schematics, objects, top_schematic, pcb | Iterate sheets by definition. objects returns a live read-only collection. Missing boards or schematics yield None. |
| iter_schematic_instances, schematic_instances, schematic_instances_for, find_schematic_instances | Native designs expand instance paths and overrides. Standalone designs expand sub_schematics from the first sheet, retaining repeated instances separately. |
| child_schematic_instances, parent_schematic_instance | Navigate by instance or path. Prefer full instance paths for duplicate names. |
| to_netlist, refresh_netlist, to_netlist_and_graph, get_component, get_net | Compile from a bound native project. Standalone sheet lists support traversal only. Electrical compilation requires the project. Return types use the EasyEDA prefix. |
| save_json | Creates a JSON file outside the source directory. Rejects overwrites and writes into the source directory. See fields below. |

## Editing limits

`save_json` and `to_json` export design data from the current candidate.

- `sheets` takes title, company, revision and date from each instance's title block. Missing blocks yield empty strings. `sheet_path` retains sheet paths.
- `variants` lists project catalog names and existing descriptions only. Parse external assembly configurations separately.
- `options` preserves the Pro settings actually used to compute the connectivity graph. Interpret them as Pro settings only.
- `net_name_to_classes` indexes only explicit `net_class` assignments in the logical netlist. An empty dictionary indicates no declarations. See `board_design_settings` for PCB `NET_CLASS` and physical routing rules.

Finish adding and removing draft boards and sheets before editing records. For existing manifests, use `EasyEDAProject.from_file(path)`, metadata methods and `write_project(new_directory)` to write a separate copy. Existing targets, targets within the source directory, digest drift and conflicts between manifest and board properties block publication. Use [EasyEDADesign.save_copy](../../src/py/easyeda_powertoys/easyeda_design.py) for managed board and sheet writes separately from existing manifest edits.

`raw`, `get_path` and `to_json` return independent data. The SDK can reread the variant catalog, text variables and bus aliases. Desktop retention of extra keys cannot establish native assembly, title block substitution or bus compilation behavior. Passing native DRC on a new empty board gives no production assurance for subsequent circuits.

Run `python -m pytest -q tests/sdk_parity/mac_project tests/sdk_parity/project_api` at the repository root to cover creation, readback, directory isolation, rollback, sheet restoration and manifest variants.

## Creating a circuit project in the editor

Use a fresh project name with `easyeda_powertoys.circuit.create_circuit_project(client, name)` in an isolated, controlled HALF_OFFLINE environment. Pro 4.1.128 may continue creating the default Board and PCB after reporting readiness. The SDK waits for one readable board, sheet and PCB, checks parent and child identities and disk persistence, then compares again after closing and reopening. Known auto-creation versions stop on timeout. Older versions attempt explicit board creation only after a persistently empty tree and an empty recheck.

Continue writing only when status is target and both project path and target match. Copying a directory can cause client reassignment of the project ID. Reread and validate the copy's target identity. Using the old directory's target on a copy produces TARGET_MISMATCH. Retain that error to diagnose accidental cross-project writes.
