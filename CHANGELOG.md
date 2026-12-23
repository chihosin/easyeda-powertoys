# Changelog

## v0.5.0rc3 (in preparation)

- Install the SDK and Cruncher `0.5.0rc3`, KiTherm `0.1.0rc3` and openEMS adapter `0.1.0rc2` together with a private Python 3.12 runtime. The add-ons require SDK `>=0.5.0rc3,<0.6`.
- Add [managed installation](docs/GettingStarted.md#managed-installation), upgrade checks, rollback, uninstall and Skill links for coding agents. The existing desktop doctor and manual wheel installation remain available.
- Include the installer and dependency constraints in Release assets. Keep the independent Linux CLI at `0.5.0-dev.1`.

## v0.5.0rc2 (tagged candidate)

This candidate pairs the SDK and Cruncher `0.5.0rc2` with KiTherm
`0.1.0rc2` and the first openEMS candidate, `0.1.0rc1`. All three add-ons
require SDK `>=0.5.0rc2,<0.6`. The native CLI remains at `0.5.0-dev.1`.
Use the [source checkout](docs/GettingStarted.md#local-installation) until the release is public.

- Run CI and Release on Linux. Bundle four wheels, four source distributions, the Linux x86_64 CLI and a checksum file. Run the [macOS arm64 build](RELEASING.md#optional-macos-build) separately on demand. Manual rehearsals stop at the verified artifact. A matching version tag creates an unpublished GitHub Release draft. TestPyPI and PyPI uploads are paused.
- Add the experimental [easyeda-openems adapter](packages/easyeda_openems/README.md) for board extraction, explicit solver runs, S-parameters, field inspection and comparison. The native solver remains a separate install. This package was absent from the first TestPyPI candidate.
- Check RF mesh sensitivity with `easyeda-openems convergence`. The command compares raw runs across at least three grids and reports complex S-parameter differences, including the coarsest and finest pair.
- Add a [Chinese README](README.zh-CN.md), the [Orbit walkthrough](docs/Orbit.md) and a [Simcom A7680C Shield case study](docs/Simcom-A7680C-Shield.md) with routing, electric field maps, four-port USB results and thermal analysis.

## v0.5.0rc1 — 2026-12-23

The first candidate pairs EasyEDA PowerToys and Cruncher `0.5.0rc1` with
the optional KiTherm adapter `0.1.0rc1`. Both add-ons require SDK
`>=0.5.0rc1,<0.6`. The native CLI keeps its own version, `0.5.0-dev.1`.
Use this candidate for evaluation on project copies.

This is the first distribution under the EasyEDA PowerToys name. See the
[installation guide](README.md#quick-start) and [migration notes](docs/GettingStarted.md#migrating-existing-scripts).

### Python SDK and bundled Skill

- Inspect saved EasyEDA Pro folder projects, compare schematic and PCB
  connectivity, plan edits and check the result on an isolated copy.
- Load a reusable layout rule profile before placement. Review fixed parts,
  routing widths, via sizes and copper clearances with the designer.
- Check routed junctions for acute angles, including branches that meet a
  segment between its endpoints. Inspect filled copper separately in Pro.

### Inspection and delivery

- Use Cruncher to generate drawings, assembly tables, review packages and
  fabrication files. Native verification needs a separately installed Pro client.
- Use the Rust CLI for offline checks without Python. Its version and supported
  commands are independent of the Python packages.
- Convert a saved board into a thermal model with the separate GPL-3.0-or-later
  KiTherm adapter. It includes KiTherm sources. Install the solver extra for
  steady-state analysis and review the model assumptions before using results.

### Limits

The desktop checks, independent film checks and physical board tests cover
different failure modes. See [operation limits](docs/GettingStarted.md#native-operation-limits)
before manufacturing. No desktop client, external router or production board
is included in the distributions.
