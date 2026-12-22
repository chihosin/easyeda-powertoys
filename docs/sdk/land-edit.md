# Batch editing connector pads and thermal reliefs

Use `easyeda_powertoys.land_edit` to edit embedded footprints in a single-board project. Install `easyeda-powertoys[design]` first. Record a digest of the entire project directory and load the candidate from that revision. The example assumes J1 and J2 are the only users of a shared footprint.

```python
from easyeda_powertoys import Project
from easyeda_powertoys.candidate import changes
from easyeda_powertoys.design import Design
from easyeda_powertoys.land_edit import LandEdit, edit_lands


def prepare(manifest, expected_digest):
    project = Project.read(manifest)
    pcb = project.board().pcb
    before = Design(project.streams[pcb.atoms[0].path].documents())
    requests = [
        LandEdit(("J1", "J2"), "1", size=(1.2, 1.8), thermal=(0.25, 0.35)),
        LandEdit(("J1", "J2"), "2", thermal=(0.25, 0.35)),
    ]
    after = edit_lands(project, before, requests, expected_digest=expected_digest)
    return after, changes(before, after)
```

1. List every reference using the footprint and one unique, nonempty pad number per request. Supply references as a tuple, using `("J1",)` for a single user. Assign a separate footprint before changing just one instance. Missing users, duplicate requests, locks or a changed source digest abort the batch.
2. Set pad-local dimensions in millimeters with `size=(width, height)`. Plain rectangles, ellipses and oblongs retain position, angle, holes and opening expansions. Board dimensions rotate with the component. Inspect top copper with `after.pad("J1", "1").land(1).bounds` and solder mask openings with `opening_on(1)`. Batch resizing excludes layer overrides, rounded rectangles and custom shapes.
3. Set thermal spoke parameters in millimeters with `thermal=(gap, spoke_width)`. The SDK writes `connectMode=DIVERGENCE`, `spokeSpace` and `spokeWidth` to the existing PAD, converting lengths to mils. It preserves `spokeAngle` as supplied, null or absent. The setting applies to pours connected to that pad. List each target pad to simulate footprint-wide thermal relief.
4. Submit all requests for a footprint together. The returned `Design` preserves candidate placement and routing. The target footprint must match the baseline or the expected result of the entire batch. Changes invalidate cached pours. Repeating an identical request preserves the current cache. The input candidate and project on disk stay unchanged.
5. Review the diff and follow the [native design workflow](../NativeDesign.md) to write a new copy with `candidate.save_candidate` in HALF_OFFLINE mode. Supply the baseline digest and authorized `footprint_refs` explicitly. Reopen the copy, verify embedded PCB and sheet definitions, repour and check actual spokes, clearance and DRC. Reading PAD fields alone cannot establish the pour result.
