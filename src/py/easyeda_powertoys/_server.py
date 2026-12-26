"""Bound a headless task to its own macOS Pro socket, never the default bridge."""

from __future__ import annotations

import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from copy import copy
from pathlib import Path

from ._desktop import Desktop, EasyEDAError

_SUPPORTED = sys.platform == "darwin"
_ROOT = "/private/tmp"
_PROBE_ERRORS = (OSError, EasyEDAError, subprocess.SubprocessError)


def _peer_pid(path: Path) -> int:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(2)
        peer.connect(str(path))
        return peer.getsockopt(0, 2)  # Darwin SOL_LOCAL, LOCAL_PEERPID


def _identity(path: Path) -> tuple[int, int, int]:
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise OSError("Unexpected bridge socket")
    pid = _peer_pid(path)
    if pid <= 1:
        raise OSError("Unknown bridge peer")
    return info.st_dev, info.st_ino, pid


def _launched_here(pid: int, directory: Path) -> bool:
    # Only the launching open (and its child server) uses this working directory.
    result = subprocess.run(
        ["/usr/sbin/lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
        capture_output=True,
        timeout=5,
        check=True,
    )
    return result.stdout.splitlines() == [
        f"p{pid}".encode(),
        b"fcwd",
        b"n" + os.fsencode(directory),
    ]


def _no_windows(pid: int) -> bool:
    # Include minimized windows and other Spaces, even after a CLI binding ends.
    script = """
    ObjC.import("CoreGraphics")
    function run(argv) {
        const info = $.CGWindowListCopyWindowInfo(0, 0)
        const windows = ObjC.deepUnwrap(ObjC.castRefToObject(info))
        return Array.isArray(windows) && windows.length > 0 &&
            windows.every(w => Number.isInteger(w.kCGWindowOwnerPID) &&
                               w.kCGWindowOwnerPID !== Number(argv[0]))
    }
    """
    result = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, str(pid)],
        capture_output=True,
        check=True,
        timeout=5,
    )
    return result.stdout.strip() == b"true"


class TaskDesktop(Desktop):
    """A single task can borrow a bridge or make one private launch attempt."""

    def __init__(self, client: Path):
        super().__init__(client)
        self.owner = os.getpid()
        self.attempted = False
        self.sessions: dict[str, int] = {}
        self.pending: set[str] = set()
        self.identity: tuple[int, int, int] | None = None
        self.endpoint: str | None = None
        self.finished = False
        self.uncertain = False

    def _prepare(self) -> None:
        self.attempted = True
        if not _SUPPORTED:
            return
        bridge = self.require_connection(allow_disconnected=True)
        name = bridge["endpoint"]
        if bridge["connected"] or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", name):
            return
        self.endpoint = name
        self._directory = Path(tempfile.mkdtemp(prefix="ept-", dir=_ROOT))
        self.address = self._directory / (name + ".sock")
        self.binary = self.path.stat()
        private = self.connection()
        if (
            private["connected"]
            or private["endpoint"] != name
            or os.path.lexists(self.address)
        ):
            raise EasyEDAError(
                "BRIDGE_CONFLICT", "Expected an unused private endpoint."
            )

    def _capture(self) -> None:
        if self._directory is None:
            return
        with suppress(*_PROBE_ERRORS):
            identity = _identity(self.address)
            if _launched_here(identity[2], self._directory):
                self.identity = identity

    def _same_server(self) -> bool:
        if self.identity is None:
            return False
        with suppress(*_PROBE_ERRORS):
            return _identity(self.address) == self.identity and os.path.samestat(
                self.binary, self.path.stat()
            )
        return False

    def call(self, *args: str, stdin: str | None = None):
        if self.finished or os.getpid() != self.owner:
            raise EasyEDAError(
                "INVALID_TASK", "Use the client only in its owning task."
            )
        if self.identity and not self._same_server():
            self.uncertain = True
            raise EasyEDAError("BRIDGE_CHANGED", "The task bridge changed during use.")
        if args[0] != "open":
            result = super().call(*args, stdin=stdin)
            # An unexpected participant vetoes shutdown even after it disappears.
            if (
                args == ("session", "list")
                and self.identity
                and not self._owned_rows(result)
            ):
                self.uncertain = True
            return result
        if args[-2:] != ("--headless", "true"):
            raise EasyEDAError("INVALID_TASK", "Task sessions must be headless.")
        first = not self.attempted
        if first:
            self._prepare()
        try:
            result = super().call(*args, stdin=stdin)
        finally:
            if first:
                self._capture()
        if (
            isinstance(result, dict)
            and result.get("headless") is True
            and result.get("origin", "cli") == "cli"
        ):
            session, render = result.get("sessionId"), result.get("renderId")
            if (
                isinstance(session, str)
                and session
                and type(render) is int
                and session not in self.sessions
            ):
                self.sessions[session] = render
                return result
        self.uncertain = True
        return result

    def _idle(self, pinned: Desktop) -> bool:
        bridge = pinned.require_connection()
        if (
            bridge["endpoint"] != self.endpoint
            or bridge.get("bridgeVersion") != self.version
        ):
            return False
        return self._owned_rows(pinned.call("session", "list"), closed=True)

    def _owned_rows(self, rows, *, closed: bool = False) -> bool:
        if not isinstance(rows, list):
            return False
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                return False
            session = row.get("sessionId")
            if (
                not isinstance(session, str)
                or session in seen
                or row.get("status")
                not in (("closed",) if closed else ("alive", "closed"))
                or row.get("origin") != "cli"
                or row.get("headless") is not True
                or type(row.get("renderId")) is not int
                or self.sessions.get(session) != row["renderId"]
            ):
                return False
            seen.add(session)
        return True

    def _stop(self) -> None:
        if (
            self.identity is None
            or self.pending
            or self.uncertain
            or not self._same_server()
        ):
            return
        pid = self.identity[2]
        if not _launched_here(pid, self._directory):
            return
        # Pin the original socket. Rebinding the launch address must never
        # redirect the final doctor, session list or graceful stop to a new peer.
        with tempfile.TemporaryDirectory(dir=self._directory) as folder:
            pinned = copy(self)
            pinned._directory = Path(folder)
            link = pinned._directory / self.address.name
            os.link(self.address, link, follow_symlinks=False)
            if (
                _identity(link) != self.identity
                or not self._idle(pinned)
                or not _no_windows(pid)
                or not self._idle(pinned)
                or not self._same_server()
                or _identity(link) != self.identity
            ):
                return
            if pinned.call("stop") == "stopping":
                # Pro acknowledges the request before unlinking its socket.
                for _ in range(20):
                    if not os.path.lexists(self.address):
                        break
                    time.sleep(0.05)

    def finish(self) -> None:
        if self.finished or os.getpid() != self.owner:
            return
        try:
            if self._directory is not None:
                with suppress(*_PROBE_ERRORS):
                    self._stop()
                # Never unlink the launch socket or recursively remove server data.
                with suppress(OSError):
                    self._directory.rmdir()
        finally:
            self.finished = True
