# Changelog

## v0.5.0rc1 — 2026-12-23

The first candidate pairs EasyEDA PowerToys and Cruncher `0.5.0rc1` with
the optional KiTherm adapter `0.1.0rc1`. Both add-ons require SDK
`>=0.5.0rc1,<0.6`. The native CLI keeps its own version, `0.5.0-dev.1`.
Use this candidate for evaluation on project copies.

This is the first distribution under the EasyEDA PowerToys name. See the
[installation guide](README.md#quick-start) and [migration notes](README.md#migrating-existing-scripts).

### Python SDK and bundled Skill

- Inspect saved EasyEDA Pro folder projects, compare schematic and PCB
  connectivity, plan edits and check the result on an isolated copy.
- Load a reusable layout rule profile before placement. Review fixed parts,
  routing widths, via sizes and copper clearances with the designer.
- Check routed junctions for acute angles, including branches that meet a
  segment between its endpoints. Inspect filled copper separately in Pro.

### Inspection and delivery

- Use Cruncher to generate drawings, assembly tables, review packages and
  fabrication files. Native verification needs a separately installed Pro client.
- Use the Rust CLI for offline checks without Python. Its version and supported
  commands are independent of the Python packages.
- Convert a saved board into a thermal model with the separate GPL-3.0-or-later
  KiTherm adapter. It includes KiTherm sources. Install the solver extra for
  steady-state analysis and review the model assumptions before using results.

### Limits

The desktop checks, independent film checks and physical board tests cover
different failure modes. See [operation limits](README.md#native-operation-limits)
before manufacturing. No desktop client, external router or production board
is included in the distributions.
