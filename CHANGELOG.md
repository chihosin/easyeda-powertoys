# Changelog

## [v0.5.4](https://github.com/chihosin/easyeda-powertoys/releases/tag/v0.5.4) — 2026-12-26

- Install, check and update Stable and Main without a GitHub account or REST API access. Stable reads the latest checksum file. Main reads a static index that points to a verified snapshot.
- Run `easyeda-powertoys upgrade --check` to check now or `easyeda-powertoys upgrade --refresh` to bypass the local cache and install updates. Rollback remains local.
- If v0.5.3 hits a GitHub rate limit, run `easyeda-powertoys upgrade --version 0.5.4` for Stable. To stay on Main, run the [new installer with the Main option](docs/GettingStarted.md#stable-and-main).

SDK and Cruncher use `0.5.4`. Cruncher requires SDK `>=0.5.4,<0.6`. KiTherm and the openEMS adapter use `0.1.4`. The standalone Linux CLI remains at `0.5.0-dev.2`.

## [v0.5.3](https://github.com/chihosin/easyeda-powertoys/releases/tag/v0.5.3) — 2026-12-26

- Choose [Stable or Main](docs/GettingStarted.md#stable-and-main) on Linux, macOS and Windows x64. Upgrade an existing managed installation once to enable channel selection.
- Run `easyeda-powertoys upgrade --channel main` to follow tested development builds. Switch back with `easyeda-powertoys upgrade --channel stable`. Rollback restores the previous environment and channel.
- Identify snapshots in version output, status, Cruncher build information and local feedback drafts. Retain stable versions and clean up inactive Main builds.

SDK and Cruncher use `0.5.3`. Cruncher requires SDK `>=0.5.3,<0.6`. KiTherm and the openEMS adapter use `0.1.3`. The standalone Linux CLI remains at `0.5.0-dev.2`.

## [v0.5.2](https://github.com/chihosin/easyeda-powertoys/releases/tag/v0.5.2) — 2026-12-26

Run `easyeda-powertoys upgrade` for a managed installation. Restart your agent
session to load the updated Skill.

- Export board reviews with rotated rectangle paths, including graphics on the bottom silkscreen and inside footprints. The Python and standalone Rust exporters now apply rotation before footprint placement.
- Read mil and mm rules in the same project. Interpret a rectangular pad's corner percentage against its shorter side in copper checks and artwork.
- [Inspect physical PCB features](docs/sdk/pcb-inspection.md), including route coverage, test access, assembly geometry and manufacturing limits. Incomplete or mismatched evidence leaves checks unresolved.
- Check [openEMS build dependencies](docs/GettingStarted.md#optional-native-tools) before downloading sources, including the HDF5 C and HL components. Preview with `install openems --check-deps`. Install missing packages with approval through Homebrew on macOS or APT on Debian and Ubuntu, then check again before compiling.

The SDK and Cruncher use `0.5.2`. Cruncher requires SDK `>=0.5.2,<0.6` for
the shared copper checks. KiTherm and the openEMS adapter use `0.1.2` and
retain SDK `>=0.5.0,<0.6`. The Linux CLI uses `0.5.0-dev.2`.

## [v0.5.1](https://github.com/chihosin/easyeda-powertoys/releases/tag/v0.5.1) — 2026-12-24

Install on [Linux, macOS or Windows x64](docs/GettingStarted.md#managed-installation).
To update a managed v0.5.0 installation, run `easyeda-powertoys upgrade`
and restart your agent session.

This update pairs the SDK and Cruncher `0.5.1` with KiTherm and the openEMS
adapter `0.1.1`. All three add-ons retain the SDK range `>=0.5.0,<0.6`.
Use the matching set for managed solver selection. The standalone Linux CLI
stays at `0.5.0-dev.1`.

- Add a [Windows x64 PowerShell installer](docs/GettingStarted.md#windows-x64) for the Python suite, shared Skill, upgrades, rollback and removal. Windows uses separately installed Pro and openEMS runtimes.
- Generate [local issue drafts](docs/GettingStarted.md#give-feedback) for errors, missing tools and usability problems. The bundled Skill asks for approval of the exact text before publishing to GitHub.
- [Install optional native tools](docs/GettingStarted.md#optional-native-tools) with `easyeda-powertoys install openems` or `easyeda-powertoys install easyeda`. Check availability with `doctor --all`. Remove either managed component independently.
- Allow managed installation on Linux ARM64 without the unavailable Gmsh wheel. KiTherm conversion works there, with a warning for mesh solving.

## [v0.5.0](https://github.com/chihosin/easyeda-powertoys/releases/tag/v0.5.0) — 2026-12-23

This first stable release brings board design, inspection and simulation
tools together for EasyEDA Pro folder projects. Try the [Orbit example](docs/Orbit.md)
without an editor or follow the [Simcom A7680C Shield](docs/Simcom-A7680C-Shield.md)
from schematic to routed board.

- **Design and review.** Trace schematic nets to PCB pads, apply layout
  rules before placement, check routing junctions and generate drawings,
  assembly tables and fabrication files. Use a fresh project copy in
  EasyEDA Pro for [native checks](docs/GettingStarted.md#native-operation-limits).
- **Simulation.** Model steady-state temperatures with [KiTherm](packages/easyeda_kitherm/README.md).
  The experimental [openEMS adapter](packages/easyeda_openems/README.md)
  supports RF feeds, four-port USB analysis, field maps and layout comparisons.
  Install the native openEMS solver separately.
- **Installation.** The [Linux and macOS installer](docs/GettingStarted.md#managed-installation)
  manages Python 3.12, the four packages and thermal solver dependencies
  under `~/.local`. Use the CLI to enable the bundled Skill, upgrade,
  roll back or uninstall. [Individual wheels](docs/GettingStarted.md#install-from-github-releases)
  are available through GitHub Releases. Python index uploads remain paused.

The SDK and Cruncher use `0.5.0`. KiTherm and the openEMS adapter use
`0.1.0`. All three add-ons require SDK `>=0.5.0,<0.6`. The standalone Linux
x86_64 CLI keeps its independent version `0.5.0-dev.1`.

## v0.5.0rc3 (tagged candidate)

- Install the SDK and Cruncher `0.5.0rc3`, KiTherm `0.1.0rc3` and openEMS adapter `0.1.0rc2` together with a private Python 3.12 runtime. The add-ons require SDK `>=0.5.0rc3,<0.6`.
- Add [managed installation](docs/GettingStarted.md#managed-installation), upgrade checks, rollback, uninstall and Skill links for coding agents. The existing desktop doctor and manual wheel installation remain available.
- Include the installer and dependency constraints in Release assets. Keep the independent Linux CLI at `0.5.0-dev.1`.

## v0.5.0rc2 (tagged candidate)

This candidate pairs the SDK and Cruncher `0.5.0rc2` with KiTherm
`0.1.0rc2` and the first openEMS candidate, `0.1.0rc1`. All three add-ons
require SDK `>=0.5.0rc2,<0.6`. The native CLI remains at `0.5.0-dev.1`.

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
