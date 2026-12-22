"""Qualify the public B commands in a newly created local folder project."""

import argparse
import json
import subprocess
from pathlib import Path
from uuid import uuid4

PACKAGE = Path(__file__).resolve().parents[3]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", default="easyeda-powertoys")
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)
    unique = "easyeda-circuit-" + uuid4().hex[:12]
    spec = PACKAGE / "examples" / "led.json"
    expected = {p["ref"]: p["pins"] for p in json.loads(spec.read_text())["components"]}

    def cli(filename, *command, expect=0):
        run = subprocess.run(
            [args.cli, *command],
            check=False,
            text=True,
            capture_output=True,
            timeout=90,
        )
        (args.evidence / filename).write_text(run.stdout, encoding="utf-8")
        if run.returncode != expect:
            raise RuntimeError(
                f"{command} exited {run.returncode}: {run.stdout or run.stderr}"
            )
        return json.loads(run.stdout)

    created = cli("created.json", "circuit", "create", "--name", unique)
    path = created["path"]
    project = cli("library-session.json", "project", "open", path)
    try:
        for lcsc in ["C49257", "C21190", "C2286"]:
            result = cli(
                f"{lcsc}.json",
                "lib",
                "inspect",
                "--session",
                project["session"],
                "--lcsc",
                lcsc,
            )
            assert result["matches"]
        missing = cli(
            "missing-part.json",
            "lib",
            "inspect",
            "--session",
            project["session"],
            "--lcsc",
            "C999999999",
            expect=3,
        )
        assert missing["error"]["code"] == "PART_NOT_FOUND"
    finally:
        cli("library-closed.json", "project", "close", "--session", project["session"])

    flags = [
        arg for key, value in created["target"].items() for arg in (f"--{key}", value)
    ]
    build = ["circuit", "build", "--path", path, *flags, "--spec", str(spec)]
    applied = cli("applied.json", *build)
    repeated = cli("repeated.json", *build)
    for result, status, count in [
        (applied, "applied", 1),
        (repeated, "already_matched", 0),
    ]:
        assert result["status"] == status
        assert result["writes"]["imports"] == count
        verification = result["verification"]
        assert verification["status"] == "verified"
        assert verification["session"] != result["writer_session"]
        schematic, pcb = (verification["observed"][key] for key in ("schematic", "pcb"))
        assert schematic["drc"] == []
        schematic_pins = {
            component["ref"]: {
                number: {"name": pin["name"], "net": pin["net"]}
                for number, pin in component["pins"].items()
            }
            for component in schematic["components"]
        }
        assert schematic_pins == expected
        actual_pads = {
            component["ref"]: {pad["number"]: pad["net"] for pad in component["pads"]}
            for component in pcb["components"]
        }
        assert actual_pads == {
            ref: {number: pin["net"] for number, pin in pins.items()}
            for ref, pins in expected.items()
        }

    bad_spec = json.loads(spec.read_text())
    bad_led = next(p for p in bad_spec["components"] if p["ref"] == "D1")
    bad_led["pins"]["1"]["name"], bad_led["pins"]["2"]["name"] = "K", "A"
    bad = args.evidence / "reversed-led.json"
    bad.write_text(json.dumps(bad_spec, indent=2) + "\n", encoding="utf-8")
    conflict = cli("polarity-conflict.json", *build[:-1], str(bad), expect=3)
    assert conflict["writes"] == {"components": [], "wires": [], "imports": 0}
    assert conflict["error"]["code"] == "PIN_NAME_MISMATCH"
    print(path)


if __name__ == "__main__":
    main()
