# Confirm layout rules before placing components

Use this step for placement design, including a new search after material changes. Read-only inspections can proceed immediately.

1. Check the user's instructions and the project's selected profile. Accept an explicit choice for this board. If the choice is open, offer a personal file, a rules-only export from an authorized project, or the target defaults with proposed changes. Keep donor geometry and design-specific decisions out of the new design. Respect reference restrictions. Prefer a supplied file when access to a previous design is restricted.
2. Read the closed project's defaults and exceptions. Compare against the intended fabrication process, copper weights, stackup, hole limits, fixed components and mechanical envelope. A template name alone cannot establish the effective rules.
3. Present one short confirmation in mil. Give the source, proposed changes, retained exceptions and any conflicts. Ask for the unresolved choices together, then wait before generating placements. Continue independent evidence gathering. Reuse prior explicit approval for the same scope. Never promote an example, process minimum or previous board to a personal preference.
4. Import approved changes on a new copy. Verify Pro's reopened defaults, board and stackup before planning. If retaining the current rules, record the decision and baseline digest directly. Revisit only decisions affected by changed inputs. Repeat affected placement and escape checks after a rule change.

## Confirmation checklist

| Topic | Include in the decision |
| --- | --- |
| Process | Layer count and roles, thickness, copper weight, process limits, board and drill clearances, fixed areas and assembly constraints |
| Signal escape | Ordinary track minimum and preferred width, applicable gaps, via minimum and preferred outer/drill diameters and radial annulus. Keep component holes separate |
| Copper | Different-net clearance, single-layer and plated through-hole pad connection, thermal gap and spoke width separately. Check ordinary stitching vias independently |
| Exceptions | Actual net and layer overrides, RF impedance and reference, differential width and gap, power trunk or pour width, return paths, via arrays and explicit pad overrides |

## Reuse ordinary defaults with the Python SDK

Install the design extra and use a local single-board Pro 4.1 folder project. Keep the personal JSON file outside every project. Each field comes from the selected defaults. For a rules-only export, run the following with a user-authorized source and a fresh profile path.

```python
import json
from pathlib import Path
from easyeda_powertoys import Client, Project
from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.layout_rules import LayoutRules, review_layout_rules

def export_defaults(client, source, path):
    project = Project.read(source)
    if Path(path).resolve().is_relative_to(project.manifest.parent):
        raise ValueError("Choose a profile outside the project")
    review = review_layout_rules(client, project)
    with Path(path).open("x", encoding="utf-8") as stream:
        print(json.dumps(review["current"], indent=2), file=stream)
    return review
```

Use the target manifest and the selected file for preview. With no file, omit the profile argument to inspect project defaults. Keep the review ID with the decision. The agent handles this ID. It binds the preview to the inputs and cannot establish user intent.

```python
client = Client()
project = Project.read(manifest)
profile = LayoutRules(**decode(Path(profile_path).read_bytes()))
review = review_layout_rules(client, project, profile)
print(review["changes"], review["via_ring_mil"], review["net_overrides"])
print(review["stackup"], review["limits_mil"], review["retained_clearances_mil"])
```

Only after confirmation, use the reviewed inputs and a new output directory. Load the verified manifest before generating poses. For an ordinary signal channel with uniform side and inter-track clearances, use the width including both margins. Supply a project-specific centerline in mm and merge the resulting area with other reservations by layer.

```python
result = review_layout_rules(client, project, profile, destination=output,
                             approved=review["review_id"])
baseline = Project.read(result["manifest"])
if baseline.digest != result["verified_sha256"]:
    raise ValueError("Changed layout baseline")
verified = LayoutRules(**result["proposed"])
reserved = {layer: centerline.buffer(verified.signal_channel_mm(count) / 2)}
```

Pass `reserved` to [placement planning](planning.md). Resolve affected nets, vias, holes and individual spacing pairs against the actual board. Trial-route escapes and verify return and power paths before accepting a placement. Keep the usual [independent copper and DRC verification](native-design.md) for the routed project.

## Scope of the profile

- Pro can report each all-layer rule in mm or mil. `review_layout_rules` returns all profile lengths in mil. The electrical checks return lengths in mm. Use each value as returned and flag unknown units for review.
- The JSON object contains the fields of `LayoutRules`. Via values are diameters. `DIRECT` gives a solid connection and `DIVERGENCE` selects thermal relief. Gap and spoke values remain stored when direct connection is active.
- Track clearance covers track against track, SMD pad, through-hole pad and via. Pour clearance covers copper/plane zone against those objects and other zones. Thermal relief applies to same-net pads separately.
- Import targets an unrouted project. It retains the target's maxima, layer stack, remaining spacing cells, individual pad settings, plane rules, thermal angles and net selectors. Review special nets separately. The personal file contains ordinary defaults only.
- When reading defaults without a profile, `copper_rule_layers` lists the original layer IDs for repeated copper settings. SMD rows must cover both faces. Explicit through-hole and track rows must cover every active copper layer. All rows within each group must agree, including any declared but disabled layers. A single key `1` is Pro's all-layer form. A conflict or a gap in coverage blocks the preview. Preserve the source rows and investigate the reported group and layer IDs.
- Import still requires all-layer defaults. Mixed clearances within a profile field, net classes, regions and pair selectors require separate review. Keep the original values when a profile cannot represent them. A successful import checks rule readback only. Verify manufacturability independently.

Compare pinned saved revisions with `before.compare_rules(after, baseline=approved_digest, final=current_digest)`. Check effective values, membership, unresolved selectors and raw definition edits. Each approval binds the exact change, scope and digests with a reason. A new digest requires a new review.

Pass `region_sets` for known overlapping regions and `native_checks=(old_check, new_check)` to compare saved per-net spacing, track and via assignments with the native tables. Missing or conflicting assignments remain unresolved even after approval.
