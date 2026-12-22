# Generate a traceable design review package

Choose a new directory or ZIP file [outside the project directory](README.md). The examples generate an offline review package and a review directory for a specific [assembly plan](Assembly.md).

```sh
ecr design "$PROJECT" -o review.zip
ecr design-review "$PROJECT" --plan pilot.json --variant pilot -o pilot-review
```

Both Python and Rust accept `design`, `design-review` and `dr`. Supply the manifest positionally or via `--path`. If omitted, discovery checks the current directory first, then visible immediate subdirectories. Exactly one match is required. Use `--board UUID` for multiple boards. Here `--doc` and `--pcbdoc` also accept Board UUIDs. `basis` selects the saved assembly state.

`-o`, `--output` and `--out` specify the destination. Output defaults to `output/design_review`. Success records list project digest, board, plan, file count and manifest name. Python `--live` can first [verify a managed copy](Desktop.md).

## Locate pins and pads from a net

1. Extract the ZIP into an empty directory and open `index.html`. Read connectivity diagnostics, model status and drawing warnings in `design_review_report.json` first.
2. Select a net. Click a pin to open its sheet instance or a pad to open its copper layer. SVG markers link back to the net.
3. Follow a reference to its assembly row. Row numbering includes headers. A dash indicates no matching entry. Components outside the purchase list may still have pads.

| File | What to verify |
| --- | --- |
| `design_review_manifest.json` | Format `easyeda.design_review_manifest.d0`, project digest, sheets, layers and SHA-256 hashes of other members |
| `review_summary.json`, `compilation.json` | Net targets, table rows, library drawings, connection groups, instances, diagnostics and source locations |
| `schematics/*.svg`, `*.layout.json`, `notes.json` | Drawing and layout per sheet occurrence plus text provenance. Sheet units are 0.01 inch. SVG uses Y down and the connectivity graph uses Y up. |
| `library/*.svg` | Local symbol units and footprints |
| `bom.csv`, `pcb/pnp.csv` | Schematic purchase entries retain DNP. Placement excludes DNP. |
| `pcb/layers/*.svg` | Copper, holes, slots and outline. Markers use pad bounding box centers in mm with Y down. |
| `pcb/manifest.json`, `pcb/board_summary.json`, `pcb/routing_context.json` | Layers, origin, hole counts, graphics and routing. Raw records use mils with Y up. |

PCB files require an associated board. A missing outline produces an unclipped frame and warning. Browser fonts and text bounds can differ from the editor. For missing graphics or netlist discrepancies, see [schematics](Schematic.md) and [PCB](PCB.md). Review generation skips board synchronization, repours, ERC and DRC.

Use Python to verify members, links and marker positions in trusted local ZIPs. Keep a separate trusted digest for package provenance.

```python
from zipfile import ZipFile
from easyeda_cruncher.design import verify_design

with ZipFile("review.zip") as archive:
    manifest = verify_design({p: archive.read(p) for p in archive.namelist()})
print(manifest["project_sha256"])
```

## Select archive contents

**Check for confidential material before sharing.** Standard review packages already contain design details and source locations. `--include-source-docs` copies the full directory verbatim to `source_documents/project/`, potentially including unrelated files and paths. `source_documents/design.json` records project structure and digests. `--no-indexes` omits the optional index. `netlist.json` records net links. `design.net` provides a separate CSV terminal table.

```sh
ecr design "$PROJECT" --include-source-docs -o handoff.zip
ecr megamaid "$PROJECT" --include-asset-scan -o backup.zip
```

Python-only `megamaid` defaults to `output/megamaid` and always includes full sources. Open `design_review/index.html` and check outer members with `megamaid_manifest.json`. `library/` stores the [extracted library](Library.md). Review missing models and BLOB mappings to `embedded_assets/<sha256>` in `library_extraction.json`. `--include-asset-scan` adds an asset manifest. `--no-embed-models` skips extra library model copies while retaining original files. `--all-embedded-models` saves local STEP files and data blocks by digest under `models/`. The tool never follows external model paths.

Customize drawings with Python `easyeda_powertoys.drawing` or Rust `easyeda_powertoys_svg::drawing`. Sheets and symbols return SVG and layout. Footprints return SVG text. Sheet title blocks expand per instance. Project context enables reconstruction of solid-color paths and polygons. Check drawing diagnostics for unsupported embedded graphics.
