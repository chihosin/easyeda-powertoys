# Simcom A7680C Shield

[Project home](../README.md) · [Copper layers](#routing-around-the-antenna) · [RF and USB](#rf-feed-and-usb) · [Thermal study](#where-does-the-heat-go) · [Try the tools](Orbit.md)

How do you fit an LTE modem, a SIM socket and USB-C between two rows of Arduino stacking headers? On the four-layer Simcom A7680C Shield, the headers set the width, the antenna needs clear space and the modem needs a short supply path. Follow the design from the schematic to its RF feed, USB pair and two ways to power the board.

![Simcom A7680C Shield assembled with a cellular modem, stacking headers, USB-C, a SIM socket and an antenna](images/a7680c-shield-hero.png)

## From schematic to placement

The rebuild started with the KiCad circuit and a mechanical outline. The two EasyEDA Pro sheets cover the main circuit and the USB-C supply. A terminal-by-terminal comparison checked 285 numbered pins across 57 references. The [Python SDK](NativeDesign.md) and project scripts used the new board geometry to plan the remaining placement, routing and pours independently of the original PCB layout.

The headers and antenna stayed fixed. To keep copper clear of the routed edge, the final design moved the SIM socket **0.10 mm** inward and USB-C **0.06 mm** inward. C12 moved with the socket. The remaining nominal pad-to-edge gaps are 0.322 mm and 0.316 mm respectively. Check plug engagement and SIM travel in the enclosure before production.

![Top views of the bare board and the assembly. The SIM socket and USB-C connector sit above the modem. The matching network and antenna sit below it.](images/a7680c-shield-assembly.png)

The [Cruncher GLB export](SOLID.md) supplied the board geometry, surface artwork and component positions. For these renders, Blender combined that export with separate STEP models matched by footprint. C13, J2 and R11 are unpopulated. The illustrations use a green solder mask and omit solder joints. The board files and component models stay outside this repository.

## Routing around the antenna

On the top layer, follow the yellow RF path from the lower left of the modem to the matching network near the antenna. On the mirrored bottom view, the two blue USB traces leave the connector area and run together toward the modem. The wide orange strip is the 5 V supply.

![Top copper with the antenna clearance and VBAT island, beside mirrored bottom copper with the USB pair and 5 V trunk](images/a7680c-shield-routing.png)

- **RF.** The JLC04161H-7628 stack places a ground plane on each inner layer. The 0.31 mm RF_MAIN and RF_EXT traces run over L2. Ground pours stop short of the antenna on all four layers.
- **USB.** The coupled section on L4 uses 0.28 mm traces with a 0.22 mm edge gap. Each line changes layer twice. The mirrored view shows both ends of the pair.
- **Power.** A solid VBAT pour links U1 and C4 to the module. The [copper check](Stackup.md) and exported top film both confirmed a continuous 5.20 × 2.23 mm rectangle in this path. That check covers the wide section only.

## A junction that passed DRC

An earlier STATUS branch on L4 met a horizontal trace at 45°. Both revisions passed the editor's PCB DRC. A separate centerline check caught the acute junction. The revised branch leaves the horizontal trace vertically for 0.88 mm before turning diagonally. The three angles at the junction are now **90°, 135° and 135°**.

![Same-scale views of the STATUS branch from below. The earlier diagonal creates a 45° angle. A short vertical section opens it to 90°.](images/a7680c-shield-junction.png)

The design review covered 359 track segments, 131 vias and nine pours. JLCEDA Pro 4.1.128 reported zero PCB DRC violations after refill and reopen. An independent SDK check of the recorded copper found no shorts, disconnected nets, open track ends or isolated fills. The final centerline check found no angles below 90°.

Supplier-code warnings for D10, L2 and L3 still need review. RF tuning, electrical tests and manufacturing approval remain separate from these [design checks](GettingStarted.md#native-operation-limits).

## RF feed and USB

### Where does the field concentrate?

Start at the bend below the modem. At 1.8 GHz the strongest colors appear near the open antenna pads at the lower edge. The [openEMS adapter](../packages/easyeda_openems/README.md) exports the same views as an offline report. You can toggle copper, switch between electric and magnetic fields, and inspect individual samples.

![Electric field along the feed at three frequencies, viewed from above with the same scale](images/a7680c-shield-field.png)

All three views sample the electric field 0.4 mm above the top copper. The scale uses a single peak across the three frequencies and both sampled heights (0.4 and 1.2 mm) for this drive. The darkest color includes everything at or below −60 dB. The feed starts at U2.32 and includes the fitted matching network. The CA-L01 pads are open. Estimated dielectric losses and inductor Q limit interpretation to this model. The colors cannot predict antenna efficiency or assembled input matching.

**How much does the grid matter?** With the cells around the contacts held fixed, the three finest grids had four, five and six cells through the top dielectric. The largest change in complex S11 across any pair was 0.07868 at 1.8 GHz, within the chosen 0.10 limit. Including the coarser three-cell grid increased the maximum to 0.24170. [See all the mesh checks](../engineering/plans/completed/easyeda-openems/evidence.md#rf-refinement-with-fixed-contact-sampling), including the runs that exceeded the limit.

### What reaches the USB connector?

The four ports follow D+ and D− at the modem (U2.25 and U2.26), then D+ and D− at the USB-C connector (U8.A6 and U8.A7). Each port was excited in turn with the other three terminated. The single-ended reference was 50 Ω, giving 100 Ω differential and 25 Ω common mode.

| Frequency | Differential reflection Sdd11 | Differential transmission Sdd21 | Conversion to common mode Scd21 |
| --- | ---: | ---: | ---: |
| 1 GHz | −15.66 dB | −0.33 dB | −25.23 dB |
| 2 GHz | −24.11 dB | −0.27 dB | −19.24 dB |
| 3 GHz | −15.52 dB | −0.59 dB | −14.51 dB |

At these samples, most of the signal remains differential. Conversion to common mode is largest at 3 GHz. The values are 20 log₁₀ of the wave magnitude ratios from the simulated bare board. Cables, packages, transceivers and actual terminations are outside the model. USB compliance requires separate testing. [Review the port order and mixed-mode definitions](../packages/easyeda_openems/README.md#four-ports-and-layout-comparisons).

## Where does the heat go?

The A7680C modem can draw power from the 5 V header or USB-C through the board's regulator. With a sustained transmit load, **which component should you probe first?**

![KiTherm prediction for two 3 W loads at 25 °C ambient. U1 peaks at 124.3 °C on the header. D10 peaks at 98.9 °C on USB-C.](images/a7680c-shield-thermal.png)

Both [KiTherm](../packages/easyeda_kitherm/README.md) runs assume a horizontal board in still air at 25 °C, a 640 mA modem load, 0.20 W leaving the RF port and 3.00 W dissipated as heat. The maps show the top surface including modeled component bodies. Both use the same temperature scale.

| Input path | U1 regulator | D10 diode | F1 fuse | U2 modem |
| --- | ---: | ---: | ---: | ---: |
| 5 V header | **124.3 °C** | 55.0 °C | 56.3 °C | 80.2 °C |
| USB-C | 96.1 °C | **98.9 °C** | 82.6 °C | 78.6 °C |

With header power, U1 dissipates 0.64 W. With USB-C, the assumed 0.40 V diode drop and 60 mΩ fuse resistance shift about 0.28 W from U1 to D10 and F1. That makes D10 the first place to check on USB-C, with U1 close behind.

These are steady-state predictions from a KiTherm 0.4.0 voxel study. The plots use the saved simulation fields. Package shapes, pad contacts and cooling are simplified. The model excludes the enclosure and host board. The values describe equivalent package temperatures. Junction temperatures and actual transmit duty cycles require hardware measurements.

## Try the workflow

Use the [Orbit walkthrough](Orbit.md) to generate a small board locally, inspect its copper, open a 3D viewer and compare two thermal runs. For your own design, start by [reading a saved project](GettingStarted.md#inspect-a-board-without-opening-the-editor).
