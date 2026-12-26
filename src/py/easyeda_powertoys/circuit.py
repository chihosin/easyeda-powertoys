"""Build a single-sheet circuit in a dedicated local EasyEDA folder project."""

from __future__ import annotations

import json
import re
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._desktop import EasyEDAError, object_value, string_value

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .client import Client


_ID = re.compile(r"[0-9a-fA-F]{16,64}")
_LCSC = re.compile(r"C[0-9]+")
_REF = re.compile(r"[A-Z]+[0-9]+")
_NET = re.compile(r"[A-Z_][A-Z0-9_]*")
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}")
_TARGET = {"project", "board", "schematic", "page", "pcb"}
_SCRIPT = "circuit.js"


def _invalid(message: str) -> EasyEDAError:
    return EasyEDAError("INVALID_CIRCUIT_SPEC", message)


def _parsed_spec(spec: Any) -> dict[str, Any]:
    if (
        not isinstance(spec, dict)
        or type(spec.get("schema_version")) is not int
        or spec["schema_version"] != 1
        or set(spec) != {"schema_version", "components"}
        or not isinstance(spec["components"], list)
        or not spec["components"]
    ):
        raise _invalid("Expected schema_version 1 and a nonempty components array.")

    refs: set[str] = set()
    nets: Counter[str] = Counter()
    for component in spec["components"]:
        if not isinstance(component, dict) or set(component) - {
            "property_overrides"
        } != {
            "ref",
            "lcsc",
            "device",
            "symbol",
            "footprint",
            "anchor",
            "pins",
        }:
            raise _invalid(
                "Each component needs ref, lcsc, device, symbol, footprint, anchor and pins."
            )
        ref = component["ref"]
        if not isinstance(ref, str) or not _REF.fullmatch(ref) or ref in refs:
            raise _invalid(f"Invalid or repeated reference {ref!r}.")
        overrides = component.get("property_overrides", {})
        if not isinstance(overrides, dict) or any(
            not isinstance(key, str)
            or not key.strip()
            or key
            in {
                "Device",
                "Designator",
                "Symbol",
                "Footprint",
                "Supplier Part",
                "Convert to PCB",
                "Name",
            }
            or not isinstance(value, str)
            or not value.strip()
            for key, value in overrides.items()
        ):
            raise _invalid(f"{ref} needs explicit nonempty property overrides.")
        refs.add(ref)
        for key, pattern in (
            ("lcsc", _LCSC),
            ("device", _ID),
            ("symbol", _ID),
            ("footprint", _ID),
        ):
            value = component[key]
            if not isinstance(value, str) or not pattern.fullmatch(value):
                raise _invalid(f"{ref} has an invalid {key}.")
        anchor = component["anchor"]
        if (
            not isinstance(anchor, list)
            or len(anchor) != 2
            or any(type(axis) is not int or abs(axis) > 2**31 - 1 for axis in anchor)
        ):
            raise _invalid(
                f"{ref} needs a two-integer schematic anchor in native units."
            )
        pins = component["pins"]
        if not isinstance(pins, dict) or not pins:
            raise _invalid(f"{ref} needs a nonempty pin connection table.")
        for number, pin in pins.items():
            if (
                not isinstance(number, str)
                or not number
                or not isinstance(pin, dict)
                or set(pin) != {"net", "name"}
                or not isinstance(pin.get("name"), str)
                or not isinstance(pin.get("net"), str)
                or not _NET.fullmatch(pin["net"])
            ):
                raise _invalid(
                    f"{ref}.{number} needs a pin name and an uppercase net name."
                )
            nets[pin["net"]] += 1

    single_pins = sorted(net for net, count in nets.items() if count == 1)
    if single_pins:
        raise _invalid(
            f"Every net needs at least two pins. Single-pin nets: {', '.join(single_pins)}."
        )
    return spec


def read_spec(path: str | Path) -> dict[str, Any]:
    """Load a circuit and reject duplicate fields, including repeated pin numbers."""

    def unique_fields(fields: list[tuple[str, Any]]) -> dict[str, Any]:
        record: dict[str, Any] = {}
        for key, value in fields:
            if key in record:
                raise _invalid(f"Repeated JSON field {key!r}.")
            record[key] = value
        return record

    try:
        spec = json.loads(
            Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_fields
        )
    except (ValueError, UnicodeError) as error:
        raise _invalid(f"Invalid JSON in {path}. {error}") from error
    return _parsed_spec(spec)


def _invoke(client: Client, session: str, **arguments: Any) -> dict[str, Any]:
    value = client._invoke(session, _SCRIPT, arguments)
    if value.get("status") == "failed":
        return value
    if value.get("status") not in {
        "inspected",
        "created",
        "target",
        "applied",
        "already_matched",
        "verified",
    }:
        raise EasyEDAError("INVALID_RESPONSE", "Unexpected circuit bridge status.")
    return value


def inspect_library(client: Client, session: str, lcsc: str) -> dict[str, Any]:
    """Return exact LCSC matches with device properties, 3D bindings, pins and pads."""
    if not isinstance(lcsc, str) or not _LCSC.fullmatch(lcsc):
        raise EasyEDAError(
            "INVALID_LCSC", "Expected an LCSC part number such as C2286."
        )
    return _invoke(client, session, operation="library", lcsc=lcsc)


def _require_exclusive(client: Client, path: Path, owned: str | None = None) -> None:
    for session, record in client._sessions().items():
        current = record.get("path")
        if (
            session != owned
            and current
            and record.get("status") != "closed"
            and Path(current).resolve() == path
        ):
            raise EasyEDAError(
                "PROJECT_ALREADY_OPEN",
                f"Close the existing session for {path} before building.",
            )


@contextmanager
def _closed_project(
    client: Client, path: Path, *, require_half_offline: bool = False
) -> Iterator[str]:
    if client._desktop.require_connection(allow_disconnected=True)["connected"]:
        _require_exclusive(client, path)
    if require_half_offline:
        session = client._open_project(
            path, require_half_offline=True, headless=True, allow_start=True
        )["session"]
    else:
        session = client.open_project(path)["session"]
    try:
        if not require_half_offline and client._owned_project_path(session) != path:
            raise EasyEDAError("TARGET_MISMATCH", f"The writer did not open {path}.")
        _require_exclusive(client, path, owned=session)
        yield session
    finally:
        client.close_project(session)


def create_circuit_project(client: Client, name: str) -> dict[str, Any]:
    """Create a blank local EPRJ3 project and return its explicit Board/SCH/page/PCB target."""
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise EasyEDAError(
            "INVALID_PROJECT_NAME",
            "Use a unique project name with letters, digits and hyphens.",
        )
    connection = client._desktop.require_connection(allow_disconnected=True)
    previous = client._sessions() if connection["connected"] else {}
    opened = object_value(
        client._desktop.call("open", "--headless", "true"), "new bare desktop session"
    )
    session = string_value(opened.get("sessionId"), "new bare desktop session ID")
    current = client._sessions().get(session)
    if (
        session in previous
        or not current
        or current.get("origin") != "cli"
        or not current.get("headless")
        or current.get("renderId") != opened.get("renderId")
        or current.get("path")
    ):
        raise EasyEDAError(
            "INVALID_RESPONSE", "The desktop did not confirm a bare headless session."
        )

    try:
        created = _invoke(client, session, operation="create", name=name)
    finally:
        client._desktop.call(
            "session", "close", "--session", session, "--destroy", "true"
        )
    if created["status"] == "failed":
        return created
    roots = created.get("roots")
    if not isinstance(roots, list) or not all(isinstance(root, str) for root in roots):
        raise EasyEDAError(
            "INVALID_RESPONSE", "The desktop did not report local project roots."
        )
    project = string_value(created.get("project"), "new local project UUID")
    paths = [Path(root) / name / f"{name}.eprj3" for root in roots]
    existing = {path.resolve() for path in paths if path.is_file()}
    if len(existing) != 1:
        raise EasyEDAError(
            "PROJECT_PATH_UNCONFIRMED",
            f"Native creation returned {project} for {name}.",
        )
    (path,) = existing
    with _closed_project(client, path) as session:
        initialised = _invoke(
            client,
            session,
            operation="initialise",
            project=project,
            autoBoard=client._desktop.version_number >= (4, 1, 128),
        )
    if initialised["status"] == "failed":
        return {**initialised, "path": path.as_posix()}
    with _closed_project(client, path) as session:
        result = _invoke(
            client,
            session,
            operation="target",
            project=project,
            target=initialised["target"],
        )
    return {**result, "path": path.as_posix()}


def _circuit_path(path: str | Path, target: dict[str, str]) -> Path:
    if set(target) != _TARGET or any(
        not isinstance(v, str) or not v for v in target.values()
    ):
        raise EasyEDAError(
            "INVALID_TARGET",
            "Pass the project, Board, schematic, page and PCB identities.",
        )
    path = Path(path).expanduser().resolve()
    if path.suffix.lower() != ".eprj3" or not path.is_file():
        raise EasyEDAError(
            "INVALID_PROJECT_PATH",
            "Expected a local .eprj3 manifest.",
        )
    return path


def check_circuit(
    client: Client, path: str | Path, *, target: dict[str, str], spec: dict[str, Any]
) -> dict[str, Any]:
    """Reopen a saved board and compare schematic pins and physical pads to the task."""
    spec = _parsed_spec(spec)
    path = _circuit_path(path, target)
    with _closed_project(client, path) as session:
        return _invoke(client, session, operation="check", target=target, spec=spec) | {
            "path": path.as_posix(),
            "reopened": True,
        }


def build_circuit(
    client: Client, path: str | Path, *, target: dict[str, str], spec: dict[str, Any]
) -> dict[str, Any]:
    """Write only a blank target or finish an exact schematic on a blank PCB."""
    spec = _parsed_spec(spec)
    path = _circuit_path(path, target)

    with _closed_project(client, path) as session:
        applied = _invoke(client, session, operation="build", target=target, spec=spec)
    if applied["status"] == "failed":
        return applied

    result = {**applied, "path": path.as_posix(), "writer_session": session}
    try:
        with _closed_project(client, path) as reopened:
            verification = _invoke(
                client,
                reopened,
                operation="verify",
                target=target,
                spec=spec,
            )
    except (EasyEDAError, OSError) as error:
        return {
            **result,
            "status": "verification_failed",
            "verification": {
                "code": getattr(error, "code", "FILESYSTEM_ERROR"),
                "message": str(error),
            },
        }
    result["verification"] = {**verification, "session": reopened}
    if (
        verification["status"] != "verified"
        or verification["observed"] != applied["observed"]
    ):
        result["status"] = "verification_failed"
    return result
