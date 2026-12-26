"""Check the commands in the installed Skill against the public CLI help."""

import re
import shlex

import pytest
from easyeda_powertoys import skill_path
from easyeda_powertoys._cli import main


def _skill_documents():
    """Follow local Markdown links as an installed skill reader would."""
    entry = skill_path().resolve()
    root = entry.parent
    pending = [entry]
    documents = {}
    while pending:
        path = pending.pop()
        if path in documents:
            continue
        assert path.is_relative_to(root) and path.is_file(), path
        body = path.read_text(encoding="utf-8")
        documents[path] = body
        for link in re.findall(r"\]\(([^)#]+\.md)(?:#[^)]*)?\)", body):
            if "://" not in link:
                pending.append((path.parent / link).resolve())
    assert root / "references/pcb-design.md" in documents
    assert set((root / "references").glob("*.md")) <= documents.keys()
    return documents


def test_skill_commands_and_flags_match_cli_help(capsys):
    skill = "\n\n".join(_skill_documents().values())
    commands = [
        line
        for block in re.findall(r"```sh\n(.*?)\n```", skill, re.DOTALL)
        for line in block.replace("\\\n", " ").splitlines()
        if line.startswith("easyeda-powertoys ")
    ]
    paragraphs = re.sub(r"```.*?```", "", skill, flags=re.DOTALL)
    groups = {"project", "layout", "lib", "circuit", "pcb", "skill"}
    for snippet in re.findall(r"`([^`\n]+)`", paragraphs):
        if snippet.startswith("easyeda-powertoys ") or snippet.split(" ")[0] in groups:
            commands.append(snippet)

    checked = set()
    for command in commands:
        words = shlex.split(command.removeprefix("easyeda-powertoys "))
        path = words[:2] if words[0] in groups else words[:1]
        with pytest.raises(SystemExit) as result:
            main([*path, "--help"])
        assert result.value.code == 0, command
        help_flags = re.findall(r"--[a-z][a-z-]*", capsys.readouterr().out)
        assert all(flag in help_flags for flag in words if flag.startswith("--")), (
            command
        )
        checked.add(tuple(path))

    assert {
        ("circuit", "create"),
        ("circuit", "build"),
        ("circuit", "check"),
        ("pcb", "setup"),
        ("pcb", "route"),
        ("pcb", "route-apply"),
        ("pcb", "check-dangling"),
        ("layout", "place"),
        ("native-index",),
        ("native-display",),
        ("native-pair-holes",),
        ("native-check",),
        ("native-films",),
        ("export",),
    } <= checked


def test_native_skill_recipe_contract(tmp_path):
    import runpy

    pytest.importorskip("shapely")
    main_skill = skill_path()
    path = main_skill.parent / "references/native-design.md"
    assert str(path.relative_to(main_skill.parent)) in main_skill.read_text()
    guide = path.read_text(encoding="utf-8")
    samples = re.findall(r"```python\n(.*?)\n```", guide, re.DOTALL)
    script = tmp_path / "recipes.py"
    script.write_text("\n".join(samples), encoding="utf-8")
    definitions = runpy.run_path(str(script))
    assert {"place_from_anchor", "evaluate", "inspect_path"} <= definitions.keys()
    from easyeda_powertoys.copper import CopperBoard, Trace
    from easyeda_powertoys.design import Pad
    from shapely import Point, Polygon, box

    def contact(ref, x):
        g = Point(x, 1).buffer(0.25)
        return Pad(ref, "1", "signal", (1,), (x, 1), g, g, Polygon(), False)

    edge = box(0, 0, 4, 2)
    b = CopperBoard(
        [contact("A", 1), contact("B", 3)],
        [Trace("signal", 1, 0.2, (1, 1), (3, 1))],
        [],
        [("ref", 2, edge)],
        edge,
    )
    route, coverage, hits = definitions["inspect_path"](
        b, ("A", "1"), ("B", "1"), 1.0, "ref", 0.1, lambda item: item.kind == "track"
    )
    assert route["planar"] == 2 and coverage[1]["missing_area"] == 0 and hits == {1: []}
