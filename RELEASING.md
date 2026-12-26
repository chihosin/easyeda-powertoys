# Releasing EasyEDA PowerToys

The [CI workflow](.github/workflows/easyeda-powertoys.yml) runs on pushes to
main, pull requests and manual requests. New commits supersede older checks
on the same PR or main. Manual and tag runs have independent job groups.
CI and Release use Linux x86_64
only. The runner uploads the Linux CLI archive with notices and four Python
distributions, each with one wheel and one source archive. Every upload
includes checksums. The [macOS build](#optional-macos-build) runs separately.

The [Release workflow](.github/workflows/release.yml) runs the same CI checks
and collects their artifacts by default. **Run workflow** in
[Actions](https://github.com/chihosin/easyeda-powertoys/actions/workflows/release.yml)
is a rehearsal, including when a tag is selected. It stops after verifying
and retaining the candidate in Actions. A new matching version tag on
the upstream repository creates a **GitHub Release draft** with the tested
files. Publishing the draft requires a separate manual decision. The workflow
never creates a tag. Obtain separate authorization for commits, tags and publication.

**TestPyPI and PyPI uploads are paused.** Preflight emits only `rehearsal`
or `github-draft`. Neither selects the `pypi` upload jobs or requests their
OIDC tokens. The build still fetches third-party dependencies as needed.
The [installation guide](docs/GettingStarted.md#install-from-github-releases)
covers the managed installer and the individual wheels.

## Main builds

The [Main workflow](.github/workflows/main-builds.yml) accepts successful upstream push CI runs for main. It downloads the exact run, verifies and assembles the files, adds the build identity and tests a disposable install. Only the final job can write release assets. The `main-builds` tag anchors a rolling prerelease. Never move the tag or promote it to Latest. After uploading and reading back the unique ZIP, the publisher pushes a fast-forward update to `channels/main.json` in a separate Git history. The JSON contains `schema` (1), `id` (the build label) and `sha256` (the ZIP digest). It then updates the release notes marker for v0.5.3 clients. Keep both in sync and rerun a failed publisher before tagging. Verify the public static index after propagation. Stable clients read the latest release's `SHA256SUMS` and pin all further downloads to the version it identifies. The ZIP includes source archives. Keep the current and five preceding builds for readers with cached metadata. The automatic GitHub source archives track the original tag.

When releasing the manager, wait for the matching Main build. Select `check_main` on the Release rehearsal and Windows installer workflow to exercise migration from 0.5.3 and public snapshot selection. On macOS set `EPT_TEST_MAIN_SHA` to the same full SHA before running `bash tools/verify-managed.sh assets`. The channel exercise supplies three local snapshots to the installed commands for repeatable upgrade, rollback and cleanup checks. The live upgrade exercise rejects requests to api.github.com. After publishing, test the public Stable and Main downloads in fresh profiles, including a pinned v0.5.3 to v0.5.4 upgrade with the REST API blocked.

## Installer checks

Assembly embeds the SDK [manager](src/py/easyeda_powertoys/_manage.py) in the
[shell bootstrap](tools/bootstrap.sh) and [PowerShell bootstrap](tools/bootstrap.ps1).
Both pin uv by version and platform digest. Review both when changing uv. The release script selects its
own SDK version. Verify that the four wheels, Linux archive, four source
archives, both installers and constraints match the twelve digests. Check the
[installation guide](docs/GettingStarted.md#managed-installation) on Linux
and macOS with isolated home directories before release. For Windows x64,
run the manual [Windows installer workflow](.github/workflows/windows.yml)
on the same commit with the numeric ID of a successful Release rehearsal.
It downloads the exact candidate and [tests it](tools/verify-managed.ps1)
in temporary profiles with Windows PowerShell 5.1 and PowerShell 7.
Keep the quick starts on the latest stable assets and pin both installers
in each release's notes.
After publishing a stable release, download each pinned and latest URL without credentials.
Compare the scripts with the verified draft and test the quick start in a
fresh home directory. For a prerelease, verify that the latest URL still
serves the previous stable installer.

## Optional macOS build

Open [macOS Build](https://github.com/chihosin/easyeda-powertoys/actions/workflows/macos.yml),
select **Run workflow** and choose the branch or tag to check. Confirm the
commit SHA on the run page. The [manual workflow](.github/workflows/macos.yml)
runs the full offline qualification suite on Apple silicon. Its only Actions
artifact is `native-macos-arm64`. Extract it into an empty directory and run
`shasum -a 256 -c SHA256SUMS` there before unpacking the CLI archive.
Keep the bundled license notices with the executable.

This job never publishes packages or attaches files to a release. CI and
Release can finish while it is queued or unavailable. To check macOS locally,
follow [Build a candidate locally](#build-a-candidate-locally) on an Apple
silicon Mac.

## Configure the publishers

These settings are retained for a future return to the Python indexes.
They are optional for GitHub drafts. Re-enabling uploads requires a reviewed
workflow change and separate approval. The reserved `pypi` channel runs the
index jobs only.

Use [Trusted Publishing](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
with owner `chihosin`, repository `easyeda-powertoys` and workflow filename
`release.yml`. Keep the following GitHub environments distinct, including
for [pending publishers](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/).
No index password or API token is needed.

| Distribution | TestPyPI environment | PyPI environment |
| --- | --- | --- |
| easyeda-powertoys | `testpypi` | `pypi` |
| easyeda-cruncher | `testpypi-cruncher` | `pypi-cruncher` |
| easyeda-kitherm | `testpypi-kitherm` | `pypi-kitherm` |
| easyeda-openems | `testpypi-openems` | `pypi-openems` |

Check [environment protection](https://github.com/chihosin/easyeda-powertoys/settings/environments)
before publication. Both openEMS environments are configured on GitHub.
Confirm the matching Trusted Publishers on both indexes before restoring uploads.
All eight environments must allow deployments from version tags matching
`v[0-9]*.[0-9]*.[0-9]*` only. TestPyPI is automatic. Each production
environment requires review by `chihosin`. The sole reviewer can approve
their own run. The **Python release tags** ruleset restricts tag creation,
updates and deletion to the release owner. Recheck these settings when
maintainers change. Never move or reuse a release tag.

Only the upload jobs have `id-token: write`. They run in release.yml, without
checking out source code, and receive one project's files. Only the final
GitHub Release job has `contents: write`. Review pinned action revisions and
the diff of every script used by the tag before authorizing a release.

## Prepare a version

1. Choose fresh versions for the release assets. Match the SDK
   [version](src/py/easyeda_powertoys/_version.py) and
   [Cruncher version](packages/easyeda_cruncher/pyproject.toml). The [thermal version](packages/easyeda_kitherm/pyproject.toml)
   and [openEMS version](packages/easyeda_openems/pyproject.toml) must have the
   same release type as the SDK. Never reuse a tag.
   Stable releases use three numeric components. Development versions can
   be rehearsed locally and manually in Actions.
2. Review the minimum tested SDK dependencies, run `uv lock --python 3.12`
   and review the lock diff. Review the independent native version in
   [Cargo.toml](Cargo.toml), the index major version and target support.
   Update the [changelog](CHANGELOG.md), README examples and compatibility
   notes. Review third-party licenses and verify all intended files are
   tracked. Do not include board files or private acceptance records.
3. Run the local checks below. For a candidate, validate the proposed name
   with `python3 -IB tools/release.py check --tag "$TAG"`, setting `TAG` to the
   selected version including its leading `v`. This only compares strings against source metadata.
4. After review and integration, run **Release** manually on main. To avoid
   repeating qualification, set `ci_run` to the numeric run ID of a successful
   **EasyEDA PowerToys** push to main at the same commit. Preflight rejects
   other workflows, PRs and different commits. Assembly still verifies the
   file lists and checksums and runs both installation tests. Leave the field
   blank for a full rebuild or if the artifacts expired. Check
   Linux qualification, the installation log and the downloaded
   `release-assets` checksums. Review the four package descriptions,
   version pins, release notes and [independent acceptance records](#review-independent-acceptance-records).
   Record the commit and run URL. A manual run cannot test publisher credentials.
5. Only after tag approval, push one new tag of the form `vX.Y.ZrcN`
   or `vX.Y.Z` pointing to the reviewed commit on main. The tag must match
   the SDK and Cruncher versions. The tag run checks ancestry and builds
   its own candidate once. Stable publication requires a new version set
   and a separate tag run.

## Follow a tag run

1. CI runs [qualification](tools/qualify.sh) and the additional Rust copper
   tests on Linux. [Packaging](tools/package.sh) reuses the qualified
   archives. Twine checks all eight Python files. The candidate job
   verifies the complete file lists and SHA-256 digests, adds the self-contained `install.sh`, `install.ps1` and
   `constraints.txt` to the nine distributions and writes `SHA256SUMS`.
   It tests [manual installation](tools/verify-install.sh) and the
   [managed installation](tools/verify-managed.sh) with an isolated HOME.
2. The draft job downloads `release-assets`, verifies the checksums again
   and checks that the existing tag still resolves to the reviewed commit.
   It uses [gh release create](https://cli.github.com/manual/gh_release_create)
   with `--verify-tag --draft`. Candidate tags also set `--prerelease`.
3. Open the draft in [Releases](https://github.com/chihosin/easyeda-powertoys/releases).
   Compare all thirteen attachments against the candidate, including the Linux
   CLI archive and the matching thermal source archive. Check that the
   generated install commands use the attached wheels. The Linux CLI is
   unsigned. No external solver binaries are included.
4. Leave the draft unpublished until approval. After publication, download
   the assets into a fresh directory. Verify `SHA256SUMS` and test the
   installation notes, installed versions and Skill.

### Recover a failed run

Check the existing tag, candidate checksums and any partial draft before
retrying. Reuse the retained candidate if possible. Never mix files from
different builds. A new build can produce different bytes. Do not overwrite
a published release or move its tag.

### Future index publishing

When the index channel is enabled, TestPyPI receives the SDK first and
the add-ons in separate jobs. [Index verification](tools/release.py)
checks exact versions, filenames and digests and installs the downloaded
wheels with third-party dependencies constrained by uv.lock. Approve the
production SDK upload only after verification, then review each add-on.
All four jobs use the same files that passed TestPyPI.

If an upload partially succeeds, compare the retained artifacts with the
files already visible on the index. Retry only failed uploads to empty
targets or read-only verification steps. For a bad public version, document
the affected files, consider [yanking](https://docs.pypi.org/project-management/yanking/)
and publish a corrected set under fresh versions.

## Build a candidate locally

Run from the repository root with the [development tools](CONTRIBUTING.md),
CMake and a C++ compiler. Use a new directory each time. Copy the results
directory printed by qualification into QUALIFIED to reuse those archives.

```sh
bash tools/qualify.sh
cargo test --locked --release -j 1 -p easyeda-powertoys-core --features copper
QUALIFIED="/path/to/easyeda-qualification.example"
WORK="$(mktemp -d)"
bash tools/package.sh "$WORK/packages" "$QUALIFIED"
(cd "$WORK/packages" && shasum -a 256 -c SHA256SUMS)
uvx --python 3.12 --from twine==7.0.0 twine check --strict \
    "$WORK"/packages/*.{whl,tar.gz} "$WORK"/packages/{thermal,openems}/*.{whl,tar.gz}
mkdir "$WORK/wheels"
cp "$WORK"/packages/*.whl "$WORK"/packages/{thermal,openems}/*.whl "$WORK/wheels/"
bash tools/verify-install.sh "$WORK/wheels"
```

Omit the second argument to tools/package.sh for a standalone rebuild.
The script checks dependency direction, entry points, resources, licenses
and paths. Keep the executable with LICENSE, NOTICE.md, NEWSTROKE.txt and
THIRD_PARTY.txt. The latter covers Cargo license declarations including
build and optional dependencies. Review the texts in tools/licenses and
target requirements when updating dependencies.

Qualification installs the [openEMS adapter](packages/easyeda_openems/README.md) wheel without native bindings and exercises its synthetic cases. Run solver checks separately with a trusted interpreter and review the [experimental scope and evidence](engineering/plans/completed/easyeda-openems/evidence.md#operator-review) before release.

Qualification tests the [thermal adapter](packages/easyeda_kitherm/README.md)
in a clean environment before adding the optional solver and running a mesh
solve. On Linux check the [Gmsh runtime libraries](docs/GettingStarted.md#managed-installation). Test Metal voxel cases separately.
When refreshing KiTherm, compare the vendored modules with the pinned Git
revision. Update the version, revision, [notices](packages/easyeda_kitherm/NOTICE.md),
tests and adapter README together. Check conversion against the source
and reopen a sample with the pinned upstream reader.

## Verify in a fresh environment

Use Bash at the repository root. Install the SDK and Cruncher wheels together with the extras needed for native export checks. The independent thermal wheel and source archive are under the packages/thermal directory created above. Set BUNDLE to the absolute path of the packages directory. Use a saved single-board project and keep real inputs and all outputs outside the repository.

```sh
WORK="$(mktemp -d)"
uv venv --no-project --python 3.12 "$WORK/env"
SDK=("$BUNDLE"/easyeda_powertoys-*.whl)
uv pip install --python "$WORK/env" "easyeda-powertoys[design,films,solid,production] @ file://${SDK[0]}" "$BUNDLE"/easyeda_cruncher-*.whl
uv pip check --python "$WORK/env"
"$WORK/env/bin/easyeda-powertoys" native-index --path "$MANIFEST" > "$WORK/sdk.json"
PATH="" "$BUNDLE"/easyeda-cruncher-cli native-index --path "$MANIFEST" > "$WORK/native.json"
"$WORK/env/bin/python" -IB -c 'import json,sys; a,b=map(json.load,map(open,sys.argv[1:])); assert a==b' "$WORK/sdk.json" "$WORK/native.json"
"$WORK/env/bin/ecr" design --path "$MANIFEST" -o "$WORK/review"
"$WORK/env/bin/ecr" fab --path "$MANIFEST" -o "$WORK/films"
"$WORK/env/bin/ecr" fab --path "$MANIFEST" -o "$WORK/films" --verify
uv pip uninstall --python "$WORK/env" easyeda-cruncher easyeda-powertoys
```

Also check the standalone program on a target without Python. Record platform, input and binary digests, exit codes and readback. Confirm uninstallation removes both commands and modules. For Pro, follow the [native acceptance record](tests/desktop/DELIVERY_ACCEPTANCE.md) for each target. Independent fab verification alone cannot qualify native delivery.

## Review independent acceptance records

Regular CI covers packages, executables and local fixtures. Authorized operators separately verify external scripts, upstream, customer projects and Pro sessions. Freeze each version's interface matrix, logs, failures and recovery steps, raw timings and per-project evidence. Store the inventory SHA-256 separately in the review record. The reviewer selects both permitted read roots.

```sh
python -IB tests/sdk_parity/qualification.py "$INDEX" "$RUN_ROOT" "$UPSTREAM" --sha256 "$PIN"
```

The inventory uses `sdk-qualification/1`. version identifies the installed package. upstream and files store relative paths and SHA-256 values under the upstream and evidence roots respectively. units covers SDK00 through SDK19. Each evidence record lists inputs, tests, real, failure, performance and report as nonempty lists of paths in files. A verified unit has an empty remaining list. A partial unit must give reasons. Exit 3 means reviewable evidence with outstanding items. Exit 0 confirms acceptance within the inventory scope and intact references. Review assertions and authorization separately from file digests. On missing files, version mismatch, path escape or digest changes, stop, preserve the run and retry from an unchanged snapshot.

For a full local build, set `EASYEDA_EVIDENCE_INDEX`, `EASYEDA_EVIDENCE_ROOT`, `EASYEDA_REFERENCE_ROOT` and `EASYEDA_EVIDENCE_SHA256` together. Without an inventory only the build and tests run. The check neither accesses online projects nor starts Pro.

## Local Python regression baseline

The first independent commit records SDK and workflow version 0.5.0.dev4. The bundled Skill follows the SDK wheel version. The Rust CLI uses the Cargo workspace version. The baseline includes committed sources, locks, existing tests and the [qualification script](tools/qualify.sh). Follow [contributing](CONTRIBUTING.md) for routine regression tests. Manage saved real-project evidence separately.

Check the development environment, wheels installed into a clean environment and commands on the user's PATH separately. Editable source and distribution metadata can fall out of sync. After a version change, run these commands from the root to refresh the workspace and verify metadata.

```sh
uv sync --locked --python 3.12 --all-packages --all-extras --inexact --reinstall-package easyeda-powertoys --reinstall-package easyeda-cruncher --reinstall-package easyeda-kitherm --reinstall-package easyeda-openems
.venv/bin/python -IB -c 'from importlib.metadata import version; import easyeda_powertoys as sdk; assert sdk.__version__ == version("easyeda-powertoys")'
.venv/bin/ecr --build-info
```

After a user-level install, run `easyeda-powertoys --version` and `easyeda-powertoys skill path` outside the development environment. Confirm the agent's Skill directory points to this installation and compare all files including references. Avoid maintaining a second copy.
