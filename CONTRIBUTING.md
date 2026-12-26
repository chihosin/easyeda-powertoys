# Development and acceptance

Read the [development guidelines](AGENTS.md) and [architecture guide](ARCHITECTURE.md). Use Python 3.12, uv, Node 26 with npm, Rust 1.95 or later, rustfmt and Clippy. Native copper tests build static GEOS and require CMake and a C++ compiler. Check uv.lock, Cargo.lock and src/tsp/package-lock.json when changing dependencies.

## Propose a change

Follow the [code of conduct](CODE_OF_CONDUCT.md). Report security issues
[privately](SECURITY.md). For other problems, use the
[issue templates](https://github.com/chihosin/easyeda-powertoys/issues/new/choose).
Include the installed version, command, expected outcome and a sanitized
example. Explain the units and layer stack for geometric issues.
The [feedback commands](docs/GettingStarted.md#give-feedback) in v0.5.1
prepare local drafts for bugs, missing capabilities and usability problems.
Review the exact text before sharing a public report.

1. Fork the repository, branch from main and follow the
   [local installation](docs/GettingStarted.md#local-installation). Keep each pull request
   focused on one problem.
2. Start protocol changes in [the TypeSpec source](src/tsp/main.tsp).
   Regenerate contracts using the [contract guide](contracts/README.md).
   Keep SDK behavior independent of the downstream packages.
3. Run the relevant [checks](#regression-checks). For public behavior changes,
   include the affected documentation, examples and Skill references in English.
   Review generated and agent-assisted changes yourself.
4. Open a pull request against main. Describe the impact, before and after
   behavior, tests run and remaining limits. Use synthetic examples only.

Keep attribution intact. The SDK, Cruncher, openEMS adapter and Rust CLI use the
[MIT license](LICENSE). The separate thermal distribution uses
[GPL-3.0-or-later](packages/easyeda_kitherm/NOTICE.md). Identify the source,
revision, license and changes for any third-party code. Keep release tags,
package uploads and GitHub releases separate from contribution work.
See the [release guide](RELEASING.md).

## PCB maintenance

Start with a concrete design, inspection or delivery task. Use the [existing entry points](README.md) on a digest-checked copy and record the expected result, observed behavior and affected objects. Keep board coordinates, routing choices and acceptance thresholds in project scripts.

Fix reusable behavior in the Python SDK and update its Skill and examples when usage changes. Keep repeated workflows and the optional official Skill and Wavenumber integrations in Cruncher. Retain the KiTherm adapter. Keep the standalone Rust CLI feature scope frozen under the [maintenance priorities](AGENTS.md#maintenance-priorities-and-scope).

For a defect, capture the smallest synthetic case that reproduces it. Run the affected checks and repeat the original task on a fresh copy. Keep commercial inputs and receipts outside Git. Reuse verification results when the inputs and relevant code are unchanged. Run full qualification for changes spanning packages.

## Regression checks

Run the full offline suite from the repository root. Linux CI and the [manual macOS build](RELEASING.md#optional-macos-build) use the same entry point. Only Linux runs automatically. The script prints its private temporary directory and keeps logs and artifacts. Initial dependency installation requires network access. Tests do not access online projects automatically.

```sh
bash tools/qualify.sh
cargo test --locked --release -j 1 -p easyeda-powertoys-core --features copper
```

Linux CI runs on pull requests and pushes to main. Use **Run workflow** on
the branch for a check before opening a PR. Locally the default is serial.
Set `CARGO_BUILD_JOBS=4` to use the Linux runner's build limit and overlap
Rust checks with Python wheel tests. Both must pass before product comparisons.
Qualification and packaging use the same path remapping so Cargo can reuse
the tested CLI. Linux caches only C++ compiler output for the static GEOS
tests. The CLI and Python packages are built from the checked-out sources.

Append one or more real project manifest paths to the first command for read-only cross-language regression checks. The default suite uses bundled cases. Cover each new feature with a positive case and a verifiable rejection. Check installed command exit codes, stdout, stderr, artifacts, repeat runs and files left after failure. Verify UI changes on copies with the [native checklist](tests/desktop/DELIVERY_ACCEPTANCE.md) and the actual host. Mocks alone are insufficient.

For targeted tests, activate the environment in the [README](README.md). Run the commands separately to avoid name collisions between package test directories.

```sh
python -IB -m pytest -q -p no:cacheprovider tests
python -IB -m pytest -q -p no:cacheprovider packages/easyeda_cruncher/tests
python -IB -m pytest -q -p no:cacheprovider packages/easyeda_kitherm/tests
python -IB -m pytest -q -p no:cacheprovider packages/easyeda_openems/tests
node --test tests/*.test.mjs
cargo test --locked --release -j 1 --workspace
```

For performance changes, use the same machine, project, options and outputs. Warm up, alternate versions for at least five runs each and compare results. Record medians, ranges and failure counts. Report cold starts and cache hits separately. Keep one-off measurements and source designs local.
