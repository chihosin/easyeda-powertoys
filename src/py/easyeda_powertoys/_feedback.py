"""Prepare local issue drafts from a fixed set of non-project metadata."""

import platform
import sys
from importlib.metadata import PackageNotFoundError, version

from ._manage import REPO, WHEELS, installation_info

KINDS = {
    "bug": (
        "bug_report",
        "Bug",
        "Steps to reproduce",
        "Expected result",
        "Observed result",
    ),
    "missing": (
        "feature_request",
        "Missing capability",
        "Task",
        "Current workaround",
        "Acceptance example",
    ),
    "usability": (
        "usability",
        "Usability",
        "Task",
        "Where it gets difficult",
        "Suggested improvement",
    ),
}


def draft(kind):
    """Only include tool versions and platform details. Never open a browser."""
    template, label, *sections = KINDS[kind]
    environment = [
        sys.platform,
        platform.machine(),
        f"Python {platform.python_version()}",
    ]
    info = installation_info()
    environment.append(f"Channel {info['channel']}")
    if info["channel"] == "main":
        environment.extend(
            [f"Commit {info['commit']}", f"Build {info['build']}.{info['attempt']}"]
        )
    for package in WHEELS:
        try:
            environment.append(f"{package} {version(package).partition('+')[0]}")
        except PackageNotFoundError:
            continue
    body = "### Environment\n\n" + ", ".join(environment)
    for heading in sections:
        body += f"\n\n### {heading}\n\n<Describe using a synthetic example>"
    return {
        "status": "local_draft",
        "form": f"https://github.com/{REPO}/issues/new?template={template}.yml",
        "title": f"[{label}] <Short summary>",
        "body": body,
        "notice": "Nothing sent. Review and redact before sharing publicly. Report security issues privately.",
    }
