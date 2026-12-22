# EasyEDA PowerToys development guidelines

Read the [README](README.md) and [architecture guide](ARCHITECTURE.md) at the repository root. Identify the affected entry points and outputs that need independent verification.

## Maintenance priorities and scope

The four-phase migration is complete. Follow the [PCB maintenance workflow](CONTRIBUTING.md#pcb-maintenance). Maintain production code only in this repository. Keep the archived repository for historical reference. Let real PCB design, inspection and delivery needs drive changes. Try the existing tools first and address specific gaps in the responsible module. Keep board-specific coordinates, routing plans, thresholds and scoring in project scripts.

- **P0 · Python SDK** (`src/py/easyeda_powertoys`) is the core product. Prioritize defects affecting real projects. Keep reusable parsing, geometry, placement, routing, edit transactions, checks, fabrication I/O and the official client JavaScript bridge in the SDK. Never import the workflow package. Update the bundled Skill and examples when usage changes.
- **P1 · Python Cruncher** (`packages/easyeda_cruncher`) preserves existing workflows. Fix commands, review, assembly and delivery as needed and adapt to SDK changes. Add commands only for repeatable workflows needed by real projects. Use the public SDK and avoid duplicating its algorithms.
- **P2 · Rust CLI** (`src/rs`) preserves standalone offline parsing and output. Freeze feature scope by default. Fix bugs, builds and compatibility as needed. Consider extensions only for an explicit deployment need or a measured performance bottleneck. Python and Rust must never invoke each other through subprocesses or share a Python extension core. Share only inspectable format contracts, static assets, samples and verification results.

Full Python and Rust feature parity is on hold. New SDK features need no automatic port to either CLI. Maintain compatibility for existing shared protocols and behavior.

## Engineering and verification

- Write all documentation, code comments, docstrings, examples and bundled Skill instructions in English.
- Start protocol changes in src/tsp/main.tsp. Never hand-edit contracts/generated. Keep readers, error codes, failure cleanup, documentation and tests in sync across implementations. Preserve original fields and return diagnostics when compatibility is uncertain.
- Record a digest of the entire external project directory first. Never write to online projects, originals or user windows. Make native changes only in fresh HALF_OFFLINE copies. Stop on any mismatch in path, project, session, Board, PCB or digest. Release only sessions acquired by the tool. External routers require explicit selection.
- Keep real boards, models, receipts, candidates, plans and logs outside the repository. Use small synthetic test cases and pass project copies as arguments for acceptance checks. Never commit commercial samples, dependency caches, secrets or absolute machine paths.
- Keep existing tests as the regression baseline. Run [relevant tests](CONTRIBUTING.md) for each change and add minimal reproducers for bug fixes. When public SDK changes affect workflows, test both installed packages together. Run agent blind trials only on explicit user request.
- Run `bash tools/qualify.sh` at the root for full regression coverage. Append manifest paths for real inputs. Verify native interactions separately using the [desktop checklist](tests/desktop/DELIVERY_ACCEPTANCE.md). Treat build, delivery and publication permissions separately. See [release checks](RELEASING.md).
