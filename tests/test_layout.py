"""Placement and coverage checks with tiny source-shaped fixtures."""

import json
import sqlite3
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from easyeda_powertoys import EasyEDAError
from easyeda_powertoys.layout import (
    _copy_saved,
    _layout_digest,
    _moved,
    _normalize_drc,
    _preview,
    _verify,
    place,
)
from easyeda_powertoys.layout_render import hole_coverage, render_snapshot


def section(value):
    return {"status": "read" if value else "empty", "data": value}


def board():
    expected = {"x": 100, "y": 160, "rotation": 0}
    sections = {
        "components": section(
            [
                {
                    "id": "moving",
                    "designator": "R1",
                    "footprint": None,
                    "locked": False,
                    "side": "top",
                    **expected,
                },
                {
                    "id": "fixed",
                    "designator": "J1",
                    "footprint": None,
                    "locked": True,
                    "side": "top",
                    **(expected | {"x": 400}),
                },
            ],
        ),
        "pads": section(
            [
                {
                    "id": "movinga",
                    "component_id": "moving",
                    "net": "GND",
                    "number": "1",
                    "layer": 1,
                    **expected,
                },
                {
                    "id": "fixeda",
                    "component_id": "fixed",
                    "net": "GND",
                    "number": "1",
                    "layer": 1,
                    **(expected | {"x": 400}),
                },
            ],
        ),
        "outline": section([[0, 0], [20, 0], [20, 20], [0, 20], [0, 0]]),
        "routing": section({"tracks": [], "vias": []}),
        "placement": section(
            {
                "components": {"R1": {"footprint": "a"}, "J1": {"footprint": "a"}},
                "footprints": {"a": {"bbox": "[-0.5,0.5,-0.5,0.5]"}},
                "clearance": {
                    "componentToBoardOutline": 0.2,
                    "componentToComponent": 0.2,
                    "componentToFillRegion": 0.2,
                    "componentToProhibitedRegion": 0.2,
                },
                "prohibitedRegions": [],
                "fillRegions": [],
            }
        ),
        "source_records": section(
            {
                '["LINE","wired"]': {
                    "layerId": 2,
                    "width": 10,
                    "startX": 0,
                    "startY": 0,
                    "endX": 400,
                    "endY": 100,
                }
            }
        ),
        "pad_geometry": section(
            [{"id": "movinga", "hole": None}, {"id": "fixeda", "hole": None}]
        ),
        "drc": section([]),
        "rules": section({}),
        "origin": section({"x": 0, "y": 0}),
    }
    snap = {
        "target": {"project": "project-a", "board": "B", "pcb": "PCB"},
        "layout_schema_version": 1,
        "coordinates": {},
        "sections": sections,
        "status": "complete",
    }
    snap["digest"] = _layout_digest(snap)
    task = {
        "schema_version": 1,
        "movable": ["R1"],
        "fixed": ["J1"],
        "pad_pairs": [
            {
                "from": {"designator": "R1", "pad": "1"},
                "to": {"designator": "J1", "pad": "1"},
            }
        ],
    }
    changes = {
        "baseline_digest": snap["digest"],
        "moves": [
            {"designator": "R1", "expected": expected, "pose": expected | {"x": 150}}
        ],
    }
    return snap, task, changes


class PlacementTests(unittest.TestCase):
    def test_verified_copy_can_be_retried_without_invoking_edit(self):
        class Client:
            session = None
            writes = 0

            def open_project(self, path):
                self.session = path
                return {"session": str(path)}

            def close_project(self, session):
                self.session = None

            def inspect_project(self, session):
                return {
                    "project": {"uuid": "project-a"},
                    "boards": [{"name": "B", "pcbs": [{"uuid": "PCB"}]}],
                }

            def _invoke(self, session, script, args):
                self.writes += 1
                with sqlite3.connect(session) as conn:
                    conn.execute(
                        "UPDATE positions SET x = ?", (args["moves"][0]["pose"]["x"],)
                    )
                return {"status": "saved", "write_calls": 1}

        baseline, task, plan = board()

        def read_saved(client, session, **kwargs):
            after = deepcopy(baseline)
            with sqlite3.connect(session) as conn:
                (x,) = conn.execute("SELECT x FROM positions").fetchone()
            after["sections"]["components"]["data"][0]["x"] = x
            after["sections"]["pads"]["data"][0]["x"] = x
            after["digest"] = _layout_digest(after)
            return after

        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch) / "source.eprj2"
            output = Path(scratch) / "output.eprj2"
            with sqlite3.connect(source) as conn:
                conn.execute("CREATE TABLE positions(x INT)")
                conn.execute("INSERT INTO positions VALUES (100)")
            baseline["source"] = {"path": str(source)}
            source_bytes = source.read_bytes()
            client = Client()
            with patch("easyeda_powertoys.layout.layout_snapshot", side_effect=read_saved):
                first = place(
                    client, baseline=baseline, task=task, changes=plan, output=output
                )
                repeat = place(
                    client, baseline=baseline, task=task, changes=plan, output=output
                )
            self.assertEqual(first["status"], "verified")
            self.assertEqual(repeat["status"], "already_applied")
            self.assertEqual(repeat["write_calls"], 0)
            self.assertEqual(client.writes, 1)
            self.assertEqual(source.read_bytes(), source_bytes)
            self.assertTrue(output.is_file())

    def test_preview_and_readback_bind_all_pads_and_copper(self):
        baseline, task, plan = board()
        preview, moves = _preview(baseline, task, plan)
        self.assertEqual(preview["status"], "preview")
        self.assertEqual(preview["write_calls"], 0)
        self.assertAlmostEqual(preview["measurements"][0]["distance_mm"], 6.35)
        after = deepcopy(baseline)
        after["sections"]["components"]["data"][0]["x"] = 150
        after["sections"]["pads"]["data"][0]["x"] = 150
        self.assertEqual(_verify(baseline, after, task, moves)["status"], "verified")
        after["sections"]["pads"]["data"][1]["net"] = "SIGNAL"
        after["sections"]["source_records"]["data"]['["LINE","wired"]']["width"] = 11
        failure = _verify(baseline, after, task, moves)
        self.assertEqual(failure["status"], "verification_failed")
        self.assertEqual(failure["differences"]["pads"], ["fixeda"])
        self.assertEqual(failure["differences"]["source_records"], [["LINE", "wired"]])

    def test_folder_copy_preserves_the_entire_native_project(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            source = root / "Board" / "Board.eprj3"
            source.parent.mkdir()
            source.write_text('{"name":"Board"}')
            page = source.parent / "sch" / "power.esch2"
            page.parent.mkdir()
            page.write_bytes(b"sheet data")
            backup = root / "capture" / "Board" / source.name
            backup.parent.parent.mkdir()
            _copy_saved(source, backup)
            self.assertEqual(backup.read_bytes(), source.read_bytes())
            self.assertEqual(
                (backup.parent / "sch" / page.name).read_bytes(), page.read_bytes()
            )
            with self.assertRaisesRegex(EasyEDAError, "outside the source project"):
                _copy_saved(source, source.parent / "nested" / source.name)
            (source.parent / "linked").symlink_to(page)
            with self.assertRaisesRegex(EasyEDAError, "Unsupported entry"):
                _copy_saved(source, root / "other" / "Board" / source.name)

    def test_conflicting_pose_is_refused_before_edit(self):
        baseline, task, plan = board()
        plan["moves"][0]["pose"]["x"] = 398
        with self.assertRaisesRegex(EasyEDAError, "conflict"):
            _preview(baseline, task, plan)

    def test_missing_outline_fails_closed(self):
        baseline, task, plan = board()
        baseline["sections"]["outline"] = {
            "status": "error",
            "message": "no board outline",
        }
        baseline["status"] = "partial"
        with self.assertRaisesRegex(EasyEDAError, "complete layout snapshot"):
            _preview(baseline, task, plan)

    def test_same_side_rotation_of_mirrored_native_pad(self):
        top, bottom = (120, 160), (80, 160)
        old = {"x": 100, "y": 160, "rotation": 0}
        new = {"x": 150, "y": 160, "rotation": 90}
        self.assertEqual(_moved(top, old, new), (150, 180))
        self.assertEqual(_moved(bottom, old, new), (150, 140))

    def test_ambiguous_physical_pad_requires_refinement(self):
        baseline, task, plan = board()
        extra = baseline["sections"]["pads"]["data"][0] | {"id": "movingb", "x": 111}
        baseline["sections"]["pads"]["data"].append(extra)
        baseline["digest"] = plan["baseline_digest"] = _layout_digest(baseline)
        with self.assertRaisesRegex(EasyEDAError, "found 2"):
            _preview(baseline, task, plan)

    def test_native_no_connection_marker_follows_only_its_own_moved_pad(self):
        before, task, plan = board()
        marker = {
            "errorType": "No Connection",
            "obj1": "movinga",
            "obj1Type": "SMD Pad",
            "position": {"x": 100.01, "y": 160},
            "layerIds": [1],
        }
        before["sections"]["drc"] = section([marker])
        before["digest"] = plan["baseline_digest"] = _layout_digest(before)
        _, moves = _preview(before, task, plan)
        after = deepcopy(before)
        after["sections"]["components"]["data"][0]["x"] = 150
        after["sections"]["pads"]["data"][0]["x"] = 150
        current = after["sections"]["drc"]["data"][0]
        current["position"]["x"] += 50
        self.assertEqual(_verify(before, after, task, moves)["status"], "verified")
        for change in (
            {"position": {"x": 151, "y": 160}},
            {"obj1": "fixeda"},
            {"layerIds": [2]},
        ):
            after["sections"]["drc"]["data"] = [current | change]
            self.assertEqual(
                _verify(before, after, task, moves)["differences"][
                    "new_drc_violations"
                ],
                [current | change],
            )

    def test_incomplete_drc_does_not_count_as_clean(self):
        report = {
            "status": "read",
            "data": {
                "state": "incomplete",
                "failedItems": 1,
                "totalCount": 0,
                "violations": [],
            },
        }
        self.assertEqual(_normalize_drc(report)["status"], "error")

    def test_unknown_embedded_drills_fail_required_hole_check(self):
        baseline, task, plan = board()
        task["require_holes"] = True
        with self.assertRaisesRegex(EasyEDAError, "complete hole coverage"):
            _preview(baseline, task, plan)


class SvgCoverageTests(unittest.TestCase):
    def test_native_null_drill_does_not_draw_a_hole(self):
        snap, _, _ = board()
        snap["sections"]["components"] = section([])
        pad = snap["sections"]["pads"]["data"][0] | {
            "id": "test-pad",
            "component_id": None,
        }
        snap["sections"]["pads"] = section([pad])
        snap["sections"]["source_records"] = section(
            {
                '["PAD","test-pad"]': {
                    "layerId": 1,
                    "defaultPad": {"padType": "RECT", "width": 40, "height": 60},
                },
            }
        )
        snap["sections"]["pad_geometry"] = section([{"id": "test-pad", "hole": None}])
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "board.svg"
            report = render_snapshot(snap, side="top", output=path)
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["holes"]["rendered"], 0)
            self.assertEqual(report["holes"]["pads_with_no_drill"], 1)
            self.assertEqual(report["pads"]["rendered"], 1)
            xml = ElementTree.parse(path).getroot()
            desc = xml.find("{http://www.w3.org/2000/svg}desc")
            self.assertEqual(json.loads(desc.text)["coverage"], "complete")
        snap["sections"]["pad_geometry"] = section([{"id": "test-pad"}])
        self.assertEqual(hole_coverage(snap)["status"], "partial")


if __name__ == "__main__":
    unittest.main()


def test_render_saved_snapshot_without_desktop_and_reject_changed_geometry(
    tmp_path, capsys
):
    from easyeda_powertoys._cli import main

    snapshot, _, _ = board()
    source, output = tmp_path / "before.json", tmp_path / "image.svg"
    source.write_text(json.dumps(snapshot))
    args = [
        "--client",
        str(tmp_path / "no desktop"),
        "layout",
        "render-snapshot",
        str(source),
        "--side",
        "top",
        "--out",
        str(output),
    ]
    assert main(args) == 3
    result = json.loads(capsys.readouterr().out)
    assert (
        result["status"] == "partial"
        and result["snapshot_digest"] == snapshot["digest"]
    )
    image = output.read_bytes()
    snapshot["sections"]["pads"]["data"][0]["x"] += 30
    source.write_text(json.dumps(snapshot))
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "BASELINE_CONFLICT"
    assert output.read_bytes() == image
