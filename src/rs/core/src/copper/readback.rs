//! Bind native fills to the selected saved PCB before interpreting their geometry.
use super::{array, number};
use crate::{
    Error::Invalid,
    Item, Result, Stream, field,
    pcb::{MIL, Pcb},
    stackup::{land_layers, through},
};
use serde_json::Value;
use std::collections::BTreeMap;

fn routes(pcb: &Pcb, report: &Value, layers: &[u32]) -> Result<()> {
    let stream = Stream::parse("native PCB", field(report, "source")?.as_bytes().to_vec())?;
    let rows = stream
        .active
        .get(&pcb.pcb)
        .ok_or_else(|| Invalid("Missing native PCB".into()))?;
    let mut routes = BTreeMap::new();
    for &i in rows {
        let source = &stream.records()[i].source;
        if matches!(source.r#type.as_str(), "VIA" | "LINE" | "ARC") {
            let key = (&source.r#type, &source.id);
            if routes.insert(key, stream.body(i)?).is_some() {
                return Err(Invalid(format!("Duplicate runtime route {key:?}")));
            }
        }
    }
    for o in &pcb.objects {
        let kind = &o.source.r#type;
        if !matches!(kind.as_str(), "VIA" | "LINE" | "ARC") {
            continue;
        }
        let id = o.source.id.as_deref().unwrap_or_default();
        let live = routes
            .remove(&(kind, &o.source.id))
            .ok_or_else(|| Invalid(format!("Missing runtime {kind} {id}")))?;
        let row = &o.native;
        let fields: &[&str] = match kind.as_str() {
            "VIA" => {
                through(&Item {
                    source: o.source.clone(),
                    body: live.clone(),
                })?;
                if land_layers(&live, layers)? != land_layers(row, layers)? {
                    return Err(Invalid(format!("Different via lands {id}")));
                }
                &["centerX", "centerY", "holeDiameter", "viaDiameter"]
            }
            "ARC" => &["startX", "startY", "endX", "endY", "width", "angle"],
            _ => &["startX", "startY", "endX", "endY", "width"],
        };
        if ["netName", "layerId", "viaType"]
            .iter()
            .any(|&key| live[key] != row[key])
        {
            return Err(Invalid(format!("Runtime route mismatch {id}")));
        }
        for &key in fields {
            if (number(&live[key])? - number(&row[key])?).abs() > 0.0001 {
                return Err(Invalid(format!("Runtime mismatch {id} {key}")));
            }
        }
    }
    if !routes.is_empty() {
        return Err(Invalid("Extra runtime routes".into()));
    }
    Ok(())
}

fn location(row: &Value, x: f64, y: f64) -> Result<bool> {
    Ok((number(&row["X"])? * MIL - x).hypot(-number(&row["Y"])? * MIL - y) <= 0.002)
}

pub(super) fn verify(pcb: &Pcb, report: &Value, layers: &[u32]) -> Result<BTreeMap<String, Value>> {
    if report["pcb"] != pcb.pcb {
        return Err(Invalid("Mismatched PCB".into()));
    }
    routes(pcb, report, layers)?;
    let mut parts: BTreeMap<_, _> = pcb
        .footprints
        .iter()
        .map(|p| (p.uuid.as_str(), p))
        .collect();
    for c in array(&report["components"])? {
        let id = field(c, "PrimitiveId")?;
        let part = parts
            .remove(id)
            .ok_or_else(|| Invalid(format!("Unexpected component {id}")))?;
        let angle = (number(&c["Rotation"])? - part.pose.angle_deg).rem_euclid(360.);
        if c["Designator"] != part.reference
            || c["Layer"] != part.pose.layer
            || !location(c, part.pose.x_mm, part.pose.y_mm)?
            || angle.min(360. - angle) > 0.001
        {
            return Err(Invalid(format!("Runtime pose mismatch {id}")));
        }
        let mut pads: BTreeMap<_, _> = part
            .pads
            .iter()
            .map(|p| (format!("{id}{}", p.pad), p))
            .collect();
        for pad in array(&c["pads"])? {
            let key = field(pad, "PrimitiveId")?;
            let saved = pads
                .remove(key)
                .ok_or_else(|| Invalid(format!("Unexpected pad {key}")))?;
            let layer = if saved.layers.len() > 1 {
                12
            } else {
                saved.layers[0]
            };
            if pad["PadNumber"] != saved.pin
                || pad["Net"] != saved.net
                || pad["Layer"] != layer
                || !location(pad, saved.x_mm, saved.y_mm)?
            {
                return Err(Invalid(format!("Runtime pad mismatch {key}")));
            }
        }
        if !pads.is_empty() {
            return Err(Invalid(format!("Missing runtime pads {id}")));
        }
    }
    if !parts.is_empty() {
        return Err(Invalid("Incomplete component coverage".into()));
    }
    let mut pours: BTreeMap<_, _> = pcb
        .objects
        .iter()
        .filter(|o| o.source.r#type == "POUR")
        .map(|o| (o.source.id.as_deref().unwrap_or_default(), o.layers[0]))
        .collect();
    let mut result = BTreeMap::new();
    for zone in array(&report["copper"])? {
        let id = field(zone, "PourPrimitiveId")?;
        let layer = pours
            .remove(id)
            .ok_or_else(|| Invalid(format!("Unexpected pour {id}")))?;
        if zone["Layer"] != layer {
            return Err(Invalid(format!("Incorrect pour layer {id}")));
        }
        let mut fills = zone["fills"].clone();
        for fill in fills
            .as_array_mut()
            .ok_or_else(|| Invalid(format!("Invalid fills {id}")))?
        {
            let width = number(&fill["width"])?;
            fill["strokeWidth"] = Value::from(width);
        }
        result.insert(id.to_string(), fills);
    }
    if !pours.is_empty() {
        return Err(Invalid("Missing native pours".into()));
    }
    Ok(result)
}
