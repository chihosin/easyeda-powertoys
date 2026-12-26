"""Exercise C1 through the CLI and an isolated Freerouting process boundary."""

from __future__ import annotations

import _thread
import base64
import hashlib
import json
import threading
from pathlib import Path

import pytest
from easyeda_powertoys import EasyEDAError
from easyeda_powertoys._cli import main
from easyeda_powertoys.route_checks import verify_route
from easyeda_powertoys.routing import route_status, verify_route_delivery

TARGET = {"project": "copy-uuid", "board": "Board 1", "pcb": "target-pcb"}
DSN = b"""(PCB native
  (resolution mil 1000)
  (structure (boundary (path signal 0 0 0 0 800 1200 800 1200 0 0 0))
             (layer TopLayer) (layer BottomLayer)
             (keepout zone (polygon TopLayer 0 400 400 400 500 500 500 500 400))
             (keepout zone2 (polygon BottomLayer 0 400 400 400 500 500 500 500 400)))
  (placement (component u1 (place u1 0 0 front 0)))
  (library (image u1 (pin smd p1 200 240) (pin smd p2 1000 240)
                     (pin smd p3 200 560) (pin smd p4 600 560) (pin hole h1 1000 700))
           (padstack smd (shape (circle TopLayer 50 0 0)))
           (padstack hole (shape (circle TopLayer 60 0 0)) (shape (circle BottomLayer 60 0 0)))
           (padstack via0 (shape (circle TopLayer 32)) (shape (circle BottomLayer 32))))
  (network (net "SIG (Test)" (pins u1-p1 u1-p2)) (net KEEP (pins u1-p3 u1-p4))
           (class "SIG (Test)" "SIG (Test)" (circuit (use_via via0)) (rule (width 10) (clearance 4.02))))
  (wiring (wire (path TopLayer 12 200 560 600 560) (net KEEP) (type protect))
          (via via0 600 560 (net KEEP) (type protect))))
"""
ENGINE = """#!/usr/bin/env python3
import os
import sys
import time
from pathlib import Path

dsn = Path(sys.argv[sys.argv.index('-de') + 1])
ses = Path(sys.argv[sys.argv.index('-do') + 1])
mode = os.environ.get('EASYEDA_TEST_ENGINE_MODE', 'ok')
print('Freerouting CLI v2.6.0', flush=True)
if mode == 'sleep':
    ses.write_text('(session incomplete')
    time.sleep(20)
if mode == 'missing':
    sys.exit(0)
if mode == 'tamper':
    dsn.chmod(0o600)
    dsn.write_bytes(dsn.read_bytes() + b' ')
stem = 'different-design' if mode == 'stale' else dsn.stem
selected = '(net "SIG (Test)" (wire (path TopLayer 10000 1000000 240000 200000 240000)))'
other = '(net KEEP (wire (path TopLayer 12000 600000 560000 200000 560000) (type protect)))'
network = '' if mode == 'unrouted' else other + '\\n   ' + selected
payload = (f'(session "{stem}"\\n (base_design "{stem}")\\n (placement)'
           f'\\n (routes (resolution mil 1000) (library_out) (network_out {network})))\\n')
if mode == 'corrupt':
    payload = payload[:-3]
ses.write_text(payload)
"""


def _board(routed: bool, observation: int) -> dict:
    pads = [
        {"PrimitiveId": "p1", "Net": "SIG (Test)", "Layer": 1, "X": 200, "Y": 240},
        {"PrimitiveId": "p2", "Net": "SIG (Test)", "Layer": 1, "X": 1000, "Y": 240},
        {"PrimitiveId": "p3", "Net": "KEEP", "Layer": 1, "X": 200, "Y": 560},
        {"PrimitiveId": "p4", "Net": "KEEP", "Layer": 1, "X": 600, "Y": 560},
    ]
    for pad in pads:
        pad.update(Pad=["ELLIPSE", 50, 50], Rotation=0)
    gaps = [
        {
            "primitiveId": f"rat-{observation}",
            "net": "SIG (Test)",
            "startId": "p1",
            "endId": "p2",
        }
    ]
    protected = {
        "PrimitiveId": "t1",
        "Net": "KEEP",
        "Layer": 1,
        "StartX": 200,
        "StartY": 560,
        "EndX": 600,
        "EndY": 560,
        "LineWidth": 12,
        "PrimitiveLock": True,
    }
    line = {
        "PrimitiveId": "t2",
        "Net": "SIG (Test)",
        "Layer": 1,
        "StartX": 200,
        "StartY": 240,
        "EndX": 1000,
        "EndY": 240,
        "LineWidth": 10,
        "PrimitiveLock": False,
    }
    return {
        "lines": [protected, line] if routed else [protected],
        "vias": [
            {
                "PrimitiveId": "v1",
                "Net": "KEEP",
                "X": 600,
                "Y": 560,
                "ViaType": 0,
                "Diameter": 32,
                "HoleDiameter": 16,
                "PrimitiveLock": True,
            }
        ],
        "pads": pads,
        "components": [],
        "ratlines": [] if routed else gaps,
        "outline": [{"path": [0, 0, "L", 0, 800, 1200, 800, 1200, 0, 0, 0]}],
        "origin": {"offsetX": 0, "offsetY": 0},
        "holes": [
            {"PrimitiveId": "h1", "Layer": 12, "path": [["CIRCLE", 1000, 700, 30]]}
        ],
        "regions": [
            {
                "PrimitiveId": "zone",
                "Layer": 12,
                "path": [[400, 400, "L", 400, 500, 500, 500, 500, 400, 400, 400]],
            }
        ],
        "stackup": {
            "layers": [
                {"kind": "copper", "layerId": 1},
                {"kind": "copper", "layerId": 2},
            ]
        },
        "rules": {},
        "unsupported": {},
        "drc": {
            "checkedAt": observation,
            "state": "passed" if routed else "failed",
            "failedItems": 0,
            "totalCount": 0 if routed else 1,
            "violations": [] if routed else [{"errorType": "No Connection"}],
            "groups": [
                {"name": name, "count": int(not routed and name == "Connection Error")}
                for name in (
                    "Physical Error",
                    "Connection Error",
                    "Clearance Error",
                    "Netlist Error",
                )
            ],
        },
    }


class NativeCopy:
    def task(self):
        from contextlib import nullcontext

        return nullcontext(self)

    def __init__(self, source: Path) -> None:
        self.source = source
        self.source_open = False
        self._desktop = self
        self.sessions = {}
        self.runs = 0
        self.observations = 0
        self.dsn = DSN
        self.imports = []
        self.break_saved_route = False
        self.extra_lines = {}

    def require_connection(self, *, allow_disconnected):
        return {"connected": True}

    def _sessions(self):
        if self.source_open:
            return {"user-session": {"path": str(self.source)}}
        return {}

    def open_project(self, path):
        assert path != self.source
        self.runs += 1
        session = f"session-{self.runs}"
        self.sessions[session] = path
        return {"session": session}

    def close_project(self, session):
        del self.sessions[session]

    def inspect_project(self, session):
        assert session in self.sessions
        return {
            "project": {"uuid": TARGET["project"]},
            "client_version": "4.1.126",
            "boards": [{"name": TARGET["board"], "pcbs": [{"uuid": TARGET["pcb"]}]}],
        }

    def _invoke(self, session, script, arguments):
        assert script == "route.js"
        path = self.sessions[session]
        assert {key: arguments[key] for key in TARGET} == TARGET
        operation = arguments["operation"]
        if operation == "observe":
            self.observations += 1
            routed = path.read_bytes().endswith(b"routed")
            state = _board(routed, self.observations)
            state["lines"].extend(self.extra_lines.get(routed, []))
            return state
        if operation == "export":
            return {"dsn_base64": base64.b64encode(self.dsn).decode()}
        assert operation == "import"
        self.imports.append(base64.b64decode(arguments["ses_base64"]))
        if not self.break_saved_route:
            path.write_bytes(path.read_bytes() + b" routed")
        return {"saved": True, "imported": True}


@pytest.fixture
def job(tmp_path, monkeypatch):
    source = tmp_path / "Input Fixture.eprj2"
    source.write_bytes(b"closed project")
    native = NativeCopy(source)
    monkeypatch.setattr("easyeda_powertoys.routing_cli.Client", lambda path: native)
    executable = tmp_path / "freerouting test"
    executable.write_text(ENGINE)
    executable.chmod(0o700)
    out = tmp_path / "candidate run"
    arguments = [
        "pcb",
        "route",
        "--engine",
        "freerouting",
        "--source",
        str(source),
        "--board",
        TARGET["board"],
        "--pcb",
        TARGET["pcb"],
        "--net",
        "SIG (Test)",
        "--out",
        str(out),
        "--freerouting",
        str(executable),
    ]
    return native, out, arguments


def test_public_route_saves_only_selected_copper_and_reopens(job, monkeypatch, capsys):
    native, out, arguments = job
    assert main(arguments) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["status"] == "verified"
    assert receipt["proof"]["added_lines"][0]["LineWidth"] == 10
    assert receipt["proof"]["protected_vias"] == 1
    assert receipt["proof"]["violations"] == receipt["proof"]["ratlines"] == 0
    assert receipt["proof"]["dangling_tracks"] == {
        "before": 0,
        "after": 0,
        "blocking": 0,
    }
    assert receipt["source"]["unchanged"]
    assert (
        receipt["engine"]["launches"] == 1 and receipt["engine"]["version"] == "2.6.0"
    )
    assert len(receipt["sessions"]) == 3 and all(
        row["closed"] for row in receipt["sessions"]
    )
    assert native.sessions == {} and native.source.read_bytes() == b"closed project"

    original = (out / "candidate.ses").read_bytes()
    protected = b"(net KEEP (wire (path TopLayer 12000 600000 560000 200000 560000) (type protect)))"
    assert protected in original
    assert (
        native.imports
        == [(out / "import.ses").read_bytes()]
        == [original.replace(protected, b"")]
    )
    assert all(
        hashlib.sha256((out / ref["file"]).read_bytes()).hexdigest() == ref["sha256"]
        for ref in receipt["artifacts"].values()
    )
    assert (out / receipt["artifacts"]["dsn"]["file"]).read_bytes() == DSN

    def no_client(path):
        pytest.fail("Reading a completed job contacted the desktop.")

    monkeypatch.setattr("easyeda_powertoys.routing_cli.Client", no_client)
    assert main(["pcb", "route-status", "--out", str(out)]) == 0
    assert json.loads(capsys.readouterr().out) == receipt
    assert main(["pcb", "route-log", "--out", str(out)]) == 0
    assert "Freerouting CLI v2.6.0" in json.loads(capsys.readouterr().out)["log"]


def test_saved_route_with_zero_drc_cannot_certify_a_dangling_branch(job, capsys):
    native, out, arguments = job
    branch = {
        **_board(True, 0)["lines"][-1],
        "PrimitiveId": "stub",
        "StartX": 600,
        "EndX": 600,
        "StartY": 240,
        "EndY": 300,
    }
    native.extra_lines = {False: [branch], True: [branch]}
    assert main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "DANGLING_TRACKS"
    receipt = route_status(out)
    assert receipt["native_import"]["status"] == "saved"
    assert receipt["status"] == "failed" and "project" not in receipt["artifacts"]
    for phase, ends in (("before", [[600, 240], [600, 300]]), ("after", [[600, 300]])):
        report = json.loads((out / f"dangling-{phase}.json").read_bytes())
        assert report["issue_count"] == 1
        assert report["issues"][0]["open_ends_mil"] == ends
    assert native.source.read_bytes() == b"closed project"


def test_check_dangling_is_read_only_and_rejects_the_wrong_project(job, capsys):
    native, out, _ = job
    path = out.with_suffix(".eprj2")
    path.write_bytes(b"project")
    session = native.open_project(path)["session"]
    arguments = [
        "pcb",
        "check-dangling",
        "--session",
        session,
        "--board",
        TARGET["board"],
        "--pcb",
        TARGET["pcb"],
        "--project",
    ]
    assert main([*arguments, "other-uuid"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "INVALID_TARGET"
    assert native.observations == 0
    native.extra_lines[False] = [
        {
            **_board(False, 0)["lines"][0],
            "PrimitiveId": "stub",
            "StartX": 400,
            "EndX": 400,
            "EndY": 650,
        }
    ]
    assert main([*arguments, TARGET["project"]]) == 3
    result = json.loads(capsys.readouterr().out)
    assert result["target"] == TARGET and result["issue_count"] == 1
    assert result["issues"][0]["primitive_id"] == "stub"
    assert native.imports == [] and native.sessions[session] == path
    assert path.read_bytes() == b"project"


@pytest.mark.parametrize(
    ("mode", "code"),
    [
        ("stale", "STALE_SES"),
        ("corrupt", "INVALID_SES"),
        ("missing", "MISSING_SES"),
        ("unrouted", "NET_NOT_ROUTED"),
        ("tamper", "STALE_ARTIFACT"),
    ],
)
def test_invalid_candidate_never_imports_or_changes_input(
    job, monkeypatch, capsys, mode, code
):
    native, out, arguments = job
    monkeypatch.setenv("EASYEDA_TEST_ENGINE_MODE", mode)
    assert main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == code
    receipt = route_status(out)
    assert receipt["status"] == "failed" and receipt["engine"]["launches"] == 1
    assert {"baseline", "after", "dsn", "log"} <= receipt["artifacts"].keys()
    assert ("original_ses" in receipt["artifacts"]) is (mode != "missing")
    assert native.sessions == {} and native.imports == []
    assert (
        native.source.read_bytes()
        == (out / "candidate.eprj2").read_bytes()
        == b"closed project"
    )
    assert receipt["source"]["unchanged"]


def test_empty_dsn_never_starts_engine(job, capsys):
    native, out, arguments = job
    native.dsn = b""
    assert main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "EMPTY_DSN"
    receipt = route_status(out)
    assert "engine" not in receipt
    assert {"baseline", "after", "dsn"} <= receipt["artifacts"].keys()
    assert native.source.read_bytes() == b"closed project"


def test_native_import_success_does_not_certify_open_saved_pcb(job, capsys):
    native, out, arguments = job
    native.break_saved_route = True
    assert main(arguments) == 1
    assert (
        json.loads(capsys.readouterr().out)["error"]["code"]
        == "ROUTE_VERIFICATION_FAILED"
    )
    receipt = route_status(out)
    assert (
        receipt["status"] == "failed" and receipt["native_import"]["status"] == "saved"
    )
    assert "after" in receipt["artifacts"] and "project" not in receipt["artifacts"]
    assert len(native.imports) == 1 and native.source.read_bytes() == b"closed project"


def test_open_source_is_rejected_and_existing_job_is_untouched(job, capsys):
    native, out, arguments = job
    native.source_open = True
    assert main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "SOURCE_OPEN"
    original = (out / "status.json").read_bytes()
    assert main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "OUTPUT_EXISTS"
    assert (out / "status.json").read_bytes() == original
    assert native.runs == 0 and native.source.read_bytes() == b"closed project"


def test_folder_candidate_publication_and_zero_launch_replay(
    job, tmp_path, capsys, monkeypatch
):
    native, out, arguments = job
    root = tmp_path / "Folder Fixture"
    root.mkdir()
    project = root / "Folder Fixture.eprj3"
    project.write_bytes(b"closed project")
    footprint = root / "embedded footprint"
    footprint.write_bytes(b"physical pads")
    native.source = project
    arguments[arguments.index("--source") + 1] = str(project)
    assert main([*arguments, "--preview"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["source"]["unchanged"]
    assert receipt["engine"]["launches"] == 1

    def no_client(path):
        pytest.fail("Candidate publication contacted the desktop.")

    monkeypatch.setattr("easyeda_powertoys.routing_cli.Client", no_client)
    delivery = tmp_path / "delivery"
    command = ["pcb", "route-apply", "--candidate", str(out), "--out", str(delivery)]
    assert main(command) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "applied" and result["engine_launches"] == 0
    saved = Path(result["project"])
    assert saved.read_bytes() == b"closed project routed"
    assert (saved.parent / footprint.name).read_bytes() == footprint.read_bytes()
    assert main(command) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "already_applied"
    assert (
        verify_route_delivery(candidate=out, project=saved)["candidate_id"]
        == receipt["candidate_id"]
    )

    footprint.write_bytes(b"edited after preview")
    assert main(command) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "STALE_SOURCE"
    footprint.write_bytes(b"physical pads")

    tampered = out / "import.ses"
    tampered.chmod(0o600)
    tampered.write_bytes(tampered.read_bytes() + b" ")
    assert main(command) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "STALE_ARTIFACT"
    assert saved.read_bytes() == b"closed project routed"


def test_folder_dsn_missing_keepout_fails_before_solve(job, tmp_path, capsys):
    native, out, arguments = job
    root = tmp_path / "Keepout case"
    root.mkdir()
    project = root / "Keepout case.eprj3"
    project.write_bytes(b"closed project")
    native.source = project
    native.dsn = DSN.replace(
        b"(keepout zone2 (polygon BottomLayer 0 400 400 400 500 500 500 500 400))", b""
    )
    arguments[arguments.index("--source") + 1] = str(project)
    assert main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "INVALID_DSN"
    assert "engine" not in route_status(out)
    assert native.imports == [] and project.read_bytes() == b"closed project"


def test_native_graph_checks_all_physical_ends_at_a_branch():
    before, after = _board(False, 1), _board(True, 2)
    third = {
        "PrimitiveId": "branch",
        "Net": "SIG (Test)",
        "Layer": 1,
        "X": 600,
        "Y": 350,
    }
    before["pads"].append(third)
    after["pads"].append(third)
    branch = {
        **after["lines"][-1],
        "PrimitiveId": "leg",
        "StartX": 600,
        "EndX": 600,
        "StartY": 240,
        "EndY": 350,
    }
    after["lines"].append(branch)
    assert verify_route(before, after, "SIG (Test)")["pads"] == ["p1", "p2", "branch"]
    branch["StartY"] = 300
    with pytest.raises(EasyEDAError, match="physical endpoints"):
        verify_route(before, after, "SIG (Test)")


@pytest.mark.parametrize(
    ("section", "field", "value"), [("lines", "LineWidth", 8), ("vias", "ViaType", 1)]
)
def test_native_proof_rejects_changes_to_locked_unselected_copper(
    section, field, value
):
    before, after = _board(False, 1), _board(True, 2)
    after[section][0][field] = value
    with pytest.raises(EasyEDAError, match=f"Protected {section}"):
        verify_route(before, after, "SIG (Test)")


def test_import_timeout_keeps_unconfirmed_candidate_even_if_copy_changed(
    job, capsys, monkeypatch
):
    native, out, arguments = job
    invoke = native._invoke

    def timeout(session, script, arguments):
        result = invoke(session, script, arguments)
        if arguments["operation"] == "import":
            raise EasyEDAError("REQUEST_TIMEOUT", "Import response did not arrive.")
        return result

    monkeypatch.setattr(native, "_invoke", timeout)
    assert main(arguments) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "REQUEST_TIMEOUT"
    receipt = route_status(out)
    assert receipt["native_import"]["status"] == "unconfirmed"
    assert "after" in receipt["artifacts"] and "project" not in receipt["artifacts"]
    assert native.source.read_bytes() == b"closed project"
    assert len(native.imports) == receipt["engine"]["launches"] == 1


@pytest.mark.parametrize(
    ("interrupt", "state", "code"),
    [
        (False, "timed_out", "ROUTE_TIMEOUT"),
        (True, "cancelled", "ROUTE_CANCELLED"),
    ],
)
def test_interrupted_solver_preserves_evidence_and_never_imports(
    job, capsys, monkeypatch, interrupt, state, code
):
    native, out, arguments = job
    monkeypatch.setenv("EASYEDA_TEST_ENGINE_MODE", "sleep")
    done = threading.Event()

    def cancel_after_solver_writes():
        if interrupt:
            while not done.wait(0.01):
                if (out / "candidate.ses").is_file():
                    _thread.interrupt_main()
                    return

    interrupter = threading.Thread(target=cancel_after_solver_writes)
    interrupter.start()
    try:
        assert main([*arguments, "--timeout", "3" if interrupt else "0.2"]) == 1
    finally:
        done.set()
        interrupter.join()
    assert json.loads(capsys.readouterr().out)["error"]["code"] == code
    receipt = route_status(out)
    assert receipt["status"] == state and receipt["engine"]["launches"] == 1
    assert receipt["engine"]["exit_code"] != 0
    assert (
        receipt["source"]["unchanged"]
        and native.source.read_bytes() == b"closed project"
    )
    assert native.imports == [] and native.sessions == {}
    assert {"baseline", "after", "log", "original_ses"} <= receipt["artifacts"].keys()
