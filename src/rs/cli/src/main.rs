mod artifacts;
mod assembly;
mod design;
mod fab;
mod pcb_svg;
mod solid;
mod vdoc;
use clap::{CommandFactory, FromArgMatches, Parser, Subcommand, ValueEnum};
use easyeda_powertoys_contracts::{Diagnostic, Failure};
use easyeda_powertoys_core::{Error, Project};
use serde_json::{Value, json};
use std::{path::PathBuf, process::ExitCode};

#[derive(Clone, Copy, PartialEq, Eq, ValueEnum)]
enum LogLevel {
    Debug,
    Info,
    Warning,
    Error,
    Critical,
}

#[derive(Parser)]
#[command(
    version,
    about = "Inspect or copy saved EasyEDA Pro folder projects offline",
    arg_required_else_help = true
)]
struct Args {
    /// Print machine-readable build information.
    #[arg(long, exclusive = true)]
    build_info: bool,
    /// Limit diagnostic messages to warnings and errors.
    #[arg(long, group = "logging")]
    quiet: bool,
    /// Trace the selected operation on stderr.
    #[arg(long, group = "logging")]
    verbose: bool,
    #[arg(long, value_enum, group = "logging")]
    log_level: Option<LogLevel>,
    /// Disable terminal colors.
    #[arg(long)]
    no_color: bool,
    #[command(subcommand)]
    command: Option<Action>,
}

#[derive(Subcommand)]
enum Action {
    /// Publish a navigable offline review of a saved project.
    #[command(visible_aliases = ["design-review", "dr"])]
    Design(design::Args),
    /// Write independent Gerber, Excellon, assembly tables and IPC-2581B.
    Fab(fab::Args),
    /// Enable Gerber and Excellon outputs.
    Gerbz(fab::Args),
    /// Enable IPC-2581B instead of default films.
    Ipc2581(fab::Args),
    /// Export a copper alignment fixture.
    PcbLayerStep(solid::Fixture),
    /// Export a faceted STEP assembly.
    Step(solid::Step),
    /// Export a binary glTF model and optional offline viewer.
    Glb(solid::Glb),
    /// Export documentation overlays without touching the board.
    #[command(visible_alias = "virtual-doc")]
    Vdoc(vdoc::Args),
    /// Draw individual PCB layers and assembly views.
    PcbSvg(Box<pcb_svg::Args>),
    /// Draw shaded assembly illustrations of a saved board.
    Toon(Box<pcb_svg::Toon>),
    /// Export parts and grouped BOM rows.
    Bom(assembly::Bom),
    /// Export reference and component-center positions.
    Pnp(assembly::Pnp),
    /// Export paired JLC BOM and machine placement CSVs.
    Jlc(assembly::Jlc),
    /// Print the native executable version.
    Version,
    /// List documents or inspect one saved PCB network.
    NativeIndex {
        #[arg(long)]
        path: PathBuf,
        #[arg(long)]
        board: Option<String>,
        #[arg(long)]
        net: Option<String>,
    },
    /// Preview a NET.retLine toggle or publish a new offline folder copy.
    NativeDisplay {
        #[arg(long)]
        path: PathBuf,
        #[arg(long)]
        net: String,
        /// Project SHA-256 from native-index.
        #[arg(long)]
        digest: String,
        /// Current display state before the toggle.
        #[arg(long)]
        expected: State,
        /// Publish to a new directory. Omit for a read-only preview.
        #[arg(long, value_name = "NEW_DIR")]
        apply: Option<PathBuf>,
    },
}

#[derive(Clone, ValueEnum)]
enum State {
    On,
    Off,
}

fn display(
    path: PathBuf,
    net: &str,
    digest: &str,
    expected: State,
    apply: Option<PathBuf>,
) -> Result<Value, Error> {
    let project = Project::read(path)?;
    let on = matches!(expected, State::On);
    let edit = project.edit_display(net, digest, on, !on)?;
    let mut result = edit.preview();
    if let Some(destination) = apply {
        result["manifest"] = json!(edit.write_copy(destination)?);
    }
    Ok(result)
}

fn query(path: PathBuf, board: Option<&str>, net: Option<&str>) -> Result<Value, Error> {
    let project = Project::read(path)?;
    Ok(match net {
        Some(name) => serde_json::to_value(project.connections(board, name)?)?,
        None => serde_json::to_value(project.summary(board)?)?,
    })
}

fn main() -> ExitCode {
    let mut command = Args::command();
    if std::env::args_os().any(|s| s == "--no-color") {
        command = command.color(clap::ColorChoice::Never);
    }
    let matches = command.clone().get_matches();
    let args = Args::from_arg_matches(&matches).unwrap_or_else(|e| e.exit());
    if !args.build_info && args.command.is_none() {
        command
            .error(
                clap::error::ErrorKind::MissingSubcommand,
                "Expected a command",
            )
            .exit();
    }
    if (args.verbose || args.log_level == Some(LogLevel::Debug))
        && let Some(action) = matches.subcommand_name()
    {
        eprintln!("DEBUG: Executing {action}");
    }
    let name = env!("CARGO_PKG_NAME");
    let version = env!("CARGO_PKG_VERSION");
    match args.command {
        Some(Action::Design(args)) => return report(args.run()),
        Some(Action::Fab(args)) => return report(fab::run(args, "fab")),
        Some(Action::Gerbz(args)) => return report(fab::run(args, "gerbz")),
        Some(Action::Ipc2581(args)) => return report(fab::run(args, "ipc2581")),
        Some(Action::PcbLayerStep(args)) => return report(args.run()),
        Some(Action::Step(args)) => return report(args.run()),
        Some(Action::Glb(args)) => return report(args.run()),
        Some(Action::Vdoc(args)) => return report(vdoc::render(args)),
        Some(Action::PcbSvg(args)) => return report(pcb_svg::render(*args)),
        Some(Action::Toon(args)) => return report(args.run()),
        Some(Action::Bom(args)) => return report(args.run()),
        Some(Action::Pnp(args)) => return report(args.run()),
        Some(Action::Jlc(args)) => return report(args.run()),
        Some(Action::Version) => println!("{name} {version}"),
        None => println!(
            "{}",
            json!({"name":name,"version":version,"index_contract":1,"os":std::env::consts::OS,"arch":std::env::consts::ARCH,"debug":cfg!(debug_assertions)})
        ),
        Some(Action::NativeIndex { path, board, net }) => {
            return report(query(path, board.as_deref(), net.as_deref()));
        }
        Some(Action::NativeDisplay {
            path,
            net,
            digest,
            expected,
            apply,
        }) => {
            return report(display(path, &net, &digest, expected, apply));
        }
    }
    ExitCode::SUCCESS
}

fn report(result: Result<Value, Error>) -> ExitCode {
    match result {
        Ok(data) => println!("{data}"),
        Err(error) => {
            let code = match error {
                Error::Invalid(_) => "INVALID_PROJECT",
                Error::Io(_) => "FILESYSTEM_ERROR",
            };
            let failure = Failure {
                error: Diagnostic {
                    code: code.into(),
                    message: error.to_string(),
                },
            };
            println!("{}", serde_json::to_string(&failure).unwrap());
            return ExitCode::FAILURE;
        }
    }
    ExitCode::SUCCESS
}
