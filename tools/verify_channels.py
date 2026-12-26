"""Exercise the installed CLI in the disposable profile created by verify-managed."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def executable(name):
    if os.name == "nt":
        return (
            Path.home()
            / ".local/share/easyeda-powertoys/managed/current/commands"
            / (name + ".exe")
        )
    return Path.home() / ".local/bin" / name


def cli(*args):
    result = subprocess.run(
        [executable("easyeda-powertoys"), *args],
        stdout=subprocess.PIPE,
        check=False,
        timeout=180,
    )
    assert result.returncode == 0, (args, result.stdout)
    return json.loads(result.stdout)


def check(channel, commit=None):
    state = cli("status")
    assert state["managed"] and state["channel"] == channel, state
    assert cli("skill", "status")["status"] == "linked"
    assert (Path.home() / ".agents/skills/easyeda-powertoys/SKILL.md").is_file()
    info = json.loads(subprocess.check_output([executable("ecr"), "--build-info"]))
    assert info["channel"] == channel
    if commit:
        assert info["commit"] == state["commit"] == commit
        assert commit in cli("feedback", "bug")["body"]
        assert commit[:12] in subprocess.check_output(
            [executable("easyeda-powertoys"), "--version"], text=True
        )
    return state


# Supply successive releases to the installed CLI without publishing test data.
# Only network reads are replaced. Package installation and link changes are real.
DRIVER = """
import sys
from pathlib import Path
from easyeda_powertoys import _manage
from easyeda_powertoys._cli import main
dist, directory = map(Path,sys.argv[1:3])
version = next(dist.glob('easyeda_powertoys-*.whl')).name.split('-')[1]
def fetch(url, timeout):
    if url == f'https://raw.githubusercontent.com/{_manage.REPO}/channels/main.json':
        return (directory/'index.json').open('rb')
    if '/download/main-builds/' in url:
        return (directory/url.split('/')[-1]).open('rb')
    if url == f'https://github.com/{_manage.REPO}/releases/latest/download/SHA256SUMS':
        return (dist/'SHA256SUMS').open('rb')
    assert '/download/v'+version+'/' in url, url
    return (dist/url.split('/')[-1]).open('rb')
_manage.urlopen = fetch
raise SystemExit(main(sys.argv[3:]))
"""


# Run the installed entry point with real downloads. Fail even if an API
# request would otherwise be swallowed by a fallback or a cache hit.
NO_API = """
import sys
from urllib.parse import urlsplit
def block(event, args):
    if event == 'urllib.Request' and urlsplit(args[0]).hostname == 'api.github.com':
        raise AssertionError('GitHub REST API access attempted')
sys.addaudithook(block)
from easyeda_powertoys._cli import main
raise SystemExit(main(sys.argv[1:]))
"""


def without_api(*args):
    return json.loads(
        subprocess.check_output(
            [cli("status")["python"], "-IB", "-c", NO_API, *args], timeout=180
        )
    )


def exercise(dist, directory):
    def upgrade(*options):
        python = cli("status")["python"]
        return json.loads(
            subprocess.check_output(
                [python, "-IB", "-c", DRIVER, dist, directory, "upgrade", *options],
                timeout=180,
            )
        )

    stable = check("stable")
    versions = Path(stable["python"]).parent.resolve().parents
    root = Path.home() / ".local/share/easyeda-powertoys/managed"
    assert (root / "current").resolve() in versions
    packages = stable["packages"]
    assert not upgrade("--check")["newer"]
    for n in range(1, 4):
        commit = str(n) * 40
        label = f"main-{n}-1-{commit}"
        manifest = json.dumps(
            {
                "schema": 1,
                "id": label,
                "version": packages["easyeda-powertoys"],
                "packages": packages,
            }
        ).encode()
        sums = (dist / "SHA256SUMS").read_bytes() + (
            hashlib.sha256(manifest).hexdigest() + "  manifest.json\n"
        ).encode()
        archive = directory / (label + ".zip")
        with ZipFile(archive, "w") as z:
            for file in dist.iterdir():
                if file.name != "SHA256SUMS" and file.is_file():
                    z.write(file, file.name)
            z.writestr("manifest.json", manifest)
            z.writestr("SHA256SUMS", sums)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (directory / "index.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "id": label,
                    "sha256": digest,
                }
            )
        )
        opts = ["--channel", "main"] if n == 1 else []
        before = cli("status")
        assert upgrade(*opts, "--check")["newer"] and cli("status") == before
        assert upgrade(*opts)["version"] == label
        check("main", commit)
        assert not upgrade("--check")["newer"]
        if n == 1:
            first = (root / "current").resolve()
            cli("rollback")
            check("stable")
            cli("rollback")
            check("main", commit)
    assert not first.exists(), first
    cli("rollback")
    check("main", "2" * 40)
    assert upgrade("--channel", "stable")["channel"] == "stable"
    check("stable")
    cli("rollback")
    check("main", "2" * 40)
    cli("upgrade", "--from-dir", str(dist))
    check("stable")
    if sha := os.environ.get("EPT_TEST_MAIN_SHA"):
        without_api("upgrade", "--channel", "main")
        check("main", sha)
        assert not without_api("upgrade", "--check")["newer"]
        assert not without_api("upgrade", "--refresh")["newer"]
        latest = without_api("upgrade", "--channel", "stable", "--check")
        if latest["available"] != packages["easyeda-powertoys"]:
            without_api("upgrade", "--channel", "stable")
            assert (
                check("stable")["packages"]["easyeda-powertoys"] == latest["available"]
            )
            without_api("rollback")
            check("main", sha)
            without_api("upgrade", "--from-dir", str(dist))
        else:
            without_api("rollback")
        check("stable")
        assert without_api("upgrade", "--check")["channel"] == "stable"
        assert not without_api("upgrade", "--refresh")["newer"]
        print("Verified public Main", sha, "and Stable without REST", flush=True)
    assert not cli("doctor", "--install")["problems"]
    print(
        "Verified Stable, three Main builds, inherited upgrades, cleanup, Skill and rollback",
        flush=True,
    )


if __name__ == "__main__":
    if (
        not __debug__
        or Path.home().resolve() != Path(os.environ["EPT_TEST_HOME"]).resolve()
    ):
        raise SystemExit("Use verify-managed with its disposable profile")
    with TemporaryDirectory() as tmp:
        exercise(Path(sys.argv[1]).resolve(), Path(tmp))
