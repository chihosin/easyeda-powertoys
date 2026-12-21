//! Enabled copper IDs, verified physical order and dielectric spacing in mm.
use crate::{Error::Invalid, Item, Project, Result, pcb::MIL};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Serialize)]
pub struct Stackup {
    layers: Vec<u32>,
    pub types: Vec<String>,
    pub copper_mm: Vec<f64>,
    pub dielectric_mm: Vec<f64>,
    pub source: &'static str,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Physical {
    layer_id: u32,
    layer_type: String,
    thickness: f64,
    z_index: i64,
}

fn layers(rows: Vec<Item>) -> Result<BTreeMap<u32, Value>> {
    let mut out = BTreeMap::new();
    for row in rows {
        let (kind, id): (String, u32) = serde_json::from_str(row.id()?)?;
        if kind != row.source.r#type
            || id == 0
            || out.contains_key(&id)
            || row.body.get("layerId").is_some_and(|v| v != id)
        {
            return Err(row.error("conflicting layer identity"));
        }
        out.insert(id, row.body);
    }
    Ok(out)
}
pub(crate) fn copper(t: &str) -> bool {
    matches!(t, "TOP" | "BOTTOM" | "SIGNAL" | "PLANE")
}

impl Project {
    pub fn stackup(&self, board: Option<&str>, native: Option<&Value>) -> Result<Stackup> {
        let doc = self.pcb_document(board)?;
        let defs = layers(doc.of("LAYER")?)?;
        let phys = layers(doc.of("LAYER_PHYS")?)?;
        let enabled = defs
            .iter()
            .filter(|(_, r)| r["use"] == true && r["layerType"].as_str().is_some_and(copper))
            .map(|(&id, r)| (id, r["layerType"].as_str().unwrap()))
            .collect::<BTreeMap<_, _>>();
        let mut rows = vec![];
        if let Some(stack) = native {
            if stack["unit"] != "mil" {
                return Err(Invalid("Expected stackup in mil".into()));
            }
            for r in stack["layers"]
                .as_array()
                .ok_or_else(|| Invalid("Missing stackup layers".into()))?
            {
                if r["layerType"].as_str().is_some_and(copper) || r["layerType"] == "SUBSTRATE" {
                    rows.push(serde_json::from_value::<Physical>(r.clone())?);
                } else if matches!(r["kind"].as_str(), Some("copper" | "dielectric")) {
                    return Err(Invalid(format!("Unknown stack layer {}", r["layerId"])));
                }
            }
        } else {
            for (&id, row) in &phys {
                let def = defs
                    .get(&id)
                    .ok_or_else(|| Invalid(format!("Unidentified LAYER_PHYS {id}")))?;
                if def["layerType"].as_str().is_some_and(copper) || def["layerType"] == "SUBSTRATE"
                {
                    let mut r = row.clone();
                    r["layerId"] = Value::from(id);
                    r["layerType"] = def["layerType"].clone();
                    rows.push(serde_json::from_value::<Physical>(r)?);
                }
            }
            rows.sort_by_key(|r| r.z_index);
            if rows
                .windows(2)
                .any(|pair| pair[0].z_index == pair[1].z_index)
            {
                return Err(Invalid(
                    "Ambiguous stack order. Supply a native readback.".into(),
                ));
            }
        }
        for r in &rows {
            let id = r.layer_id;
            if defs
                .get(&id)
                .is_some_and(|d| d["layerType"] != r.layer_type)
                || phys.get(&id).is_some_and(|p| {
                    p["zIndex"] != r.z_index
                        || p["thickness"]
                            .as_f64()
                            .is_none_or(|n| (n - r.thickness).abs() > 0.0005)
                })
            {
                return Err(Invalid(format!("Stackup differs at layer {id}")));
            }
        }
        Stackup::checked(
            rows,
            enabled,
            if native.is_some() {
                "getStackup"
            } else {
                "LAYER_PHYS"
            },
        )
    }
}

impl Stackup {
    fn checked(
        rows: Vec<Physical>,
        enabled: BTreeMap<u32, &str>,
        source: &'static str,
    ) -> Result<Self> {
        let mut stack = Self {
            layers: vec![],
            types: vec![],
            copper_mm: vec![],
            dielectric_mm: vec![],
            source,
        };
        let mut ids = BTreeSet::new();
        let mut prev = i64::MIN;
        let mut last = i64::MIN;
        for r in rows {
            let id = r.layer_id;
            if id == 0
                || !ids.insert(id)
                || r.z_index < prev
                || !r.thickness.is_finite()
                || r.thickness <= 0.
            {
                return Err(Invalid(format!("Invalid order or thickness at layer {id}")));
            }
            prev = r.z_index;
            let expect_copper = stack.layers.len() == stack.dielectric_mm.len();
            if r.layer_type == "SUBSTRATE" {
                if expect_copper {
                    return Err(Invalid(format!("Unexpected dielectric {id}")));
                }
                stack.dielectric_mm.push(r.thickness * MIL);
            } else {
                if !expect_copper
                    || r.z_index <= last
                    || enabled.get(&id) != Some(&r.layer_type.as_str())
                {
                    return Err(Invalid(format!(
                        "Missing dielectric or incorrect order at layer {id}"
                    )));
                }
                last = r.z_index;
                stack.layers.push(id);
                stack.types.push(r.layer_type);
                stack.copper_mm.push(r.thickness * MIL);
            }
        }
        if stack.layers.first() != Some(&1)
            || stack.layers.last() != Some(&2)
            || enabled.get(&1) != Some(&"TOP")
            || enabled.get(&2) != Some(&"BOTTOM")
            || stack.layers.len() != enabled.len()
            || stack.layers.len() != stack.dielectric_mm.len() + 1
            || enabled
                .iter()
                .any(|(&id, &kind)| id > 2 && !matches!(kind, "SIGNAL" | "PLANE"))
        {
            return Err(Invalid(format!(
                "Incomplete copper or dielectric stack {:?}, enabled {enabled:?}",
                stack.layers
            )));
        }
        Ok(stack)
    }
    pub fn layers(&self) -> &[u32] {
        &self.layers
    }
    fn position(&self, id: u32) -> Result<usize> {
        self.layers
            .iter()
            .position(|&i| i == id)
            .ok_or_else(|| Invalid(format!("Unknown copper layer {id}")))
    }
    pub fn span(&self, start: u32, end: u32) -> Result<&[u32]> {
        let (a, b) = (self.position(start)?, self.position(end)?);
        if a >= b {
            return Err(Invalid(format!("Invalid span {start} to {end}")));
        }
        Ok(&self.layers[a..=b])
    }
    pub fn separation(&self, start: u32, end: u32) -> Result<f64> {
        let (a, b) = (self.position(start)?, self.position(end)?);
        if a == b {
            return Ok(0.);
        }
        let (a, b) = (a.min(b), a.max(b));
        Ok(self.dielectric_mm[a..b].iter().sum::<f64>()
            + self.copper_mm[a + 1..b].iter().sum::<f64>()
            + (self.copper_mm[a] + self.copper_mm[b]) / 2.)
    }
}

pub(crate) fn land_layers(row: &Value, ids: &[u32]) -> Result<Vec<u32>> {
    let mut unused = BTreeSet::new();
    if let Some(v) = row.get("unusedInnerLayers") {
        for i in v
            .as_array()
            .ok_or_else(|| Invalid("Invalid unusedInnerLayers".into()))?
        {
            let id: u32 = serde_json::from_value(i.clone())?;
            if !ids.contains(&id) || matches!(id, 1 | 2) || !unused.insert(id) {
                return Err(Invalid(format!("Invalid unusedInnerLayers {id}")));
            }
        }
    }
    Ok(ids
        .iter()
        .copied()
        .filter(|i| !unused.contains(i))
        .collect())
}
pub(crate) fn through(row: &Item) -> Result<()> {
    if row.text("viaType")? != "NORMAL"
        || [
            ("startLayer", 1),
            ("endLayer", 2),
            ("startLayerId", 1),
            ("endLayerId", 2),
        ]
        .iter()
        .any(|&(key, id)| row.body.get(key).is_some_and(|v| v != id))
    {
        return Err(row.error("Unverified via span"));
    }
    Ok(())
}
