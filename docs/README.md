# EasyEDA PowerToys documentation

[Project home](../README.md) · [Linux and macOS](GettingStarted.md#linux-and-macos) · [Windows x64](GettingStarted.md#windows-x64) · [Examples](../examples/README.md) · [Contributing](../CONTRIBUTING.md)

[Upgrade or remove the tools](GettingStarted.md#updates-and-removal) · [Set up EasyEDA Pro and openEMS](GettingStarted.md#optional-native-tools) · [Give feedback](GettingStarted.md#give-feedback)

## Start with a result

| I want to… | First step | What I get |
| --- | --- | --- |
| See a four-layer LTE shield | [Explore the Simcom A7680C Shield](Simcom-A7680C-Shield.md) | Assembly renders, copper layers, junction checks and a thermal comparison |
| Inspect an RF feed and USB pair | [Explore the Shield simulations](Simcom-A7680C-Shield.md#rf-feed-and-usb) | Electric field maps, mesh sensitivity and four-port results |
| Try a complete PCB example | [Build Orbit](Orbit.md) | Copper and silkscreen drawings, a 3D viewer and an optional thermal study |
| Check a board I already have | [Inspect the saved folder](GettingStarted.md#inspect-a-board-without-opening-the-editor) | A project digest and board IDs |
| Give a coding agent a task | [Connect the bundled Skill](GettingStarted.md#use-with-a-coding-agent) | A read-only first review |
| Check a circuit before layout | [Run the LED check](../examples/README.md#check-the-led-circuit) | A comparison of pin assignments and layout constraints |

## Design and edit

Start with the [Python design workflow](NativeDesign.md). It explains how to inspect the saved state, create a candidate and review changes before writing a copy.

- [Read schematics](Schematic.md) and [follow nets to PCB pads](../examples/README.md#trace-schematic-terminals-to-board-pads).
- [Inspect footprints and local libraries](Library.md) or [compare a supplier part](../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/parts.md).
- [Reuse layout rules](../examples/README.md#reuse-layout-rules-before-placement), [plan placements and routes](../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/planning.md) and [preview PCB edits](PCB.md).
- [Read the stackup and check copper](Stackup.md). Use [managed desktop sessions](../packages/easyeda_cruncher/Desktop.md) for native refill, DRC and readback on a copy.

## Review and deliver

| Output | Guide |
| --- | --- |
| Drawings, inspection reports and review packages | [Cruncher commands](../packages/easyeda_cruncher/README.md) · [Layer rendering](FabView.md) |
| Component lists, placement and assembly variants | [Assembly](Assembly.md) |
| Gerbers, drills, IPC-2581 and production checks | [Fabrication](Fabrication.md) |
| STEP assemblies, fixtures and interactive GLB models | [3D export](SOLID.md) |
| S-parameters, field maps, differential ports and layout comparisons | [Experimental openEMS adapter](../packages/easyeda_openems/README.md) |
| Thermal models, mesh and voxel solvers | [KiTherm](../packages/easyeda_kitherm/README.md) · [Worked example](Orbit.md#which-part-gets-hottest) |

## Reference

- [Python recipes](../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/sdk.md) · [Supported interfaces](sdk/support.md) · [Compatibility](sdk/compatibility.md) · [Migrate older scripts](GettingStarted.md#migrating-existing-scripts)
- [Standalone Rust CLI](native.md) · [Project index format](../contracts/README.md) · [Optional official draft generation](../src/py/easyeda_powertoys/skills/easyeda-powertoys/references/official.md)
- [Architecture](../ARCHITECTURE.md) · [Desktop acceptance](../tests/desktop/DELIVERY_ACCEPTANCE.md) · [Release procedure](../RELEASING.md) · [Changelog](../CHANGELOG.md)
