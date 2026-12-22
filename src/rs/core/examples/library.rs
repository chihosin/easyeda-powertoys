use easyeda_powertoys_core::{Error, Project, Result};
fn main() -> Result<()> {
    let path = std::env::args_os()
        .nth(1)
        .ok_or_else(|| Error::Invalid("Expected project path".into()))?;
    serde_json::to_writer(std::io::stdout().lock(), &Project::read(path)?.library()?)?;
    Ok(())
}
