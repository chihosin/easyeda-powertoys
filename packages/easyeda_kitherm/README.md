# EasyEDA to KiTherm

Use a saved EasyEDA Pro folder project as input to [KiTherm](https://github.com/samerps/KiTherm). Conversion is read-only. No KiCad installation, EasyEDA desktop session or CAD round trip is required. Keep the manifest, PCB and embedded definitions together. Unsaved edits are invisible.

## What does a simulation show?

![Simcom A7680C Shield steady-state temperature maps for 5 V header and USB-C power at equal heat load](https://raw.githubusercontent.com/chihosin/easyeda-powertoys/main/docs/images/a7680c-shield-thermal.png)

In the [Simcom A7680C Shield study](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#where-does-the-heat-go), the simulated hotspot moves from regulator U1 to diode D10 when the supply changes from the header to USB-C. Both cases dissipate 3 W. The study used a custom voxel model with explicit component losses and package geometry.

To run your own comparison, follow the [Orbit mesh example](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Orbit.md#which-part-gets-hottest). The [second run](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Orbit.md#what-if-the-hot-channels-are-farther-apart) switches the active channels on the same synthetic board.

## Install and inspect

The distribution includes a private copy of the KiTherm 0.4.0 board reader,
project format and steady-state solver code. It uses the SDK design extra
and NumPy for conversion. No Git client or separate KiTherm installation is
required. Existing installations of upstream KiTherm keep their commands
and top-level Python modules.

Use the SDK and KiTherm wheels from a single
[GitHub Release](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#install-from-github-releases) or install from source below. For conversion, install the SDK and
adapter wheels together. Cruncher is optional. Use the adapter's `[solver]`
extra for steady-state analysis. Python 3.12 is the reference version.

For local development use the repository root. Omit `--extra solver` for
conversion only.

```sh
uv sync --locked --inexact --python 3.12 --package easyeda-kitherm --extra solver
. .venv/bin/activate
easyeda-kitherm --help
```

Read an in-memory board. Its path is a logical snapshot name. Use export_project
for a portable interchange with an upstream KiTherm installation. The board
class belongs to the private copy, so code relying on upstream class identity
should reopen the exported snapshot in its own environment.

```python
from os import environ
from easyeda_kitherm import load_board

board = load_board(environ["MANIFEST"])
print(board.size, board.copper_layers(), board.warnings)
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

## Solve during export

The `solver` extra installs SciPy and Gmsh 4. The mesh method uses Gmsh
and KiTherm's finite-element assembly with SciPy's direct solver. The
voxel method uses Metal on supported Apple GPUs. Neither method downloads
tools. Gmsh needs its platform libraries, including libGLU on Linux.
Allow sufficient memory for dense copper and fine grids.

```sh
easyeda-kitherm "$MANIFEST" --out "$OUT" --power U1=0.25 --ambient-c 22 --h 8 --solve mesh
```

Choose `--solve voxel` for Metal. In Python, pass `solve="mesh"` or
`solve="voxel"` to export_project. Without this option export only converts.
Each run needs a new OUT. The solver runs on the staged copy before publication.
A missing dependency, failed solve or rejected result leaves no output directory.

The CLI adds a `results` path on success. Open thermal_sim/baseline/results.json
to review the heat input, heat out, energy error, per-source temperatures
and notes. The `vtu` field is relative to that file. The conversion report
records the upstream revision and the results digest. Keep the full directory
together. Use upstream KiTherm separately for the browser UI, custom studies,
airflow or other solver engines.

## Interpretation limits

- Dimensions are document millimeters with Y down. Inner copper names follow physical stack order. The SDK discretizes arcs. Filled regions retain islands and holes. The built-in reader approximates curved shapes and trace ends.
- The model uses SDK land shapes. Check rounded rectangles and unequal ellipse axes against the fabrication films. Pro can interpret these dimensions differently during film generation.
- The board outline includes non-plated mounting holes so the solver removes the dielectric. The adapter rejects unplated holes with remaining pad copper. KiTherm can omit isolated internal via lands during meshing.
- Through vias and centered round drills are supported. Plated slots fail by default. With --approximate-slots (approximate_slots=True), each centered plated slot becomes a round drill of its smaller dimension, following KiTherm's convention. Each substitution is reported. It changes hole area and barrel conduction. Offset drills, blind or buried vias, missing via lands and differing per-layer pad shapes are unsupported.
- Mask openings use SDK pad expansions only. Vias are treated as tented. Review manual windows, mask thickness and finish separately. Body extents use the envelope of solderable pads on the mounting side. No STEP solids, die geometry or enclosure are imported.
- The adapter checks the PCB DNP attribute. It retains the copper and rejects power assignments to those parts. Verify the fitted assembly separately when using schematic or external variants. Each heat source needs a mounting-side contact and a unique KiTherm group name after punctuation replacement.
- The initial boundary uses one convection coefficient on all exposed surfaces. Check material conductivities, plating, solder, body size, contact, airflow and cooling before interpreting temperatures. Compare against measured temperatures for critical decisions.

## License

The combined distribution is GPL-3.0-or-later. Each wheel includes the
GPL text, preserved MIT notice and NOTICE.md. The matching source archive
includes the Python sources and build configuration. See the
[upstream license](https://github.com/samerps/KiTherm/blob/703e35d70eb451b2c277362a7f7b1965debdd50a/LICENSE)
and [third-party inventory](https://github.com/samerps/KiTherm/blob/703e35d70eb451b2c277362a7f7b1965debdd50a/THIRD_PARTY.md).
The package excludes SPARTA, third-party binaries, web assets and example boards.
