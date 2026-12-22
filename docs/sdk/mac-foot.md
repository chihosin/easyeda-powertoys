# Footprint definitions, pads and project extensions

`EasyEDAFootprint()` creates a standalone footprint. Assign or replace its name, properties, graphics, pads, constraints, process declarations, 3D models and attachments directly. `objects` follows library order, graphics before pads. Add `FpEllipse`, `FpEllipseArc` and `ExtrudedModel` via their owning lists as upstream does. `add_object` raises TypeError for these objects. Standalone previews use a millimeter page with a top-left origin and retain local primitive coordinates. They draw pads, supported graphics, visible properties and local text, excluding drills, ellipses, regions and 3D solids.

Before layer filtering, standalone previews resolve `${REFERENCE}` and `${VALUE}` in `FpText` and standalone `%R` and `%V` using reference and value. Hidden fields can supply values. If both a property and text declare a primary field, missing source order raises `ValueError`. Browser fonts may differ from editor fonts in glyph shape and width.

Use `EasyEDAFootprint.from_file(manifest, uuid=..., revision=...)` for precise selection in saved projects. Use `EasyEDAFootprint(manifest)` directly for a single footprint. For multiple footprints or duplicate names, enumerate with `from_library_file` and select by UUID. Definitions use front-side local coordinates and expose collections as tuples that cannot be replaced directly. Edit shared pad settings through `edit_pad` with the digest and all users. Writes to standalone objects leave source files intact.

| Field | Meaning in saved definitions |
|---|---|
| `custom_properties` | Raw parentless ATTR values. Read display values and aliases from `get_property`. |
| `models` | All default 3D model bindings referencing the footprint in DEVICE order. Retains device UUIDs, native transform strings, provenance and resolution status. Model IDs do not guarantee installed files. Placement overrides are excluded. |
| `embedded_files`, `embedded_fonts` | Resolves only inline content or hash-verified BLOBs used by OBJ in this definition. Font detection uses attachment media types. |
| `height`, `clearance`, `zone_connect`, `solder_mask_margin`, `solder_paste_margin`, `solder_paste_margin_ratio` | Supplementary footprint declarations with millimeter lengths and dimensionless decimal ratios. Missing values remain empty. Never infer these rules from board defaults or individual pad openings. |
| `net_tie_pad_groups`, `jumper_pad_groups`, `duplicate_pad_numbers_are_jumpers` | Supplementary declarations. Equal pad numbers alone do not imply jumpers. Named groups must refer to existing pad numbers in this definition. |
| `constraints`, `fp_ellipses`, `fp_ellipse_arcs`, `extruded_models` | Supplementary declarations. Native keepouts remain in zones and noncircular elliptical pads in pads. Unknown footprint records prevent confirmation of missing declarations. |

## Transfer supplementary declarations between machines

This example exports the 13 declarations in the last three rows without changing the manifest, original footprints or manufacturing files. Transfer the project directory and separate JSON file. Reloading verifies the full project digest, footprint UUID, source identity and revision. Write outside the project to a new file.

```python
from easyeda_powertoys import EasyEDAFootprint
from easyeda_powertoys.footprint_metadata import ExtrudedModel

def review(manifest, uuid, revision, output):
    base = EasyEDAFootprint.from_file(manifest, uuid=uuid, revision=revision)
    draft = EasyEDAFootprint()
    draft.height = 1.2
    draft.extruded_models.append(ExtrudedModel(overall_height=1.2))
    base.write_declarations(output, draft)
    return base.with_declarations(output)
```

`with_declarations` returns a separate review view. Only review scripts consume these declarations. They have no effect on Pro DRC, rendering or fabrication. Missing declarations establish neither rule validity nor design acceptance.

## Migration limits

* `Footprint` keeps all upstream positional and keyword arguments and adds the source keyword. Lines, polygons and text remain compatible with board primitives. Board property writes require strings and a candidate transaction. Collections return EasyEDAObjectCollection. This package supplies default factories for placement and Pad.net.
* `Pad` accepts standalone drilling, post-processing, teardrop, layer connection, tenting and pad stack data. Native specialPad maps to explicit overrides on actual board layers, reversing physical layer order on the bottom. Use `land(layer_id)` for effective contours. Standalone parameters alone never trigger manufacturing or change native rules.
* Library construction accepts native bindings and names. Disambiguate projects with multiple definitions. Revision mismatches fail. Bound children cannot join another definition. SVG lacks KiCad render configuration, low-level options and full Plotter IR. Saved previews reuse Pro manufacturing graphics.
* Run `python -m pytest -q tests/sdk_parity/mac_foot` for package regressions. Structural checks and small call samples leave host reopening, performance and full manufacturing acceptance unverified.
