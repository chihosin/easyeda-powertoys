# 3D models from saved projects

`pcb-layer-step` generates alignment fixtures. `step` and `glb` generate board assemblies. Python uses Shapely and Pillow through `easyeda-powertoys[solid]`, included with `easyeda-cruncher`. Rust releases include geometry and PNG support. Both run offline without the editor or cloud libraries. Supply a complete saved project and a new output directory outside it.

## Generate a fixture or assembly

Build the Rust CLI from the [repository root](../README.md). Set `MANIFEST` to the saved manifest path. Geometry comes from the [fabrication view](FabView.md).

```sh
BIN=target/release/easyeda-cruncher-cli
"$BIN" pcb-layer-step "$MANIFEST" --layer BOTTOM --drill-hole-mode cut -o out/jig
"$BIN" step "$MANIFEST" --step-schema ap214 -o out/mechanical
"$BIN" glb "$MANIFEST" --surface-mode geometry -o out/mesh
.venv/bin/ecr glb "$MANIFEST" --texture-ppi 1016 --html -o out/view
```

In Python, inspect the manifest before saving. Export the Board UUID as `BOARD`. This STEP example returns bytes for a bottom alignment fixture without writing to disk.

```python
from os import environ
from easyeda_powertoys import Project
from easyeda_powertoys.fab.solid import Options, export_model

project = Project.read(environ["MANIFEST"])
data, info = export_model(project, "pcb-layer-step", board=environ["BOARD"],
                          options=Options(layer="BOTTOM", drill_hole_mode="cut"))
print(info["layer"], info["holes"], info["slots"], info["diagnostics"])
```

## Output and units

- With no input argument, the current directory must contain exactly one `.eprj3` manifest. For multiple boards pass `--board`, `--pcbdoc` or `--doc` and the Board UUID. Specify output with `-o`, `--output` or `--out`.
- XY is relative to the canvas origin with X right, Y up and Z from bottom to top. STEP uses mm. glTF 2.0 vertices use `(x,z,-y)/1000` to convert to meters and Y up. Names and sides follow board instances.
- Board height uses saved `LAYER_PHYS` including both solder masks. Bottom mask starts at Z=0. Ink lies outside the mask with illustrative silk thickness 0.01 mm. `--via-barrels` illustrates barrels at 0.025 mm radial thickness. Never use unmeasured fields for manufacturing. Embed inner copper in the continuous core. Texture mode bakes both copper, mask and silk faces into embedded PNGs and extrudes between outer surfaces. Geometry mode models individual layers.
- STEP writes `FACETED_BREP` with named assembly relationships. Fixtures and copper default to 32 segments per circle. `--arc-segments` accepts 8 through 512. Deviation depends on radius. The 0.000001 mm Boolean grid does not imply mechanical accuracy. Check optional AP214 and AP242 modes in the receiving CAD system before exchange. GLB supports plain encoding only and rejects Draco.
- Each model has a matching `easyeda.solid.v1` JSON manifest with project SHA-256, Board UUID, original canvas origin in document mm with Y down, diagnostics, drill and slot counts, layer areas, Z ranges, component states and sources. `holes` includes slots and `slots` counts slots alone. Fixture hole counts cover the project. `drill_mode` indicates actual cutting. The manifest provides no electrical, manufacturing or editor approval.
- Python `easyeda_powertoys.fab.solid.export_model(project, kind, board=None, models=None, variant=None, options=None)` returns bytes and a manifest. Rust `easyeda_powertoys_fab::solid::export_model` returns bytes and JSON. The CLI handles publication and HTML.

GLB stores single-precision vertices in meters. Merge consecutive coincident points at that precision before building sidewalls and triangulated faces with holes from identical contours. Collapsed contours fail export. For independent checks merge identical vertices per layer and verify each edge occurs once in each direction and every triangle has positive area. glTF syntax alone cannot prove watertightness.

## Model sources and assembly plans

`--variant plan.json` takes a complete external [assembly plan](Assembly.md) with one decision per reference, using `smt`, `manual` or `dnp`. DNP affects components only. Copper, holes and silk remain unchanged. `--exclude-component-model 'J*'` filters references using case-insensitive `*` and `?` on both implementations. For complete assembly, `--require-models` rejects unresolved fitted parts.

`--models parts.json` points to an explicit local model map. Match each top-level key to the full `3D Model` string including revision suffix. `file` must be a regular OBJ filename next to the map without directories or links. `sha256` is its 64-digit lowercase hexadecimal digest. Replace the placeholders in this example.

```json
{
  "model-id|revision": {
    "file": "connector.obj",
    "sha256": "replace-with-file-sha256",
    "transform": "299.9994,100,0,0,0,0,0,0,-118.11",
    "offset_mm": [2.54, 0, 0],
    "rotation_deg": [0, 0, 0],
    "scale": [1, 1, 1],
    "color": "#475263"
  }
}
```

Import **calibrated OBJ geometry in local mm**. Use positive indices and outward triangle winding. Each `o` object must be closed. Use one mapped color without MTL, textures or network resources. `transform` checks the saved `3D Model Transform` string. Leave it empty when absent. Specify the OBJ-to-footprint transformation explicitly. Never infer scale or rotation from nonstandard parameters. Apply positive scale, rotations about X, Y and Z, then offset. Flip bottom parts 180 degrees about X before footprint rotation and anchoring. Offset and rotation default to zero, scale to one per axis.

`placed` indicates real model output. `dnp`, `disabled` and `excluded` denote configured omissions. `unspecified`, `unresolved` and `not_embedded` mean unspecified, unavailable and embedded-only with no usable embedded model respectively. Native embedded payloads and direct STEP merging are unsupported. `--embedded-only` excludes external OBJs. Missing parts never get estimated boxes.

## Configuration and errors

`step` and `glb` use `--write-config board-3d.jsonc` to create configurations. `pcb-layer-step --init-config --config pcb-layer-step.jsonc` creates fixture settings. Existing configurations remain untouched. `--force-config` accepts JSON templates declaring the current schema only. Pass `--config` or use the matching configuration beside the input. Flat JSONC and CLI overrides are supported. Unknown fields fail. No configuration is created beside the input by default.

Success returns 0 and JSON. Project, option value and file errors return 1 and an error object. CLI syntax errors return 2. Failures publish no partial models. Choose a new directory for each export.
