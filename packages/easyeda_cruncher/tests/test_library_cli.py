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


def test_health_local_library_references_are_not_missing(command, manifest):
    from test_cli import run

    key = "part.step|/local/models"
    doc = b'{"type":"DOCHEAD"}||{"docType":"DEVICE","uuid":"d","version":"v"}|\n'
    body = {"title": "device", "attributes": {"3D Model": key}}
    doc += b'{"type":"META","id":"META"}||' + json.dumps(body).encode() + b"|"
    (manifest.parent / "part.esch2").write_bytes(doc)
    health = json.loads(run(command, "health", "--path", manifest))
    assert health["model_status"] == {"external": 1}
    assert health["issues"][0]["code"] == "EXTERNAL_MODEL"
    assert health["models"][0]["model"] == key
    assert (
        json.loads(run(command, "health", manifest, "--fail-on-issues", status=1))
        == health
    )
    preview = json.loads(run(command, "pcb", "embed-models", manifest, "--dry-run"))
    assert preview["models"] == health["models"] and not preview["native_embedding"]
