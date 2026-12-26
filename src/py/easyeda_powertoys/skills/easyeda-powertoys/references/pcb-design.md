# Translate circuit requirements into PCB checks

Define the user's decision first. For review alone, measure the existing project and preserve placement. For revisions, record permitted changes and protected geometry before generating options per [native design and verification](native-design.md).

For new or revised placements, [confirm the user's rules](layout-rules.md) before choosing positions. Include escape space, via access, ground returns, pour connections and power corridors in the feasibility review.

## Establish verifiable evidence

1. Fix project revision, assembly variant, outline, stackup, process, mounting envelope and immovable items. Distinguish required layouts, measured prototypes and finished comparison boards. In agreed blind trials, consult only permitted inputs and vendor materials before freezing results.
2. Look up manufacturer datasheets, hardware guides, application notes, reference schematics and evaluation board layouts by exact part number, suffix and package. Inspect dimension drawings, footnotes and legends directly. Confirm revision, operating conditions, board thickness, ground reference and supporting components.
3. Map reference pins, nets and functions to board references. Mark orientation after side changes, optional branches and omitted parts. Draw signal and return paths. Establish mechanical constraints and critical loops before ordinary nets.
4. For each judgment record source, page or figure, operating conditions, constrained object, endpoints, layers, units and criteria. Separate hard user requirements, device and manufacturing limits, vendor recommendations, examples, engineering inferences and optimization preferences. Resolve conflicts by checking versions, measurement methods and applicability first. Explain missing information and continue independent checks.

## Follow actual nets

| Circuit | What to check |
| --- | --- |
| RF and antennas | Distinguish controlled-impedance feeds, matching networks, radiators, external connections and test branches. Measure each segment as described below. |
| Switching supplies | Draw current paths for each switch state. Mark high di/dt loops and check input and freewheeling paths, SW copper, feedback sensing and ground returns. |
| USB, differential and high-speed interfaces | Check rate, stackup, impedance and skew budgets. Inspect escape routing, stubs, protection devices, layer transitions, reference gaps and return vias per segment. Report board length and link delay separately. |
| Crystals | Check oscillator type, load and parasitic assumptions. Inspect paths from both pins to loads and returns, neighboring switching signals and ground pour requirements. |
| MCU and SoC | Trace pins, decoupling capacitors and returns per power domain. Verify power sequencing, boot configuration and reset. |
| Analog sampling | Check source, input filtering, sampling conditions, voltage reference and return paths. Mark shared impedance with noisy loops. |
| High current | Check copper thickness, local necks, pads, via groups and loop voltage drop against load and duty cycle. Support temperature rise claims with thermal boundary conditions and calculations or measurements. |

## Measure RF placement

- Follow the fitted path from module pin to antenna. Mark series and shunt order, component orientation, junctions, ground terminals and return vias. Trace both sides of omitted series parts separately. Include pads and stubs still connected to the main path. Require circuit evidence for symmetry or length matching.
- Measure board edge, antenna body or pad distance to ground copper from the vendor's specified datum. Measure long-side clearance, open space at both short ends and metal above and below separately. Inspect pours, vias, other traces and fitted parts layer by layer. With pad data alone, flag the body outline as unconfirmed.
- Establish whether the standard or space-constrained vendor layout applies. For example, if the junction must be centered in a clearance, measure along the feed from ground pour boundary to junction and from junction to the specified antenna edge. Report both distances, relative position, copper layer and datum. Never infer tolerances from illustration scale.
- For ground-referenced feed segments, verify stackup, trace width, side clearance, copper below, layer changes and return paths. List intentional antenna clearances separately. Limit cross-section impedance estimates to corresponding straight segments. System matching, bandwidth and efficiency each require separate evidence.

## Compare and recheck candidates

Preserve or reproduce the accepted reference first. Record topology, relative placement, orientation, copper shapes and keepout intent. Recalculate dimensions when package or stackup changes. If exact reuse is impossible, locate conflicts and quantify minimum deviations. Explain benefits, risks and verification methods for exploratory options.

Check whether candidates cover the reference layout. If all deviate in one direction, revisit fixed items, movement ranges and generation parameters. Test scoring against known deviations. For example, move only the junction, preserve nets and confirm the measurement detects the change.

Exclude hard constraint failures first and list unverified items separately. Compare gains and regressions against vendor recommendations and user goals. Rank by length, bends or via counts only when they have engineering significance. Retaining the original is acceptable.

After repouring, saving and reopening independently, remeasure actual copper by the same methods. At delivery distinguish circuit and native rule checks, reference layout compliance, manufacturing consistency, simulations and physical tests. State the scope of findings and the most important outstanding checks.

## Confirm access after assembly

Use `quality.mounting_clearance` on both faces with actual hardware sections and mask openings. Use `quality.body_clearance` with fitted outlines and labeled break lines. Retain copper and exposed lands even where a part is omitted.

Check `inspection.probe_access` for the signal and its simultaneous return with contact, shaft, alignment and height limits. Resolve sheet instances and pad IDs before `inspection.programming_paths`. Declare which fitted links conduct in each boot mode. Reconcile the same variant with BOM, placement and paste. Keep unknown enclosure, firmware and recovery conditions open. See [production](production.md) for film evidence and [quality](quality.md) for electrical checks.
