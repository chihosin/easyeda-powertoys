"""Test the Python and CLI behavior at the native desktop boundary."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from easyeda_powertoys import Client, EasyEDAError, skill_path
from easyeda_powertoys._cli import main

SESSION = "12345678-1234-1234-1234-123456789abc"
UNRELATED = "12345678-1234-1234-1234-123456789def"
TARGET = {"project": "project-id", "board": "Board With Spaces", "pcb": "selected-pcb"}
PROJECT = {"uuid": TARGET["project"], "name": "Project Copy"}
BOARDS = [
    {
        "name": TARGET["board"],
        "pcbs": [{"uuid": pcb, "name": "Same Display Name"}],
        "schematics": [],
    }
    for pcb in ("other-pcb", TARGET["pcb"])
]


class FakeDesktop:
    def __init__(self, executable: Path) -> None:
        self.executable = executable
        self.invokes = 0
        self.closed = []
        self.opened_path = None
        self.session_origin = "cli"
        self.reuse_unrelated = False
        self.change_target = False
        self.missing_origin = False
        self.reverse_pads = False

    def run(self, args, **kwargs):
        binary, *command = args
        assert Path(binary) == self.executable
        if command == ["--help"]:
            help_text = "JLCEDA Pro 4.1.126.test\nCommands:\n  doctor  \n  open  \n  invoke  \n  session/\n  doc/\n"
            return subprocess.CompletedProcess(args, 0, help_text, "")

        if command == ["doctor"]:
            value = {
                "endpoint": "test-endpoint",
                "connected": True,
                "versionMatch": True,
            }
        elif command == ["mode", "query"]:
            value = {"mode": "OFFLINE"}
        elif command[:3] == ["doc", "api", "--class-name"]:
            methods = {"PCB_Drc": [{"name": "getNetRules", "visibility": "beta"}]}
            value = {"methods": methods.get(command[3], [])}
        elif command == ["session", "list"]:
            value = [
                {"sessionId": UNRELATED, "origin": "cli", "path": "/unrelated.eprj2"}
            ]
            if self.opened_path is not None:
                value.append(
                    {
                        "sessionId": SESSION,
                        "origin": self.session_origin,
                        "path": self.opened_path,
                        "renderId": 7,
                        "headless": True,
                    }
                )
        elif command[0] == "open":
            assert command[1] == "--path" and command[3:] == ["--headless", "true"]
            self.opened_path = command[2]
            value = {
                "sessionId": UNRELATED if self.reuse_unrelated else SESSION,
                "renderId": 7,
                "path": self.opened_path,
                "headless": True,
            }
        elif command[:2] == ["session", "close"]:
            assert command[2:] == ["--session", SESSION, "--destroy", "true"]
            self.closed.append(SESSION)
            self.opened_path = None
            value = {"sessionId": SESSION, "status": "closed"}
        else:
            assert command[:3] == ["invoke", "--session", SESSION]
            assert command[3] == "--args" and command[5] == "--code-file"
            assert Path(command[6]).read_text(encoding="utf-8")
            self.invokes += 1
            arguments = json.loads(command[4])
            if arguments == {"operation": "inspect"}:
                value = {
                    "project": PROJECT,
                    "boards": BOARDS,
                    "client_version": "4.1.126",
                }
            else:
                assert arguments == {"operation": "snapshot", **TARGET}
                value = self.board_result()
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"ok": True, "value": value}), ""
        )

    def board_result(self):
        pads = [
            {
                "id": "p1",
                "component_id": None,
                "number": "1",
                "x": 125,
                "y": -75,
                "net": "VCC",
            },
            {
                "id": "p2",
                "component_id": None,
                "number": "2",
                "x": 25,
                "y": -85,
                "net": "",
            },
        ]
        identity = {**TARGET, "tab": "target-tab"}
        origin = (
            {"status": "unsupported", "message": "No canvas-origin method."}
            if self.missing_origin
            else {"status": "read", "data": {"x": 25, "y": -75}}
        )
        return {
            "client_version": "4.1.126",
            "identity_before": identity,
            "identity_after": {**identity, "pcb": "other-pcb"}
            if self.change_target
            else identity,
            "project": PROJECT,
            "board": BOARDS[1],
            "target": TARGET,
            "sections": {
                "components": {"status": "empty", "data": []},
                "pads": {
                    "status": "read",
                    "data": list(reversed(pads)) if self.reverse_pads else pads,
                },
                "rules": {"status": "read", "data": {"configuration": {"name": ""}}},
                "origin": origin,
            },
        }


@pytest.fixture
def fake(tmp_path, monkeypatch):
    binary = tmp_path / "Desktop Pro With Spaces"
    binary.touch(mode=0o700)
    desktop = FakeDesktop(binary.resolve())
    monkeypatch.setattr(subprocess, "run", desktop.run)
    monkeypatch.delenv("EASYEDA_MONKEY_STATE_DIR", raising=False)
    monkeypatch.setenv("EASYEDA_POWERTOYS_STATE_DIR", str(tmp_path / "user state"))
    return desktop


def test_session_state_overrides(fake, tmp_path, monkeypatch):
    from easyeda_powertoys.client import _state_dir

    state = tmp_path / "user state"
    monkeypatch.setenv("EASYEDA_MONKEY_STATE_DIR", str(state / ".." / state.name))
    assert _state_dir() == state.resolve()
    monkeypatch.delenv("EASYEDA_POWERTOYS_STATE_DIR")
    assert _state_dir() == state.resolve()
    monkeypatch.setenv("EASYEDA_POWERTOYS_STATE_DIR", str(tmp_path / "other"))
    path = tmp_path / "copy.eprj2"
    path.touch()
    with pytest.raises(EasyEDAError) as error:
        Client(fake.executable).open_project(path)
    assert error.value.code == "STATE_DIR_CONFLICT"
    assert not state.exists() and not (tmp_path / "other").exists()
    assert fake.opened_path is None and not fake.closed


def test_default_state_does_not_adopt_legacy_sessions(fake, tmp_path, monkeypatch):
    from easyeda_powertoys.client import _state_dir

    monkeypatch.delenv("EASYEDA_POWERTOYS_STATE_DIR")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    state = _state_dir()
    assert state.name == "easyeda_powertoys" and state.is_relative_to(tmp_path)
    legacy = state.with_name("easyeda_monkey")
    monkeypatch.setenv("EASYEDA_MONKEY_STATE_DIR", str(legacy))
    path = tmp_path / "copy.eprj2"
    path.touch()
    client = Client(fake.executable)
    client.open_project(path)
    receipt = client._receipt_path(SESSION)
    before = receipt.read_bytes()
    monkeypatch.delenv("EASYEDA_MONKEY_STATE_DIR")
    with pytest.raises(EasyEDAError) as error:
        client.close_project(SESSION)
    assert error.value.code == "SESSION_NOT_OWNED"
    assert receipt.read_bytes() == before and not state.exists() and not fake.closed


def test_open_and_close_only_own_headless_sessions(fake, tmp_path, capsys):
    path = tmp_path / "Project Ω copy with spaces.eprj3"
    path.mkdir()
    executable = ["--client", str(fake.executable)]
    assert main([*executable, "project", "open", str(path)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["session"] == SESSION and result["path"] == path.as_posix()
    assert fake.opened_path == path.as_posix()
    assert main([*executable, "project", "close", "--session", UNRELATED]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "SESSION_NOT_OWNED"
    fake.session_origin = "user"
    assert main([*executable, "project", "close", "--session", SESSION]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "SESSION_NOT_OWNED"
    assert fake.closed == []
    fake.session_origin = "cli"
    assert main([*executable, "project", "close", "--session", SESSION]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "closed"
    assert fake.closed == [SESSION]


def test_open_refuses_to_claim_existing_native_session(fake, tmp_path):
    path = tmp_path / "Project.eprj2"
    path.touch()
    fake.reuse_unrelated = True
    client = Client(fake.executable)
    with pytest.raises(EasyEDAError) as error:
        client.open_project(path)
    assert error.value.code == "SESSION_REUSED"
    with pytest.raises(EasyEDAError) as error:
        client.close_project(UNRELATED)
    assert error.value.code == "SESSION_NOT_OWNED"
    assert fake.closed == []


def test_inspect_and_snapshot_exact_same_name_selection(fake):
    client = Client(fake.executable)
    inspected = client.inspect_project(SESSION)
    assert [board["pcbs"][0]["name"] for board in inspected["boards"]] == [
        "Same Display Name"
    ] * 2
    first = client.snapshot(SESSION, **TARGET)
    assert first["target"] == TARGET
    assert fake.invokes == 2
    assert first["status"] == "complete"
    assert first["sections"]["components"] == {"status": "empty", "data": []}
    pads = first["sections"]["pads"]["data"]
    assert (pads[0]["x_nm"], pads[0]["y_nm"], pads[0]["net"]) == (2_540_000, 0, "VCC")
    assert (pads[1]["x_nm"], pads[1]["y_nm"], pads[1]["net"]) == (0, -254_000, "")
    assert (pads[0]["x"], pads[0]["y"]) == (125, -75)
    fake.reverse_pads = True
    assert client.snapshot(SESSION, **TARGET)["digest"] == first["digest"]
    assert fake.invokes == 3
    fake.change_target = True
    with pytest.raises(EasyEDAError) as error:
        client.snapshot(SESSION, **TARGET)
    assert error.value.code == "TARGET_MISMATCH"


def test_partial_snapshot_writes_usable_data_and_does_not_claim_a_baseline(
    fake, tmp_path, capsys
):
    fake.missing_origin = True
    output = tmp_path / "Partial Snapshot.json"
    assert (
        main(
            [
                "--client",
                str(fake.executable),
                "snapshot",
                "--session",
                SESSION,
                "--project",
                TARGET["project"],
                "--board",
                TARGET["board"],
                "--pcb",
                TARGET["pcb"],
                "--out",
                str(output),
            ]
        )
        == 3
    )
    assert json.loads(capsys.readouterr().out) == {
        "status": "partial",
        "target": TARGET,
        "digest": None,
        "path": str(output),
    }
    snapshot = json.loads(output.read_text(encoding="utf-8"))
    assert snapshot["sections"]["origin"]["status"] == "unsupported"
    assert "data" not in snapshot["sections"]["origin"]
    pad = snapshot["sections"]["pads"]["data"][0]
    assert (pad["x"], pad["y"], pad["net"]) == (125, -75, "VCC")
    assert "x_nm" not in pad and "y_nm" not in pad


def test_doctor_reports_documented_beta_methods_and_skill_works_without_client(
    fake, capsys
):
    result = Client(fake.executable).doctor(freerouting=fake.executable.parent / "missing-engine")
    assert result["freerouting"]["status"] == "unavailable"
    assert result["status"] == "ready" and result["mode"] == "OFFLINE"
    assert result["capabilities"]["documented_read_apis"]["PCB_Drc"] == {
        "getCurrentRuleConfiguration": False,
        "getNetRules": True,
        "getRegionRules": False,
        "getNetByNetRules": False,
    }
    assert main(["--client", "/missing", "skill", "path"]) == 0
    assert Path(json.loads(capsys.readouterr().out)["path"]) == skill_path()
    assert "easyeda-powertoys snapshot" in skill_path().read_text(encoding="utf-8")


def test_saved_closed_session_does_not_keep_the_project_busy(fake, monkeypatch):
    client = Client(fake.executable)
    records = [
        {"sessionId": SESSION, "status": "closed", "path": "/board.eprj2"},
        {"sessionId": UNRELATED, "path": "/different.eprj2"},
    ]
    monkeypatch.setattr(client._desktop, "call", lambda *args: records)
    assert list(client._sessions()) == [UNRELATED]


def test_list_desktop_windows_without_claiming_the_user_session(fake, capsys):
    fake.opened_path = ""
    fake.session_origin = "user"
    args = ["--client", str(fake.executable), "project"]
    assert main([*args, "sessions"]) == 0
    rows = json.loads(capsys.readouterr().out)["sessions"]
    assert [(row["session"], row["origin"], row["path"]) for row in rows] == [
        (UNRELATED, "cli", "/unrelated.eprj2"), (SESSION, "user", ""),
    ]
    assert main([*args, "close", "--session", SESSION]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "SESSION_NOT_OWNED"
    assert fake.closed == []


@pytest.mark.parametrize("state", ["disconnected", "version_mismatch"])
def test_doctor_stops_at_unready_bridge(fake, monkeypatch, capsys, state):
    """The next command could start Pro even after a disconnected result."""
    calls = []

    def run(args, **kwargs):
        _, *cmd = args
        calls.append(cmd)
        if cmd == ["--help"]:
            return fake.run(args, **kwargs)
        assert cmd == ["doctor"]
        bridge = {
            "connected": state == "version_mismatch",
            "versionMatch": False,
            "endpoint": "test-endpoint",
        }
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"ok": True, "value": bridge}), ""
        )

    monkeypatch.setattr(subprocess, "run", run)
    assert main(["--client", str(fake.executable), "doctor", "--native-only"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == state and result["mode"] is None
    assert result["capabilities"]["native_commands"]["doc"]
    assert result["capabilities"]["documented_read_apis"] == {}
    assert calls == [["--help"], ["doctor"]]
