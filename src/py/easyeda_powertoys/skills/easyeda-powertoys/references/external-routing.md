# Run authorized external routing or review delivery

Probe or run Freerouting only when the user explicitly selects an external engine. For native projects, follow [native design and verification](native-design.md). For review only, skip to "Check an existing job" without starting the engine.

## Prepare isolated inputs

Follow [project operations](operations.md) to confirm local `HALF_OFFLINE` mode, project identity, Board name and PCB UUID. Use only closed independent copies. Close only windows you opened. In these commands `JOB`, `SETUP` and `DELIVERY` are separate fresh directories outside the project.

For a packaged two-layer project, select one authorized unrouted two-pad net. Preserve the input copy, target net name and fixed geometry. The following command launches an external program.

```sh
easyeda-powertoys pcb route --engine freerouting --source "$SOURCE_EPRJ2" \
	--board "$BOARD" --pcb "$PCB" --net "$NET" --out "$JOB"
```

For a folder project, finish single-sheet creation and connectivity checks first. Set `CIRCUIT` to the closed local `.eprj3` manifest. The following example uses a standalone LED job. Inspect bundled `led.json` and `led-board.json` first. Run only on matching examples.

```sh
EXAMPLES=$(python -c 'from importlib.resources import files; print(files("easyeda_powertoys").joinpath("examples"))')
easyeda-powertoys pcb setup --source "$CIRCUIT" --board "$BOARD" --pcb "$PCB" \
	--spec "$EXAMPLES/led-board.json" --out "$SETUP"
```

The specification uses mils, degrees and endpoints identified by reference and pin number. Check components, part numbers, pins and nets. Inspect the outline, circular mounting holes, double-sided keepouts, single-sided pour and protected cross-layer traces. The job record should include original placements, new segments and vias. Confirm status `prepared` or `already_prepared` and set `PREPARED` from the returned `path`.

`--preview` still runs solving, import and validation and leaves results in the candidate copy. Each `--net` authorizes one net. Never expand that scope independently.

```sh
easyeda-powertoys pcb route --engine freerouting --preview --source "$PREPARED" \
	--board "$BOARD" --pcb "$PCB" --net LED_A --net GND --out "$JOB"
```

## Check an existing job

```sh
easyeda-powertoys pcb route-status --out "$JOB"
easyeda-powertoys pcb route-log --out "$JOB"
```

1. Verify job path, input digest, engine logs and `status`. A successful status read establishes only that the record is readable. Continue only for job status `verified`. Keep failed jobs and original inputs and retry in a fresh directory.
2. Compare the complete DSN with the import SES. The import file retains only authorized nets. Use `proof`, original readings and reopened readings to check endpoints, editable copper, protected traces and vias, keepouts, ratsnest and full DRC. Packaged candidates use `candidate.eprj2`. For folder candidates use the project path in the job record.
3. Compare `dangling-before.json` and `dangling-after.json`. Both reports cover the entire board. Existing trace ends can be extended. Reject dangling target connections, new dangling connections on other nets or insufficient geometric coverage. List existing unrelated issues separately.

## Publish a verified copy

Publish only with delivery authorization. Preserve the original job location, source project and evidence files.

```sh
easyeda-powertoys pcb route-apply --candidate "$JOB" --out "$DELIVERY"
```

Set `DELIVERED` to the delivery path from result `project`. When repeating a job and destination, check `already_applied`, `engine_launches` and `write_calls`. The latter two should both be zero. For folder projects, recheck the tree at the delivery path, obtain the project UUID again and run `circuit check` against the original specification. Never reuse the original window's project UUID after a path change.

## Check the factory ZIP for an external job

Install `easyeda-powertoys[production]`. Provide actual LCSC part numbers and assembly decisions for each reference. Use `smt` for machine placement, `manual` for purchased parts installed manually and `dnp` for parts omitted from this variant. Save the following LED variant as `variant.json`.

```json
{"name":"led-enabled","parts":{"J1":{"lcsc":"C49257","fit":"manual"},"R1":{"lcsc":"C21190","fit":"smt"},"D1":{"lcsc":"C2286","fit":"smt"}}}
```

Close the delivery copy before generation. Set `PACKAGE` to a ZIP outside both job and project. Initial export requires Pro. To verify an existing ZIP, run only the second command.

```sh
easyeda-powertoys export --candidate "$JOB" --project "$DELIVERED" --variant variant.json --out "$PACKAGE"
easyeda-powertoys export --candidate "$JOB" --project "$DELIVERED" --variant variant.json --out "$PACKAGE" --verify
```

Verification and reuse both reread archived routing geometry and packaged Gerber, drills and native assembly tables, checking both SVG sides, purchase list, placement table and manifest report. On `PACKAGE_CONFLICT`, keep the existing package and inspect failing members and inputs. A pass establishes consistency within these checks only. Review actual copper layer by layer. Deliver the complete project, job evidence and ZIP and list outstanding checks.
