# EasyEDA Cruncher workflow commands

Use the Python CLI to read folder projects saved by EasyEDA Pro and generate assembly tables, drawings and review packages. The workflow connects to a managed copy in Pro for editor status checks and edit verification.

![The Simcom A7680C Shield bare board and the same board with 54 component models](https://raw.githubusercontent.com/chihosin/easyeda-powertoys/main/docs/images/a7680c-shield-assembly.png)

The [Simcom A7680C Shield case study](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#from-schematic-to-placement) combines Cruncher's board export and placement data with separate STEP models in Blender. [Try the Orbit example](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Orbit.md#rotate-the-board) to export a bare board as an interactive 3D model and check its Gerber and drill files.

## Installation and first query

Use the matching SDK and Cruncher wheels from a single
[GitHub Release](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#install-from-github-releases) or install from source below.
Cruncher 0.5.3 requires SDK `>=0.5.3,<0.6`. Run `ecr --build-info` to see the managed channel and Main commit.
Use a Python 3.12 environment. The SDK films extra
enables manufacturing film readback. Offline commands work without Rust
or an open editor.

```sh
ecr version
```

For a source installation, run the following at the
[repository root](https://github.com/chihosin/easyeda-powertoys/blob/main/README.md). See [contributing](https://github.com/chihosin/easyeda-powertoys/blob/main/CONTRIBUTING.md)
for the development tools. Later examples assume an activated environment.

```sh
uv sync --locked --python 3.12 --all-packages --all-extras
. .venv/bin/activate
easyeda-cruncher version
ecr --build-info
```

`ecr`, `easyeda-cruncher` and `python -m easyeda_cruncher` share an entry point. `version`, `-V` and `--version` show workflow, SDK and Python versions and format support. `--build-info` returns JSON with `null` for missing optional library versions. When using wheels, install both workflow and SDK in one environment. The SDK command `easyeda-powertoys` has its own help and version.

Use [Wavenumber parts](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/skills/easyeda-powertoys/references/parts.md) to import a raw EasyEDA response with `ecr parts fetch`. Compare the snapshot with a selected device, saved Pro geometry and a verified model reference using `ecr parts compare`. Both commands leave the project unchanged.

Use [official drafts and diagnostics](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/skills/easyeda-powertoys/references/official.md) for the optional `ecr official draft` and `ecr official diagnose` commands. They run a pinned external checkout with Node and retain raw reports. A completed run can contain errors. No command in this group opens or saves a project in Pro.

Set `PROJECT` to the saved `.eprj3` manifest path. Preserve adjacent PCB, configuration, sheet and resource files. Run examples outside the project and use fresh output names each time. Substitute real references and net names from the project.

```sh
ecr native-index --path "$PROJECT"
ecr native-index --path "$PROJECT" --board "$BOARD" --net GND
```

The first command lists `boards` and the entire directory's `sha256`. Assign the target Board's `uuid` to `BOARD` and the original digest to `SHA`. Select a board for multiboard net queries. The second command returns pins, net settings and matching copper records. Perform a separate [native check](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/native.md) for copper connectivity.

Python `native-index --out FILE` also publishes stdout JSON to a fresh file. The parent must exist and support hard links. On a name collision, keep the original and retry with another name.

## Find commands by task

| Task | Commands and entry points |
| --- | --- |
| Create projects and verify sheet instances and pins | [project and sch](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/Schematic.md) |
| Inspect rules, move references and check properties and ratsnest visibility | [pcb and native-display](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/PCB.md) |
| Check model portability, extract or relink local libraries | [health and project-lib](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/Library.md) |
| Compare assembly plans and export purchase lists and placement coordinates | [variant, bom, pnp and jlc](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/Assembly.md) |
| Draw multilayer boards and assembly illustrations | [pcb-svg and toon](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/PCB-SVG.md) |
| Generate markers, write copies and clean up using run records | [vdoc and pcb clean](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/Virtual.md) |
| Review by net and package sources and assets | [design and megamaid](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/Design.md) |
| Bind sessions, inspect selections and locate components | [desktop, daemon and plugin](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/Desktop.md) |
| Generate independent artwork, capture Pro output and deliver files | [fab, native-fab and export](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Fabrication.md) |
| Create 3D assemblies, previews and fixtures | [step, glb and pcb-layer-step](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/SOLID.md) |

## Runtime conventions

Python usually writes one JSON object to stdout. Success returns 0. Project, file and workstation errors usually return 1. Read `error.code` and `error.message`. `health --fail-on-issues` also returns 1 for findings while providing the report. Argument errors return 2 with help on stderr. Place one global logging option from `--quiet`, `--verbose` or `--log-level` before the subcommand.

Standalone Rust program `easyeda-cruncher-cli` provides offline indexing, ratsnest display copies, tables, drawings, manufacturing, 3D and review commands. Verify the installed version with `easyeda-cruncher-cli --help`. Python handles desktop sessions, `--live`, native readback and library relinking. Managed sessions verify only the saved copy and current PCB. Choose a fresh directory for every project change.
