# EasyEDA Monkey

Read schematics, PCBs and library definitions from EasyEDA Pro folder projects. Check connectivity, placement and fabrication data, then verify edits on separate copies. Offline analysis starts with a saved `.eprj3` manifest. Keep the entire project directory together.

| Task | Start here |
|---|---|
| Read or edit projects in Python and write AI-assisted design scripts | [SDK and design iteration](docs/NativeDesign.md) · [Local placement, routing and pours](src/py/easyeda_monkey/skills/easyeda-monkey/references/planning.md) · [PCB](docs/PCB.md) · [Schematics](docs/Schematic.md) |
| Inspect projects and produce review, assembly and fabrication files | [Python workflows with ecr](packages/easyeda_cruncher/README.md) · [Fabrication checks](docs/Fabrication.md) |
| Prepare saved boards for thermal analysis | [EasyEDA to KiTherm](packages/easyeda_kitherm/README.md) |
| Run a standalone tool without Python | [Rust CLI](docs/native.md) |
| Control Pro, read selections or check refilled copper | [Desktop sessions](packages/easyeda_cruncher/Desktop.md) · [Bundled Skill](src/py/easyeda_monkey/skills/easyeda-monkey/SKILL.md) |

The [Python SDK support contract](docs/sdk/support.md) describes migration limits. Start with [four runnable recipes](src/py/easyeda_monkey/skills/easyeda-monkey/references/sdk.md) for Python design scripts. Review [compatibility checks](docs/sdk/compatibility.md) before porting older scripts.

## Local installation

Run uv from the repository root to install the SDK, Cruncher, the KiTherm adapter and all workspace extras, including Gerbonara for film readback. The full environment supports Python 3.12 through 3.14. The tested default is 3.12. Python 3.11 can also install the base SDK or workflow wheel. The Python commands work without Rust. The [thermal solver](packages/easyeda_kitherm/README.md#run-the-solver-separately) needs a separate installation.

```sh
uv sync --locked --python 3.12 --all-packages --all-extras
. .venv/bin/activate
easyeda_monkey --version
ecr --build-info
easyeda_monkey skill path
python examples/check_led.py
```

The last command checks the bundled circuit and board constraints without opening an editor. Expect 3 components, 7 pins, 3 nets and locked J1. See [examples](examples/README.md).

## Review a single-board project

Set MANIFEST to the absolute path of a saved manifest. Run these commands outside the project. OUT is a fresh temporary directory. The first query computes the directory digest. The remaining steps inspect the project, generate navigable drawings, export Gerbers and drills, then recalculate from the same inputs for verification.

```sh
OUT="$(mktemp -d)"
easyeda_monkey native-index --path "$MANIFEST" > "$OUT/summary.json"
python -IB contracts/generated/index_v1.py "$OUT/summary.json"
ecr health --path "$MANIFEST"
ecr design --path "$MANIFEST" --out "$OUT/review"
ecr fab --path "$MANIFEST" --out "$OUT/films"
ecr fab --path "$MANIFEST" --out "$OUT/films" --verify
```

For multiple boards, find the Board UUID in the summary and pass `--board` where supported. Independent film generation and Pro verification are separate workflows. Before factory handoff, follow the [production package checks](docs/Fabrication.md) to bind the saved revision, native receipts and assembly plan. Review supplier codes, ERC warnings, hand-soldered parts and unpopulated positions.

## Standalone executable

Build from the root with a Rust 2024 toolchain, version 1.95 or later. Six crates form one standalone executable. The first build fetches locked dependencies. The release binary runs without Python, Node or the editor.

```sh
cargo build --locked --release --bin easyeda-cruncher-cli
target/release/easyeda-cruncher-cli --build-info
target/release/easyeda-cruncher-cli native-index --path "$MANIFEST"
```

## Native operation limits

Use the installed official Pro client and the SDK JavaScript Bridge. Run `easyeda_monkey doctor --native-only` first. Write only to fresh HALF_OFFLINE copies. Verify path, session, board and saved digest before and after each operation. Offline results exclude unsaved changes. Preserve originals and user windows.

- Native production package verification covers two-layer boards. Inner and outer film checks for multilayer through-hole boards cannot qualify blind or buried vias or authorize multilayer production.
- [Assembly variants](docs/Assembly.md) use external configuration. [3D exports](docs/SOLID.md) use bound models. Outlines without models cannot establish assembly clearance. Official model embedding, native variant persistence and standalone plugin installation remain unverified.
- A [saved project index](contracts/README.md) cannot establish continuity. [Physical copper checks](docs/Stackup.md) and native DRC still require electrical testing on actual boards.

[Architecture](ARCHITECTURE.md) · [Contributing](CONTRIBUTING.md) · [Local releases](RELEASING.md) · [License](LICENSE) · [Sources](NOTICE.md)
