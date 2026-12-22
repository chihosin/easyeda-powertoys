# Adapted from KiCad Monkey fab/output.py, c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""A Fab output in memory: its files (``FabFile``), the files the output
leaves out (``FabOmitted``) and its diagnostics, as ``FabOutput``.

Artwork, drill, IPC and CSV calls return one. Files stay in memory until
``FabOutput.write``, which writes every file that holds content into one
folder and never replaces a file unless asked.
"""

from __future__ import annotations

import os
import tempfile
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class FabDiagnostic:
    role: str
    severity: Literal["warning", "error", "info"]
    code: str
    message: str
    layer_key: str | None = None
    source: str | None = None
    step: str | None = None
    copy: str | None = None


FabFileStatus = Literal["written", "partial", "empty", "unavailable"]


@dataclass(frozen=True, slots=True)
class FabFile:
    """One file of a Fab output.

    - ``name``: the file name, no folder.
    - ``data``: its bytes; empty for an ``unavailable`` file.
    - ``key``: the layer key it draws, None for a file drawn from no layer
      (the NC drill's files, the profile film's is ``PROFILE``).
    - ``role``: what it holds: a layer's role, or an NC drill file's kind
      (``round``, ``slot``, ``square``, ``board_edge_rout``,
      ``counterhole``).
    - ``status``: ``written``; ``partial``, where an error diagnostic names
      something it leaves out; ``empty``, written with nothing in it; or
      ``unavailable``, not made, with its ``cause``.
    - ``count``: what it holds: a layer file's items written, an NC drill
      file's holes or rout paths; None for an unavailable file.
    - ``diagnostics``: this file's own; the output's are on ``FabOutput``.
    - ``plated`` and ``span``: an NC drill file's plating and its drill
      span's end layers by name, where it has them.
    - ``encoding``: character encoding for ``text`` (``utf-8`` by default;
      ``cp1252`` for Altium's Pick and Place and PCB BOM CSVs).
    """

    name: str
    data: bytes
    key: str | None = None
    role: str | None = None
    status: FabFileStatus = "written"
    count: int | None = None
    cause: str | None = None
    diagnostics: tuple[FabDiagnostic, ...] = ()
    plated: bool | None = None
    span: tuple[str, str] | None = None
    encoding: str = "utf-8"

    @property
    def text(self) -> str:
        """The file's bytes decoded with ``encoding`` (UTF-8 by default;
        ``cp1252`` for Altium's Pick and Place and PCB BOM CSVs)."""

        # codec: the file's stated encoding, UTF-8 or the CSVs' cp1252
        return self.data.decode(self.encoding)


@dataclass(frozen=True, slots=True)
class FabOmitted:
    """A file the output does not make for a layer the board uses: the
    output, the file it would be, and why."""

    output: str
    files: str
    reason: str


class FabOutput(Mapping[str, FabFile]):
    """A Fab output's files by name, in the output's order, with its
    diagnostics and the files it leaves out.

    ``diagnostics`` holds every file's own diagnostics, then the output's.
    ``status`` is ``partial`` where an error diagnostic names something left
    out, ``empty`` where no file holds content, else ``written``."""

    __slots__ = ("_diagnostics", "_files", "_omitted", "_source_root")

    def __init__(
        self,
        files: Sequence[FabFile],
        diagnostics: Sequence[FabDiagnostic] = (),
        omitted: Sequence[FabOmitted] = (),
        *,
        source_root: Path | None = None,
    ) -> None:
        found: dict[str, FabFile] = {}
        self._source_root = source_root.resolve() if source_root is not None else None
        seen = set()
        for file in files:
            require_leaf_filename(file.name)
            identity = unicodedata.normalize("NFC", file.name).casefold()
            if identity in seen:
                raise ValueError(f"a Fab output names {file.name!r} twice")
            seen.add(identity)
            found[file.name] = file
        self._files = found
        self._diagnostics = tuple(diagnostics)
        self._omitted = tuple(omitted)

    def __getitem__(self, name: str) -> FabFile:
        return self._files[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._files)

    def __len__(self) -> int:
        return len(self._files)

    def __repr__(self) -> str:
        return f"FabOutput({list(self._files)!r}, status={self.status!r})"

    @property
    def diagnostics(self) -> tuple[FabDiagnostic, ...]:
        """Every file's diagnostics, in file order, then the output's own."""

        return (
            *(item for file in self._files.values() for item in file.diagnostics),
            *self._diagnostics,
        )

    @property
    def omitted(self) -> tuple[FabOmitted, ...]:
        """The files the output leaves out, each with why."""

        return self._omitted

    @property
    def status(self) -> Literal["written", "partial", "empty"]:
        """``partial`` where an error diagnostic names something left out,
        ``empty`` where no file holds content, else ``written``."""

        if any(item.severity == "error" for item in self.diagnostics):
            return "partial"
        if any(file.status in ("written", "partial") for file in self.values()):
            return "written"
        return "empty"

    def write(
        self, directory: str | PathLike[str], *, overwrite: bool = False
    ) -> tuple[Path, ...]:
        """Write every file that was made (not ``unavailable``) into
        ``directory``, creating it, and return their paths in order.

        Raises ``FileExistsError`` before writing anything when a file is
        already in the way, unless ``overwrite`` replaces it, and
        ``OSError`` when a file cannot be written."""

        folder = Path(directory)
        made = [file for file in self.values() if file.status != "unavailable"]
        resolved = folder.resolve()
        targets = [resolved / file.name for file in made]
        if self._source_root is not None and any(
            path.exists() and path.samefile(self._source_root)
            for path in (resolved, *resolved.parents)
        ):
            raise ValueError("Cannot export into the source project")
        for target in targets:
            if target.exists() or target.is_symlink():
                if not overwrite:
                    raise FileExistsError(str(target))
                if target.is_symlink() or not target.is_file():
                    raise ValueError(f"Cannot replace non-regular target {target}")
        # Stage every payload before touching existing files. Link, rather than
        # open, new names exclusively to avoid a clobber between check and write.
        resolved.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=resolved) as tmp:
            stage = Path(tmp)
            for n, file in enumerate(made):
                (stage / str(n)).write_bytes(file.data)
            installed = []
            try:
                for n, target in enumerate(targets):
                    new = stage / str(n)
                    backup = None
                    if overwrite and target.exists():
                        backup = stage / f"saved-{n}"
                        os.link(target, backup, follow_symlinks=False)
                        os.replace(new, target)
                    else:
                        os.link(new, target)
                    installed.append((target, backup))
            except BaseException:
                for target, backup in reversed(installed):
                    if backup is not None:
                        os.replace(backup, target)
                    else:
                        target.unlink()
                raise
        return tuple(folder / file.name for file in made)


def require_leaf_filename(filename: str) -> None:
    """Refuse a file name that is not one plain leaf name: empty, a dot
    name, a trailing dot or space, a path, drive or device character, or a
    Windows device name (Rust ``output::require_leaf_filename``)."""

    if not isinstance(filename, str):
        raise TypeError("filename must be str")
    if not filename or filename in {".", ".."} or filename[-1] in {".", " "}:
        raise ValueError("file name must be an exact nonempty leaf name")
    if any(char in '/\\:<>"|?*' or ord(char) < 32 for char in filename):
        raise ValueError("file name must not contain path, drive or device syntax")
    device = filename.split(".", 1)[0].rstrip(" .").upper()
    if device in {"CON", "PRN", "AUX", "NUL"} or (
        len(device) == 4 and device[:3] in {"COM", "LPT"} and device[3] in "123456789"
    ):
        raise ValueError("file name must not name a Windows device")


__all__ = ["FabFile", "FabFileStatus", "FabOmitted", "FabOutput"]
