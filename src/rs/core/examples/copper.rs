//! Inspect saved copper. Arguments are MANIFEST and optionally a native report.
use easyeda_powertoys_core::{Error, Project, Result};
use geos::Geom;
use serde_json::{Value, json};
fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let path = args
        .next()
        .ok_or_else(|| Error::Invalid("Expected .eprj3".into()))?;
    let project = Project::read(path)?;
    let native: Option<Value> = args
        .next()
        .map(|s| -> Result<_> { Ok(serde_json::from_slice(&std::fs::read(s)?)?) })
        .transpose()?;
    let pcb = project.pcb(None)?;
    if native.as_ref().is_some_and(|r| r["pcb"] != pcb.pcb) {
        return Err(Error::Invalid("Mismatched PCB".into()));
    }
    let board = match args.next().as_deref() {
        Some("--readback") => project.copper_from_report(
            None,
            native
                .as_ref()
                .ok_or_else(|| Error::Invalid("Missing report".into()))?,
        )?,
        None => project.copper(None, native.as_ref().map(|r| &r["stackup"]))?,
        _ => return Err(Error::Invalid("Unexpected argument".into())),
    };
    let layers = board.stack.layers();
    let mut measured = vec![];
    for (i, &id) in layers.iter().enumerate() {
        let ref_id = if i == 0 { layers[1] } else { layers[i - 1] };
        measured.push(json!({"id":id,"metal_mm2":board.metal(id,None)?.area()?,
            "reference":ref_id,"gap_mm2":board.reference_gap(id,ref_id,"GND")?.area()?,
            "fragments":board.conductors.iter().filter(|f|f.layer==id).count()}));
    }
    println!(
        "{}",
        json!({"pcb":pcb.pcb,"stack":board.stack,"layers":measured,"audit":board.audit()?,
    "holes":board.holes.len(),"plated":board.holes.iter().filter(|h|h.plated).count()})
    );
    Ok(())
}
