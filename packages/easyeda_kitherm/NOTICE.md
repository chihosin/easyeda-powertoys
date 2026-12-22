# EasyEDA KiTherm distribution

This combined work is distributed under GPL-3.0-or-later, without warranty.
See LICENSE for the GNU GPL version 3 and LICENSE-MIT for the preserved MIT
copyright, permission and warranty notices of the adapter. The separately
distributed EasyEDA PowerToys SDK retains its own license.

The private package easyeda_kitherm._vendor.kitherm contains selected Python
sources from [KiTherm 0.4.0](https://github.com/samerps/KiTherm/tree/703e35d70eb451b2c277362a7f7b1965debdd50a)
by samerps and contributors, licensed under GPL-3.0-or-later. Upstream commit
`703e35d70eb451b2c277362a7f7b1965debdd50a` is the source for both the modules
and the verbatim license. This independent distribution is maintained by
EasyEDA PowerToys.

On 2026-12-22 EasyEDA PowerToys placed the board reader, project and mask
code and the steady-state mesh and voxel modules in a private namespace.
In model.py and via_cell.py we import the installed Gmsh directly. The model
records the portable board filename. In elmer.py
we select SciPy directly, omit discovery of SPARTA, Git and user settings,
and skip forced-air imports for fixed convection. The adapter uses local
imports, records the upstream revision and runs solves on fresh exports.
The remaining upstream files in that namespace are unmodified.

The corresponding source distribution for each wheel includes the complete
shipped Python sources, tests, build metadata and notices. Extract it and
run `uv build --no-sources` in its root to rebuild. The upstream browser UI,
example boards, third-party models, downloads and external solver binaries
are excluded. NumPy and the optional SciPy and Gmsh are installed separately.
