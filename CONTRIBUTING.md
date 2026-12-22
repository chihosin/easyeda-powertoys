# Development and acceptance

Read the [development guidelines](AGENTS.md) and [architecture guide](ARCHITECTURE.md). Use Python 3.12, uv, Node 26 with npm, Rust 1.95 or later, rustfmt and Clippy. Native copper tests build static GEOS and require CMake and a C++ compiler. Check uv.lock, Cargo.lock and src/tsp/package-lock.json when changing dependencies.

## PCB maintenance

Start with a concrete design, inspection or delivery task. Use the [existing entry points](README.md) on a digest-checked copy and record the expected result, observed behavior and affected objects. Keep board coordinates, routing choices and acceptance thresholds in project scripts.

Fix reusable behavior in the Python SDK and update its Skill and examples when usage changes. Keep repeated workflows and the optional official Skill and Wavenumber integrations in Cruncher. Retain the KiTherm adapter. Keep the standalone Rust CLI feature scope frozen under the [maintenance priorities](AGENTS.md#maintenance-priorities-and-scope).

For a defect, capture the smallest synthetic case that reproduces it. Run the affected checks and repeat the original task on a fresh copy. Keep commercial inputs and receipts outside Git. Reuse verification results when the inputs and relevant code are unchanged. Run full qualification for changes spanning packages.

## Regression checks

Run the full offline suite from the repository root. CI uses the same entry point on macOS and Linux. The script prints its private temporary directory and keeps logs and artifacts. Initial dependency installation requires network access. Tests do not access online projects automatically.

```sh
bash tools/qualify.sh
cargo test --locked --release -j 1 -p easyeda-powertoys-core --features copper
```

Append one or more real project manifest paths to the first command for read-only cross-language regression checks. The default suite uses bundled cases. Cover each new feature with a positive case and a verifiable rejection. Check installed command exit codes, stdout, stderr, artifacts, repeat runs and files left after failure. Verify UI changes on copies with the [native checklist](tests/desktop/DELIVERY_ACCEPTANCE.md) and the actual host. Mocks alone are insufficient.

For targeted tests, activate the environment in the [README](README.md). Run the commands separately to avoid name collisions between package test directories.

```sh
python -IB -m pytest -q -p no:cacheprovider tests
python -IB -m pytest -q -p no:cacheprovider packages/easyeda_cruncher/tests
python -IB -m pytest -q -p no:cacheprovider packages/easyeda_kitherm/tests
node --test tests/*.test.mjs
cargo test --locked --release -j 1 --workspace
```

For performance changes, use the same machine, project, options and outputs. Warm up, alternate versions for at least five runs each and compare results. Record medians, ranges and failure counts. Report cold starts and cache hits separately. Keep one-off measurements and source designs local.
