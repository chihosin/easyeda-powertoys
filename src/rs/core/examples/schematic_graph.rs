use easyeda_powertoys_core::{Error, Project, Result};
fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let project = Project::read(
        args.next()
            .ok_or_else(|| Error::Invalid("Supply a saved .eprj3 file".into()))?,
    )?;
    let board = args.next();
    let graph = if args.next().as_deref() == Some("--schematic-only") {
        project.schematic_only(board.as_deref())?
    } else {
        project.schematic(board.as_deref())?
    };
    serde_json::to_writer(std::io::stdout().lock(), &graph)?;
    graph.checked_groups()?;
    Ok(())
}
