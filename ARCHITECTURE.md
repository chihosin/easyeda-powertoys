# Project data flow

Maintain the SDK and workflows against [real PCB tasks](CONTRIBUTING.md#pcb-maintenance). The [completed migration](engineering/plans/completed/technical-positioning/README.md) records the design decisions, verification results and limits of both optional integrations.

EasyEDAProject records the source. EasyEDADesign binds boards, sheets, nets and candidate changes. EasyEDAPcb resolves footprints and conductors on that candidate. Native verification creates a new directory. Bind the directory digest, session and films after an independent reopen. See [public objects and verification](src/py/easyeda_powertoys/skills/easyeda-powertoys/references/sdk.md).

## Reading, editing and verification

A folder project contains a manifest and related files. Python [Project](src/py/easyeda_powertoys/eprj3.py) hashes the directory, then parses documents and records in source order. The index preserves record locations, duplicate definitions and instance paths. Queries read saved state. The native client maintains its own session and editor state.

The [connectivity graph](src/py/easyeda_powertoys/schematic_graph.py) handles sheets, reused instances and pin groups. The [copper model](src/py/easyeda_powertoys/copper.py) covers pads, tracks, vias and saved fills. Check schematic grouping and physical connectivity separately against Pro readback. Project scripts choose candidates and scoring rules. The SDK supplies coordinates, geometry and evidence.

Bind edits to a baseline digest, preview actions and write a separate copy. Preserve unknown records and fields outside the authorized scope. [Client](src/py/easyeda_powertoys/client.py) and [Bridge](src/py/easyeda_powertoys/bridge) manage Pro interactions. The PCB binding checks launch identity against the current source. Other unsaved sheets remain unverified. Reopen in Pro before accepting native results.

## Entry points

| Entry point | Responsibility | Runtime |
|---|---|---|
| [easyeda-powertoys](src/py/easyeda_powertoys/_cli.py) | Project access, design primitives, native operations and evidence | Base Python install for saved projects. Pro for native operations |
| [ecr](packages/easyeda_cruncher/src/py/easyeda_cruncher/_cli.py) | Project workflows, review, assembly, rendering, export and verification | SDK only, no Rust executable required |
| [ecr parts](packages/easyeda_cruncher/src/py/easyeda_cruncher/parts.py) | Capture raw supplier responses and compare pins, pads and model evidence against one saved DEVICE | Separate Wavenumber Python environment for acquisition. Comparison uses the SDK and local files |
| [ecr official](packages/easyeda_cruncher/src/py/easyeda_cruncher/official.py) | Optional offline draft generation and advisory diagnostics on copies | SDK, Git, Node and a pinned external checkout. Pro only for requested format checks |
| [easyeda-openems](packages/easyeda_openems/README.md) | Physical copper extraction, solver execution and offline reports | MIT adapter. A registered or explicitly selected external Python interpreter runs its self-contained worker with native openEMS and CSXCAD bindings |
| [easyeda-kitherm](packages/easyeda_kitherm/README.md) | Convert SDK copper and component data into portable thermal projects and optionally solve before publication | Independent GPL-3.0-or-later package with private KiTherm modules, SDK design extra and NumPy. The solver extra supplies SciPy and Gmsh |
| [easyeda-cruncher-cli](src/rs/cli/src/main.rs) | Offline indexing, assembly, fabrication, drawings and 3D export | Standalone release binary without Python or Pro |

Rust [contracts](src/rs/contracts) imports generated transport types. [core](src/rs/core) parses files and builds the source model and project index. [text](src/rs/text) handles glyphs and strokes. [fab](src/rs/fab) builds fabrication views, graphics and files. [svg](src/rs/svg) produces vector drawings. [cli](src/rs/cli) handles arguments, file publication and command lifecycle. Font tables and viewer HTML are compiled in. The SDK is unnecessary at runtime.

## Contracts and evidence

TypeSpec defines [index v1](contracts/README.md). Review packages, variants and fabrication receipts have separate schemas and versions. A production package binds the design digest, native check digest, actual exports and assembly choices. Digests establish file identity. Parse geometry, layer order, holes, references and mounting sides independently. Compute pre-drill geometry and post-drill conductive area separately.

[Wheel tests](tests/wheel.sh), [downstream tests](packages/easyeda_cruncher/tests/wheel.sh) and [cross-product comparisons](packages/easyeda_cruncher/tests/product_parity.py) cover different boundaries. Even when both implementations agree, read outputs independently or compare against the host. See [contributing](CONTRIBUTING.md).
