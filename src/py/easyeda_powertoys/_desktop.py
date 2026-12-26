"""Select a desktop installation and decode its native CLI responses."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from functools import cached_property
from pathlib import Path
from typing import Any


class EasyEDAError(RuntimeError):
    """A failed desktop operation with a machine-readable code."""

    diagnostics: dict | None = None

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_COMMANDS = ("easyeda-pro", "lceda-pro")
_BANNER = re.compile(
    r"^(EasyEDA Pro|JLCEDA Pro) ((\d+\.\d+\.\d+)\S*)\s*$", re.MULTILINE
)
_MIN_VERSION = (4, 1, 70)


def installed_clients() -> list[Path]:
    from ._manage import _owned, _redirected, _root

    candidates = [Path(found) for name in _COMMANDS if (found := shutil.which(name))]
    root = _root()
    managed = root / "easyeda"
    if _owned(root) and not _redirected(managed) and (managed / ".installed").is_file():
        candidates.append(managed / "client")
    if sys.platform == "darwin":
        for root in (Path("/Applications"), Path.home() / "Applications"):
            for bundle in root.glob("*.app"):
                bin_dir = bundle / "Contents" / "MacOS"
                candidates.extend(
                    path for path in bin_dir.glob("*") if path.name.lower() in _COMMANDS
                )
    elif sys.platform == "win32":
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(variable)
            if root:
                directory = (
                    Path(root) / "Programs"
                    if variable == "LOCALAPPDATA"
                    else Path(root)
                )
                for name, product in zip(
                    _COMMANDS, ("EasyEDA Pro", "JLCEDA Pro"), strict=True
                ):
                    candidates.extend(
                        directory / folder / f"{name}.exe" for folder in (name, product)
                    )
    elif sys.platform.startswith("linux"):
        for base in (Path("/opt"), Path("/opt/apps")):
            candidates.extend(base / name / name for name in _COMMANDS)

    found = sorted(
        {
            path.resolve()
            for path in candidates
            if path.is_file() and os.access(path, os.X_OK)
        }
    )
    return found


def _discover_client() -> Path:
    found = installed_clients()
    if not found:
        raise EasyEDAError(
            "CLIENT_NOT_FOUND",
            "EasyEDA Pro was not found. Pass its executable with --client.",
        )
    if len(found) != 1:
        paths = ", ".join(str(path) for path in found)
        raise EasyEDAError(
            "AMBIGUOUS_CLIENT",
            f"Multiple clients found ({paths}). Select one with --client.",
        )
    return found[0]


def object_value(value: Any, description: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EasyEDAError(
            "INVALID_RESPONSE", f"Expected a JSON object for {description}."
        )
    return value


def string_value(value: Any, description: str) -> str:
    if not isinstance(value, str) or not value:
        raise EasyEDAError(
            "INVALID_RESPONSE", f"Expected a nonempty string for {description}."
        )
    return value


class Desktop:
    _directory: Path | None = None

    def __init__(self, client: str | Path | None) -> None:
        self.path = (
            _discover_client()
            if client is None
            else Path(client).expanduser().resolve()
        )
        if not self.path.is_file() or not os.access(self.path, os.X_OK):
            raise EasyEDAError(
                "CLIENT_NOT_FOUND", f"Client executable is unavailable at {self.path}."
            )
        help_result = self._run("--help", timeout=15)
        self.help = help_result.stdout
        if help_result.returncode != 0 or not (match := _BANNER.search(self.help)):
            if sys.platform == "linux" and "sandbox" in help_result.stderr.lower():
                raise EasyEDAError(
                    "CLIENT_SANDBOX_UNAVAILABLE",
                    "Pro could not start its Chromium sandbox. Use a Linux desktop with "
                    "working user namespaces or an administrator-configured Pro installation.",
                )
            raise EasyEDAError(
                "INVALID_CLIENT", f"Expected a desktop Pro CLI at {self.path}."
            )
        self.product, self.version, numbers = match.groups()
        self.version_number = tuple(int(part) for part in numbers.split("."))
        self.edition = "mainland" if self.product == "JLCEDA Pro" else "international"

    def _run(
        self, *args: str, timeout: int = 75, stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [str(self.path), *args],
                env=None
                if self._directory is None
                else {**os.environ, "TMPDIR": str(self._directory)},
                cwd=self._directory if args[0] == "open" else None,
                input=stdin,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as error:
            raise EasyEDAError(
                "CLIENT_TIMEOUT", f"The desktop command {args[0]} timed out."
            ) from error
        except OSError as error:
            raise EasyEDAError("CLIENT_EXECUTION_FAILED", str(error)) from error

    def require_supported_cli(self) -> None:
        if self.version_number < _MIN_VERSION:
            raise EasyEDAError(
                "UNSUPPORTED_CLIENT",
                "This operation requires desktop Pro 4.1.70 or later.",
            )

    def call(self, *args: str, stdin: str | None = None) -> Any:
        completed = self._run(*args, stdin=stdin)
        try:
            response = object_value(
                json.loads(completed.stdout), f"desktop command {args[0]}"
            )
        except json.JSONDecodeError as error:
            raise EasyEDAError(
                "INVALID_RESPONSE",
                f"The desktop command {args[0]} returned invalid JSON.",
            ) from error

        if response.get("ok") is False:
            failure = object_value(response.get("error"), "desktop error")
            raise EasyEDAError(
                string_value(failure.get("code"), "desktop error code"),
                string_value(failure.get("message"), "desktop error message"),
            )
        if (
            response.get("ok") is not True
            or "value" not in response
            or completed.returncode
        ):
            raise EasyEDAError(
                "INVALID_RESPONSE",
                f"The desktop command {args[0]} did not report success.",
            )
        return response["value"]

    @cached_property
    def session_modes(self) -> bool:
        """Check the CLI options without opening a session or changing mode."""
        opened = self._run("open", "--help", timeout=15)
        queried = self._run("mode", "query", "--help", timeout=15)
        if not opened.returncode and not queried.returncode:
            request = "--mode" in opened.stdout.split()
            scoped = "--session" in queried.stdout.split()
            if request and scoped:
                return True
            # Older Pro releases, including the pinned 4.1.128, only have
            # one shared mode. Never downgrade after a scoped command fails.
            if not request and not scoped and self.version_number <= (4, 1, 128):
                return False
        raise EasyEDAError(
            "UNSUPPORTED_CLIENT",
            "Cannot verify support for open --mode and mode query --session.",
        )

    def require_half_offline(self, session: str | None = None) -> None:
        if self.session_modes:
            if not session:
                raise EasyEDAError(
                    "INVALID_MODE", "A session ID is required to verify the mode."
                )
            try:
                result = self.call("mode", "query", "--session", session)
            except EasyEDAError as exc:
                raise EasyEDAError(
                    "INVALID_MODE",
                    f"Cannot verify mode for session {session} ({exc.code}).",
                ) from exc
            if (
                not isinstance(result, dict)
                or result.get("sessionId") != session
                or result.get("status") != "alive"
            ):
                raise EasyEDAError(
                    "INVALID_MODE", f"Cannot verify the live mode of session {session}."
                )
        else:
            result = self.call("mode", "query")
        if not isinstance(result, dict) or result.get("mode") != "HALF_OFFLINE":
            raise EasyEDAError(
                "INVALID_MODE", "Expected a verified HALF_OFFLINE session."
            )

    def connection(self) -> dict[str, Any]:
        value = object_value(self.call("doctor"), "desktop bridge")
        string_value(value.get("endpoint"), "desktop endpoint")
        if type(value.get("connected")) is not bool:
            raise EasyEDAError(
                "INVALID_RESPONSE", "The desktop did not report bridge connectivity."
            )
        return value

    def require_connection(self, *, allow_disconnected: bool = False) -> dict[str, Any]:
        self.require_supported_cli()
        value = self.connection()
        if value["connected"] and value.get("versionMatch") is not True:
            raise EasyEDAError(
                "BRIDGE_VERSION_MISMATCH",
                "The bridge and desktop CLI versions must match.",
            )
        if not value["connected"] and not allow_disconnected:
            raise EasyEDAError(
                "BRIDGE_DISCONNECTED",
                "The desktop bridge is disconnected. Open a project first.",
            )
        return value
