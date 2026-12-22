# Exporting manufacturing files with pcb.fab()

Select one PCB from a saved Pro project with no pending edits. This example exports outside the project directory. The filename prefix defaults to the selected board name. Pass a single filename as `stem` to override it.

```python
from pathlib import Path
from easyeda_powertoys import EasyEDAPcb

pcb = EasyEDAPcb(Path("project/design.eprj3"))
fab = pcb.fab(stem="panel-a")
out = Path("artwork")
fab.to_svg(layers=["BOTTOM", "TOP", "PROFILE"]).write(out)
fab.to_layer_svgs(layers=["F.Cu", "B.Cu"]).write(out)
fab.to_gerbers(profile_cutouts=True).write(out)
drills = fab.to_nc_drill()
print(drills.status, drills.omitted)
drills.write(out)
fab.to_ipc2581().write(out)
fab.to_bom().write(out)
fab.to_pnp(units="mm").write(out)
stats = fab.to_micro_step(out / "board.step", {"layer_key": "TOP"})
print(stats.entity_count, stats.instance_count)
```

Existing entry points such as `pcb.fabrication()`, `pcb.fab_view()` and `pcb.fab().svg(...)` keep their units, options and return values. `fab.view()` and `fab.view` access the same Pro layer data. `layers` maps native keys to primitive lists. Coordinates use document millimeters with Y increasing downward. Every export and `view()` call rechecks the source project and pending edits.

## Assembly plans

`pcb.fab(variant=plan)` accepts a complete assembly plan, copies it on read and validates each entry. The example requires a board containing exactly R1 and J1, with R1 surface mounted.

```python
plan = {
    "name": "pilot",
    "parts": {"R1": {"fit": "smt"}, "J1": {"fit": "dnp"}},
}
pilot = pcb.fab(stem="pilot", variant=plan)
pilot.to_bom().write(out)
pilot.to_pnp(units="mil").write(out)
```

Each saved reference needs exactly one `smt`, `manual` or `dnp` decision. Optional `lcsc` must match the current part number exactly. To register a board plan in the SDK manifest, use `pcb.set_assembly_plan(plan)` and authorize `allow_board_properties={("setting", "assembly_plans")}` via `save_copy`. Save, reload the copy and use `pcb.fab(variant="pilot")` or `pcb.bake_virtual_layers(variant="pilot")`. Reads revalidate references and part numbers. A registered project variant name alone supplies no assembly decisions. Unknown names, stale part numbers, missing entries and SMT decisions for non-SMT footprints raise exceptions. Without a plan, exports use saved Pro assembly data. Variants affect the new BOM, placement, IPC and virtual layer exports. Physical copper, holes and outlines remain unchanged. Existing `ipc2581(variant=...)` and `virtual_view(plan=...)` use their own explicit arguments.

## Export contents

| Entry point | Files and coordinates |
|---|---|
| `to_svg`, `to_layer_svgs` | Composite and single-layer SVG. Accepts native keys, `TOP`, `BOTTOM`, `PROFILE`, `MID1`, `TOPOVERLAY`, `TOPSOLDER`, `TOPPASTE`, corresponding bottom names and layer names such as `F.Cu`. Configure colors, scale, mirroring, cropping and metadata. |
| `to_gerbers` | Metric 4.6 Gerber for available layers in saved stack order. Defaults to X2. Use `x2_attributes=False` for X1. GM1 contains only the outer profile by default. `profile_cutouts=True` adds saved inner profiles. Configure extensions, time, shared coordinate identifiers and virtual layers. |
| `to_nc_drill` | Metric Excellon split by plating and round versus slotted holes. Slots use G85. Coordinates support one to six decimal places, defaulting to four. Pro layers lack board-edge tool center paths, so `omitted` lists missing routing files by default. Use `board_edge_rout=False` to request only drill data. |
| `to_ipc2581` | `.cvg` produces IPC-2581 B with stackup, assembly and layer features. Time defaults to the saved update time. Supply ISO 8601 `creation_date` to override it. Times without zones use UTC. This entry point runs without launching Pro. |
| `to_bom`, `to_pnp` | UTF-8 CSV with LF endings. BOM groups by native fields, part number and assembly state. Placement includes manual assembly, uses the midpoint of the Pro pad-center bounding box with the canvas origin and Y up, and accepts `mm` or `mil`. Both exclude DNP. |
| `to_micro_step(path, options)` | Install optional `solid` to write directly to the specified path and return `MicroStepStats`. Defaults to AP242, bottom copper, solid board, drill overlay and instancing of repeated geometry. Supports AP214, top copper, outlines, hole subtraction and merging. Board thickness uses the saved copper and dielectric stack or explicit `board_thickness_mm`. Pads, outlines and straight traces can retain analytic arcs. Boolean operations, complex strokes and slot overlays use polygon approximations. |

Gerber and drill outputs default to the canvas origin with Y up. `datum="absolute"` selects the document origin. `offset_nm=(dx, dy)` offsets output coordinates after origin selection. IPC uses the canvas origin. Exports never infer panels, machining paths, pad masters or drill drawings. Micro-STEP lacks reference filtering, highlighting and virtual layers. Unsupported options raise errors.

## Output and recovery

Except for Micro-STEP, new interfaces return `FabOutput`. Look up `FabFile` by filename. Inspect `data`, `text`, `count`, `role`, `status`, `diagnostics` and output `omitted`. Only `write(directory)` writes files. Empty CSVs retain headers. Files marked `unavailable` are skipped. Writes reject the source project and directory aliases, invalid filenames, normalized name collisions and symlink targets. Existing files are rejected by default. Explicit `overwrite=True` allows replacement of regular files. Micro-STEP follows upstream behavior and directly replaces the specified regular file. Writes stage the entire set before installing files individually. Installation exceptions restore replaced files in reverse order. Recovery requires hard links and cannot guarantee cross-process transactions or power-loss recovery.

Run `python -m pytest -q tests/sdk_parity/mac_fab` to check readback, plans, coordinates and failure recovery. Offline checks on real boards cover SVG, Gerber, Excellon, IPC XML, CSV and STEP entity references. Open CASCADE also read board G's AP242 file and verified it with BRepCheck. This evidence covers only the tested boards and options. External XSD validation of IPC remains pending.
