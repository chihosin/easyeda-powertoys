"""Native footprint-slot and through-hole coverage checks."""

from __future__ import annotations

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from easyeda_powertoys.footprint_holes import (
    document_footprints,
    footprint_slots,
    saved_footprints,
)
from easyeda_powertoys.layout import _layout_digest, _preview, _verify
from easyeda_powertoys.layout_render import (
    _holes,
    _verified_pad_geometry,
    hole_coverage,
)
from test_layout import board


def record(kind, body, item=None):
    head = {"type": kind}
    if item is not None:
        head["id"] = item
    return f"{json.dumps(head)}||{json.dumps(body)}|\n"


def section(data):
    return {"status": "read" if data else "empty", "data": data}


def fixture():
    records = record("DOCHEAD", {"docType": "FOOTPRINT", "uuid": "fp"})
    records += record("LAYER", {"layerId": 47}, "hole-layer-definition")
    records += record("PAD", {"num": "1", "centerX": 10, "centerY": 20}, "p1")
    records += record(
        "FILL",
        {
            "layerId": 12,
            "fillStyle": "SOLID",
            "path": [["CIRCLE", 30, -20, 7], [-4, 0, "L", 4, 0, 4, 5, -4, 5, -4, 0]],
        },
        "slot",
    )
    source = [{"footprintUuid": "fp", "documentSource": records}]
    component = {
        "id": "u1",
        "designator": "U1",
        "footprint": {"uuid": "fp"},
        "x": 100,
        "y": 200,
        "rotation": 90,
        "side": "bottom",
    }
    pad = {"id": "u1p1", "number": "1", "component_id": "u1", "x": 80, "y": 190}
    return source, component, pad


class FootprintCoverageTests(unittest.TestCase):
    def test_move_verification_protects_footprint_content_not_export_metadata(self):
        baseline, task, plan = board()
        sources, _, _ = fixture()
        baseline["sections"]["footprint_sources"] = section(sources) | {
            "format": "native3_records",
        }
        baseline["digest"] = plan["baseline_digest"] = _layout_digest(baseline)
        _, moves = _preview(baseline, task, plan)

        current = deepcopy(baseline)
        current["sections"]["components"]["data"][0]["x"] = 150
        current["sections"]["pads"]["data"][0]["x"] = 150
        doc = current["sections"]["footprint_sources"]["data"][0]
        doc["documentSource"] = doc["documentSource"].replace(
            '{"type": "DOCHEAD"}', '{"type": "DOCHEAD", "ticket": 99}'
        )
        self.assertEqual(_verify(baseline, current, task, moves)["status"], "verified")

        copy = deepcopy(baseline)
        copy["sections"]["footprint_sources"]["data"][0] = doc
        self.assertEqual(_layout_digest(copy), baseline["digest"])

        doc["documentSource"] = doc["documentSource"].replace(
            '"CIRCLE", 30', '"CIRCLE", 31'
        )
        mismatch = _verify(baseline, current, task, moves)
        self.assertEqual(mismatch["status"], "verification_failed")
        self.assertEqual(
            mismatch["differences"]["footprint_sources"], "changed or missing"
        )

    def test_mirrored_and_rotated_slot_needs_native_pad_center(self):
        sources, component, pad = fixture()
        shapes, gaps, unverified = footprint_slots(sources, [component], [pad])
        self.assertEqual(gaps, [])
        self.assertEqual(unverified, [])
        self.assertEqual(len(shapes), 2)
        self.assertAlmostEqual(shapes[0].center[0], 120)
        self.assertAlmostEqual(shapes[0].center[1], 170)
        self.assertEqual(shapes[0].radius, 7)
        self.assertEqual(shapes[1].ring[0], (100.0, 204.0))

        unrelated = pad | {"x": 82}
        shapes, gaps, unverified = footprint_slots(sources, [component], [unrelated])
        self.assertEqual(shapes, [])
        self.assertEqual(unverified, ["U1"])

    def test_missing_duplicate_or_mismatched_source_remains_unverified(self):
        sources, component, pad = fixture()
        for candidate in ([], sources * 2, [sources[0] | {"footprintUuid": "other"}]):
            with self.subTest(candidate=candidate):
                self.assertEqual(
                    footprint_slots(candidate, [component], [pad]), ([], [], ["U1"])
                )

    def test_unsupported_slot_arc_is_not_approximated(self):
        sources, component, pad = fixture()
        text = sources[0]["documentSource"]
        arc = record(
            "FILL",
            {"layerId": 12, "fillStyle": "SOLID", "path": [[0, 0, "ARC", 90, 1, 1]]},
            "arc",
        )
        shapes, unknown, unverified = footprint_slots(
            [sources[0] | {"documentSource": text + arc}], [component], [pad]
        )
        self.assertEqual(len(shapes), 2)
        self.assertEqual(unknown, ["u1/arc.0"])
        self.assertEqual(unverified, [])

    def test_same_footprint_header_and_nonzero_canvas_origin(self):
        sources, component, pad = fixture()
        prefix = record("DOCHEAD", {"docType": "FOOTPRINT", "uuid": "fp"})
        canvas = record("CANVAS", {"originX": 10, "originY": -20}, "CANVAS")
        rows = sources[0]["documentSource"] + canvas
        shape, gaps, missing = footprint_slots(
            [sources[0] | {"documentSource": prefix + rows}],
            [component],
            [pad | {"x": 60, "y": 200}],
        )
        self.assertEqual(gaps, [])
        self.assertEqual(missing, [])
        self.assertEqual(shape[0].center, (100, 180))

        conflicting = record(
            "DOCHEAD", {"docType": "FOOTPRINT", "uuid": "fp", "version": "changed"}
        )
        self.assertEqual(
            footprint_slots(
                [sources[0] | {"documentSource": conflicting + rows}],
                [component],
                [pad],
            ),
            ([], [], ["U1"]),
        )

    def test_local_pcb_fallback_requires_matching_version_and_geometry(self):
        sources, _, _ = fixture()
        head = record("DOCHEAD", {"docType": "PCB", "uuid": "pcb", "version": "1"})
        board_pad = record("PAD", {"centerX": 10}, "p1")
        disk = sources[0]["documentSource"] + head + board_pad
        disk += '{"type":"NET","id":"removed"}|||\n'
        with tempfile.TemporaryDirectory() as scratch:
            manifest = Path(scratch) / "a.eprj3"
            manifest.write_text(
                json.dumps(
                    {"profile": {"pcbs": {"pcb": {"uuid": "pcb", "title": "PCB"}}}}
                )
            )
            pcb_dir = manifest.parent / "pcb"
            pcb_dir.mkdir()
            (pcb_dir / "PCB.epcb2").write_text(disk, encoding="utf-8")
            self.assertEqual(
                saved_footprints(str(manifest), head + board_pad, "pcb"),
                document_footprints(disk, "pcb"),
            )
            changed = record("PAD", {"centerX": 11}, "p1")
            self.assertEqual(saved_footprints(str(manifest), head + changed, "pcb"), [])
            self.assertEqual(
                saved_footprints(str(manifest), head + board_pad, "other"), []
            )


class ViaCoverageTests(unittest.TestCase):
    def make_snapshot(self):
        native = {
            "id": "via",
            "x": 600,
            "y": 560,
            "hole_diameter": 16,
            "diameter": 32,
            "type": 0,
            "blind_rule": "",
            "net": "KEEP",
        }
        source = {
            "viaType": "NORMAL",
            "centerX": 600,
            "centerY": 560,
            "holeDiameter": 16,
            "viaDiameter": 32,
            "ruleName": "",
            "netName": "KEEP",
        }
        return {
            "sections": {
                "source_records": section(
                    {'["VIA","via"]': source, '["LAYER","hole-def"]': {"layerId": 47}}
                ),
                "pads": section([]),
                "pad_geometry": section([]),
                "components": section([]),
                "via_geometry": section([native]),
            }
        }

    def test_verified_round_through_via_is_a_plated_hole(self):
        snap = self.make_snapshot()
        report = hole_coverage(snap)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["ordinary_through_vias"], 1)
        (hole,) = _holes(snap)
        self.assertEqual(
            (
                hole.source,
                hole.kind,
                hole.plated,
                round(
                    (max(p.x for p in hole.paths[0]) - min(p.x for p in hole.paths[0]))
                    * 500000
                ),
            ),
            ("via", "via", True, 203200),
        )

    def test_failed_mismatched_and_blind_via_stay_partial(self):
        snap = self.make_snapshot()
        original = snap["sections"]["via_geometry"]["data"][0]
        for read in (
            {"status": "error", "message": "unavailable"},
            section([original | {"x": 601}]),
            section([original | {"type": 1, "blind_rule": "middle"}]),
        ):
            with self.subTest(read=read):
                snap["sections"]["via_geometry"] = read
                report = hole_coverage(snap)
                self.assertEqual(report["status"], "partial")
                self.assertEqual(report["ordinary_through_vias"], 0)
                self.assertEqual(report["unsupported_ids"], ["via"])


class PadDrillEvidenceTests(unittest.TestCase):
    def test_copper_only_polygon_excludes_false_flattened_hole(self):
        flattened = {"hole": ["ROUND", 11.811], "shape": ["POLYGON", []]}
        self.assertEqual(
            _verified_pad_geometry({"layer": 1}, flattened, {"hole": None}),
            ({"hole": None}, True),
        )
        self.assertEqual(
            _verified_pad_geometry({"layer": 1}, flattened, {}), ({}, False)
        )

    def test_positive_pad_drill_needs_matching_native_definition(self):
        flattened = {
            "hole": ["ROUND", 39.3701],
            "hole_x": 0,
            "hole_y": 0,
            "hole_rotation": 0,
            "plated": True,
        }
        source = {
            "hole": {"holeType": "ROUND", "width": 39.3701, "height": 39.3701},
            "plated": True,
        }
        self.assertEqual(
            _verified_pad_geometry({"layer": 12}, flattened, source),
            (flattened, False),
        )
        self.assertEqual(
            _verified_pad_geometry(
                {"layer": 12}, flattened, source | {"plated": False}
            ),
            ({}, False),
        )
