# Getting started

[Documentation](README.md) · [Orbit walkthrough](Orbit.md) · [Project home](../README.md)

Choose a starting point.

- **Explore a finished layout.** Follow the [Simcom A7680C Shield case study](Simcom-A7680C-Shield.md) from schematic to RF, USB and thermal analysis.
- **Try a project without an editor.** Run [Orbit](../README.md#quick-start) with a source checkout.
- **Use your own board.** Install the [Python tools from source or GitHub Releases](#install-from-github-releases) and [read a saved project](#inspect-a-board-without-opening-the-editor).
- **Contribute or run all examples.** Set up the [local workspace](#local-installation).
- **Use a coding agent.** Install the SDK first, then [link the Skill](#use-with-a-coding-agent).
- **Work without Python.** Build the [standalone executable](#standalone-executable).

| Choose a tool | What it does | License |
| --- | --- | --- |
| `easyeda-powertoys` | Python SDK, offline index, design tools, Pro bridge and bundled Skill | [MIT](../LICENSE) |
| `easyeda-cruncher` (`ecr`) | Review drawings, assembly tables, manufacturing files and desktop workflows | [MIT](../packages/easyeda_cruncher/LICENSE) |
| `easyeda-openems` | [Experimental transmission-line and field analysis](../packages/easyeda_openems/README.md) from a wheel or checkout. Install openEMS separately | [MIT](../packages/easyeda_openems/LICENSE) |
| `easyeda-kitherm` | Convert saved copper into a thermal model. Add `[solver]` to solve it | [GPL-3.0-or-later](../packages/easyeda_kitherm/NOTICE.md) |
| `easyeda-cruncher-cli` | Standalone Rust executable for offline inspection and export | [MIT](../LICENSE) |

## Install from GitHub Releases

**Until a release with all four wheels is published, use the [local installation](#local-installation).** The v0.5.0rc2 checkout pairs SDK and Cruncher `0.5.0rc2` with KiTherm `0.1.0rc2` and openEMS `0.1.0rc1`. The earlier TestPyPI candidate lacks the openEMS adapter. New uploads to both Python indexes are paused.

Choose one version from [GitHub Releases](https://github.com/chihosin/easyeda-powertoys/releases). Its notes include commands with exact filenames. For a manual download, save the four wheels, four source distributions, Linux CLI archive and `SHA256SUMS` in an empty directory. GitHub's automatic source archives are separate. Open Bash there and stop if any checksum fails.

```sh
shasum -a 256 -c SHA256SUMS
```

Use Python 3.12 and [uv](https://docs.astral.sh/uv/). Install the local SDK and Cruncher wheels together. Third-party dependencies still come from your normal Python index.

```sh
uv venv --python 3.12 .venv
. .venv/bin/activate
sdk=(./easyeda_powertoys-*.whl)
uv pip install "${sdk[0]}[design,solid,films,typeface]" ./easyeda_cruncher-*.whl
easyeda-powertoys --version
ecr version
```

For [thermal analysis](../packages/easyeda_kitherm/README.md), install KiTherm in the same environment. Omit `[solver]` for conversion only.

```sh
thermal=(./easyeda_kitherm-*.whl)
uv pip install "${thermal[0]}[solver]"
easyeda-kitherm --help
```

For [electromagnetic analysis](../packages/easyeda_openems/README.md#try-a-reference-line), install the adapter. Solving requires a separate openEMS installation.

```sh
uv pip install ./easyeda_openems-*.whl
easyeda-openems --help
uv pip check
```

## Local installation

Clone the [repository](https://github.com/chihosin/easyeda-powertoys) and
run these commands from the root. No real board or editor is needed.
The LED example cross-checks three LED circuit components, seven pins and
three nets against the PCB constraints. J1 must stay locked.

```sh
uv sync --locked --python 3.12 --all-packages --all-extras
. .venv/bin/activate
python examples/check_led.py
```

The full workspace including Gerbonara film readback supports Python
3.12–3.14. Python 3.11 can install the base SDK and workflow packages.
The full sync includes SciPy and Gmsh. On Linux the Gmsh runtime may
need libGLU. The Python tools do not require a Rust installation.

## Inspect a board without opening the editor

Keep the entire folder containing the `.eprj3` manifest together.
Offline commands see the last saved state. Native checks and writeback
need the EasyEDA Pro desktop client. Work on fresh HALF_OFFLINE copies.
This independent project does not ship the editor or customer designs.

Set `MANIFEST` to the absolute path to the saved manifest. Run from outside
its folder. This reads the complete directory and prints the digest and
available boards. Record the digest before making a copy.

```sh
export MANIFEST="/path/to/project/board.eprj3"
easyeda-powertoys native-index --path "$MANIFEST"
```

The same inspection from Python uses only the base SDK.

```python
import os
from easyeda_powertoys import Project

project = Project.read(os.environ["MANIFEST"])
print(project.digest)
for board in project.boards.values():
    print(board.uuid)
```

## Review a single-board project

Set MANIFEST to the absolute path of a saved manifest. Use a project with linked schematics and run these commands outside its folder. OUT is a fresh temporary directory. The first query computes the directory digest. The remaining steps inspect the project, generate navigable drawings, export Gerbers and drills, then recalculate from the same inputs for verification.

```sh
OUT="$(mktemp -d)"
easyeda-powertoys native-index --path "$MANIFEST" > "$OUT/summary.json"
ecr health --path "$MANIFEST"
ecr design --path "$MANIFEST" --out "$OUT/review"
ecr fab --path "$MANIFEST" --out "$OUT/films"
ecr fab --path "$MANIFEST" --out "$OUT/films" --verify
```

For multiple boards, find the Board UUID in the summary and pass `--board` where supported. Independent film generation and Pro verification are separate workflows. Before factory handoff, follow the [production package checks](Fabrication.md) to bind the saved revision, native receipts and assembly plan. Review supplier codes, ERC warnings, hand-soldered parts and unpopulated positions.

## Use with a coding agent

```sh
easyeda-powertoys skill path
```

The command prints JSON containing the path to the installed SKILL.md. Link its **parent directory**
into the agent's skills directory so the references stay together. For
Codex, keep the environment in a stable location and run the following
once. Inspect any existing link before changing it.

```sh
skill_dir="$(python -c 'from easyeda_powertoys import skill_path; print(skill_path().parent)')"
mkdir -p "$HOME/.codex/skills"
target="$HOME/.codex/skills/easyeda-powertoys"
if [ ! -e "$target" ] && [ ! -L "$target" ]; then
    ln -s "$skill_dir" "$target"
fi
```

Use the same Python environment for the SDK and CLI. Start a new agent session with the environment available. Try this request
after setting MANIFEST.

> Use `$easyeda-powertoys` to inspect the saved project at `$MANIFEST`. Report its
> layers, available copper evidence and unconnected nets. List any checks
> that need Pro. Show me the layout rules and fixed components to confirm
> before placement. Keep this review read-only.

## Standalone executable

GitHub Releases include the Linux x86_64 CLI. On Apple silicon, build from source or download the `native-macos-arm64` artifact from a [manual macOS build](../RELEASING.md#optional-macos-build) for the desired commit. The Python tools work independently of this executable.

Build from the repository root with a Rust 2024 toolchain, version 1.95 or later. Six crates form one standalone executable. The first build fetches locked dependencies. The release binary runs without Python, Node or the editor.

```sh
cargo build --locked --release --bin easyeda-cruncher-cli
target/release/easyeda-cruncher-cli --build-info
target/release/easyeda-cruncher-cli native-index --path "$MANIFEST"
```

## Native operation limits

Use the installed official Pro client and the SDK JavaScript Bridge. Run `easyeda-powertoys doctor --native-only` first. Write only to fresh HALF_OFFLINE copies. Verify path, session, board and saved digest before and after each operation. Offline results exclude unsaved changes. Preserve originals and user windows.

- Native production package verification covers two-layer boards. Inner and outer film checks for multilayer through-hole boards cannot qualify blind or buried vias or authorize multilayer production.
- [Assembly variants](Assembly.md) use external configuration. [3D exports](SOLID.md) use bound models. Outlines without models cannot establish assembly clearance. Official model embedding, native variant persistence and standalone plugin installation remain unverified.
- A [saved project index](../contracts/README.md) cannot establish continuity. [Physical copper checks](Stackup.md) and native DRC still require electrical testing on actual boards.

## Migrating existing scripts

Change imports such as `from easyeda_monkey import EasyEDADesign` to `from easyeda_powertoys import EasyEDADesign`. Run `easyeda-powertoys` or `python -m easyeda_powertoys`. The Skill ID is `easyeda-powertoys`. Point the agent's Skill link at the directory containing the file reported by `easyeda-powertoys skill path`. Keep the old wheel in a separate environment for scripts awaiting migration. Rebuild virtual environments after moving a checkout.

Existing JSON schema IDs and the manifest key `easyeda_monkey.boards` stay unchanged. New desktop receipts default to the platform's `easyeda_powertoys` state directory. Leave old receipts in place and use the original installation to finish any open sessions. Set `EASYEDA_POWERTOYS_STATE_DIR` to override the location. The legacy `EASYEDA_MONKEY_STATE_DIR` override is also accepted. If both are set they must resolve to the same directory.

Wavenumber's [easyeda-monkey](https://pypi.org/project/easyeda-monkey/) is a separate parser.
