"""Public Python operations for the EasyEDA Pro desktop client."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from contextlib import contextmanager
from copy import copy
from importlib.resources import as_file, files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ._desktop import (
    Desktop,
    EasyEDAError,
    installed_clients,
    object_value,
    string_value,
)
from ._server import TaskDesktop
from ._snapshot import snapshot_result
from .routing import freerouting_info


@contextmanager
def _program(bridge):
    if bridge.name not in ("read.js", "native.js"):
        with as_file(bridge) as path:
            yield path
        return
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / bridge.name
        shared = files("easyeda_powertoys").joinpath("bridge", "rules.js")
        path.write_text(
            shared.read_text(encoding="utf-8")
            + "\n"
            + bridge.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        yield path


_SESSION = re.compile(
    r"(?:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[1-9][0-9]*)\Z"
)
_BRIDGE_ERROR = re.compile(
    r"\b(INVALID_MODE|TARGET_MISMATCH|TARGET_NOT_FOUND|TARGET_AMBIGUOUS|DOCUMENT_NOT_READY|"
    r"SELECTION_CHANGED|DESIGN_CHANGED|UNSUPPORTED_METHOD|PROJECT_NOT_READY):\s*([^\n]+)"
)
_READ_APIS = {
    "SYS_Environment": ("getEditorCurrentVersion",),
    "SYS_Timer": ("setTimeoutTimer",),
    "DMT_Project": ("getCurrentProjectInfo", "waitForReady"),
    "DMT_Board": ("getAllBoardsInfo", "getCurrentBoardInfo"),
    "DMT_EditorControl": (
        "openDocument",
        "activateDocument",
        "waitForDocumentReady",
    ),
    "DMT_Event": ("addEditorTabEventListener", "removeEventListener"),
    "DMT_SelectControl": ("getCurrentDocumentInfo",),
    "PCB_PrimitiveComponent": ("getAll", "getAllPinsByPrimitiveId"),
    "PCB_PrimitivePad": ("getAll",),
    "PCB_Drc": (
        "getCurrentRuleConfiguration",
        "getNetRules",
        "getRegionRules",
        "getNetByNetRules",
    ),
    "PCB_Document": ("getCanvasOrigin",),
}


def skill_path() -> Path:
    """Return the installed Codex skill's SKILL.md path."""
    return Path(__file__).resolve().parent / "skills" / "easyeda-powertoys" / "SKILL.md"


def _state_dir() -> Path:
    overrides = {
        Path(value).expanduser().resolve()
        for key in ("EASYEDA_POWERTOYS_STATE_DIR", "EASYEDA_MONKEY_STATE_DIR")
        if (value := os.environ.get(key))
    }
    if len(overrides) > 1:
        raise EasyEDAError(
            "STATE_DIR_CONFLICT",
            "EASYEDA_POWERTOYS_STATE_DIR and EASYEDA_MONKEY_STATE_DIR disagree.",
        )
    if overrides:
        return overrides.pop()
    if sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        root = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return root / "easyeda_powertoys"


def _session_id(session: object) -> str:
    if not isinstance(session, str) or not _SESSION.fullmatch(session):
        raise EasyEDAError(
            "INVALID_SESSION", "Pass the session ID returned by the desktop client."
        )
    return session


def _project_path(value: Any) -> Path:
    return Path(string_value(value, "session project path")).resolve()


class Client:
    """Read projects through a selected local desktop installation."""

    def __init__(self, client: str | Path | None = None) -> None:
        self._desktop = Desktop(client)

    @contextmanager
    def task(self):
        """Yield a task-local client and release its headless sessions on exit."""
        if isinstance(self._desktop, TaskDesktop):
            yield self
            return
        client = copy(self)
        desktop = client._desktop = TaskDesktop(self._desktop.path)
        failure = None
        try:
            yield client
        except BaseException as error:
            failure = error
            raise
        finally:
            errors = []
            try:
                if os.getpid() == desktop.owner:
                    for session in tuple(desktop.pending):
                        try:
                            client.close_project(session)
                        except (EasyEDAError, OSError) as error:
                            errors.append(error)
            finally:
                desktop.finish()
            if errors:
                if failure is None:
                    raise errors[0]
                for error in errors:
                    failure.add_note(f"Session cleanup failed. {error}")

    @staticmethod
    def installations() -> list[dict[str, str]]:
        """Probe the version banner of each detected desktop executable."""
        result = []
        for path in installed_clients():
            try:
                desktop = Desktop(path)
            except EasyEDAError as exc:
                result.append({"path": str(path), "error": exc.code})
            else:
                result.append(
                    {
                        "path": str(path),
                        "version": desktop.version,
                        "edition": desktop.edition,
                    }
                )
        return result

    def watch_pcb(
        self,
        session: str,
        *,
        project: str,
        pcb: str,
        digest: str,
        headless: bool = True,
    ) -> dict:
        """Bind a freshly opened private tab to its saved and live baselines."""
        path = self._session_path(session, headless=headless)
        from .eprj3 import Project

        if Project.read(path).digest != digest:
            raise EasyEDAError("DESIGN_CHANGED", "Saved project changed at launch.")
        watch = self._receipt_path(session).with_suffix(".pcb.json")
        if watch.exists():
            raise EasyEDAError("SESSION_IN_USE", "Already watching this session.")
        result = self._invoke(
            session, "focus.js", {"project": project, "pcb": pcb, "open": True}
        )
        source = string_value(result.pop("source", None), "PCB source digest")
        if not re.fullmatch("[0-9a-f]{64}", source):
            raise EasyEDAError("INVALID_RESPONSE", "Expected a SHA-256 digest.")
        if not headless:
            if result.get("selection") != []:
                raise EasyEDAError(
                    "SELECTION_CHANGED", "The new window already has a selection."
                )
            self._session_path(session, headless=False)
            if Project.read(path).digest != digest:
                raise EasyEDAError(
                    "DESIGN_CHANGED", "Saved copy changed while binding."
                )
        identity = {
            "headless": headless,
            "session": session,
            "path": str(path),
            "project": project,
            "pcb": pcb,
            "tab": string_value(result["tab"], "PCB tab"),
            "digest": digest,
            "source_sha256": source,
        }
        with watch.open("x", encoding="utf-8") as handle:
            json.dump(identity, handle)
        return {**identity, "is_dirty": None, "selection": result["selection"]}

    def live_pcb(
        self, session: str, *, path: Path, pcb: str, ids=(), clear=False, release=False
    ) -> dict:
        """Operate on one bound PCB only while both saved and editor sources match."""
        from .eprj3 import Project

        if release and (ids or clear):
            raise ValueError("Cannot focus and release together")
        path = Path(path).resolve(strict=True)
        _session_id(session)
        watch = self._receipt_path(session).with_suffix(".pcb.json")
        try:
            identity = json.loads(watch.read_bytes())
        except (OSError, ValueError) as exc:
            raise EasyEDAError(
                "SESSION_NOT_OWNED", "No PCB binding for this session."
            ) from exc
        if not isinstance(identity, dict) or type(identity.get("headless")) is not bool:
            raise EasyEDAError("SESSION_NOT_OWNED", "Missing PCB window identity.")
        headless = identity["headless"]
        if self._session_path(session, headless=headless) != path:
            raise EasyEDAError("TARGET_MISMATCH", "Unexpected session path.")
        if (identity["session"], identity["path"], identity["pcb"]) != (
            session,
            str(path),
            pcb,
        ):
            raise EasyEDAError("TARGET_MISMATCH", "Unexpected PCB binding.")
        if Project.read(path).digest != identity["digest"]:
            raise EasyEDAError("DESIGN_CHANGED", "The saved project has changed.")
        args = {key: identity[key] for key in ("project", "pcb", "tab")}
        result = self._invoke(session, "focus.js", args)
        source = string_value(result.pop("source", None), "PCB source digest")
        if not re.fullmatch("[0-9a-f]{64}", source):
            raise EasyEDAError("INVALID_RESPONSE", "Expected a SHA-256 digest.")
        if source != identity["source_sha256"]:
            raise EasyEDAError("DESIGN_CHANGED", "Live PCB changed since launch.")
        if result.get("tab") != identity["tab"] or not isinstance(
            result.get("selection"), list
        ):
            raise EasyEDAError("TARGET_MISMATCH", "Unexpected editor tab or selection.")
        if ids or clear:
            self._session_path(session, headless=headless)
            result = self._invoke(
                session,
                "focus.js",
                {**args, "expected": source, "ids": list(ids), "clear": clear},
            )
        if release:
            if headless:
                result.update(self.close_project(session))
            else:
                self._session_path(session, headless=False)
                self._close_session(session, destroy=False)
                result["status"] = "released"
        return {**identity, **result, "is_dirty": None}

    def registered_extensions(
        self, session: str, *, path: Path, pcb: str
    ) -> list[dict[str, str]]:
        """List registration metadata only while the bound PCB remains current."""
        before = self.live_pcb(session, path=path, pcb=pcb)
        rows = self._desktop.call("functions", "--session", session)
        after = self.live_pcb(session, path=path, pcb=pcb)
        if any(
            before[key] != after[key]
            for key in ("project", "tab", "digest", "source_sha256", "headless")
        ):
            raise EasyEDAError("TARGET_MISMATCH", "The editor binding changed.")
        if not isinstance(rows, list):
            raise EasyEDAError("INVALID_RESPONSE", "Expected an extension list.")
        extensions = {}
        for row in rows:
            entry = object_value(row, "registered extension")
            config = object_value(entry.get("config"), "extension configuration")
            uuid = string_value(entry.get("uuid"), "extension UUID")
            if config.get("uuid") != uuid or uuid in extensions:
                raise EasyEDAError("INVALID_RESPONSE", "Conflicting extension UUID.")
            extensions[uuid] = {
                "uuid": uuid,
                "name": string_value(config.get("name"), "extension name"),
                "version": string_value(config.get("version"), "extension version"),
            }
        return list(extensions.values())

    def doctor(
        self, *, freerouting: str | Path | None = None, native_only: bool = False
    ) -> dict[str, Any]:
        """Report the installed CLI, native bridge connection, and command capabilities."""
        bridge = self._desktop.connection()
        # Pro can start a server for mode and documentation queries. The
        # bridge probe alone is authoritative when no matching peer is ready.
        mode = None
        native_commands = {
            name: re.search(rf"^  {name}(?:/|\s)", self._desktop.help, re.MULTILINE)
            is not None
            for name in ("doctor", "open", "invoke", "session", "doc")
        }
        if not bridge["connected"]:
            status = "disconnected"
        elif bridge.get("versionMatch") is not True:
            status = "version_mismatch"
        else:
            status = "ready"
            response = object_value(
                self._desktop.call("mode", "query"), "desktop run mode"
            )
            mode = string_value(response.get("mode"), "desktop run mode")
        return {
            "status": status,
            "client": str(self._desktop.path),
            "product": self._desktop.product,
            "edition": self._desktop.edition,
            "client_version": self._desktop.version,
            "bridge": bridge,
            "mode": mode,
            "freerouting": {"status": "skipped"}
            if native_only
            else freerouting_info(freerouting),
            "capabilities": {
                "native_commands": native_commands,
                "documented_read_apis": self._documented_read_apis()
                if status == "ready" and native_commands["doc"]
                else {},
            },
        }

    def _documented_read_apis(self) -> dict[str, dict[str, bool]]:
        capabilities = {}
        for class_name, methods in _READ_APIS.items():
            try:
                documented = object_value(
                    self._desktop.call("doc", "api", "--class-name", class_name),
                    class_name,
                ).get("methods")
            except EasyEDAError as error:
                if error.code != "DOC_QUERY_FAILED":
                    raise
                documented = []
            if not isinstance(documented, list):
                raise EasyEDAError(
                    "INVALID_RESPONSE",
                    f"Missing method documentation for {class_name}.",
                )
            exposed = {
                method.get("name")
                for method in documented
                if isinstance(method, dict)
                and method.get("visibility") in ("public", "beta")
            }
            capabilities[class_name] = {method: method in exposed for method in methods}
        return capabilities

    def _sessions(self) -> dict[str, dict[str, Any]]:
        value = self._desktop.call("session", "list")
        if not isinstance(value, list):
            raise EasyEDAError("INVALID_RESPONSE", "Expected the desktop session list.")
        sessions = {}
        for item in value:
            record = object_value(item, "desktop session")
            if record.get("status") == "closed":
                continue
            session = _session_id(record.get("sessionId"))
            if session in sessions:
                raise EasyEDAError(
                    "INVALID_RESPONSE", "The desktop returned a duplicate session ID."
                )
            sessions[session] = record
        return sessions

    def list_sessions(self) -> dict[str, Any]:
        """List desktop windows available for inspection, including user-opened projects."""
        return {
            "sessions": [
                {
                    "session": session,
                    "title": row.get("title") or row.get("windowTitle"),
                    "path": row.get("path"),
                    "origin": row.get("origin"),
                    "headless": row.get("headless"),
                }
                for session, row in self._sessions().items()
            ]
        }

    def _receipt_path(self, session: str) -> Path:
        key = hashlib.sha256(session.encode()).hexdigest()
        return _state_dir() / "sessions" / f"{key}.json"

    def open_project(
        self, path: str | Path, *, require_half_offline: bool = False
    ) -> dict[str, Any]:
        """Open a local project in a new headless session.

        require_half_offline checks a connected bridge and verifies the new
        session's effective mode without switching any existing session.
        """
        return self._open_project(
            path, require_half_offline=require_half_offline, headless=True
        )

    def open_workstation_copy(
        self, source: Path, destination: Path, digest: str, *, visible: bool = False
    ) -> dict[str, Any]:
        """Open only a new, independently published EPRJ3 copy for PCB inspection."""
        from .eprj3 import Project
        from .transaction import publish_copy

        manifest = publish_copy(source, destination, digest, {}, Project.read)
        return self._open_project(
            manifest, require_half_offline=True, headless=not visible
        )

    def _local_open_options(self, *, allow_start: bool):
        """Preflight a local open. Only the live session can authorize the operation."""
        bridge = self._desktop.require_connection(allow_disconnected=allow_start)
        if self._desktop.session_modes:
            return bridge, ("--mode", "half_offline")
        if not bridge["connected"]:
            raise EasyEDAError(
                "BRIDGE_DISCONNECTED",
                "This Pro version needs a connected HALF_OFFLINE bridge.",
            )
        self._desktop.require_half_offline()
        return bridge, ()

    def _open_project(
        self,
        path: str | Path,
        *,
        require_half_offline: bool,
        headless: bool,
        allow_start: bool = False,
    ) -> dict[str, Any]:
        project = Path(path).expanduser().resolve()
        if (
            project.suffix.lower() not in (".eprj", ".eprj2", ".eprj3")
            or not project.exists()
        ):
            raise EasyEDAError(
                "INVALID_PROJECT_PATH",
                f"Expected an existing .eprj, .eprj2, or .eprj3 project at {project}.",
            )

        if require_half_offline:
            bridge, mode_args = self._local_open_options(allow_start=allow_start)
        else:
            bridge = self._desktop.require_connection(allow_disconnected=True)
            mode_args = ()
        existing = self._sessions() if bridge["connected"] else {}
        exclusive = require_half_offline or not headless
        if exclusive and any(
            row.get("path") and _project_path(row["path"]) == project
            for row in existing.values()
        ):
            raise EasyEDAError("PROJECT_ALREADY_OPEN", "The copy is already open.")
        receipt_dir = _state_dir() / "sessions"
        receipt_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        opened = object_value(
            self._desktop.call(
                "open",
                "--path",
                project.as_posix(),
                *mode_args,
                "--headless",
                "true" if headless else "false",
            ),
            "opened project",
        )
        session = _session_id(opened.get("sessionId"))
        if session in existing:
            raise EasyEDAError(
                "SESSION_REUSED", f"The desktop returned existing session {session}."
            )
        render = opened.get("renderId")
        if (
            opened.get("headless") is not headless
            or type(render) is not int
            or _project_path(opened.get("path")) != project
        ):
            raise EasyEDAError(
                "INVALID_RESPONSE",
                f"The desktop did not confirm the new project session {session}.",
            )

        if exclusive and (
            opened.get("origin", "cli") != "cli"
            or any(row.get("renderId") == render for row in existing.values())
        ):
            raise EasyEDAError("SESSION_REUSED", "Expected a new CLI window.")

        result = {
            "session": session,
            "path": project.as_posix(),
            "render_id": render,
            "headless": headless,
        }
        receipt = {
            **result,
            "client": str(self._desktop.path),
            "endpoint": bridge["endpoint"],
        }
        receipt_path = self._receipt_path(session)
        if not headless:
            receipt["version"] = self._desktop.version
            receipt_path = receipt_path.with_suffix(".visible.json")
        try:
            with receipt_path.open("x", encoding="utf-8") as record:
                json.dump(receipt, record, ensure_ascii=False)
        except OSError as error:
            raise EasyEDAError(
                "SESSION_RECORD_FAILED",
                f"Could not record ownership of session {session}. {error}",
            ) from error
        if isinstance(self._desktop, TaskDesktop):
            self._desktop.pending.add(session)
        if require_half_offline:
            try:
                if "mode" in opened and opened["mode"] != "HALF_OFFLINE":
                    raise EasyEDAError(
                        "INVALID_MODE",
                        "Pro did not open the project in HALF_OFFLINE mode.",
                    )
                self._require_local_project(session, project, headless=headless)
            except BaseException as exc:
                if headless:
                    try:
                        self.close_project(session)
                    except (EasyEDAError, OSError) as close_error:
                        exc.add_note(
                            f"Could not release session {session}. {close_error}"
                        )
                raise
        return result

    def _owned_project_path(self, session: str) -> Path:
        return self._session_path(session, headless=True)

    def _require_local_project(
        self, session: str, project: Path, *, headless: bool = True
    ) -> None:
        if self._session_path(session, headless=headless, local=True) != project:
            raise EasyEDAError("TARGET_MISMATCH", "The local project path changed.")

    def _session_path(
        self, session: str, *, headless: bool, local: bool = False
    ) -> Path:
        _session_id(session)
        receipt_path = self._receipt_path(session)
        if not headless:
            receipt_path = receipt_path.with_suffix(".visible.json")
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise EasyEDAError(
                "SESSION_NOT_OWNED", f"No ownership record for session {session}."
            ) from error
        if (
            not isinstance(receipt, dict)
            or receipt.get("session") != session
            or receipt.get("client") != str(self._desktop.path)
            or receipt.get("headless") is not headless
            or type(receipt.get("render_id")) is not int
            or (not headless and receipt.get("version") != self._desktop.version)
        ):
            raise EasyEDAError(
                "SESSION_NOT_OWNED",
                f"Ownership record does not match session {session} and client.",
            )

        bridge = self._desktop.require_connection()
        rows = self._sessions()
        current = rows.get(session)
        if (
            receipt.get("endpoint") != bridge["endpoint"]
            or not current
            or current.get("origin") != "cli"
            or current.get("headless") is not headless
            or type(current.get("renderId")) is not int
            or any(
                key != session and row.get("renderId") == receipt["render_id"]
                for key, row in rows.items()
            )
            or current.get("renderId") != receipt.get("render_id")
            or _project_path(current.get("path")) != _project_path(receipt.get("path"))
        ):
            raise EasyEDAError(
                "SESSION_NOT_OWNED",
                f"The current desktop session {session} does not match its ownership record.",
            )
        if local or not headless:
            if "mode" in current and current["mode"] != "HALF_OFFLINE":
                raise EasyEDAError(
                    "INVALID_MODE", f"Session {session} is not HALF_OFFLINE."
                )
            self._desktop.require_half_offline(session)
        return _project_path(current["path"])

    def owned_project_path(self, session: str) -> Path:
        """Check the receipt against the live headless session and return its path."""
        return self._owned_project_path(session)

    def close_project(self, session: str) -> dict[str, Any]:
        """Close a headless session created by this package and still matching its receipt."""
        if (
            isinstance(self._desktop, TaskDesktop)
            and session not in self._desktop.pending
        ):
            raise EasyEDAError(
                "SESSION_NOT_OWNED", "The session belongs to another task."
            )
        self._owned_project_path(session)
        self._close_session(session, destroy=True)
        return {"session": session, "status": "closed"}

    def _close_session(self, session: str, *, destroy: bool) -> None:
        result = object_value(
            self._desktop.call(
                "session",
                "close",
                "--session",
                session,
                "--destroy",
                "true" if destroy else "false",
            ),
            "session close result",
        )
        if result.get("sessionId") != session or result.get("status") != "closed":
            raise EasyEDAError(
                "SESSION_CLOSE_FAILED", f"Could not confirm closure of {session}."
            )
        receipt = self._receipt_path(session)
        if not destroy:
            if session in self._sessions():
                raise EasyEDAError(
                    "PROJECT_STILL_OPEN", "The CLI binding is still listed."
                )
            receipt = receipt.with_suffix(".visible.json")
        if isinstance(self._desktop, TaskDesktop):
            self._desktop.pending.discard(session)
        receipt.unlink(missing_ok=True)
        self._receipt_path(session).with_suffix(".pcb.json").unlink(missing_ok=True)

    def _invoke(
        self, session: str, script: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        _session_id(session)
        self._desktop.require_connection()
        bridge = files("easyeda_powertoys").joinpath("bridge", script)
        payload = json.dumps(arguments, separators=(",", ":"), allow_nan=False)
        try:
            if len(payload) < 8000:
                with _program(bridge) as path:
                    value = self._desktop.call(
                        "invoke",
                        "--session",
                        session,
                        "--args",
                        payload,
                        "--code-file",
                        path.as_posix(),
                    )
            else:
                # SES files and large circuits can exceed the OS argument length limit.
                with _program(bridge) as path:
                    program = path.read_text(encoding="utf-8")
                body = (
                    "return await (async (__CLI__) => {\n"
                    + program
                    + "\n})({args:"
                    + payload
                    + "});"
                )
                value = self._desktop.call(
                    "invoke",
                    "--session",
                    session,
                    "--code-file",
                    "-",
                    stdin=body,
                )
        except EasyEDAError as error:
            if match := _BRIDGE_ERROR.search(str(error)):
                raise EasyEDAError(*match.groups()) from error
            raise
        return object_value(value, "editor response")

    def inspect_project(self, session: str) -> dict[str, Any]:
        """List the actual project, Board, schematic, sheet and PCB identities."""
        value = self._invoke(session, "read.js", {"operation": "inspect"})
        project = object_value(value.get("project"), "project identity")
        string_value(project.get("uuid"), "project UUID")
        if not isinstance(value.get("boards"), list):
            raise EasyEDAError(
                "INVALID_RESPONSE",
                "The editor did not return the project's Board list.",
            )
        string_value(value.get("client_version"), "editor runtime version")
        return {**value, "session": session}

    def snapshot(
        self, session: str, *, project: str, board: str, pcb: str
    ) -> dict[str, Any]:
        """Read the selected PCB in one native invocation and report its coverage."""
        target = {"project": project, "board": board, "pcb": pcb}
        if any(not isinstance(value, str) or not value for value in target.values()):
            raise EasyEDAError(
                "INVALID_TARGET",
                "Pass the project UUID, Board name, and PCB UUID from inspect.",
            )
        value = self._invoke(session, "read.js", {"operation": "snapshot", **target})
        return snapshot_result(
            value,
            target=target,
            session=session,
            edition=self._desktop.edition,
            cli_version=self._desktop.version,
        )
