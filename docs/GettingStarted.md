# Getting started

[Documentation](README.md) · [Orbit walkthrough](Orbit.md) · [Project home](../README.md)

Choose a starting point.

- **Explore a finished layout.** Follow the [Simcom A7680C Shield case study](Simcom-A7680C-Shield.md) from schematic to RF, USB and thermal analysis.
- **Try a project without an editor.** Run [Orbit](../README.md#quick-start) with the managed installation and one example script.
- **Use your own board.** Install the [managed Python tools](#managed-installation) and [read a saved project](#inspect-a-board-without-opening-the-editor).
- **Contribute or run all examples.** Set up the [local workspace](#local-installation).
- **Use a coding agent.** Install the SDK first, then [link the Skill](#use-with-a-coding-agent).
- **Work without Python.** Build the [standalone executable](#standalone-executable).

| Choose a tool | What it does | License |
| --- | --- | --- |
| `easyeda-powertoys` | Python SDK, offline index, design tools, Pro bridge and bundled Skill | [MIT](../LICENSE) |
| `easyeda-cruncher` (`ecr`) | Review drawings, assembly tables, manufacturing files and desktop workflows | [MIT](../packages/easyeda_cruncher/LICENSE) |
| `easyeda-openems` | [Experimental transmission-line and field analysis](../packages/easyeda_openems/README.md) from a wheel or checkout. Install openEMS separately | [MIT](../packages/easyeda_openems/LICENSE) |
| `easyeda-kitherm` | Convert saved copper into a thermal model. Add `[solver]` to solve it | [GPL-3.0-or-later](../packages/easyeda_kitherm/NOTICE.md) |
| `easyeda-cruncher-cli` | Standalone Rust executable for offline inspection and export | [MIT](../LICENSE) |

## Managed installation

Choose [Linux or macOS](#linux-and-macos) or [Windows x64](#windows-x64). If you used the installer for an earlier version, run `easyeda-powertoys upgrade` and restart your agent session.

Both installers run as a regular user. They verify a pinned uv archive, download a private Python 3.12 runtime and check all four wheels and the dependency constraints against the release's `SHA256SUMS`. The suite includes the MIT SDK, Cruncher and openEMS adapter plus [KiTherm under GPL-3.0-or-later](../packages/easyeda_kitherm/NOTICE.md). It includes thermal solver dependencies except on Linux ARM64, where KiTherm supports conversion only. [The Pro client and native openEMS solver](#optional-native-tools) and the [standalone Rust CLI](#standalone-executable) are separate.

After installation, run `easyeda-powertoys status` to check package versions. Run your scripts with `easyeda-powertoys python design.py` to use the managed interpreter. To enable a [coding agent](#use-with-a-coding-agent), run `easyeda-powertoys skill install` and open a new session.

### Linux and macOS

Use a POSIX shell with curl, tar, gzip and either sha256sum or shasum. Run the [latest stable installer](https://github.com/chihosin/easyeda-powertoys/releases/latest) or download and review the [v0.5.4 shell script](https://github.com/chihosin/easyeda-powertoys/releases/download/v0.5.4/install.sh) and run `sh install.sh`.

```sh
curl -fsSL https://github.com/chihosin/easyeda-powertoys/releases/latest/download/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
easyeda-powertoys doctor --install
```

Add the `export PATH` line to your shell profile to keep commands available. The installer leaves shell profiles unchanged. Review any conflicting command before removing it with its original installation method.

On minimal Ubuntu 24.04 x86_64 systems, Gmsh also needs graphics libraries and OpenMP. If `doctor --install` reports missing system libraries, ask the administrator to install `libglu1-mesa libgl1 libxcursor1 libxft2 libxinerama1 libgomp1`. The installer never runs sudo.

### Windows x64

Use 64-bit Windows PowerShell 5.1 or PowerShell 7 and a local NTFS user profile. Run the following commands for the latest stable release or download and review the [v0.5.4 PowerShell script](https://github.com/chihosin/easyeda-powertoys/releases/download/v0.5.4/install.ps1) and run `.\install.ps1`.

```powershell
irm https://github.com/chihosin/easyeda-powertoys/releases/latest/download/install.ps1 | iex
easyeda-powertoys doctor --install
```

The installer sets PATH for the current PowerShell session. For future sessions, add `%USERPROFILE%\.local\share\easyeda-powertoys\managed\current\commands` to your user PATH and restart the terminal and agent. The installer leaves your permanent PATH and Python registry settings unchanged. The [Skill](#use-with-a-coding-agent) uses an NTFS directory junction under `%USERPROFILE%\.agents\skills`.

**Windows native dependencies.** Install EasyEDA Pro or JLCEDA Pro separately and use `easyeda-powertoys install easyeda` to check discovery. For a custom location pass `--client PATH` before the command. Register an existing solver environment with `easyeda-powertoys install openems --python C:\path\to\python.exe`. The automatic desktop download and solver build below target Linux and macOS.

### Optional native tools

Choose only the tools you need. The commands below work on Linux and macOS. For Windows, follow the [Windows x64 instructions](#windows-x64). Use `doctor --install` to check the Python suite alone.

```sh
easyeda-powertoys install easyeda
easyeda-powertoys install openems
easyeda-powertoys doctor --all
```

**Desktop client.** The first command checks for an existing Pro CLI. With no client installed it downloads EasyEDA Pro 4.1.128 from the vendor. To install JLCEDA Pro instead, use `easyeda-powertoys install easyeda --edition mainland` on the first run. The installer verifies the platform archive against a pinned SHA-256 digest, checks the macOS app signature and tests the CLI before making it discoverable. It prints the executable path. It leaves existing installations alone. When multiple clients exist, select one with the global `--client /absolute/path` option before each command.

Use a regular desktop account. Linux needs `unzip`, the desktop runtime libraries and a working Chromium sandbox. If the host restricts the sandbox, use an administrator-configured installation. Open the application yourself for first-run consent, activation and mode selection. The installer never changes the editor mode.

**openEMS.** The manager reuses a trusted `openems-python` on PATH or builds openEMS 0.37.0 and CSXCAD 0.7.0 in their own environment. To register another existing interpreter, use `easyeda-powertoys install openems --python /absolute/path/to/python`. The probe loads the solver, CSXCAD, NumPy and h5py. The [openEMS adapter](../packages/easyeda_openems/README.md) uses the registered interpreter for `geometry` and `run`. An explicit `--python` overrides it for one command.

To build from source even with a wrapper on PATH, use `easyeda-powertoys install openems --build` on the first run. The build verifies the downloaded source archives and takes several minutes. To install the prerequisites manually, use the following packages.

- On macOS, install the Xcode Command Line Tools and run `brew install cmake boost cgal vtk hdf5`.
- On Ubuntu 24.04, install `build-essential cmake libboost-all-dev libcgal-dev libvtk9-dev libhdf5-dev libtinyxml-dev`.

**Automatic dependency checks (v0.5.2 and later).** Before downloading solver sources, the installer checks the C/C++ toolchain, Make, CMake, Boost, CGAL, VTK and the HDF5 C and HL components. Linux also needs TinyXML. Reusing an existing solver skips the build checks.

On macOS, install Homebrew and the Xcode Command Line Tools first. On Debian and Ubuntu, the installer uses APT. Other Linux distributions get diagnostics for manual installation. In a terminal the installer shows the proposed commands and waits for approval. Press Enter to decline. The package manager can install transitive dependencies, upgrade packages and consume several GB. APT refreshes its package lists and may request sudo authentication. Only the APT commands use sudo. System packages remain installed after PowerToys removal.

Choose one command for your workflow.

| Command | Behavior |
| --- | --- |
| `easyeda-powertoys install openems --check-deps` | Check build dependencies only. Exit with a nonzero status if anything is missing. |
| `easyeda-powertoys install openems` | Reuse an existing interpreter or ask before installing missing system packages for a build. |
| `easyeda-powertoys install openems --install-deps` | Authorize the listed package manager operations for this build. Recheck dependencies before compiling. |
| `easyeda-powertoys install openems --no-install-deps` | Build only if dependencies are ready. Never prompt or install system packages. |

Without an interactive terminal the default is to stop and print the proposed commands if dependencies are missing. Use `--install-deps` only when authorized. Non-interactive sudo requires permission without a password prompt. Combine either installation policy with `--build` to skip automatic interpreter discovery. Use `--python` separately to register an existing interpreter.

**If CMake cannot find HDF5 on macOS.** When the CSXCAD configuration reports `Could NOT find HDF5` with missing `C HL` components, check the Homebrew dependencies and point this build at the HDF5 installation. The Python package `h5py` alone cannot supply these native development files.

```sh
brew install cmake boost cgal vtk hdf5
HDF5_ROOT="$(brew --prefix hdf5)" easyeda-powertoys install openems --build
```

This sets the path for one command. For a custom HDF5 build, use its installation prefix instead. A failed managed build cleans up its temporary files automatically.

**Checks and removal.** `doctor --all` checks the suite, Pro executable and solver bindings. Use `doctor --native-only` separately to test the running desktop bridge. On Linux ARM64 the pinned Gmsh wheel is unavailable. The installer keeps KiTherm conversion available and warns about unavailable mesh solving. The full check reports this as a problem.

Managed tools live under `~/.local/share/easyeda-powertoys/managed` across Python upgrades and rollbacks. Close the managed desktop or finish solver jobs first. Remove a component before switching its configuration. External applications and interpreters stay in place. Omitting the component from `uninstall --yes` removes the entire suite.

```sh
easyeda-powertoys uninstall openems --yes
easyeda-powertoys uninstall easyeda --yes
```

### Give feedback

With the bundled Skill, an agent can offer a draft when a capability is missing, a workflow is difficult or a tool fails. You can also generate a local outline yourself.

```sh
easyeda-powertoys feedback missing
easyeda-powertoys feedback usability
easyeda-powertoys feedback bug
```

These commands only print a template with platform, Python and package versions. They do not inspect the design, collect logs or contact GitHub. The agent should fill in a small synthetic example, show the exact public title and body, then let you approve, edit or skip. Approval applies to one draft. You can also use the [issue forms](https://github.com/chihosin/easyeda-powertoys/issues/new/choose) directly. Keep designs, customer data, paths and credentials private. Report security concerns [privately](../SECURITY.md).

### Stable and Main

New installs use Stable. On 0.5.2 or earlier, first run `easyeda-powertoys upgrade` to get the channel-aware manager. Use Stable for routine work. Choose [Main](https://github.com/chihosin/easyeda-powertoys/releases/tag/main-builds) to try merged changes after CI and the Linux installation check. A failing or pending commit may be newer than the published build. Main receives less cross-platform testing than Stable.

**Upgrading from v0.5.3 during a GitHub API outage.** For Stable, run `easyeda-powertoys upgrade --version 0.5.4`. To stay on Main, download the new [shell installer](https://github.com/chihosin/easyeda-powertoys/releases/latest/download/install.sh) or [PowerShell installer](https://github.com/chihosin/easyeda-powertoys/releases/latest/download/install.ps1) and run `sh install.sh --channel main` or `.\install.ps1 -Channel main`. Keep your existing installation and Skill links. Rollback restores the previous manager, including its original update behavior.

From v0.5.4 onward, both channels work without a GitHub token or REST API access. Downloads still need network access. Plain upgrades can reuse a validated index for 15 minutes on Stable or 5 minutes on Main. Checks and explicit switches always request the index again. A failed refresh leaves the installation unchanged. The optional `--pre` release candidate search still uses GitHub REST.

| Task | Command |
| --- | --- |
| Check now without installing | `easyeda-powertoys upgrade --check` |
| Upgrade without the local cache | `easyeda-powertoys upgrade --refresh` |
| Preview a switch without changing the active environment | `easyeda-powertoys upgrade --channel main --check` |
| Switch to Main | `easyeda-powertoys upgrade --channel main` |
| See the installed channel and Main commit without a network request | `easyeda-powertoys status` |
| Follow the current channel | `easyeda-powertoys upgrade` |
| Return to the latest stable release, including an older package version | `easyeda-powertoys upgrade --channel stable` |
| Swap the current and previous environments and their channels | `easyeda-powertoys rollback` |

The four packages and linked Skill switch together. Restart agent and Python sessions after switching. Use `ecr --build-info` or `easyeda_powertoys.installation_info()` to distinguish Main builds with identical package versions. The standalone Rust executable, native solver and Pro installation are separate.

For a fresh Main install, download the latest stable script above and run `sh install.sh --channel main` or `.\install.ps1 -Channel main`. To recover if Main cannot launch, rerun the latest stable installer without arguments. This also works when there is no previous installation. Keep managed environments outside your project directory.

### Updates and removal

Run these commands individually. Plain upgrades follow the active channel. Windows requires v0.5.1 or later. Use `--pre` to include public candidates or `--version` with a published version to select a particular managed release. Drafts are unavailable through the public installer.

```sh
easyeda-powertoys upgrade --check
easyeda-powertoys upgrade
easyeda-powertoys upgrade --pre
easyeda-powertoys rollback
```

Each version has an isolated environment under `~/.local/share/easyeda-powertoys/managed/versions`. The installer verifies a new environment before switching the `current` link. Rollback swaps the active installation with the previous one. Stable environments are retained. After an upgrade, the manager removes obsolete Main environments except the active and previous ones. Busy SDK environments are deferred. An explicit release or RC selection follows Stable on subsequent plain upgrades. Restart agent sessions after switching.

For a trusted local candidate, verify all release files in an empty download directory with `shasum -a 256 -c SHA256SUMS`. Run `sh install.sh --from-dir "$PWD"` in Bash or `.\install.ps1 -FromDir .` in PowerShell. Alternatively, use `easyeda-powertoys upgrade --from-dir "$PWD"` from an existing managed installation. This still needs network access for the runtime and uncached dependencies.

To remove the managed runtime, cached files, version directories and owned command and Skill links, run `easyeda-powertoys uninstall --yes`. On Windows, close other PowerToys sessions first. Removal finishes after the launcher exits. Remove any PATH entry you added manually. Keep projects outside the managed directory. Desktop receipts and unrelated links are preserved. Manual wheel installations use their original package manager for updates and removal.

## Install from GitHub Releases

The following manual alternative allows selecting individual packages. Python index uploads are paused.

Choose one version from [GitHub Releases](https://github.com/chihosin/easyeda-powertoys/releases). Its notes include commands with exact filenames. Download the attachments into an empty directory. The [v0.5.4 release](https://github.com/chihosin/easyeda-powertoys/releases/tag/v0.5.4) has 13 files including four wheels, four source distributions, the Linux CLI archive, `install.sh`, `install.ps1`, `constraints.txt` and `SHA256SUMS`. Skip GitHub's automatic source archives. Open Bash there and stop if any checksum fails.

```sh
shasum -a 256 -c SHA256SUMS
```

Use Python 3.12 and [uv](https://docs.astral.sh/uv/). Install the local SDK and Cruncher wheels together. Third-party dependencies still come from your normal Python index.

```sh
uv venv --python 3.12 .venv
. .venv/bin/activate
sdk=(./easyeda_powertoys-*.whl)
uv pip install "${sdk[0]}[design,solid,films,typeface]" ./easyeda_cruncher-*.whl
easyeda-powertoys --version
ecr version
```

For [thermal analysis](../packages/easyeda_kitherm/README.md), install KiTherm in the same environment. Omit `[solver]` for conversion only.

```sh
thermal=(./easyeda_kitherm-*.whl)
uv pip install "${thermal[0]}[solver]"
easyeda-kitherm --help
```

For [electromagnetic analysis](../packages/easyeda_openems/README.md#try-a-reference-line), install the adapter. Solving requires a separate openEMS installation.

```sh
uv pip install ./easyeda_openems-*.whl
easyeda-openems --help
uv pip check
```

## Local installation

Clone the [repository](https://github.com/chihosin/easyeda-powertoys) and
run these commands from the root. No real board or editor is needed.
The LED example cross-checks three LED circuit components, seven pins and
three nets against the PCB constraints. J1 must stay locked.

```sh
uv sync --locked --python 3.12 --all-packages --all-extras
. .venv/bin/activate
python examples/check_led.py
```

The full workspace including Gerbonara film readback supports Python
3.12–3.14. Python 3.11 can install the base SDK and workflow packages.
The full sync includes SciPy and Gmsh. On Linux the Gmsh runtime may
need libGLU. The Python tools do not require a Rust installation.

## Inspect a board without opening the editor

Keep the entire folder containing the `.eprj3` manifest together.
Offline commands see the last saved state. Native checks and writeback
need the EasyEDA Pro desktop client. Work on fresh HALF_OFFLINE copies.
This independent project does not ship the editor or customer designs.

Set `MANIFEST` to the absolute path to the saved manifest. Run from outside
its folder. This reads the complete directory and prints the digest and
available boards. Record the digest before making a copy.

```sh
export MANIFEST="/path/to/project/board.eprj3"
easyeda-powertoys native-index --path "$MANIFEST"
```

The same inspection from Python uses only the base SDK.

```python
import os
from easyeda_powertoys import Project

project = Project.read(os.environ["MANIFEST"])
print(project.digest)
for board in project.boards.values():
    print(board.uuid)
```

## Review a single-board project

Set MANIFEST to the absolute path of a saved manifest. Use a project with linked schematics and run these commands outside its folder. OUT is a fresh temporary directory. The first query computes the directory digest. The remaining steps inspect the project, generate navigable drawings, export Gerbers and drills, then recalculate from the same inputs for verification.

```sh
OUT="$(mktemp -d)"
easyeda-powertoys native-index --path "$MANIFEST" > "$OUT/summary.json"
ecr health --path "$MANIFEST"
ecr design --path "$MANIFEST" --out "$OUT/review"
ecr fab --path "$MANIFEST" --out "$OUT/films"
ecr fab --path "$MANIFEST" --out "$OUT/films" --verify
```

For multiple boards, find the Board UUID in the summary and pass `--board` where supported. Independent film generation and Pro verification are separate workflows. Before factory handoff, follow the [production package checks](Fabrication.md) to bind the saved revision, native receipts and assembly plan. Review supplier codes, ERC warnings, hand-soldered parts and unpopulated positions.

## Use with a coding agent

Install the Skill once and start a new agent session.

```sh
easyeda-powertoys skill install
easyeda-powertoys skill status
```

The default link is `~/.agents/skills/easyeda-powertoys`. Codex and other agents that scan this shared directory can use the same installation. Use `--agent claude` for `~/.claude/skills` or `--dir /path/to/skills` for another parent directory. The same options work with `skill status` and `skill uninstall`. Existing files, other links and legacy Codex installations under `~/.codex/skills` are protected. Inspect a conflict and move the old Skill aside before retrying.

The directory link keeps references together and follows managed upgrades and rollbacks. For a manual installation it points directly to the installed SDK. Run `easyeda-powertoys skill path` to locate the current SKILL.md.

Use the same Python environment for the SDK and CLI. Start a new agent session with the environment available. Try this request
after setting MANIFEST.

> Use `$easyeda-powertoys` to inspect the saved project at `$MANIFEST`. Report its
> layers, available copper evidence and unconnected nets. List any checks
> that need Pro. Show me the layout rules and fixed components to confirm
> before placement. Keep this review read-only.

## Standalone executable

GitHub Releases include the Linux x86_64 CLI. On Apple silicon, build from source or download the `native-macos-arm64` artifact from a [manual macOS build](../RELEASING.md#optional-macos-build) for the desired commit. The Python tools work independently of this executable.

Build from the repository root with a Rust 2024 toolchain, version 1.95 or later. Six crates form one standalone executable. The first build fetches locked dependencies. The release binary runs without Python, Node or the editor.

```sh
cargo build --locked --release --bin easyeda-cruncher-cli
target/release/easyeda-cruncher-cli --build-info
target/release/easyeda-cruncher-cli native-index --path "$MANIFEST"
```

## Native operation limits

Use the installed official Pro client and the SDK JavaScript Bridge. Run `easyeda-powertoys doctor --native-only` first. Write only to fresh HALF_OFFLINE copies. Verify path, session, board and saved digest before and after each operation. Offline results exclude unsaved changes. Preserve originals and user windows.

- Native production package verification covers two-layer boards. Inner and outer film checks for multilayer through-hole boards cannot qualify blind or buried vias or authorize multilayer production.
- [Assembly variants](Assembly.md) use external configuration. [3D exports](SOLID.md) use bound models. Outlines without models cannot establish assembly clearance. Official model embedding, native variant persistence and standalone plugin installation remain unverified.
- A [saved project index](../contracts/README.md) cannot establish continuity. [Physical copper checks](Stackup.md) and native DRC still require electrical testing on actual boards.

## Migrating existing scripts

Change imports such as `from easyeda_monkey import EasyEDADesign` to `from easyeda_powertoys import EasyEDADesign`. Run `easyeda-powertoys` or `python -m easyeda_powertoys`. The Skill ID is `easyeda-powertoys`. Point the agent's Skill link at the directory containing the file reported by `easyeda-powertoys skill path`. Keep the old wheel in a separate environment for scripts awaiting migration. Rebuild virtual environments after moving a checkout.

Existing JSON schema IDs and the manifest key `easyeda_monkey.boards` stay unchanged. New desktop receipts default to the platform's `easyeda_powertoys` state directory. Leave old receipts in place and use the original installation to finish any open sessions. Set `EASYEDA_POWERTOYS_STATE_DIR` to override the location. The legacy `EASYEDA_MONKEY_STATE_DIR` override is also accepted. If both are set they must resolve to the same directory.

Wavenumber's [easyeda-monkey](https://pypi.org/project/easyeda-monkey/) is a separate parser.
