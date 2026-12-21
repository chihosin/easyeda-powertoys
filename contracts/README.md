# Saved project index contract v1

The [TypeSpec definition](../src/tsp/main.tsp) generates [JSON Schema](generated/index-v1.json), a [Python validator](generated/index_v1.py) and [Rust types](generated/index_v1.rs). TypeSpec is unnecessary at runtime. The SDK and native program read the original files independently.

- Summary records relative paths, per-file SHA-256 hashes, documents and instances. The project digest hashes compact UTF-8 JSON of path and digest pairs sorted by relative path using SHA-256. Preserve duplicate locations and all instances. Library consumers carry a document UUID, component ID and nullable reference.
- Network retains settings and provenance for copper records, logical pins and physical pads. Line numbers start at 1. Matching net names cannot establish physical connectivity.
- Failure describes input or file errors. Exit codes are 0 for success, 1 for project errors and 2 for usage errors. Callers select a supported major version before checking JSON types and constraints. v1 objects have no extra version envelope.

Run from the repository root. Checks leave generated files untouched. For protocol changes, run `npm run generate:contracts` in src/tsp first, then review the diff and both implementations.

```sh
(cd src/tsp && npm ci --ignore-scripts && npm run check:contracts)
python -IB -m pytest -c /dev/null -p no:cacheprovider -q contracts/test_index.py
python -IB contracts/generated/index_v1.py "$OUT/summary.json"
```

Save responses from the [SDK or standalone executable](../README.md) native-index command. Rust types describe fields only. Fully validate external inputs.
