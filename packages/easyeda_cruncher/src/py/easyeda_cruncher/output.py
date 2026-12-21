"""Publish a complete report once without replacing a competing output."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory


def outside_project(directory: Path, project_root: Path) -> Path:
    directory = directory.resolve(strict=True)
    if not directory.is_dir():
        raise NotADirectoryError(str(directory))
    if any(parent.samefile(project_root) for parent in (directory, *directory.parents)):
        raise PermissionError(f"Choose a directory outside the project: {directory}")
    return directory


def publish(path: Path, data: bytes, project_root: Path) -> None:
    parent = outside_project(path.parent, project_root)
    with TemporaryDirectory(dir=parent) as folder:
        stage = Path(folder) / "report"
        with stage.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(stage, parent / path.name)
