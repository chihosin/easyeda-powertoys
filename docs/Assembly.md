# Assembly tables from a saved project

Find the Board UUID in the [project index](native.md). This example reads PCB components and applies an external plan to generate a grouped BOM, placement rows and JLC coordinates. Set `MANIFEST` to the manifest path, `BOARD` to the Board UUID and `PLAN` to the plan path.

```python
from os import environ
from pathlib import Path
from easyeda_powertoys import Project
from easyeda_powertoys.assembly import apply_variant, bom_rows, placement_rows, read_assembly
from easyeda_powertoys.eprj3 import decode

project = Project.read(environ["MANIFEST"])
parts = read_assembly(project, environ["BOARD"], source="pcb")
selected = apply_variant(parts, decode(Path(environ["PLAN"]).read_bytes()))
orders = bom_rows(selected, grouped=True)
review = placement_rows(selected)
machine = placement_rows(selected, jlc=True)
```

`read_assembly` returns a tuple in natural reference order. Entries carry source addresses, effective fields, LCSC codes, BOM inclusion, assembly decisions and optional poses. Instance properties override embedded device defaults. Missing codes are empty strings. Ambiguous references fail. With `source="schematic"` the reader includes sheet instances and pinless symbols and omits PCB poses.

## Plans and filters

`parts` must cover each reference exactly once. `fit` accepts `smt`, `manual` or `dnp`. Optional `lcsc` must match the resolved value to catch stale decisions. Adapt this three-reference example to the actual board.

```json
{"name":"pilot","parts":{"D1":{"fit":"smt"},"J1":{"fit":"manual"},"R1":{"fit":"dnp"}}}
```

External plans leave components and projects unchanged. Drilled and through-hole parts default to manual assembly and reject forced SMT. `DNP=yes` defaults to exclusion from purchasing and placement. `Add into BOM=no` excludes purchases. Use `exclude_no_bom=True` separately for placement. Reconcile DNP, manual, missing and mechanical parts by reference. Group quantities may differ from placement counts.

## Coordinates and output

| Field | Calculation |
|---|---|
| `Ref X`, `Ref Y` | PCB component anchor minus `CANVAS` origin, Y up |
| `Mid X`, `Mid Y` | Bounding box center of physical pad centers |
| Bottom | Reflect local Y, then rotate counterclockwise by the component angle |
| Angle | Native angle modulo 360 degrees |

Standard coordinates default to mm. Use `units="mils"` for mils. JLC CPL uses mm with up to four decimal places and angles with up to two. Anchors may differ from placement centers even at zero rotation. Center calculations have been checked for axis-aligned and 90-degree footprints. Compare other asymmetric parts individually with Pro placement output.

Run the [native executable](native.md) from the repository root with a new directory outside the project each time. `--variant` selects the plan name and `--plan` points to the plan file.

```sh
BIN=target/release/easyeda-cruncher-cli
"$BIN" bom "$MANIFEST" --board "$BOARD" --plan "$PLAN" --variant pilot --format grouped-json -o out/orders
"$BIN" pnp "$MANIFEST" --board "$BOARD" --plan "$PLAN" --variant pilot --format csv -o out/placements
"$BIN" jlc "$MANIFEST" --board "$BOARD" --plan "$PLAN" --variant pilot --gerbers -o out/kit
```

Rust exposes `easyeda_powertoys_fab::assembly`. See [Python workflows](../packages/easyeda_cruncher/README.md) for spreadsheets, filename options and variant edits. `jlc --gerbers` adds independently generated films. For original Pro films follow [fabrication review](Fabrication.md). Legacy routing production ZIPs still require a valid LCSC code for every reference and verification of native assembly tables.

## Check access and orientation for each population

Use the [PCB inspection recipes](sdk/pcb-inspection.md) after resolving fitted parts. Pass the same variant and reviewed films to `inspection.programming_paths`. Name initial load, normal update and recovery separately. A DNP jumper removes its electrical link. Its pads and paste still need review. Check every declared probe against actual mask openings and installed obstacles.

For `delivery.orientation_review`, normalize the native placement and supplier CPL to the same board coordinates and physical side. Preserve the drawing revision, marked terminal and supplier rotation correction. Confirm the result against the factory preview.
