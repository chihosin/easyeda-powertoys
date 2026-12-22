# Development and acceptance

Read the [development guidelines](AGENTS.md) and [architecture guide](ARCHITECTURE.md). Use Python 3.12, uv, Node 26 with npm, Rust 1.95 or later, rustfmt and Clippy. Native copper tests build static GEOS and require CMake and a C++ compiler. Check uv.lock, Cargo.lock and src/tsp/package-lock.json when changing dependencies.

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
