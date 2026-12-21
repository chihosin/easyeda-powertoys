use crate::pcb::MIL;
use serde_json::{Value, json};

fn length(v: &Value) -> Option<f64> {
    v.as_f64().filter(|n| *n >= 0.).map(|n| n * MIL)
}
fn limits(c: &Value, min: &str, default: &str, max: &str, factor: f64) -> Option<Value> {
    let lo = length(&c[min])? * factor;
    let nominal = length(&c[default])? * factor;
    let hi = length(&c[max])? * factor;
    (lo <= nominal && nominal <= hi).then(|| json!({"min":lo,"default":nominal,"max":hi}))
}

/// Saved lengths use mil. The context unit controls the display. Via radii
/// must be doubled when reporting the outer and drill diameters.
pub(super) fn extract(kind: &str, c: &Value) -> Option<Value> {
    if c.as_object()?.is_empty() {
        return None;
    }
    let mut out = json!({});
    if matches!(
        kind,
        "DIFFER_ENTAIL" | "NET_LENGTH_TOLERANCE" | "NET_LENGTH"
    ) && !matches!(
        c.get("toleranceUnit").unwrap_or(&c["unit"]).as_str(),
        Some("mm" | "mil")
    ) {
        return None;
    }
    match kind {
        "SAFE" => {
            let mut spacing = vec![];
            for row in c["safeSpacing"].as_array()? {
                let mut table = vec![];
                for items in row["content"].as_array()? {
                    table.push(
                        items
                            .as_array()?
                            .iter()
                            .map(length)
                            .collect::<Option<Vec<_>>>()?,
                    );
                }
                spacing.push(json!({"layer":row["layerId"].as_u64()?,"table":table}));
            }
            if spacing.is_empty() {
                return None;
            }
            out["spacing"] = json!(spacing);
        }
        "RADIUS" => {
            out["diameter"] = limits(c, "minRadius", "defRadius", "maxRadius", 2.)?;
            out["drill"] = limits(c, "minInner", "defInner", "maxInner", 2.)?;
        }
        "TRACK" | "DIFFER_ENTAIL" => {
            let key = if kind == "TRACK" {
                "track"
            } else {
                "stroWidth"
            };
            let mut widths = vec![];
            for row in c[key]["content"].as_array()? {
                let mut width = limits(row, "stroMin", "stroDef", "stroMax", 1.)?;
                width["layer"] = json!(row["layerId"].as_u64()?);
                widths.push(width);
            }
            if widths.is_empty() {
                return None;
            }
            out["width"] = json!(widths);
            if kind == "DIFFER_ENTAIL" {
                let mut gaps = vec![];
                for row in c["spacing"]["content"].as_array()? {
                    let min = length(&row["spacMin"])?;
                    let default = length(&row["spacDef"])?;
                    if min > default {
                        return None;
                    }
                    gaps.push(
                        json!({"layer":row["layerId"].as_u64()?,"min":min,"default":default}),
                    );
                }
                if gaps.is_empty() {
                    return None;
                }
                out["gap"] = json!(gaps);
                out["tolerance"] = json!(length(&c["differPairLenTolerMax"])?);
            }
        }
        "NET_LENGTH" => {
            out["min"] = json!(length(&c["netLenMin"])?);
            out["max"] = json!(length(&c["netLenMax"])?);
        }
        "NET_LENGTH_TOLERANCE" => out["tolerance"] = json!(length(&c["netLengthTolerance"])?),
        "OTHER" | "BLIND" | "CREEPAGE" | "PLANE" | "COPPER" | "PASTE" | "SOLDER"
        | "AUTO_ROUTER" => (),
        _ => return None,
    }
    Some(out)
}
