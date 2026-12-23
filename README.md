# EasyEDA PowerToys

**Automate PCB design and review for EasyEDA Pro.** Use Python, the command line or a coding agent to trace signals, plan layouts, check routing and generate Gerbers from `.eprj3` projects.

[简体中文](https://github.com/chihosin/easyeda-powertoys/blob/main/README.zh-CN.md) · [Quick start](#quick-start) · [Install](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md) · [Agents](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#use-with-a-coding-agent) · [Docs](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/README.md)

![Simcom A7680C Shield, a four-layer LTE shield with an A7680C modem, USB-C, SIM socket, antenna and Arduino stacking headers](https://raw.githubusercontent.com/chihosin/easyeda-powertoys/main/docs/images/a7680c-shield-hero.png)

[**Simcom A7680C Shield**](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md) · [Routing](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#routing-around-the-antenna) · [RF and USB](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#rf-feed-and-usb) · [Thermals](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#where-does-the-heat-go)

## Install on Linux or macOS

Install the [latest stable release](https://github.com/chihosin/easyeda-powertoys/releases/latest) for your user account. The installer adds the SDK, Cruncher, KiTherm with solver dependencies and the openEMS adapter under `~/.local`. It manages its own Python. EasyEDA Pro and the native openEMS solver are separate.

```sh
curl -fsSL https://github.com/chihosin/easyeda-powertoys/releases/latest/download/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
easyeda-powertoys doctor --install
easyeda-powertoys skill install
```

The last command enables the bundled Skill for Codex. [Manage versions, set PATH or remove the tools](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#managed-installation).

## Quick start

Build **Orbit**, a small synthetic board you can inspect without EasyEDA Pro. The example generates its own project files. Run these commands in Bash with [uv](https://docs.astral.sh/uv/) installed.

```sh
git clone https://github.com/chihosin/easyeda-powertoys.git
cd easyeda-powertoys
OUT="$(mktemp -d)"
uv run --locked --python 3.12 --extra design \
    python examples/orbit.py "$OUT/orbit"
echo "$OUT/orbit"
```

Open **board.svg** and **copper.svg** in the printed directory. The script checks 73 pads, 152 track segments and 33 vias. Expect zero shorts, disconnected nets and open track ends. Continue with [the 3D viewer, fabrication files and thermal simulation](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Orbit.md).

Already have a project? [Install from source or GitHub Releases](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#install-from-github-releases) and [inspect a saved board](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#inspect-a-board-without-opening-the-editor).

## What can I do with my board?

| Task | Try it |
| --- | --- |
| Find where a signal goes | [Follow a schematic net to its physical pads](https://github.com/chihosin/easyeda-powertoys/blob/main/examples/README.md#trace-schematic-terminals-to-board-pads) |
| Change a layout | [Import design rules](https://github.com/chihosin/easyeda-powertoys/blob/main/examples/README.md#reuse-layout-rules-before-placement), lock fixed parts and [preview routing and pours](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/NativeDesign.md) |
| Review a design | [Generate drawings and assembly tables](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/README.md) or [inspect a 3D model](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/SOLID.md) |
| Prepare for fabrication | [Export and verify Gerbers and drill files](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Fabrication.md) |
| Inspect a transmission line | [Run the experimental openEMS adapter](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_openems/README.md) for S-parameters, mixed modes and offline field maps |
| Investigate a hotspot | [Assign power to components and run KiTherm](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_kitherm/README.md) |

Offline tools read the last saved project folder. Use a fresh **HALF_OFFLINE** copy in EasyEDA Pro for native edits, copper refill and DRC. Read the [verification limits](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#native-operation-limits) before manufacturing.

## PCB design for the Simcom A7680C Shield

The shield started with a two-sheet circuit and fixed mechanical constraints. PowerToys helped place the components, route 41 nets and check the copper after refill. Follow the yellow RF feed on the top layer and the blue USB pair on the bottom.

![Simcom A7680C Shield top and mirrored bottom copper. Orange highlights the VBAT and 5 V pours. Blue marks USB and yellow marks RF.](https://raw.githubusercontent.com/chihosin/easyeda-powertoys/main/docs/images/a7680c-shield-routing.png)

A 45° branch on the STATUS net passed the editor's DRC. [See how the centerline check caught it](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#a-junction-that-passed-drc).

## RF and USB

Follow the bright trace from the modem to the matching network. The [experimental openEMS adapter](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_openems/README.md) uses the saved copper and layer stack to show how the electric field changes with frequency.

![Electric field 0.4 mm above the Simcom A7680C Shield at 900 MHz, 1.8 GHz and 2.6 GHz on one relative scale](https://raw.githubusercontent.com/chihosin/easyeda-powertoys/main/docs/images/a7680c-shield-field.png)

The antenna pads are open in this simulation. [Inspect the feed and four-port USB results](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#rf-feed-and-usb) or [try a reference line](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_openems/README.md#try-a-reference-line) without a board of your own.

## Thermal analysis

**Where would you put a temperature probe?** At the same 3 W heat load, the [KiTherm simulation](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#where-does-the-heat-go) predicts a different hotspot for each supply path. With 5 V from the header, regulator U1 reaches 124.3 °C. On USB-C, diode D10 leads at 98.9 °C.

![Two simulated temperature fields at 25 °C ambient. The hotspot moves from the regulator near the antenna to the input diode near USB-C.](https://raw.githubusercontent.com/chihosin/easyeda-powertoys/main/docs/images/a7680c-shield-thermal.png)

The values are simulated package temperatures under sustained transmission. [Review the assumptions](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Simcom-A7680C-Shield.md#where-does-the-heat-go) or [run a thermal example locally](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/Orbit.md#which-part-gets-hottest).

## Work with a coding agent

The Python SDK includes a [Skill](https://github.com/chihosin/easyeda-powertoys/blob/main/src/py/easyeda_powertoys/skills/easyeda-powertoys/SKILL.md) with design and verification instructions. [Connect it to your agent](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/GettingStarted.md#use-with-a-coding-agent), then try a read-only review.

> Follow the USB data pair from the connector to the controller. Show both paths, report their lengths and layer changes, and flag any checks that need EasyEDA Pro. Leave the project unchanged.

## Tools and licenses

The [Python SDK](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/NativeDesign.md), [Cruncher CLI](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_cruncher/README.md) and [standalone Rust CLI](https://github.com/chihosin/easyeda-powertoys/blob/main/docs/native.md) use the [MIT license](https://github.com/chihosin/easyeda-powertoys/blob/main/LICENSE). The [openEMS adapter](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_openems/README.md) is also MIT-licensed and requires a separate solver installation for simulation. The optional [thermal package](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_kitherm/NOTICE.md) includes KiTherm under GPL-3.0-or-later. EasyEDA Pro is installed separately.

[Examples](https://github.com/chihosin/easyeda-powertoys/blob/main/examples/README.md) · [Contribute](https://github.com/chihosin/easyeda-powertoys/blob/main/CONTRIBUTING.md) · [Report an issue](https://github.com/chihosin/easyeda-powertoys/issues/new/choose) · [Security](https://github.com/chihosin/easyeda-powertoys/blob/main/SECURITY.md) · [Changelog](https://github.com/chihosin/easyeda-powertoys/blob/main/CHANGELOG.md) · [Third-party notices](https://github.com/chihosin/easyeda-powertoys/blob/main/NOTICE.md)
