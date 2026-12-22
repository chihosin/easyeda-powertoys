# Local release checks

Public distribution and release automation are on hold. Continue using these local checks for regression testing. Review the [EasyEDA PowerToys naming decision](engineering/plans/completed/technical-positioning/README.md#naming-decision) before resuming distribution work.

Check the SDK `_version.py`, workflow pyproject.toml and dependency range, native version in Cargo.toml and index major version. Python and native versions are independent. Use clean inputs. Retain installation records for both locked Python environments, Rust toolchain version and build platform. Obtain separate authorization for commits and publication.

## Build a candidate

Qualification also builds and tests the optional [KiTherm adapter](packages/easyeda_kitherm/README.md) under the separate `thermal` directory. The standard release bundle below contains the SDK and Cruncher distributions. Keep solver dependencies outside that bundle.

Run from the repository root with the [development environment](CONTRIBUTING.md), CMake and a C++ compiler. Choose a new directory name. Manual workflow runs also build candidates without uploading or publishing them.

```sh
bash tools/qualify.sh
cargo test --locked --release -j 1 -p easyeda-powertoys-core --features copper
bash tools/package.sh dist
(cd dist && shasum -a 256 -c SHA256SUMS)
```

`tools/package.sh` builds both wheels from source distributions and checks dependency direction, entry points, resources, licenses and project paths. Outputs include two source archives, two wheels, the platform executable, licenses and digests. THIRD_PARTY.txt lists Cargo license declarations and files, including build and optional dependencies. tools/licenses holds missing license texts from the corresponding upstream commits. Check provenance and target requirements when updating dependencies. The build remaps local paths and stops if the binary contains workspace or home paths or license files are missing.

## Verify in a fresh environment

Use Bash at the repository root. Install both new wheels together with the extras needed for native export checks. Use a saved single-board project and keep real inputs and all outputs outside the repository.

```sh
WORK="$(mktemp -d)"
uv venv --no-project --python 3.12 "$WORK/env"
SDK=(dist/easyeda_powertoys-*.whl)
uv pip install --python "$WORK/env" "easyeda-powertoys[design,films,solid,production] @ file://$PWD/${SDK[0]}" dist/easyeda_cruncher-*.whl
uv pip check --python "$WORK/env"
"$WORK/env/bin/easyeda-powertoys" native-index --path "$MANIFEST" > "$WORK/sdk.json"
PATH="" dist/easyeda-cruncher-cli native-index --path "$MANIFEST" > "$WORK/native.json"
"$WORK/env/bin/python" -IB -c 'import json,sys; a,b=map(json.load,map(open,sys.argv[1:])); assert a==b' "$WORK/sdk.json" "$WORK/native.json"
"$WORK/env/bin/ecr" design --path "$MANIFEST" -o "$WORK/review"
"$WORK/env/bin/ecr" fab --path "$MANIFEST" -o "$WORK/films"
"$WORK/env/bin/ecr" fab --path "$MANIFEST" -o "$WORK/films" --verify
uv pip uninstall --python "$WORK/env" easyeda-cruncher easyeda-powertoys
```

Also check the static program on a target without Python. Record platform, input and binary digests, exit codes and readback. Confirm uninstallation removes both commands and modules. For Pro, follow the [native acceptance record](tests/desktop/DELIVERY_ACCEPTANCE.md) for each target. Independent fab verification alone cannot qualify native delivery.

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
uv sync --locked --python 3.12 --all-packages --all-extras --inexact --reinstall-package easyeda-powertoys --reinstall-package easyeda-cruncher
.venv/bin/python -IB -c 'from importlib.metadata import version; import easyeda_powertoys as sdk; assert sdk.__version__ == version("easyeda-powertoys")'
.venv/bin/ecr --build-info
```

After a user-level install, run `easyeda-powertoys --version` and `easyeda-powertoys skill path` outside the development environment. Confirm the agent's Skill directory points to this installation and compare all files including references. Avoid maintaining a second copy.
