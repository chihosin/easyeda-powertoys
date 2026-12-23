# EasyEDA PowerToys

Inspect a saved EasyEDA Pro project, plan PCB changes in Python and check
the result on a separate copy. The SDK includes a Skill for coding agents.
Use it to agree on design rules before placement, protect fixed parts,
route selected nets and review copper, connectivity and fabrication data.

[Quick start](#quick-start) · [Agent setup](#use-with-a-coding-agent) · [Examples](https://github.com/chihosin/easyeda-powertoys/blob/main/examples/README.md) · [Contributing](https://github.com/chihosin/easyeda-powertoys/blob/main/CONTRIBUTING.md) · [Changes](https://github.com/chihosin/easyeda-powertoys/blob/main/CHANGELOG.md)

| Choose a tool | What it does | License |
| --- | --- | --- |
| `easyeda-powertoys` | Python SDK, offline index, design tools, Pro bridge and bundled Skill | [MIT](https://github.com/chihosin/easyeda-powertoys/blob/main/LICENSE) |
| `easyeda-cruncher` (`ecr`) | Review drawings, assembly tables, manufacturing files and desktop workflows | [MIT](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/LICENSE) |
| `easyeda-kitherm` | Convert saved copper into a thermal model. Add `[solver]` to solve it | [GPL-3.0-or-later](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_kitherm/NOTICE.md) |
| `easyeda-cruncher-cli` | Standalone Rust executable for offline inspection and export | [MIT](https://github.com/chihosin/easyeda-powertoys/blob/main/LICENSE) |

Keep the entire folder containing the `.eprj3` manifest together.
Offline commands see the last saved state. Native checks and writeback
need the EasyEDA Pro desktop client. Work on fresh HALF_OFFLINE copies.
This independent project does not ship the editor or customer designs.

## Quick start

The first release candidate pairs the SDK and Cruncher `0.5.0rc1` with
optional KiTherm `0.1.0rc1`. Use Python 3.12, [uv](https://docs.astral.sh/uv/)
and Bash in a fresh directory. For a checkout, see [local installation](#local-installation).

### Test the candidate from TestPyPI

Download the two matching wheels without dependencies. Install them together
so third-party packages come from your normal package index. The commands
below use the test index only for the named candidates.

```sh
uv venv --python 3.12 --seed .venv
. .venv/bin/activate
python -m pip download --no-deps --only-binary=:all: --dest wheels \
    --index-url https://test.pypi.org/simple/ \
    'easyeda-powertoys==0.5.0rc1' 'easyeda-cruncher==0.5.0rc1'
uv pip install 'wheels/easyeda_powertoys-0.5.0rc1-py3-none-any.whl[design,solid,films,typeface]' \
    wheels/easyeda_cruncher-0.5.0rc1-py3-none-any.whl
easyeda-powertoys --version
ecr version
```

For thermal conversion, run the following in the same environment. Append
`[solver]` to the quoted wheel path to include the optional solver.

```sh
python -m pip download --no-deps --only-binary=:all: --dest wheels \
    --index-url https://test.pypi.org/simple/ 'easyeda-kitherm==0.1.0rc1'
uv pip install 'wheels/easyeda_kitherm-0.1.0rc1-py3-none-any.whl'
easyeda-kitherm --help
```

See the [thermal guide](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_kitherm/README.md) for the
conversion-only install, optional solver libraries and platform limits.

### Inspect a board without opening the editor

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

### Use with a coding agent

```sh
easyeda-powertoys skill path
```

The command prints the installed SKILL.md. Link its **parent directory**
into the agent's skills directory so the references stay together. For
Codex, keep the environment in a stable location and run the following
once. Inspect any existing link before changing it.

```sh
skill_dir="$(dirname "$(easyeda-powertoys skill path)")"
mkdir -p "$HOME/.codex/skills"
target="$HOME/.codex/skills/easyeda-powertoys"
if [ ! -e "$target" ] && [ ! -L "$target" ]; then
    ln -s "$skill_dir" "$target"
fi
```

Start a new agent session with the environment available. Try this request
after setting MANIFEST.

> Use $easyeda-powertoys to inspect the saved board at MANIFEST. Report its
> layers, available copper evidence and unconnected nets. List any checks
> that need Pro. Show me the layout rules and fixed components to confirm
> before placement. Keep this review read-only.

## Local installation

Clone the [repository](https://github.com/chihosin/easyeda-powertoys) and
run these commands from the root. No real board or editor is needed.
The example cross-checks three LED circuit components, seven pins and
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

## Guides

| Task | Start here |
|---|---|
| Read or edit projects in Python and write AI-assisted design scripts | [SDK and design iteration](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/NativeDesign.md) · [Local placement, routing and pours](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/skills/easyeda-powertoys/references/planning.md) · [PCB](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/PCB.md) · [Schematics](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Schematic.md) |
| Inspect projects and produce review, assembly and fabrication files | [Python workflows with ecr](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/README.md) · [Fabrication checks](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Fabrication.md) |
| Prepare saved boards for thermal analysis | [EasyEDA to KiTherm](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_kitherm/README.md) |
| Run a standalone tool without Python | [Rust CLI](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/native.md) |
| Acquire a supplier part and verify the selected device | [Wavenumber import and comparison](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/skills/easyeda-powertoys/references/parts.md) |
| Generate a new draft or run the official Skill on a saved copy | [Optional Cruncher commands](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/skills/easyeda-powertoys/references/official.md) |
| Control Pro, read selections or check refilled copper | [Desktop sessions](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/Desktop.md) · [Bundled Skill](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/skills/easyeda-powertoys/SKILL.md) |

The [Python SDK support contract](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/sdk/support.md) describes migration limits. Start with [four runnable recipes](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/skills/easyeda-powertoys/references/sdk.md) for Python design scripts. Review [compatibility checks](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/sdk/compatibility.md) before porting older scripts.

## Review a single-board project

Set MANIFEST to the absolute path of a saved manifest. Run these commands outside the project. OUT is a fresh temporary directory. The first query computes the directory digest. The remaining steps inspect the project, generate navigable drawings, export Gerbers and drills, then recalculate from the same inputs for verification.

```sh
OUT="$(mktemp -d)"
easyeda-powertoys native-index --path "$MANIFEST" > "$OUT/summary.json"
ecr health --path "$MANIFEST"
ecr design --path "$MANIFEST" --out "$OUT/review"
ecr fab --path "$MANIFEST" --out "$OUT/films"
ecr fab --path "$MANIFEST" --out "$OUT/films" --verify
```

For multiple boards, find the Board UUID in the summary and pass `--board` where supported. Independent film generation and Pro verification are separate workflows. Before factory handoff, follow the [production package checks](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Fabrication.md) to bind the saved revision, native receipts and assembly plan. Review supplier codes, ERC warnings, hand-soldered parts and unpopulated positions.

## Standalone executable

Build from the root with a Rust 2024 toolchain, version 1.95 or later. Six crates form one standalone executable. The first build fetches locked dependencies. The release binary runs without Python, Node or the editor.

```sh
cargo build --locked --release --bin easyeda-cruncher-cli
target/release/easyeda-cruncher-cli --build-info
target/release/easyeda-cruncher-cli native-index --path "$MANIFEST"
```

## Native operation limits

Use the installed official Pro client and the SDK JavaScript Bridge. Run `easyeda-powertoys doctor --native-only` first. Write only to fresh HALF_OFFLINE copies. Verify path, session, board and saved digest before and after each operation. Offline results exclude unsaved changes. Preserve originals and user windows.

- Native production package verification covers two-layer boards. Inner and outer film checks for multilayer through-hole boards cannot qualify blind or buried vias or authorize multilayer production.
- [Assembly variants](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Assembly.md) use external configuration. [3D exports](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/SOLID.md) use bound models. Outlines without models cannot establish assembly clearance. Official model embedding, native variant persistence and standalone plugin installation remain unverified.
- A [saved project index](https://github.com/chihosin/easyeda-powertoys/blob/main/contracts/README.md) cannot establish continuity. [Physical copper checks](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Stackup.md) and native DRC still require electrical testing on actual boards.

## Migrating existing scripts

Change imports such as `from easyeda_monkey import EasyEDADesign` to `from easyeda_powertoys import EasyEDADesign`. Run `easyeda-powertoys` or `python -m easyeda_powertoys`. The Skill ID is `easyeda-powertoys`. Point the agent's Skill link at the directory containing the file reported by `easyeda-powertoys skill path`. Keep the old wheel in a separate environment for scripts awaiting migration. Rebuild virtual environments after moving a checkout.

Existing JSON schema IDs and the manifest key `easyeda_monkey.boards` stay unchanged. New desktop receipts default to the platform's `easyeda_powertoys` state directory. Leave old receipts in place and use the original installation to finish any open sessions. Set `EASYEDA_POWERTOYS_STATE_DIR` to override the location. The legacy `EASYEDA_MONKEY_STATE_DIR` override is also accepted. If both are set they must resolve to the same directory.

## Project information

See the [architecture](https://github.com/chihosin/easyeda-powertoys/blob/main/ARCHITECTURE.md), [release checks](https://github.com/chihosin/easyeda-powertoys/blob/main/RELEASING.md),
[third-party notices](https://github.com/chihosin/easyeda-powertoys/blob/main/NOTICE.md), [security reporting policy](https://github.com/chihosin/easyeda-powertoys/blob/main/SECURITY.md)
and [code of conduct](https://github.com/chihosin/easyeda-powertoys/blob/main/CODE_OF_CONDUCT.md). Wavenumber's
[easyeda-monkey](https://pypi.org/project/easyeda-monkey/) is a separate parser.
