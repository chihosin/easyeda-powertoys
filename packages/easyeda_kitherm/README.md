# EasyEDA to KiTherm

Use a saved EasyEDA Pro folder project as input to [KiTherm](https://github.com/samerps/KiTherm). Conversion is read-only. No KiCad installation, EasyEDA desktop session or CAD round trip is required. Keep the manifest, PCB and embedded definitions together. Unsaved edits are invisible.

## Install and inspect

Run at the repository root with Python 3.12 and uv. The workspace pins KiTherm 0.4.0 from Git. The adapter also supports 0.3.0. Its wheel declares ordinary dependencies on the SDK with the design extra and KiTherm. Install the matching SDK and KiTherm alongside the adapter when working outside this workspace.

```sh
uv sync --locked --inexact --python 3.12 --package easyeda-kitherm
. .venv/bin/activate
easyeda-kitherm --help
```

Read a KiTherm Board in memory. Its path is a logical snapshot name. Call export_project when a KiTherm tool needs to reopen files.

```python
from os import environ
from easyeda_kitherm import load_board
from kitherm.kicad import summary

board = load_board(environ["MANIFEST"])
print(summary(board), board.warnings)
```

## Create an analysis directory

Set MANIFEST to an absolute .eprj3 path and OUT to a new directory under an existing parent outside the project. Replace the example reference, dissipated power in watts, ambient temperature in degrees Celsius and fixed external convection coefficient in W/(m² K) with values for the operating case. Repeat --power for additional sources. Input power to a regulator is generally different from its heat loss.

```sh
easyeda-kitherm "$MANIFEST" --out "$OUT" --power U1=0.25 --ambient-c 22 --h 8
```

The Python equivalent returns the new project path.

```python
from os import environ
from easyeda_kitherm import export_project

config = export_project(
    environ["MANIFEST"], environ["OUT"], power={"U1": 0.25}, ambient_c=22, h=8
)
```

Use `--board UUID` (`board=`) for multi-board projects. By default, the SDK reads saved pour caches, which can be stale. For a single board prefer `--check FILE` (`check=`) with the full native-check/2 receipt for the same independently reopened project. The SDK checks source identity and actual pours. Missing fills, failed checks and incomplete stacks block export. Review any remaining warnings.

- board.thermal.json contains the heat sources, convection conditions and KiTherm defaults for materials and package bodies. Open this file in KiTherm.
- board.kicad_pcb is an analysis snapshot for KiTherm's built-in copper and mask readers only. Keep copper_source set to builtin. Never edit, refill or fabricate from this partial representation.
- conversion.json records versions, source digest, Board and PCB UUIDs, copper evidence, the native receipt seal when supplied, counts, warnings and initial output hashes. Review before solving. Move all files together. Export again after any change to the PCB.

The adapter reopens the snapshot and verifies the mapped board, mask apertures and thermal settings before publishing. The CLI writes JSON paths on success and returns 1 on conversion failure or 2 for invalid command syntax. Existing destinations are never replaced. KiTherm's reader retains escape sequences, so export rejects quotes, backslashes and control characters in snapshot strings.

## Run the solver separately

Use a KiTherm installation with solver dependencies. Conversion alone does not install Gmsh, SPARTA or SciPy. For example, create a dedicated solver environment with KiTherm's all extra. Check local tool availability before solving. KiTherm may download missing components.

```sh
uv venv --python 3.12 "$SOLVER"
uv pip install --python "$SOLVER/bin/python" "kitherm[all] @ git+https://github.com/samerps/KiTherm.git@703e35d70eb451b2c277362a7f7b1965debdd50a"
"$SOLVER/bin/kitherm" check "$OUT/board.thermal.json"
"$SOLVER/bin/kitherm" run "$OUT/board.thermal.json" --json
```

## Interpretation limits

- Dimensions are document millimeters with Y down. Inner copper names follow physical stack order. The SDK discretizes arcs. Filled regions retain islands and holes. The built-in reader approximates curved shapes and trace ends.
- The model uses SDK land shapes. Check rounded rectangles and unequal ellipse axes against the fabrication films. Pro can interpret these dimensions differently during film generation.
- The board outline includes non-plated mounting holes so the solver removes the dielectric. The adapter rejects unplated holes with remaining pad copper. KiTherm can omit isolated internal via lands during meshing.
- Through vias and centered round drills are supported. Plated slots fail by default. With --approximate-slots (approximate_slots=True), each centered plated slot becomes a round drill of its smaller dimension, following KiTherm's convention. Each substitution is reported. It changes hole area and barrel conduction. Offset drills, blind or buried vias, missing via lands and differing per-layer pad shapes are unsupported.
- Mask openings use SDK pad expansions only. Vias are treated as tented. Review manual windows, mask thickness and finish separately. Body extents use the envelope of solderable pads on the mounting side. No STEP solids, die geometry or enclosure are imported.
- The adapter checks the PCB DNP attribute. It retains the copper and rejects power assignments to those parts. Verify the fitted assembly separately when using schematic or external variants. Each heat source needs a mounting-side contact and a unique KiTherm group name after punctuation replacement.
- The initial boundary uses one convection coefficient on all exposed surfaces. Check material conductivities, plating, solder, body size, contact, airflow and cooling before interpreting temperatures. Compare against measured temperatures for critical decisions.
- The adapter ships independently of KiTherm. See the upstream [license](https://github.com/samerps/KiTherm/blob/main/LICENSE) and solver terms before redistribution.
