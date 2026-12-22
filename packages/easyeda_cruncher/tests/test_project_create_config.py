import json
from pathlib import Path

import pytest
import test_schematic_cli
from easyeda_powertoys import Project

project = test_schematic_cli.project
run = test_schematic_cli.run


def _source(project, directory):
    return (
        "--template",
        project.manifest,
        "--digest",
        project.digest,
        "--dir",
        directory,
    )


def test_config_creates_the_same_project_as_flags(command, project, tmp_path):
    cfg = tmp_path / "settings.jsonc"
    cfg.write_text(
        "\ufeff{ // set the name\n"
        '"name":"Build_1","company":"Lab","revision":"A","date":"2026-12-15",'
        '"comments":["One","Two",], /* preserve punctuation */'
        '"text_variables":{"@Build":"a=1 // keep /* literal */ ,] Text Ω",},}'
    )
    create = ("project", "create")
    options = (*create, "--config", cfg, *_source(project, tmp_path))
    result = run(command, *options)
    copy = Project.read(result["path"])
    assert copy.digest == result["project_sha256"]
    assert not result["native_reopen"]
    assert result["template_sha256"] == project.digest
    fields = run(command, "project", "vars", result["path"])["instances"][0][
        "definitions"
    ]
    assert {
        k: fields[k]["value"]
        for k in [
            "@Project Name",
            "CompanyName",
            "Revision",
            "Date",
            "Comment1",
            "Comment2",
            "@Build",
        ]
    } == {
        "@Project Name": "Build_1",
        "CompanyName": "Lab",
        "Revision": "A",
        "Date": "2026-12-15",
        "Comment1": "One",
        "Comment2": "Two",
        "@Build": "a=1 // keep /* literal */ ,] Text Ω",
    }
    run(command, *options, status=1)
    assert Project.read(copy.manifest).digest == copy.digest
    other = tmp_path / "flags"
    other.mkdir()
    flags = run(
        command,
        *create,
        *_source(project, other),
        "--name",
        "Build_1",
        "--company",
        "Lab",
        "--rev",
        "A",
        "--date",
        "2026-12-15",
        "--comment",
        "One",
        "--comment",
        "Two",
        "--text-var",
        "Build=a=1 // keep /* literal */ ,] Text Ω",
    )
    assert flags["project_sha256"] == copy.digest
    assert Project.read(project.manifest).digest == project.digest


def test_emit_config_is_offline_and_never_clobbers(command, project, tmp_path):
    cfg = tmp_path / "project-create.jsonc"
    create = ("project", "create")
    emit = (*create, "--emit-config")
    run(command, *emit, status=2)
    assert run(command, *emit, cfg) == {"config": str(cfg)}
    original = cfg.read_bytes()
    assert b"//" in original and bytes(project.manifest) not in original
    run(command, *emit, cfg, status=1)
    assert cfg.read_bytes() == original
    run(command, *create, *_source(project, tmp_path), status=2)
    assert not (tmp_path / "MyProject").exists()
    result = run(command, *create, *_source(project, tmp_path), "--config", cfg)
    assert Path(result["path"]) == tmp_path / "MyProject/MyProject.eprj3"
    link = tmp_path / "alias"
    link.symlink_to(project.manifest.parent, target_is_directory=True)
    run(command, *emit, link / "nested.jsonc", status=1)
    assert not (link / "nested.jsonc").exists()
    output = tmp_path / "output.jsonc"
    output.symlink_to(tmp_path / "missing")
    run(command, *emit, output, status=1)
    assert output.is_symlink() and not output.exists()
    assert Project.read(project.manifest).digest == project.digest


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        '{"name":"../escape"}',
        '{"name":"A","name":"B"}',
        '{"name":"A","schema":"future"}',
        '{"name":"A","directory":"elsewhere"}',
        '{"name":"A","client":"/bin/false"}',
        '{"name":"A","template":"other.eprj3"}',
        '{"name":"A","digest":"override"}',
        '{"name":"A","text_variables":{"Build":"x","@Build":"y"}}',
        '{"name":"A","text_variables":{"Build":"x","Build":"y"}}',
        '{"name":"A","text_variables":{" ": "x"}}',
        '{"name":"A","text_variables":{"Build":2}}',
        '{"name":"A","comments":[,]}',
        '{"name":"A","comments":["a","b","c","d","e"]}',
        '{"name":"A","comments":[false]}',
        '{"name":"A","date":null}',
        '{"name":"A","rev":"B"}',
        '{"name":"A","text_variables":{"Build":"x"} /* unterminated}',
    ],
)
def test_invalid_config_never_publishes(command, project, tmp_path, text):
    cfg = tmp_path / "invalid.jsonc"
    cfg.write_text(text)
    dest = tmp_path / "out"
    dest.mkdir()
    err = run(
        command, "project", "create", "--config", cfg, *_source(project, dest), status=1
    )
    assert err["error"]["code"] == "INVALID_PROJECT"
    assert not list(dest.iterdir())


def test_config_conflicts_and_stale_digest(command, project, tmp_path):
    cfg = tmp_path / "copy.jsonc"
    cfg.write_text(json.dumps({"name": "Copy"}))
    args = ("project", "create", "--config", cfg)
    run(command, *args, status=2)
    for opt in [
        ("--name", "Other"),
        ("--text-var", "X=1"),
        ("--rev", "A"),
        ("--company", ""),
        ("--config", cfg),
        ("--emit-config", tmp_path / "extra"),
        ("--client", tmp_path / "no"),
        ("--directory", tmp_path),
    ]:
        run(command, *args, *_source(project, tmp_path), *opt, status=2)
    run(
        command,
        *args,
        "--template",
        project.manifest,
        "--dir",
        tmp_path,
        "--digest",
        "old",
        status=1,
    )
    run(command, *args, *_source(project, project.manifest.parent), status=1)
    assert not (tmp_path / "Copy").exists() and not (tmp_path / "extra").exists()
    assert Project.read(project.manifest).digest == project.digest
