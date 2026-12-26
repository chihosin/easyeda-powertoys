"""Exercise the session and export guards through the actual Pro CLI adapter."""

import json
import subprocess
from pathlib import Path

import pytest
from easyeda_powertoys import Client, EasyEDAError, native
from easyeda_powertoys.delivery import verify_bundle
from test_pcb import board


class Host:
    """A connected desktop with a user window and a second agent."""

    version = "4.1.140"
    global_mode = "ONLINE"
    local = "HALF_OFFLINE"
    query = None
    after_inspect = None
    after_export = None
    fail_export = False
    scoped_query = True
    connected = True
    hide_busy_once = False

    def __init__(self):
        self.calls = []
        self.rows = [
            {
                "sessionId": "1",
                "origin": "user",
                "headless": False,
                "renderId": 1,
                "path": "/user.eprj3",
                "mode": "ONLINE",
                "status": "alive",
            },
            {
                "sessionId": "2",
                "origin": "cli",
                "headless": True,
                "renderId": 2,
                "path": "/agent.eprj3",
                "mode": "OFFLINE",
                "status": "alive",
            },
        ]

    def run(self, args, **kwargs):
        _, *cmd = args
        self.calls.append(cmd)
        if cmd == ["--help"]:
            return subprocess.CompletedProcess(
                args, 0, f"JLCEDA Pro {self.version}.test", ""
            )
        if cmd in (["open", "--help"], ["mode", "query", "--help"]):
            option = "--mode" if cmd[0] == "open" else "--session"
            help_text = (
                "Usage"
                if self.version == "4.1.128"
                or (cmd[0] == "mode" and not self.scoped_query)
                else f"Options: {option} <value>"
            )
            return subprocess.CompletedProcess(args, 0, help_text, "")
        if cmd == ["doctor"]:
            value = {
                "endpoint": "Pro",
                "connected": self.connected,
                "versionMatch": True,
            }
        elif cmd == ["mode", "query"]:
            value = {"mode": self.global_mode}
        elif cmd == ["mode", "query", "--session", "3"]:
            if isinstance(self.query, EasyEDAError):
                raise self.query
            value = (
                self.query
                if self.query is not None
                else {"sessionId": "3", "status": "alive", "mode": self.local}
            )
        elif cmd == ["session", "list"]:
            value = [] if self.hide_busy_once else self.rows
            self.hide_busy_once = False
        elif cmd[0] == "open":
            assert kwargs.get("env") is None and cmd[1:2] == ["--path"]
            assert cmd[-2:] == ["--headless", "true"]
            value = {
                "sessionId": "3",
                "origin": "cli",
                "headless": True,
                "renderId": 3,
                "path": cmd[2],
                "status": "alive",
            }
            if self.version != "4.1.128":
                value["mode"] = self.local
            self.rows.append(value)
        elif cmd == ["session", "close", "--session", "3", "--destroy", "true"]:
            assert self.rows.pop()["sessionId"] == "3"
            value = {"sessionId": "3", "status": "closed"}
        elif cmd[:3] == ["invoke", "--session", "3"]:
            if Path(cmd[-1]).name == "read.js":
                self.query = self.after_inspect
                value = {
                    "project": {"uuid": "project"},
                    "boards": [],
                    "client_version": self.version,
                }
            else:
                assert Path(cmd[-1]).name == "native_films.js"
                if self.fail_export:
                    raise EasyEDAError("CLIENT_TIMEOUT", "export failed")
                self.query = self.after_export
                value = {
                    "status": "exported",
                    "target": {"project": "project", "board": "A", "pcb": "P"},
                    "files": {
                        name: {"base64": "YQ==", "byte_count": 1}
                        for name in ("bom", "placements", "gerber")
                    },
                }
        else:
            pytest.fail(f"Unexpected desktop command {cmd!r}")
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"ok": True, "value": value}), ""
        )


@pytest.fixture
def films(tmp_path, monkeypatch):
    host = Host()
    binary = tmp_path / "Pro"
    binary.touch(mode=0o700)
    path = board(tmp_path / "board").manifest
    pcb = path.parent / "pcb" / "b.epcb2"
    pcb.parent.mkdir()
    (path.parent / pcb.name).rename(pcb)
    report = {
        "board": "A",
        "pcb": "P",
        "project": "project",
        "project_sha256": native.project_digest(path),
        "design_sha256": native.design_digest(native.read_documents(pcb)),
        "drc": {
            "state": "passed",
            "totalCount": 0,
            "failedItems": 0,
            "violations": [],
            "groups": [{"count": 0}],
        },
        "sheets": {},
    }
    check, out = tmp_path / "check.json", tmp_path / "films"
    monkeypatch.setattr(subprocess, "run", host.run)
    monkeypatch.setenv("EASYEDA_POWERTOYS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("EASYEDA_MONKEY_STATE_DIR", raising=False)
    monkeypatch.setattr(
        native, "compare_connections", lambda report: {"differences": []}
    )
    monkeypatch.setattr(native, "require_copper", lambda project, evidence: None)

    def export():
        before = json.dumps(host.rows)
        check.write_text(
            json.dumps(
                native.seal(
                    {
                        "schema": "native-check/2",
                        "summary": {"status": "passed", "pcb_drc": 0},
                        "report": report,
                    }
                )
            )
        )
        try:
            with Client(binary).task() as client:
                return native.export_native(client, path, check, out)
        finally:
            assert json.dumps(host.rows) == before
            assert not list((tmp_path / "state").rglob("*.json"))

    return host, export, out, report


@pytest.mark.parametrize("mode", ["ONLINE", "HALF_OFFLINE"])
def test_films_use_only_own_effective_mode(films, mode):
    host, export, out, report = films
    host.global_mode = mode
    result = export()
    assert (
        native.verified(
            json.loads((out / "receipt.json").read_text()), "native-films/2"
        )
        == result
    )
    assert (
        verify_bundle(
            out.parent / "board" / "seed.eprj3", out.parent / "check.json", out
        )
        == report
    )
    (opened,) = [cmd for cmd in host.calls if cmd[:2] == ["open", "--path"]]
    assert opened[opened.index("--mode") + 1].upper() == "HALF_OFFLINE"
    assert ["mode", "query"] not in host.calls
    assert ["mode", "query", "--session", "3"] in host.calls
    assert host.global_mode == mode


@pytest.mark.parametrize(
    "value",
    [
        EasyEDAError("CLIENT_TIMEOUT", "mode query failed"),
        {},
        {"mode": "HALF_OFFLINE"},
        {"sessionId": "2", "status": "alive", "mode": "HALF_OFFLINE"},
        {"sessionId": "3", "status": "closed", "mode": "HALF_OFFLINE"},
        {"sessionId": "3", "status": "alive", "mode": "ONLINE"},
        {"sessionId": "3", "status": "alive", "mode": "OFFLINE"},
    ],
)
def test_wrong_or_unknown_session_fails_even_with_local_global_mode(films, value):
    host, export, out, _ = films
    host.global_mode = "HALF_OFFLINE"
    host.query = value
    with pytest.raises(EasyEDAError) as error:
        export()
    assert error.value.code == "INVALID_MODE" and not out.exists()
    assert ["mode", "query"] not in host.calls
    assert not any(c[0] == "invoke" for c in host.calls)


@pytest.mark.parametrize("stage", ["open", "after_inspect", "after_export", "failure"])
def test_late_mode_change_or_export_failure_releases_only_owned_session(films, stage):
    host, export, out, _ = films
    if stage == "open":
        host.local = "ONLINE"
        host.query = {"sessionId": "3", "status": "alive", "mode": "HALF_OFFLINE"}
    elif stage == "failure":
        host.fail_export = True
    else:
        setattr(host, stage, {"sessionId": "3", "status": "alive", "mode": "ONLINE"})
    with pytest.raises(EasyEDAError) as error:
        export()
    assert error.value.code == (
        "CLIENT_TIMEOUT" if stage == "failure" else "INVALID_MODE"
    )
    assert not out.exists()
    assert any(c[:2] == ["session", "close"] for c in host.calls)
    if stage in ("open", "after_inspect"):
        assert not any(
            c[0] == "invoke" and c[-1].endswith("native_films.js") for c in host.calls
        )


@pytest.mark.parametrize(
    "field,code",
    [
        ("board", "TARGET_MISMATCH"),
        ("pcb", "TARGET_MISMATCH"),
        ("design_sha256", "INCOMPLETE_EXPORT"),
        ("project_sha256", "INCOMPLETE_EXPORT"),
    ],
)
def test_reject_mismatched_input_before_open(films, field, code):
    host, export, out, report = films
    report[field] = "stale"
    with pytest.raises(EasyEDAError) as error:
        export()
    assert error.value.code == code and not out.exists()
    assert not any(c[0] in ("mode", "open") for c in host.calls)


def test_legacy_desktop_only_accepts_confirmed_shared_local_mode(films):
    host, export, out, _ = films
    host.version = "4.1.128"
    with pytest.raises(EasyEDAError) as error:
        export()
    assert error.value.code == "INVALID_MODE" and not out.exists()
    assert not any(c[:2] == ["open", "--path"] for c in host.calls)
    host.global_mode = "HALF_OFFLINE"
    assert export()["status"] == "captured"
    assert not any("--mode" in c for c in host.calls)


@pytest.mark.parametrize("peer", [0, 1])
def test_busy_project_never_opens_or_closes_a_session(films, peer):
    host, export, out, _ = films
    host.hide_busy_once = peer == 1
    host.rows[peer]["path"] = str(out.parent / "board" / "seed.eprj3")
    with pytest.raises(EasyEDAError) as error:
        export()
    assert error.value.code == "PROJECT_ALREADY_OPEN" and not out.exists()
    assert not any(
        c[:2] in (["open", "--path"], ["session", "close"]) for c in host.calls
    )


def test_incomplete_support_cannot_use_the_global_mode(films):
    host, export, out, _ = films
    host.global_mode = "HALF_OFFLINE"
    host.scoped_query = False
    with pytest.raises(EasyEDAError) as error:
        export()
    assert error.value.code == "UNSUPPORTED_CLIENT" and not out.exists()
    assert ["mode", "query"] not in host.calls
    assert not any(c[:2] == ["open", "--path"] for c in host.calls)


def test_legacy_desktop_without_a_known_mode_cannot_open_a_project(films):
    host, export, out, _ = films
    host.version = "4.1.128"
    host.connected = False
    with pytest.raises(EasyEDAError) as error:
        export()
    assert error.value.code == "BRIDGE_DISCONNECTED" and not out.exists()
    assert not any(c[:2] == ["open", "--path"] for c in host.calls)


@pytest.mark.parametrize(
    "stage", ["open", "unknown", "before_save", "after_save", "reopen", "legacy"]
)
def test_repour_uses_local_mode_before_save_and_on_reopen(
    films, tmp_path, monkeypatch, stage
):
    from easyeda_powertoys import candidate
    from easyeda_powertoys.design import Design
    from test_schematic import fixture, line

    host, _, _, _ = films
    initial = json.dumps(host.rows)
    path = fixture(tmp_path / "source")
    (path.parent / "board.epcb2").unlink()
    pcb = path.parent / "pcb" / "board.epcb2"
    pcb.parent.mkdir()
    # Use the board fixture with its routable net and the two-page profile.
    source = (tmp_path / "board" / "pcb" / "b.epcb2").read_text()
    pcb.write_text(
        source.replace('"uuid":"P"', '"uuid":"pcb"')
        + line("POURED", '["POURED","stale"]', pourFill=[])
    )
    before = native.project_digest(path)
    design = Design(native.read_documents(pcb))
    design.pour("D+", 1, [(0, 0), (1, 0), (1, 1), (0, 1)], "plane", 1, 0.1)
    dest = tmp_path / "rebuild"
    monkeypatch.setattr(native, "validate_source", lambda *_: {})
    monkeypatch.setattr(candidate, "preflight_geometry", lambda *_: {})
    if stage == "legacy":
        host.version = "4.1.128"
    elif stage == "open":
        host.local = "ONLINE"
    elif stage == "unknown":
        host.query = {}
    elif stage == "before_save":
        host.after_inspect = {"sessionId": "3", "status": "alive", "mode": "ONLINE"}
    calls = []
    original = Client._invoke

    def invoke(self, session, script, args):
        if script != "native.js":
            return original(self, session, script, args)
        assert session == "3" and args["repour"] and args["layers"] == [1]
        calls.append(script)
        if stage == "after_save":
            host.query = {"sessionId": "3", "status": "alive", "mode": "ONLINE"}
        report = {
            "project": "project",
            "pcb": "pcb",
            "board": "board",
            "sheets": {"child": {}, "root": {}},
            "rebuilt": {"1": 1},
        }
        return {"json": json.dumps(report)}

    if stage == "reopen":
        check = native.check_project

        def reopen(*args, **kwargs):
            assert json.dumps(host.rows) == initial
            host.local = "ONLINE"
            return check(*args, **kwargs)

        monkeypatch.setattr(native, "check_project", reopen)
    monkeypatch.setattr(Client, "_invoke", invoke)
    with Client(tmp_path / "Pro").task() as client, pytest.raises(EasyEDAError) as exc:
        candidate.save_candidate(
            client, path, dest, design, expected_digest=before, repour=True
        )
    assert exc.value.code == "INVALID_MODE"
    assert calls == (["native.js"] if stage in ("after_save", "reopen") else [])
    assert (
        native.project_digest(path) == before and not (dest / "receipt.json").exists()
    )
    assert json.dumps(host.rows) == initial and host.global_mode == "ONLINE"
    if stage == "legacy":
        assert not dest.exists()
    else:
        assert ["mode", "query"] not in host.calls
        opens = [c for c in host.calls if c[:2] == ["open", "--path"]]
        assert len(opens) == (2 if stage == "reopen" else 1)
        assert all(c[c.index("--mode") + 1] == "half_offline" for c in opens)
        assert json.loads((dest / "failure.json").read_text())["stage"] == (
            "reopen" if stage == "reopen" else "repour"
        )
