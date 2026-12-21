# Assembly plans, purchase lists and placement coordinates

Prepare `PROJECT` per the [installation guide](README.md). Add `--board "$BOARD"` for multiple boards. Store assembly plans outside the project and cover every reference in each plan. Preview, save the plan, then compare two assemblies.

```sh
ecr variant edit "$PROJECT" --variant pilot --dnp R1 --dry-run
ecr variant edit "$PROJECT" --variant pilot --dnp R1 --apply --out pilot.json
ecr bom "$PROJECT" --plan pilot.json --all-variants --format grouped-xlsx -o purchases
ecr pnp "$PROJECT" --plan pilot.json --all-variants --format json -o positions
ecr jlc "$PROJECT" --plan pilot.json --all-variants --format csv --exclude-no-bom -o assembly
```

`--dnp` omits parts, `--manual` selects manual assembly, `--smt` selects machine placement and `--fit` restores the footprint's mounting method. Separate references with commas or repeat the option. Conflicting decisions raise errors. Only `--apply --out FILE` writes a new plan. Native Pro variant writes and reloads remain unverified, so `--native` refuses the operation.

`basis` retains the saved project state. A single `--plan` is selected by default. With several, use `--variant NAME` or `--all-variants`. Before delivery, review each plan's `fit`, `missing_lcsc` and `no_bom`. Missing supplier numbers stay blank.

## Table conventions

| Command | Contents | Formats supported by Python |
| --- | --- | --- |
| `bom` | Defaults to PCB properties. Sheet properties are optional. Grouped counts separate assembly states. | `csv`, `xlsx`, `json`, `raw-json`, `generic-json`, `legacy-json`, `grouped-json`, `grouped-csv`, `grouped-xlsx`, `jlc-csv`, `jlc-xlsx` |
| `pnp` | Regular placement tables include manual and machine placement in `mm` or `mils`. | `csv`, `json`, `xlsx`, `jlc-cpl`, `jlc-cpl-xlsx` |
| `jlc` | Paired BOM for purchased fitted parts and CPL for machine placement only | Defaults to `xlsx` with optional `csv` |

Use `--include-dnp` for BOM review. `--exclude-no-bom` also excludes components omitted from the BOM from placement tables. Trace provenance and raw properties with `raw-json`. Get column definitions and counts with `generic-json` or `legacy-json`. `jlc --gerbers` adds independently generated Gerber X2 and Excellon files. See [manufacturing files](../../docs/Fabrication.md) for delivery packages with Pro records.

## Configure output

```sh
ecr bom "$PROJECT" --source schematic --format grouped-csv --group-by "Supplier Part,Footprint" --fields "Designator,Quantity,Comment,Footprint,Supplier Part" -o grouped
ecr bom --write-config review.config
ecr bom "$PROJECT" --config review.config -o reports
```

Python reads explicit JSON or JSONC configuration first, then `bom.config` in the current directory. Omit `--format` to generate configured formats in `bom.config.used.json`. Defaults are raw JSON and grouped XLSX for BOM, JSON and CSV for placement.

Define columns and grouping with `bom.output_fields` and `bom.group_fields`. Set `field_aliases` to `{"Part":["Supplier Part","LCSC"]}` if needed. `output.name_template` and `output.dir_template` accept `{Command}`, `{SourceStem}`, `{SourceName}`, `{VariantName}` and `{OutputKind}`. Filename collisions and paths outside the destination fail.

Rust `bom`, `pnp` and `jlc` default to CSV. The first two also support JSON. Rust validates explicit configuration syntax and takes output settings from command-line arguments. Use Python for workbooks, naming templates, plan edits and [managed copy checks](Desktop.md). Both implementations read external plans. Avoid combining a plan name with all plans. Python prioritizes all plans and Rust rejects the combination.
