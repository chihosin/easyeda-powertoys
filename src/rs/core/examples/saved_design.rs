use easyeda_powertoys_core::{Error, Project, Result};
use serde_json::json;
fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let project = Project::read(
        args.next()
            .ok_or_else(|| Error::Invalid("Supply a saved .eprj3 file".into()))?,
    )?;
    let id = args.next();
    let board = id.as_deref();
    let graph = project.schematic(board)?;
    let rules = project.rules(board, None, None, &[])?;
    let pcb = project.pcb(board)?;
    serde_json::to_writer(
        std::io::stdout().lock(),
        &json!({"graph":graph,"pcb":pcb,"rules":rules}),
    )?;
    Ok(())
}
