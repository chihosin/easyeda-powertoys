# First EasyEDA PowerToys distribution

The [release guide](../../../../RELEASING.md) defines version selection,
publisher mapping, build and recovery steps. The [README](../../../../README.md)
is the installation guide. The [naming decision](../../completed/technical-positioning/README.md#naming-decision)
preserves the independent Python distributions and native CLI.

## Handoff

- TestPyPI and PyPI registrations were reported complete for the three
  projects. The GitHub environments restrict deployments to version tags.
  Production environments require review. Validate the actual OIDC exchanges
  on the first authorized tag run.
- The first candidate uses SDK and Cruncher `0.5.0rc1` with KiTherm
  `0.1.0rc1`. Both add-ons require at least SDK `0.5.0rc1`. The native
  CLI remains at `0.5.0-dev.1`.
- The [hosted rehearsal](https://github.com/chihosin/easyeda-powertoys/actions/runs/51151860749)
  on `a3233b4` passed both targets and clean installation. The downloaded
  eight files matched their checksums. Both native executables and the SDK
  produced matching indexes on a synthetic project.
- Verify both files for each project on TestPyPI against the tagged
  candidate, then install the downloaded wheels in a fresh environment.
  Production approval is a separate decision. Keep desktop checks on
  controlled copies separate from CI.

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
