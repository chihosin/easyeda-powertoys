# First EasyEDA PowerToys distribution

The [release guide](../../../../RELEASING.md) defines version selection,
publisher mapping, build and recovery steps. The [README](../../../../README.md)
is the installation guide. The [naming decision](../../completed/technical-positioning/README.md#naming-decision)
preserves the independent Python distributions and native CLI.

## Handoff

The first release feature set is frozen. The [openEMS review](../../completed/easyeda-openems/evidence.md#operator-review) is complete for experimental use. Preserve its stated limits. Use the public name Simcom A7680C Shield for the case study.

- The [RC1 tag run](https://github.com/chihosin/easyeda-powertoys/actions/runs/51214456122) passed both targets, uploaded three distributions to TestPyPI and passed `verify-test`. It was cancelled while awaiting SDK production approval. No production upload or GitHub Release ran. Keep the existing tag and TestPyPI files unchanged.
- GitHub now has all eight [release environments](../../../../RELEASING.md#configure-the-publishers). The two openEMS environments match KiTherm's deployment policies. Keep these environments in place. Index uploads and new Trusted Publisher registrations are paused. They do not block the GitHub draft workflow.
- The [Linux rehearsal](https://github.com/chihosin/easyeda-powertoys/actions/runs/51323441183) and [RC2 tag run](https://github.com/chihosin/easyeda-powertoys/actions/runs/51326755354) passed at `a72264f`. All ten draft attachments matched the tag run. Keep the RC2 draft unpublished.
- [RC3](../../../../CHANGELOG.md) adds a managed installer and dependency constraints. The [release guide](../../../../RELEASING.md#installer-checks) covers the twelve attachments and candidate checks. Keep the current version untagged until separately approved.
- Keep independent project evidence and native desktop acceptance separate from CI. The local regression suite does not include the pinned external inventory unless explicitly supplied.

## RC3 installer acceptance

Isolated home directories on macOS arm64 and Ubuntu 24.04 x86_64 (Docker on Apple silicon) used the generated installer with local release files and online uv, Python and third-party downloads. Both passed activation, package and runtime checks, Codex, Claude and custom Skill link management, upgrade to a disposable higher-version build, rollback and uninstall. A corrupted wheel left the current environment intact. User-created command and Skill conflicts survived removal. The Ubuntu base image needed the [additional Gmsh libraries](../../../../docs/GettingStarted.md#managed-installation).

The local fixture only exercised version switching. No additional version was tagged. The public download path and a hosted RC3 run remain unverified. Run the Linux rehearsal on the reviewed commit before tagging.

## Linux release rehearsal

[Branch CI](https://github.com/chihosin/easyeda-powertoys/actions/runs/51277713139) passed on both platforms at `14e75e9`. The [first](https://github.com/chihosin/easyeda-powertoys/actions/runs/51277715523) and [second](https://github.com/chihosin/easyeda-powertoys/actions/runs/51285999186) RC2 rehearsals completed Linux qualification. The hosted macOS jobs could not acquire a runner in four attempts, so candidate assembly was skipped.

CI and Release now run on Linux. Keep [macOS qualification](../../../../RELEASING.md#optional-macos-build) manual and separate. The Linux rehearsal and draft verification results are recorded above.

## Earlier two-platform draft rehearsal

A local rehearsal used the four rebuilt wheels, an existing Linux executable
as a fixture and a fresh macOS package. Qualification, strict Twine checks
and installation passed. Both the generated notes and the
[wheel guide](../../../../docs/GettingStarted.md#install-from-github-releases)
installed all four packages in separate environments using cached dependencies.

With a local substitute for the GitHub CLI, manual requests selected rehearsal,
version and commit mismatches failed, and both candidate and stable tag paths
required an existing tag and a draft with eleven attachments. The candidate
also set the prerelease flag. A damaged attachment stopped the draft step.
No tag or remote draft was created.

## Three-package baseline

- The first candidate uses SDK and Cruncher `0.5.0rc1` with KiTherm
  `0.1.0rc1`. Both add-ons require at least SDK `0.5.0rc1`. The native
  CLI remains at `0.5.0-dev.1`.
- The [hosted rehearsal](https://github.com/chihosin/easyeda-powertoys/actions/runs/51151860749)
  on `a3233b4` passed both targets and clean installation. The downloaded
  eight files matched their checksums. Both native executables and the SDK
  produced matching indexes on a synthetic project.

## Workflow rehearsal

The working tree based on `471495e` passed local qualification on macOS arm64
and the additional Rust copper tests. The six Python files passed strict
Twine checks for both the development versions and the proposed release
candidate versions. The candidate used a temporary source copy with updated
SDK dependencies and a fresh lock resolution. No Git references changed.

- The SDK installed without dependencies on Python 3.11–3.14. The three
  packages installed together and uninstalled on those versions. Design,
  solid, films and typeface extras were checked on 3.12–3.14. The solver
  extra was checked on 3.12.
- The macOS arm64 executable and a locally cross-compiled Linux x86_64 musl
  executable returned the same index as Python on a synthetic project.
  Linux ran inside a container. The hosted Ubuntu build still needs its
  own run.
- The local rehearsal checked archive contents, the eight artifact hashes,
  publisher-to-package mapping, manual run guards, invalid tags and the
  release command with a local stub. Index responses were simulated.
  No tag, release or package upload was made.

## Earlier local evidence

The first rehearsal used a working tree based on `471495e`, including uncommitted changes. SDK and Cruncher used `0.5.0.dev7`, and the Rust executable used `0.5.0-dev.1`. The pre-existing dist folder held older files. Use a new output directory for every run.

- On macOS arm64 the local bundle passed artifact and digest checks. Both wheels and both sdists passed strict Twine checks. Isolated Python 3.12 installation, CLI tool installation and removal succeeded. The base SDK also read the same saved four-layer board on 3.11 and 3.13. Python 3.11 correctly rejected the film extra.
- The clean installation loaded the new rule profile module and bundled guide. The SDK, Cruncher and isolated native executable produced identical parsed indexes for the same project digest. Offline design review, manufacturing export and verification succeeded. Evidence remains outside this repository.
- The next local rehearsal added the GPL thermal distribution. All six
  Python archives passed strict Twine checks. The two thermal artifacts from
  qualification and local packaging matched byte for byte. The standalone
  executable and every candidate checksum passed the local release checks.
- Python 3.11 installed the thermal sdist without a Git dependency or solver.
  Python 3.12 ran 21 installed-wheel tests before adding the solver extra,
  then passed a mesh solve. The same wheel solved a four-source Metal voxel
  case on a digest-checked four-layer copy. A separate upstream KiTherm 0.4.0
  environment reopened the project and results. The board bytes matched the
  earlier project-side workaround. This checks conversion and packaging.
  Thermal predictions still depend on the assumed bodies and boundaries.
  Check Linux and the target package index before release.
