# From a saved project to native verification

Install `easyeda-powertoys[design,films]` with Python 3.12. Supply `pathlib.Path` pointing to `.eprj3` in a complete folder project. Saved-state analysis runs without launching the client. Execute each snippet independently to define its functions, then call them with arguments. Geometry uses absolute board mm, counterclockwise degrees and square mm. Native previews retain raw mils. Convert to board coordinates with `(x * 0.0254, -y * 0.0254)`. Layer names use F.Cu and B.Cu. Preserve numeric physical layer order from readback without sorting by ID.

| Object | Public entry point and limits |
| --- | --- |
| KiCad projects and designs | Import EasyEDAProject, EasyEDADesign and EasyEDAPcb from easyeda_powertoys. Use as to alias actual legacy class names at import time. `with EasyEDADesign.from_file(path, board=None, pcb=None) as d` selects native board and PCB UUIDs. `d.project.source` is a read-only Project and `d.version` the directory digest. Release handles on context exit. |
| Schematic to board | `d.get_component(ref)` and `d.get_net(name)` return None for missing matches. `d.connections()` enumerates terminals, sheet instances, board nets, physical pads and assigned traces. Distinguish repeated sheets by instance. Resolve aliases before comparing identity within a design. |
| Footprints and pads | Check `d.pcb is not None` first. Iterate `d.pcb.footprints` and use `fp.get_property_value("Reference")`, `fp.layer`, `fp.locked` and `fp.pads`. Preserve empty and duplicate numbers. `d.pcb.pad(ref, pin, local_id=None)` raises ValueError for missing matches and AmbiguousLookupError for ambiguity. Retry with local_id. Read board coordinates from pad.center. |
| Editing | `d.fork()` returns an independent candidate. Retrieve objects again from that candidate. Use authorize, remove_object, relocate, flip and trace for geometry. For linked property edits call `d.linked_properties([ref], expected_digest=d.version, set_props={key: value})` on a clean design, then preview. DNP retains pads and copper. |
| Saving and rejection | `d.preview()["actions"]` shows differences and `d.updates()` checks pending writes. There is no equivalent in-place single-file overwrite. For stale digests or directory conflicts reload and use a fresh path. Keep failure records. Never mix primitives from different candidates. |
| Diagnostics | NetlistError and IncompleteGeometryError indicate incomplete connectivity or geometry resolution respectively. Install the corresponding extra for missing optional modules. For unknown layers, ambiguous targets, evidence mismatches or session errors, keep exceptions and inputs. Never guess default layers or reuse stale records. |

## 1. Query connections

Read `pad.land(layer)` for copper before drilling and `pad.opening_on(layer)` for the mask. A Pro `RECT` pad stores the corner diameter as a percentage of the short side. Keep `pad.native_radius` unchanged. For a rotated PCB `R` path, use the top-left anchor and a corner radius in mil.

`endpoints(d, name)` returns a list. Record logical membership, traces assigned to board nets and verified conductive paths separately. Measure paths with measure in section 4. Inspect actual pad lists per terminal to avoid overwriting by number.

```python
from easyeda_powertoys import EasyEDADesign

def endpoints(d: EasyEDADesign, name: str) -> list[dict]:
    net = d.get_net(name)
    if net is None:
        raise ValueError(name)
    return [
        dict(sheet=c.occurrence.sheet_instance_path,
             ref=c.terminal.designator, pin=c.terminal.pin,
             logical=net.name, board=c.pcb_net_name,
             pads=[(p.local_id, p.number, p.center, p.layer_ids) for p in c.pads],
             assigned=[s.uuid for s in c.routes])
        for c in d.connections() if c.net is net
    ]
```

## 2. Detach straight branches, translate and reconnect

Use when one endpoint of each selected straight trace lands at a component pad center. Inspect uuid, net.name, layer, width, locked, start_x/y and end_x/y in pcb.segments first. Supply `lines` mapping each permitted trace ID to a pair of expected net name and target pad number string. Take fixed components from the task instead of inferring them from locked. Use a separate `with d.fork() as trial` for each offset. After `branch(trial, ref, fixed, lines, offset)` inspect trial.preview() and recheck the baseline and other candidates. Reference text may move too. Check each ATTR parentId, displacement, mirroring and style. This preview example leaves clearance and delivery checks open.

```python
from math import dist
from easyeda_powertoys import EasyEDADesign

def branch(d: EasyEDADesign, ref: str, fixed: set[str],
           lines: dict[str, tuple[str, str]], offset: float) -> dict:
    b = d.pcb
    if b is None or d.updates() or ref in fixed or not lines:
        raise ValueError("Expected a clean, movable candidate")
    fp, = [f for f in b.footprints if f.get_property_value("Reference") == ref]
    if fp.locked:
        raise ValueError(ref)
    pose = (fp.at_x, fp.at_y + offset, fp.at_angle)
    tracks = {s.uuid: s for s in b.segments}
    plan = []
    for uid, (net, pin) in lines.items():
        s = tracks[uid]
        pad = b.pad(ref, pin)
        a, z = (s.start_x, s.start_y), (s.end_x, s.end_y)
        first, last = (dist(p, pad.center) < 1e-6 for p in (a, z))
        if s.locked or s.net.name != net or pad.net.name != net or first == last:
            raise ValueError(uid)
        anchor = f"{ref}.{pin}"
        plan.append((net, s.layer, s.width, [anchor, z] if first else [a, anchor]))
    b.authorize(nets={n for n, pin in lines.values()}, primitives=set(lines),
                movable={ref}, fixed=fixed)
    try:
        for uid in lines:
            if not b.remove_object(tracks[uid]):
                raise ValueError(uid)
        b.relocate(ref, pose)
        for args in plan:
            b.trace(*args)
        return d.preview()
    except Exception:
        b.discard_geometry()
        raise
```

For rotation, pass an absolute triple to relocate or align a pad using `b.pose_for_pad(ref, pin, target, angle)`. Flip with `b.flip(ref)` and recheck copper layers and silkscreen. For multiple options use `easyeda_powertoys.candidate.select_candidate(source, proposals, evaluate, seed=1101)`. The scoring function receives candidate, proposal and random source. Return None to reject. Lower scores are better. Close the result's design when done.

## 3. Repour, save, reopen and export in a fresh directory

Confirm client version, session isolation and HALF_OFFLINE mode. Pass `Client(executable)` or a client from a controlled runner. dest must be a previously unused directory outside the project. Review the preview first and explicitly approve movable references and the allowed set. Elements are (type, id) string pairs covering old traces, new traces and ATTR records permitted to follow. movable authorizes COMPONENT. Never automatically allow unknown actions. Preserve failures, inspect failure.json and recreate candidates from the baseline.

```python
from pathlib import Path
import json
from easyeda_powertoys import Client, EasyEDADesign
from easyeda_powertoys.native import verify_refill_bundle, verified
from easyeda_powertoys.delivery import review

def confirm(candidate: EasyEDADesign, client: Client, dest: Path,
            movable: set[str], allowed: set[tuple[str, str]]) -> dict:
    if candidate.pcb is None or dest.exists():
        raise ValueError(dest)
    receipt = candidate.pcb.verify_copy(
        dest, client=client, expected_digest=candidate.version,
        movable=movable, allow_primitives=allowed)
    verify_refill_bundle(dest, expected_digest=candidate.version)
    check, films = dest / "reopened.json", dest / "films"
    with EasyEDADesign.from_file(receipt.path) as live:
        if live.pcb is None:
            raise ValueError("Missing reopened PCB")
        export = live.pcb.fabrication().export_native(client, against=check, out=films)
        verified(export, "native-films/2")
        if export["project_sha256"] != live.version:
            raise ValueError("Changed project")
    return dict(check=json.loads(check.read_bytes())["summary"],
                films=review(receipt.path, check, films))
```

This example assumes no DNP or mechanical exceptions. For other plans supply variant-specific dnp and mechanical lists to review. Compare session in saved.json with report.session in reopened.json. Check per-sheet ERC, rules, connectivity, DRC, copper shapes and drills. Inspection records alone grant no fabrication approval.

## 4. Report whole nets and endpoint paths separately

evidence accepts a matching readback.json dictionary or report from a verified check.json. Pass None initially for saved data. Record rejection without a valid stackup. If readback and project differ, stop quantitative conclusions for that project. Never substitute evidence from another revision.

```python
from easyeda_powertoys import EasyEDADesign
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.measurements import layer_lengths, path_details

def measure(d: EasyEDADesign, evidence: dict | None, name: str,
            start: tuple[str, str], end: tuple[str, str]) -> dict:
    b = CopperBoard.from_project(d.project.source, d.board_uuid, evidence=evidence)
    path = path_details(b, start, end)
    if path["net"] != name:
        raise ValueError(name)
    lines = [s.primitive_id for s in path.pop("segments", ())]
    return dict(layers=b.layers, evidence=b.evidence, all_mm=layer_lengths(b, name),
                lines=lines, path=path)
```

Use string pairs of reference and pad number for start and end. all_mm includes explicit traces on every layer across the net, including possible branches. In path, nodes includes endpoints and layers, planar includes pad-center connections in pad_links, vertical gives via spans and estimated gives estimated path length. Check status, via_steps and uncovered. Missing explicit paths need not mean opens. Existing paths cannot rule out shorts. Inspect actual copper separately with b.audit(). Paths use centerlines and arc chords without inferring impedance or propagation delay. For format.json, iterate problems per file to locate records. Report separately from silk_mask_overlap in artwork layers. List delivery limits even with zero native DRC findings.

Format reports may truncate details. Sum each file's summary.error, summary.warning and summary.info separately for totals by severity. Use problems only to locate examples. Never use list length for totals. For artwork and BOM exception mismatches, report rejection first, then review variant evidence. Label hypothetical rechecks separately.

## Automatic net names in legacy scripts

Use `EasyEDAPcb.from_file(manifest, net_names="kicad")` for resolve_net_name to generate report labels from schematic terminals. This applies only to automatically named nets with clear schematic-to-board correspondence. Edit and save with native net names. Generate assembly tables from a saved board using `pcb.fab(stem="lot").to_bom()`. Inspect status, omitted and diagnostics before writing outside the project.

When matching flat schematic root paths, `EasyEDAPcb.from_file(manifest, instance_paths="absolute")` displays a nonempty Unique ID as footprint.path with one leading slash. Retrieve the original via footprint.native_instance_id. This cannot reconstruct KiCad hierarchy paths.

## Optional electromagnetic analysis

Use the separate experimental `easyeda-openems` distribution for saved-board transmission-line studies. Keep native solver imports out of the SDK. Read the [adapter guide](https://github.com/chihosin/easyeda-powertoys/blob/main/packages/easyeda_openems/README.md) for the settings and port conventions.

1. Work from a digested copy. Bind a matching native receipt with `prepare --check` when available. Keep all stage directories outside the project.
2. Run `preflight` before launching a solver. Review drill sampling, return paths, port shifts, load gaps, material sources and memory. Resolve missed walls and sampled shorts or opens before launch. Use only a trusted, explicitly selected interpreter. Budget `run --jobs` within `max_jobs` and account for `mesh.threads` per drive.
3. Inspect the actual decay and solver warnings for every excitation. For late energy growth, test absorbing boundaries and air margins separately from grid refinement. Keep changes to material losses or component models in distinct cases. Preserve failed runs.
4. For a vertical RF feed, select the top signal nets in `mesh.rf.nets`. Freeze the tolerance before launch. Decrease `pitch_mm` and increase `depth_cells` across at least three runs with identical contacts and loads. If contact sampling drifts, test a separate series with fixed `contact_mm` and `surface_mm`. Preserve both studies. Use `convergence --runs` in coarse-to-fine order with `--limit` and a fresh `--out`. Inspect the complex differences and status in `convergence.json`. Check the air domain separately.
5. Check the offline report before interpreting curves. A rejected run supports diagnostic inspection only. Exploratory reports cannot rank layouts. Require comparable screened cases and matched refinement, boundary and model studies for a numerical preference. Record unresolved loads and assumptions separately from native DRC and measurement evidence.
