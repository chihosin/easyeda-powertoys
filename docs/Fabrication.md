# Generate fabrication files and audit native films

## Independent generation and verification

The [native CLI](native.md) and [Python workflow](../packages/easyeda_cruncher/README.md) support `fab`, `gerbz` and `ipc2581`. Supply a saved manifest and add `--board "$BOARD"` for multiple boards. Choose a fresh external directory per run. Commands collect files and digests in memory and publish the whole directory on success.

```sh
BIN=target/release/easyeda-cruncher-cli
"$BIN" fab "$MANIFEST" --all --virtual-layers all -o out/batch
"$BIN" fab "$MANIFEST" --all --virtual-layers all -o out/batch --verify
"$BIN" gerbz "$MANIFEST" --x1 --no-drill --layers TOP,BOTTOM -o out/outer
"$BIN" fab "$MANIFEST" --no-gerbers --drill -o out/drills
"$BIN" ipc2581 "$MANIFEST" -o out/ipc
"$BIN" fab --init-config --config fab.jsonc
```

`<stem>.fab-report.json` includes the project SHA-256, board UUID, [assembly plan](Assembly.md), per-reference decisions, layer order, diagnostics and artifact digests. `--verify` regenerates with the same program, inputs and options and compares every file including the report. `--dry-run` runs in memory only. `--examples N` limits stdout examples per message and `diagnostic_counts` retains totals. Zero shows counts only. The disk report always includes all diagnostics.

| Option | Output |
|---|---|
| `fab`, `gerbz` | Gerber X2 and metric Excellon by default. `gerbz` explicitly enables both. `--x1` removes X2 attributes |
| `--no-gerbers` | Python also disables implicit drills. Rust selects drills independently. Pass `--drill` or `--no-drill` explicitly in portable scripts |
| `--layers` | Filters physical Gerber layers only. Supports `TOP`, `INNER_<native_layer_id>`, `BOTTOM`, `BOARD_OUTLINE` and `TOP_`, `BOT_` with `SOLDER_MASK`, `PASTE_MASK`, `SILK`. `--no-silk` excludes silk from Gerber and SVG |
| `ipc2581`, `--ipc2581` | The first defaults to `ipc2581/*.cvg` only. The second adds full-board IPC-2581B XML |
| `--bom`, `--pnp`, `--svg`, `--layer-svgs` | Grouped BOM, placement table, composite drawing and per-layer drawings |
| `--micro-step` | `step/<stem>__micro.step` single-layer fixture. Defaults to top copper, outline, cutouts and separate plated and unplated hole overlays relative to the canvas origin |
| `--all` | Enables films, drills, IPC, assembly tables, composite and layered SVGs and fixture. `--all --diagnostic` selects 2D only. Unresolved physical geometry blocks the entire batch when STEP is enabled explicitly or by configuration |

`--virtual-layers CUTOUTS,PIN1_TOP,DIODES_BOTTOM` uses [virtual layer keys](FabView.md). `all` selects all 17 layers. CLI settings override both enabled formats' lists. `--no-virtual-layers` clears both. Each nonempty layer becomes `gerbers/<stem>__<key>.gbr` or IPC `DOCUMENT` as appropriate. Report field `virtual_layers` includes empty layer counts. Assembly drawings omit DNP and report unresolved symbols. Virtual layers leave the physical stackup and source untouched.

## Configuration and coordinates

`--config` takes precedence over `fab.jsonc` next to the manifest. Only `--init-config` creates a new configuration, by default in the current directory outside the project. `datum` accepts `user` or `absolute`. `--aux-origin` forces the user origin. Select `mils` for placement units. A fixture uses one copper layer. Cutout contours depend on the outline.

```json
{
  "schema": "easyeda.fab.v1",
  "gerbers": {"enabled": true, "x2_attributes": true, "datum": "user", "profile": true, "virtual_layers": []},
  "nc_drill": {"enabled": true, "datum": "user"},
  "ipc2581": {"enabled": false, "virtual_layers": []},
  "micro_step": {"enabled": false, "layers": ["TOP"], "include_board_outline": true, "include_cutouts": true, "include_drills": true},
  "pnp": {"enabled": false, "units": "mm"},
  "bom": {"enabled": false}
}
```

For incomplete saved stackups, `--readback` accepts a native report for the same target with `pcb`, `board` and `stackup`. `--diagnostic` allows flagged partial graphics. Compare geometry with Pro before use, especially silk fonts and clipping.

Python exposes `easyeda_powertoys.fab.films` and `easyeda_powertoys.fab.ipc2581`. Rust exposes `easyeda_powertoys_fab::films` and `easyeda_powertoys_fab::ipc2581`. Supply the fabrication view, layers or stackup and board coordinate reference. Files use mm with Y up. Gerbers use a 4.6 grid, arc interpolation and dark and clear regions. Mask regions represent openings. X2 net and pin attributes use escaping. Inner layer names follow physical order. Through holes and G85 slots group by plating, omitting empty groups. Revision time comes from the saved PCB update.

IPC-2581B includes outlines, stackup, layers, holes, slots, placements, footprint pins, logical nets and assembly data. Pad envelopes define footprint outlines. The `Z_` prefix reserves hexadecimal UTF-8 IDs. Python `read_ipc2581` checks revision, namespace, mm units and layer references. Run full XSD validation separately.

## Pro capture and verified production packages

Prepare a closed local copy of a single-board two-layer project and a passing [`native-check/2` receipt](NativeDesign.md) for the same revision. The SDK verifies the export session in `HALF_OFFLINE` mode. On Pro 4.1.140 the global desktop mode can stay `ONLINE`. `CLIENT` points to Pro, `CHECK` to the receipt and `PLAN` to the complete assembly plan named `pilot`.

```sh
.venv/bin/ecr native-fab --client "$CLIENT" --path "$MANIFEST" --against "$CHECK" -o out/films
.venv/bin/ecr export --path "$MANIFEST" --against "$CHECK" --films out/films --plan "$PLAN" --variant pilot -o out/production
.venv/bin/ecr export --path "$MANIFEST" --against "$CHECK" --films out/films --plan "$PLAN" --variant pilot -o out/production --verify
```

`native-fab` verifies the active target, runs full PCB DRC and captures the native Gerber ZIP, BOM, placement table and `native-films/2` receipt. `--ipc2581c` requests Rev C from Pro. Empty responses or `{}` stop publication. Never substitute independently generated Rev B.

`export` checks receipt binding, schematic and PCB connections, copper, holes, outline, mask, paste, silk overlap, BOM coverage, placement sides and angles. Output includes audited films, grouped JLC BOM, placements, original plan, optional verified Rev C and `manifest.json`. Resolve manual assembly, DNP, mechanical exclusions, missing codes and ERC warnings before ordering. The SDK supports [per-layer multilayer through-hole review](Stackup.md) separately. This package accepts two layers only. Legacy routing jobs retain their own export flow.

## Inspect an order against a process profile

Run [the Python inspection recipe](../examples/pcb_inspection.py) with the same manifest, native check and films as the order. Use the [profile and measurement guide](sdk/pcb-inspection.md) to select limits. A process report applies only to the bound revision, profile, panel sections and assembly option. Resolve every missing item and review each exception before placing an order.

Delivery compares the two endpoints of each straight slot in either order, its tool diameter and plating. It requires a one-to-one match within 0.003 mm. `artwork.drill_operations` returns these records. `drill_geometry` retains the legacy display bounds. A mirrored oblique slot can have identical bounds. Curved tool paths require separate review. The via file duplicates part of the plated drill file.

Native export, verified refill and strict packaging check shorts, disconnected copper, open ends, isolated pours, point contacts and traces swallowed by drills. They check the saved summary and recalculate the physical evidence. Run a fresh native check on a verified copy when evidence is incomplete. A new receipt cannot correct a physical defect. Locate the affected primitives before revising the board.
