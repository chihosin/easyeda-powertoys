"""Drive both wheel packages with the Pro process boundary replaced."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from easyeda_cruncher._cli import main
from easyeda_powertoys import Client, EasyEDAError, Project


class Desktop:
    def __init__(self):
        self.mode = "HALF_OFFLINE"
        self.mode_after_copy = None
        self.connected = self.matches = True
        self.target = "pcb"
        self.user = {"sessionId": "7", "origin": "user", "path": "/user.eprj3"}
        self.rows = [self.user]
        self.opened = self.closed = None
        self.reuse = self.switch = False
        self.headless = True
        self.open_result = {}
        self.close_result = {"sessionId": "8", "status": "closed"}
        self.live = {"selection": [], "tab": "tab", "source": "a" * 64}
        self.keep_binding = False
        self.extensions = []
        self.change_during_listing = False
        self.queries = 0

    def run(self, args, **kwargs):
        executable, *cmd = args
        assert Path(executable) == Path(sys.executable).resolve()
        if cmd == ["--help"]:
            return subprocess.CompletedProcess(args, 0, "JLCEDA Pro 4.1.128.test\n", "")
        if cmd in (["open", "--help"], ["mode", "query", "--help"]):
            return subprocess.CompletedProcess(args, 0, "Usage", "")
        if cmd == ["doctor"]:
            value = {
                "endpoint": "Pro",
                "connected": self.connected,
                "versionMatch": self.matches,
            }
        elif cmd == ["mode", "query"]:
            value = {"mode": self.mode}
            if self.mode_after_copy:
                self.mode = self.mode_after_copy
        elif cmd == ["session", "list"]:
            value = self.rows
        elif cmd == ["functions", "--session", "8"]:
            self.queries += 1
            value = self.extensions
            if self.change_during_listing:
                self.live["source"] = "c" * 64
        elif cmd[0] == "open":
            assert cmd[1] == "--path" and cmd[3:] == [
                "--headless",
                "true" if self.headless else "false",
            ]
            self.opened = Path(cmd[2])
            assert self.opened.is_file()
            value = {
                "sessionId": "8",
                "origin": "cli",
                "headless": self.headless,
                "renderId": 3,
                "path": cmd[2],
                **self.open_result,
            }
            if self.reuse:
                value = self.user
            else:
                self.rows.append(value)
        elif cmd[:3] == ["invoke", "--session", "8"]:
            payload = json.loads(cmd[4])
            if Path(cmd[6]).name == "focus.js":
                assert (
                    payload["project"] == "editor-project" and payload["pcb"] == "pcb"
                )
                if "ids" in payload:
                    assert payload["expected"] == self.live["source"]
                    assert payload["ids"] == ["line"]
                    self.live["selection"] = [] if payload["clear"] else payload["ids"]
                return subprocess.CompletedProcess(
                    args, 0, json.dumps({"ok": True, "value": self.live}), ""
                )
            assert payload == {"operation": "inspect"}
            value = {
                "project": {"uuid": "editor-project"},
                "client_version": "4.1.128",
                "boards": [
                    {
                        "uuid": "board",
                        "name": "A",
                        "pcbs": [{"uuid": self.target}],
                        "schematics": [],
                    }
                ],
            }
            if self.switch:
                self.rows[1]["origin"] = "user"
        else:
            assert cmd == [
                "session",
                "close",
                "--session",
                "8",
                "--destroy",
                "true" if self.headless else "false",
            ]
            self.closed = "8"
            if not self.keep_binding:
                self.rows[1].update(status="closed", path=None)
            value = self.close_result
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"ok": True, "value": value}), ""
        )


@pytest.fixture
def desktop(monkeypatch, manifest, tmp_path, capsys):
    state = tmp_path / "state"
    work = tmp_path / "work"
    work.mkdir()
    host = Desktop()
    monkeypatch.delenv("EASYEDA_MONKEY_STATE_DIR", raising=False)
    monkeypatch.setenv("EASYEDA_POWERTOYS_STATE_DIR", str(state))
    monkeypatch.setattr(subprocess, "run", host.run)

    def call(status):
        original = Project.read(manifest).digest
        assert (
            main(
                [
                    "session-check",
                    "--client",
                    sys.executable,
                    "--path",
                    str(manifest),
                    "--work-dir",
                    str(work),
                ]
            )
            == status
        )
        assert Project.read(manifest).digest == original
        assert host.rows[0] == {
            "sessionId": "7",
            "origin": "user",
            "path": "/user.eprj3",
        }
        return json.loads(capsys.readouterr().out)

    return host, work, state, call


@pytest.mark.parametrize(
    ("attr", "value", "code"),
    [
        ("mode", "OFFLINE", "INVALID_MODE"),
        ("mode", "ONLINE", "INVALID_MODE"),
        ("matches", False, "BRIDGE_VERSION_MISMATCH"),
        ("connected", False, "BRIDGE_DISCONNECTED"),
    ],
)
def test_refuse_before_copy(desktop, attr, value, code):
    host, work, state, call = desktop
    setattr(host, attr, value)
    assert call(1)["error"]["code"] == code
    assert host.opened is host.closed is None
    assert not list(work.iterdir()) and not state.exists()


def test_open_close_copy(desktop):
    host, work, state, call = desktop
    result = call(0)
    assert host.opened.is_relative_to(work.resolve())
    assert result["pcb"] == "pcb" and result["project"] == "editor-project"
    assert result["session"] == host.closed == "8" and result["status"] == "closed"
    assert not list(work.iterdir()) and not list(state.rglob("*.json"))


def test_target_mismatch_releases_only_owned_copy(desktop):
    host, _work, state, call = desktop
    host.target = "wrong-pcb"
    error = call(1)["error"]
    assert error["code"] == "TARGET_MISMATCH"
    assert host.closed == "8" and host.opened.exists()
    assert str(host.opened.parent.parent) in error["message"]
    assert not list(state.rglob("*.json"))


@pytest.mark.parametrize(
    ("attr", "code"),
    [
        ("switch", "SESSION_NOT_OWNED"),
        ("reuse", "SESSION_REUSED"),
    ],
)
def test_ownership_lost_keeps_workspace(desktop, attr, code):
    host, _work, _state, call = desktop
    setattr(host, attr, True)
    assert call(1)["error"]["code"] == code
    assert host.closed is None and host.opened.exists()


def test_late_mode_switch_stops_open(desktop):
    host, _work, _state, call = desktop
    host.mode_after_copy = "ONLINE"
    assert call(1)["error"]["code"] == "INVALID_MODE"
    assert host.opened is host.closed is None


@pytest.fixture
def workstation(desktop, capsys):
    def desktop_cmd(operation, path, *args, status=0):
        assert (
            main(
                [
                    "pcb" if operation in ("focus", "inspect", "props") else "desktop",
                    operation,
                    "--client",
                    sys.executable,
                    "--path",
                    str(path),
                    *args,
                ]
            )
            == status
        )
        return json.loads(capsys.readouterr().out)

    return desktop_cmd


@pytest.mark.parametrize("visible", [False, True])
def test_reconnect_and_stop_only_unchanged_managed_copy(
    desktop, manifest, workstation, visible
):
    host, work, state, _ = desktop
    host.headless = not visible
    desktop_cmd = workstation
    live = host.live
    flags = ["--visible"] if visible else []
    opened = desktop_cmd("launch", manifest, "--copy", str(work / "private"), *flags)
    path = Path(opened["path"])
    assert opened["is_dirty"] is None and path != manifest

    def stop(code):
        assert (
            desktop_cmd("stop", path, "--session", "8", status=1)["error"]["code"]
            == code
        )
        assert host.closed is None

    assert (
        desktop_cmd("stop", manifest, "--session", "8", status=1)["error"]["code"]
        == "TARGET_MISMATCH"
    )
    host.connected = False
    stop("BRIDGE_DISCONNECTED")
    host.connected = True
    assert desktop_cmd("live", path, "--session", "8")["tab"] == "tab"
    live["source"] = "b" * 64
    stop("DESIGN_CHANGED")
    live["source"] = "a" * 64
    saved = path.read_bytes()
    path.write_bytes(saved + b" ")
    stop("DESIGN_CHANGED")
    path.write_bytes(saved)
    assert opened["headless"] is host.headless
    assert opened["render_id"] == 3 and opened["board"] == "board"
    assert desktop_cmd("stop", path, "--session", "8")["status"] == (
        "released" if visible else "closed"
    )
    assert host.closed == "8" and host.user["sessionId"] == "7"
    assert not list(state.rglob("*.json"))


@pytest.mark.parametrize("action", ["install", "uninstall"])
def test_plugin_does_not_claim_extension_management(action, capsys):
    assert main(["plugin", action]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "UNSUPPORTED_METHOD"


def test_visible_focus_without_generic_ownership(desktop, manifest, workstation):
    host, work, state, _ = desktop
    host.headless = False
    pcb = manifest.parent / "a.epcb2"
    pcb.write_bytes(
        pcb.read_bytes()
        + b'\n{"type":"LINE","id":"line"}||{"layerId":1,"netName":"n","startX":0,"startY":0,"endX":10,"endY":10,"width":1}|'
    )
    original = Project.read(manifest).files
    opened = workstation("launch", manifest, "--copy", str(work / "view"), "--visible")
    client = Client(sys.executable)
    for action in (client.owned_project_path, client.close_project):
        with pytest.raises(EasyEDAError) as error:
            action("8")
        assert error.value.code == "SESSION_NOT_OWNED"
    args = [opened["path"], "--session", "8"]
    assert workstation("focus", *args, "--live", "--nets", "n")["editor"][
        "selection"
    ] == ["line"]
    assert workstation("live", *args)["selection"] == ["line"]
    assert (
        workstation("focus", *args, "--net", "n", "--clear")["editor"]["selection"]
        == []
    )
    assert workstation("stop", *args)["status"] == "released"
    assert workstation("stop", *args, status=1)["error"]["code"] == "SESSION_NOT_OWNED"
    assert Project.read(manifest).files == Project.read(host.opened).files == original
    assert not list(state.rglob("*.json"))


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"headless": True}, "INVALID_RESPONSE"),
        ({"headless": 0}, "INVALID_RESPONSE"),
        ({"renderId": 77}, "SESSION_REUSED"),
        ({"renderId": None}, "INVALID_RESPONSE"),
        ({"path": "/other.eprj3"}, "INVALID_RESPONSE"),
        ({"origin": "user"}, "SESSION_REUSED"),
        ({"sessionId": "7"}, "SESSION_REUSED"),
    ],
)
def test_visible_never_adopts_a_window(desktop, manifest, workstation, changes, code):
    host, work, state, _ = desktop
    host.headless = False
    host.user["renderId"] = 77
    host.open_result = changes
    result = workstation(
        "launch", manifest, "--copy", str(work / "view"), "--visible", status=1
    )
    assert result["error"]["code"] == code
    assert host.closed is None and not list(state.rglob("*.json"))


@pytest.mark.parametrize(
    "changes",
    [
        {"headless": True},
        {"origin": "user"},
        {"path": "/other.eprj3"},
        {"renderId": 55},
        {"sessionId": "9"},
    ],
)
def test_visible_stale_session(desktop, manifest, workstation, changes):
    host, work, state, _ = desktop
    host.headless = False
    opened = workstation("launch", manifest, "--copy", str(work / "view"), "--visible")
    host.rows[1].update(changes)
    for operation in ("live", "stop"):
        error = workstation(operation, opened["path"], "--session", "8", status=1)[
            "error"
        ]
        assert error["code"] == "SESSION_NOT_OWNED"
    assert host.closed is None and list(state.rglob("*.json"))


@pytest.mark.parametrize(
    ("result", "keep", "code"),
    [
        ({"sessionId": "7", "status": "closed"}, False, "SESSION_CLOSE_FAILED"),
        ({"sessionId": "8"}, False, "SESSION_CLOSE_FAILED"),
        ({"sessionId": "8", "status": "closed"}, True, "PROJECT_STILL_OPEN"),
    ],
)
def test_visible_keeps_receipts_until_release_confirmed(
    desktop, manifest, workstation, result, keep, code
):
    host, work, state, _ = desktop
    host.headless = False
    host.close_result = result
    host.keep_binding = keep
    opened = workstation("launch", manifest, "--copy", str(work / "view"), "--visible")
    receipts = set(state.rglob("*.json"))
    assert (
        workstation("stop", opened["path"], "--session", "8", status=1)["error"]["code"]
        == code
    )
    assert set(state.rglob("*.json")) == receipts and host.closed == "8"


@pytest.fixture
def plugin_status(desktop, capsys):
    def call(*args, status=0):
        assert (
            main(["plugin", "status", "--client", sys.executable, *map(str, args)])
            == status
        )
        return json.loads(capsys.readouterr().out)

    return call


def test_visible_extension_metadata_only(desktop, manifest, workstation, plugin_status):
    host, work, _state, _ = desktop
    host.headless = False
    host.extensions = [
        {
            "uuid": "id",
            "config": {
                "name": "one",
                "uuid": "id",
                "version": "2.3",
                "entry": "private",
            },
            "isEnable": True,
            "fileIndex": ["private"],
        }
    ]
    opened = workstation("launch", manifest, "--copy", str(work / "view"), "--visible")
    assert "registered_extensions" not in plugin_status()
    for partial in (
        ["--session", "8"],
        ["--path", opened["path"]],
        ["--board", "board"],
    ):
        assert plugin_status(*partial, status=1)["error"]["code"] == "INVALID_PROJECT"
    assert (
        plugin_status("--session", "7", "--path", opened["path"], status=1)["error"][
            "code"
        ]
        == "SESSION_NOT_OWNED"
    )
    assert (
        plugin_status("--session", "8", "--path", manifest, status=1)["error"]["code"]
        == "TARGET_MISMATCH"
    )
    assert host.queries == 0
    args = ["--session", "8", "--path", opened["path"]]
    result = plugin_status(*args)
    assert result["registered_extensions"] == [
        {"uuid": "id", "name": "one", "version": "2.3"}
    ]
    assert (
        result["extension_enabled"] is None and result["standalone_extension"] is False
    )
    host.change_during_listing = True
    assert plugin_status(*args, status=1)["error"]["code"] == "DESIGN_CHANGED"
    assert host.queries == 2 and host.closed is None


@pytest.mark.parametrize(
    "extensions",
    [
        None,
        [{"uuid": "a", "config": {"uuid": "b", "name": "x", "version": "1"}}],
        [{"uuid": "a", "config": {"uuid": "a", "name": "x", "version": "1"}}] * 2,
        [{"uuid": "a", "config": {"uuid": "a", "name": "x"}}],
    ],
)
def test_plugin_refuses_invalid_registration(
    desktop, manifest, workstation, plugin_status, extensions
):
    host, work, _state, _ = desktop
    host.extensions = extensions
    opened = workstation("launch", manifest, "--copy", str(work / "view"))
    assert (
        plugin_status("--session", "8", "--path", opened["path"], status=1)["error"][
            "code"
        ]
        == "INVALID_RESPONSE"
    )
    assert host.closed is None


@pytest.mark.parametrize("failure", ["target", "selection", "switch"])
def test_visible_refuses_binding_changed_window(
    desktop, manifest, workstation, failure
):
    host, work, _state, _ = desktop
    host.headless = False
    if failure == "target":
        host.target = "other"
    elif failure == "selection":
        host.live["selection"] = ["user"]
    else:
        host.switch = True
    result = workstation(
        "launch", manifest, "--copy", str(work / "view"), "--visible", status=1
    )
    assert result["error"]["code"] == "BINDING_FAILED"
    assert host.closed is None and host.opened.exists()
    assert (
        workstation("stop", host.opened, "--session", "8", status=1)["error"]["code"]
        == "SESSION_NOT_OWNED"
    )
    assert host.closed is None


def test_visible_copy_must_be_new(desktop, manifest, workstation):
    host, work, state, _ = desktop
    for dest in (work, manifest.parent / "nested"):
        assert (
            workstation("launch", manifest, "--copy", str(dest), "--visible", status=1)[
                "error"
            ]["code"]
            == "INVALID_PROJECT"
        )
    assert host.opened is None and not state.exists()


def test_headless_stop_never_destroys_a_visible_window(desktop, manifest, workstation):
    host, work, state, _ = desktop
    opened = workstation("launch", manifest, "--copy", str(work / "private"))
    host.rows[1]["headless"] = False
    assert (
        workstation("stop", opened["path"], "--session", "8", status=1)["error"]["code"]
        == "SESSION_NOT_OWNED"
    )
    assert host.closed is None and list(state.rglob("*.json"))


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        ("mode", "INVALID_MODE"),
        ("matches", "BRIDGE_VERSION_MISMATCH"),
        ("missing", "SESSION_NOT_OWNED"),
        ("client", "SESSION_NOT_OWNED"),
        ("version", "SESSION_NOT_OWNED"),
        ("endpoint", "SESSION_NOT_OWNED"),
        ("render_id", "SESSION_NOT_OWNED"),
        ("headless", "SESSION_NOT_OWNED"),
        ("session", "SESSION_NOT_OWNED"),
    ],
)
def test_visible_stop_requires_matching_receipt_and_bridge(
    desktop, manifest, workstation, failure, code
):
    host, work, state, _ = desktop
    host.headless = False
    opened = workstation("launch", manifest, "--copy", str(work / "view"), "--visible")
    (receipt,) = state.rglob("*.visible.json")
    if failure == "mode":
        host.mode_after_copy = "ONLINE"
    elif failure == "matches":
        host.matches = False
    elif failure == "missing":
        receipt.rename(receipt.with_suffix(".bak"))
    else:
        data = json.loads(receipt.read_text())
        data[failure] = "stale"
        receipt.write_text(json.dumps(data))
    assert (
        workstation("stop", opened["path"], "--session", "8", status=1)["error"]["code"]
        == code
    )
    assert host.closed is None


def test_bound_selection_scope(desktop, board, workstation):
    host, work, _, _ = desktop
    manifest = board.manifest
    opened = workstation("launch", manifest, "--copy", str(work / "view"))
    path = opened["path"]
    args = [path, "--session", "8", "--live"]
    props = [*args, "--selection", "--set", "Demo=1", "--digest", opened["digest"]]
    result = workstation("inspect", *args, "--selection")
    assert result["footprints"] == [] and result["objects"] == []
    assert workstation("props", *props, status=1)["error"]["code"] == "EMPTY_SELECTION"
    host.live["selection"] = ["x"]
    result = workstation("inspect", *args, "--selection")
    assert result["footprint_count"] == 1 and result["selection_refs"] == ["R1"]
    assert [row["reference"] for row in result["footprints"]] == ["R1"]
    preview = workstation("props", *props)
    assert preview["actions"][0]["value"]["value"] == "1"
    assert Project.read(path).digest == opened["digest"]
    host.live["selection"] = ["foreign"]
    assert workstation("props", *props, status=1)["error"]["code"] == "EMPTY_SELECTION"
    host.live["source"] = "b" * 64
    assert workstation("inspect", *args, status=1)["error"]["code"] == "DESIGN_CHANGED"


def test_live_exports_check_bound_pcb_before_publication(
    desktop, manifest, workstation, capsys
):
    host, work, _, _ = desktop
    opened = workstation("launch", manifest, "--copy", str(work / "copy"))
    live = ["--live", "--session", "8", "--client", sys.executable]
    source = ["--path", opened["path"]]
    output = work / "out"
    args = ["--output", str(output)]
    assert main(["health", *source, *live]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert main(["health", opened["path"]]) == 0
    assert json.loads(capsys.readouterr().out) == saved
    assert main(["health", str(manifest), *live]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "TARGET_MISMATCH"
    host.live["source"] = "b" * 64
    for cmd in (
        "health",
        "bom",
        "pnp",
        "jlc",
        "fab",
        "design",
        "pcb-svg",
        "toon",
        "vdoc",
    ):
        assert main([cmd, *source, *live, *args]) == 1
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "DESIGN_CHANGED"
        assert not output.exists()
    assert main(["pcb", "rules", *source, *live]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "DESIGN_CHANGED"
    assert main(["bom", *source, "--session", "8", *args]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "INVALID_PROJECT"
    assert not output.exists()
    assert Project.read(opened["path"]).digest == opened["digest"]
