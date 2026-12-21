import json
import subprocess


def test_extract_health_and_replay_without_pro(command, manifest, tmp_path):
    def run(*args, status=0):
        p = subprocess.run(
            [command, *args, "--path", manifest],
            capture_output=True,
            check=False,
            env={"PATH": ""},
        )
        assert p.returncode == status, p.stdout
        return json.loads(p.stdout)

    doc = b'{"type":"DOCHEAD"}||{"docType":"SYMBOL","uuid":"lib","version":"v"}|\n{"type":"META","id":"META"}||{"title":"sym"}|'
    (manifest.parent / "sym.esch2").write_bytes(doc)
    assert run("health")["assets"][0]["title"] == "sym"
    dest = tmp_path / "lib"
    assert run("lib-extract", "-o", dest)["created"] == 1
    assert run("library-extract", "-o", dest)["created"] == 0
    for alias in (
        "project-lib",
        "project-library",
        "project-local-lib",
        "local-library",
    ):
        assert run(alias, "--out", dest)["created"] == 0
    assert run("project-lib", "--library", dest, "--relink-dry-run")["actions"] == []
    assert run("pcb", "embed-models", "--dry-run")["native_embedding"] is False
    invalid = tmp_path / "invalid"
    assert run("pcb", "embed-models", "--require-embedded", "--out", invalid, status=1)[
        "error"
    ]
    assert not invalid.exists()
    assert run("health", "--out", manifest.parent / "health.json", status=1)["error"]
    assert not (manifest.parent / "health.json").exists()
