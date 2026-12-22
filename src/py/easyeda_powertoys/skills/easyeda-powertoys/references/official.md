# Official EasyEDA drafts and diagnostics

Use this optional workflow for a new, explicitly laid out draft or a second opinion on a closed project. For changes to an existing design, use [native design and verification](native-design.md). Omit the `official` subcommand to work without the upstream checkout or Node. Keep the input, reports and any generated projects outside the repository.

## Prepare once

Use Cruncher 0.5.0.dev6 or later with the matching SDK, Git and Node with permission support (tested on Node 26). Set `SKILL_ROOT` to a **new** checkout outside any project. The adapter checks both HEAD and the contents of the scripts, templates and package manifest. It uses a temporary runtime copy. No npm install is needed.

```sh
git clone --no-checkout https://github.com/easyeda/easyeda-eprj3-skill.git "$SKILL_ROOT"
git -C "$SKILL_ROOT" checkout --detach 93c2598e19ca433f833a32ad727aaaf3543c37ac
```

## Choose one operation

Before choosing positions for a new draft, [confirm layout rules](layout-rules.md). Use the approved values to prepare the design input and applicable check thresholds. Verify the resulting project separately.

For a **new draft**, start from the [upstream resistor example](https://github.com/easyeda/easyeda-eprj3-skill/blob/93c2598e19ca433f833a32ad727aaaf3543c37ac/test/fixtures/ai-resistor-link.json). Specify board width and height, offline parts, schematic placements and wiring, top-side PCB placements, tracks and vias. Use two copper layers, PCB mil and the upstream schematic coordinate system. Specify placements as `[x, y, angle]`. Use local design JSON without client library references. Do not use a saved project as the destination.

```sh
ecr official draft --skill-root "$SKILL_ROOT" --design "$SKILL_ROOT/test/fixtures/ai-resistor-link.json" \
  --units mil --rules 10 8 12 --timeout 30 --out "$DRAFT_OUT" --client "$PRO"
```

For an **existing project**, set `MANIFEST` to the single-board copy's only folder manifest. The SDK hashes the complete directory before copying it. The six scripts read a disposable snapshot. Check `input_sha256`, board and PCB identities against the expected saved version.

```sh
ecr official diagnose --skill-root "$SKILL_ROOT" --path "$MANIFEST" \
  --units mil --rules 10 8 12 --pour-net GND --out "$CHECK_OUT" --client "$PRO"
```

Choose fresh output names with an existing parent outside all projects and the checkout. Set `PRO` to the Pro executable for read-only format validation or omit `--client "$PRO"` to record `not_checked`. Neither operation needs an editor session.

Replace the example clearance, minimum track width and edge clearance with explicit positive thresholds in mil. Use the correct expected pour net (default GND). Resolve conflicts with `pcb.rules` first. Draft DRC also receives the effective design for net widths and drill rules. Standalone checks on saved files have no design contract. Other upstream defaults, including padcheck's own millimeter thresholds, still apply. Record the actual project and fabrication rules separately. Each Node command has a 1–120 second timeout, default 30. Reports over 32 MiB remain on disk for review without automatic interpretation.

## Read the evidence

- `report.json` records input and project digests, revision, rules, commands, exit codes, report hashes and diagnostics. A draft retains the effective `design.json`, `build.json`, build output and `draft/`. Keep the per-command JSON and stderr files with the report. Paths inside raw reports can name the temporary copy.
- Exit 0 and `complete` mean collection finished. Read the findings in `validate`, `netcheck`, `erc`, `drc`, `padcheck` and `lint-layout`. Exit 3 means incomplete evidence. Resolve any timeout, skipped check, malformed or truncated JSON, inconsistent counts or missing stream before relying on the result.
- Check `format`, `copper`, `limitations` and `discrepancies` separately. A declared pour can satisfy D004 while actual fill is missing. Require saved or refilled copper. For segmented outlines, rotated pads, bottom footprints, non-plated holes and slots, compare the indicated objects and layers with SDK geometry and exported films. For repeated sheets, compare instance-specific terminal groups. Keep the local decision when the sources disagree.
- All output is for inspection only. Even the unmodified resistor example passes the six checks while Pro reports missing PCB fields and a dangling schematic reference. Keep invalid drafts closed. Never use upstream launch, autofix, route or save to continue this workflow. Correct the inputs, regenerate in a fresh directory and repeat validation. Require [managed verification](native-design.md) on a separate, digest-checked HALF_OFFLINE copy before any native change.
- Keep upstream rules advisory until matching positive and negative controls, actual project rules and independent native or manufacturing evidence agree. Repeat those controls after changing the pinned revision or client.
