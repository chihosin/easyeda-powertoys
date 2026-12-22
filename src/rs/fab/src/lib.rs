//! Fabrication artwork in document mm, positive Y down, swept CCW angles.
pub mod assembly;
pub mod films;
pub mod ipc2581;
pub mod paths;
pub mod solid;
mod view;
pub mod virtual_layers;
use easyeda_powertoys_core::{Error::Invalid, Result};
use serde_json::Value;
pub use view::{FabView, Item};
fn num(v: &Value) -> Result<f64> {
    v.as_f64()
        .filter(|n| n.is_finite())
        .ok_or_else(|| Invalid(format!("Invalid dimension {v}")))
}
fn array(v: &Value) -> Result<&[Value]> {
    v.as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| Invalid("Missing path array".into()))
}
fn text(v: &Value) -> Result<&str> {
    v.as_str().ok_or_else(|| Invalid("Expected string".into()))
}
fn layer(v: &Value, pose: Pose) -> Result<u32> {
    let n = v
        .as_u64()
        .and_then(|n| u32::try_from(n).ok())
        .ok_or_else(|| Invalid("Invalid layer".into()))?;
    Ok(if pose.layer == 2 && (1..=10).contains(&n) {
        ((n - 1) ^ 1) + 1
    } else {
        n
    })
}
use easyeda_powertoys_core::pcb::Pose;
