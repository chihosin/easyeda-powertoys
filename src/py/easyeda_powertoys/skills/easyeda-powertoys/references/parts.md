# Wavenumber parts and Pro library evidence

Use `ecr parts fetch` to capture one LCSC part. Use `ecr parts compare` to check the snapshot against one embedded DEVICE definition without changing a project. Component instances can override definitions. Check the actual placement, netlist and BOM variant separately. Never infer approval to relink, purchase or distribute a part.

## Prepare the provider once

Use Cruncher 0.5.0.dev7 or later. Only acquisition needs the [pinned Wavenumber parser](https://github.com/wavenumber-eng/easyeda_monkey/tree/ba26d9fd8a19107190fb4f53de23274bddc21bcc). Set `PARTS_ENV` to a new directory outside the project. Use a separate Python environment and keep its console off the SDK's search path.

```sh
uv venv --no-project --python 3.12 "$PARTS_ENV"
PARTS_PY="$PARTS_ENV/bin/python"
uv pip install --python "$PARTS_PY" "easyeda-monkey @ git+https://github.com/wavenumber-eng/easyeda_monkey.git@ba26d9fd8a19107190fb4f53de23274bddc21bcc"
```

The worker checks the installed command, version 2026.9.11 and source digest before parsing. It runs with a 45-second timeout. The normal SDK and the offline comparison work without this environment.

## Capture the original response

Set `RAW` to an existing provider cache entry, `fetch-part --raw` output or `download-part`'s `easyeda-api.json`. A summary lacks pin and pad data. Set `SNAPSHOT` to a fresh directory outside all projects and `USAGE` to the actual usage permissions or `unknown`. Preserve the original retrieval timestamp with its UTC offset. Omit `--retrieved-at` if unknown. A file's modification or import time cannot establish freshness.

```sh
ecr parts fetch --python "$PARTS_PY" --lcsc C21190 --raw "$RAW" \
  --retrieved-at "$RETRIEVED_AT" --usage "$USAGE" --out "$SNAPSHOT"
```

A missing cache entry stops the command. Only on an explicit refresh request, replace `--raw "$RAW" --retrieved-at "$RETRIEVED_AT"` with `--refresh` to run the live Wavenumber fetch and record the new retrieval time. Use a new output directory. Do not send project files or credentials to the provider.

Model references are metadata. To include already authorized local files, pass `--models "$MODELS"` pointing to the provider's downloaded models directory. Only matching UUID-named OBJ and STEP files are copied and hashed. No remote model is fetched by this adapter. Keep the command's `snapshot_sha256` separately as `SNAPSHOT_SHA`. The directory contains the raw response, parsed part, receipt and any included models. Keep usage restrictions with the data.

## Compare a closed project copy

Read the saved directory digest and choose the exact DEVICE UUID from `assets`. When authorized and available, use [Pro library inspection](operations.md#build-a-single-sheet-circuit) in a separately managed session to save the JSON for the same LCSC ID as `PRO_REPORT`. Use a new report path. Standard supplier IDs and Pro library IDs belong to different namespaces.

```sh
easyeda-powertoys lib inspect --session "$SESSION" --lcsc C21190 > "$PRO_REPORT"
```

Check the library, device, symbol and footprint UUIDs. Treat a project-local UUID without source information as insufficient evidence of catalog identity.

```sh
ecr health --path "$MANIFEST"
ecr parts compare --bundle "$SNAPSHOT" --expected-sha256 "$SNAPSHOT_SHA" \
  --path "$MANIFEST" --device "$DEVICE" --max-age-days 30 \
  --pro "$PRO_REPORT" --out "$REPORT"
```

Replace the example 30-day limit with the project's freshness requirement. Choose a new report file outside the project and snapshot. Omit `--pro` when unavailable. No editor session or provider is opened during comparison.

- Verify supplier ID and manufacturer part number, named pin numbers and the numbered pad map. The report compares local centers and dimensions in mil, removing the origin and reversing Y for Standard PCB coordinates. Full comparison covers unrotated top-side rectangular, elliptical and oval lands. Review unsupported geometry, holes, multi-unit symbols and repeated or unnumbered pads manually.
- Check the raw provider origin, rotation and transform against the saved Pro model and nine-value transform. The parameterizations differ. Supply `--model-reference "$REFERENCE"` only for a separately calibrated pair. Its JSON must match the `model_pair` fields, including supplier, variant, footprint, provider UUID, raw transform fields, file hashes, embedded model key and transform. Never use the current unverified result as its own reference. File identity alone cannot verify fit or clearance.
- Exit 0 on comparison means the recorded fields matched. Exit 3 reports `conflict` or `incomplete`. Read both lists even when an identity conflict takes precedence. Stale or undated input, absent models, unverified transforms and missing or ambiguous Pro evidence preclude a match. Resolve each discrepancy before considering a separate project change.
