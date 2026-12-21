# Draw PCB layers and assembly illustrations

Both the [Python workflow](README.md) and Rust program `easyeda-cruncher-cli` provide `pcb-svg` and `toon`. Supply the manifest positionally or with `--path`. If omitted, the current directory must contain exactly one `.eprj3`. For multiple boards, pass the Board UUID via `--board`, `--doc` or `--pcbdoc`. Python also supports [managed copy verification](Desktop.md).

## Select views from the layer list

```sh
ecr pcb-svg "$PROJECT" --views none
ecr pcb-svg "$PROJECT" --views all -o review-views
ecr pcb-svg "$PROJECT" --layers TOP,TOP_SOLDER_MASK,DRILLS,SLOTS -o openings
```

The first command reads statistics only. Check `layers` and `diagnostics` before selecting valid layer names. The default output directory is `output/pcb-svg`. There, `views/top_assy_view.svg` and `views/bottom_assy_view.svg` use saved assembly graphics with bottom mirroring. Ordinary 2D views require no model cache.

`--views layers` exports each nonempty layer separately, `--layers` specifies layer names and `--views all` produces composite and single-layer views together. Separate view names with commas and optionally include `layers`. `--pcb-views`, `--pcb-layers`, `--pcb-svg-scale` and `--pcb-svg-size-unit` are also accepted. Existing directories are preserved. `--clean-output` still requires a new directory.

## Zoom into a region

Save this configuration as `closeup.jsonc`. Supply left, top, right and bottom in document millimeters with Y down. `views` replaces default views. Layers draw in array order.

```json
{
  "schema": "easyeda.pcb-svg.v1",
  "global": {
    "frame_mm": [10, 10, 24, 18],
    "canvas": {"margin_mm": 0},
    "svg_scale": 1,
    "svg_size_unit": "mm",
    "clip_to_outline": true,
    "clip_holes_from_copper": true,
    "include_metadata": true,
    "styles": {"TOP": {"color": "#EBB670", "opacity": 0.9}}
  },
  "views": [
    {"name": "connector", "mirror": false, "layers": ["BOARD_SUBSTRATE", "TOP", "TOP_SILK", "DRILLS"]}
  ]
}
```

```sh
ecr pcb-svg "$PROJECT" --config closeup.jsonc --views connector -o detail
```

Explicit configuration takes precedence over `<stem>.pcb.svg.config` and `pcb.svg.config` beside the manifest. Defaults are scale 10, an empty unit suffix and a 1 mm margin. `--scale` and `--size-unit` change display size and suffix. The viewBox always uses mm.

## Assembly and model projection

```sh
ecr toon --write-config illustrated.jsonc
ecr toon "$PROJECT" --assembly --theme blue --no-cache -o illustrated
ecr toon "$PROJECT" --variant pilot.json --assembly --theme white -o pilot-art
```

`toon` reads `toon.config` beside the manifest by default. Specify another file with `--config`. Configuration is written only on template requests. Default outputs under `output/toon` are `views/top.svg`, `views/bottom.svg` and `manifest.json`. The bottom is mirrored. `--side` accepts `top`, `bottom` and `both`. `--footprint REF` isolates target components with a 3 mm margin and fails for an unfitted side. `--assembly` labels fitted references above components using `Newstroke` or `Newstroke Mono`.

`--theme saved` uses `D3_ATTRIBUTE.boardColor`. Missing fields default to green with `saved_mask` set to `null` in the manifest. Choose `white`, `black`, `blue`, `red`, `purple`, `yellow` or `green`, or use `--soldermask-color auto` with a quoted hexadecimal color. Command-line colors override global and view settings.

`--models` shares the [STEP and GLB](../../docs/SOLID.md) binding table. For each native model ID, specify a closed, oriented triangular OBJ mesh in the same directory, SHA-256, saved `transform` and any required offset, rotation, scale and color. Vertices use mm. Convert STEP first. Bindings are checked on every run. Unresolved models use assembly outlines marked `data-kind="fallback"`. See `runs[].components[].status` for details. `--require-models` rejects missing parts. `--embedded-only` or `ECR_EMBEDDED_MODELS_ONLY=1` skips external files. Embedded project OBJ files remain unsupported.

`--variant FILE` or `--plan FILE` accepts a [complete assembly plan](Assembly.md). Register plans by name in top-level `variants` and use `--variant NAME` or `--all-variants` for separate subdirectories. Names allow ASCII letters, digits, underscores and hyphens only. DNP hides illustrations, virtual markers and references while preserving physical copper, openings and silkscreen.

## Combine projection layers and styles

Both drawing commands can overlay [17 virtual layers](Virtual.md) through configuration. `VIRTUAL_CUTOUTS` is equivalent to `CUTOUTS`. Replace `TOP` with `BOTTOM` in the top-side names below.

| Layer | Graphics |
| --- | --- |
| `ILLUSTRATION_TOP` | Shading based on transformed normals |
| `ASSEMBLY_HLR_TOP` | Opaque projected silhouette. Append `_DETAIL` or use `_OUTLINE` for an unfilled outline. |
| `ASSEMBLY_BOUNDS_TOP_MODEL`, `ASSEMBLY_BOUNDS_TOP_PADS` | Mesh shell bounding box and assembly outline respectively |

`styles.illustration` and `styles.assembly_hlr` support `opacity`, `outline_width_mm`, `detail_width_mm`, `line_mode` and `arc_tolerance_mm`. Line widths range from 0 to 10 mm. Line styles include `lines`, the default `arcs` and `curves`. Fitting tolerance ranges from 0.000001 to 1 mm and defaults to 0.005 mm. View styles replace matching global entries. Set reference fonts globally.

The board outline obscures rear geometry. Cutouts, pad holes and slots allow visibility through the board. Vias leave the mask closed. Check intersecting solids, complex self-occlusion, tenting and backdrilling against [manufacturing data](../../docs/Fabrication.md) separately.

## Caching and timing

Both implementations share numeric contours per side in `.ecr-cache` beside the output directory. Select a trusted separate directory with `--cache-dir` or disable persistence with `--no-cache`. Keys cover renderer version, project digest, board, fonts, glyphs, models and file digests, plan, assembly state, references and side. Failed validation preserves old records and bypasses the cache. Colors and contour styles apply after geometry retrieval.

`--workers` defaults to 4 and accepts 1 through 64. The number of board sides limits actual concurrency. Point `--timings` to a new file under an existing parent outside the project, output and cache. The drawing set is published first, followed by separate timing and per-side cache status.
