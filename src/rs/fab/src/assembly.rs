//! Saved assembly. Native coordinates are canvas-relative mm, positive Y up.
use easyeda_powertoys_core::{
    Error::Invalid,
    Item, Project, Result,
    pcb::{Footprint, MIL},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    cmp::Ordering,
    collections::{BTreeMap, BTreeSet},
};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Fit {
    Smt,
    Manual,
    Dnp,
}

#[derive(Debug, Clone)]
pub struct Placement {
    pub center: [f64; 2],
    pub anchor: [f64; 2],
    pub angle: f64,
    pub bottom: bool,
    pub smd: bool,
}
#[derive(Debug, Clone)]
pub struct Part {
    pub reference: String,
    pub fields: BTreeMap<String, String>,
    pub lcsc: String,
    pub in_bom: bool,
    pub smd: bool,
    pub fit: Fit,
    pub placement: Option<Placement>,
    pub source: Value,
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub name: String,
    pub parts: BTreeMap<String, Decision>,
}
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decision {
    pub fit: Fit,
    pub lcsc: Option<String>,
}

impl Plan {
    pub fn apply(&self, parts: &[Part]) -> Result<Vec<Part>> {
        if self.name.trim().is_empty() || self.parts.len() != parts.len() {
            return Err(Invalid("Plan must cover every designator".into()));
        }
        parts
            .iter()
            .map(|p| {
                let r = &p.reference;
                let decision = self
                    .parts
                    .get(r)
                    .ok_or_else(|| Invalid(format!("Missing fit for {r}")))?;
                if decision.lcsc.as_ref().is_some_and(|id| *id != p.lcsc)
                    || decision.fit == Fit::Smt && !p.smd
                {
                    return Err(Invalid(format!("Invalid fit or stale LCSC for {r}")));
                }
                let mut part = p.clone();
                part.fit = decision.fit;
                Ok(part)
            })
            .collect()
    }
}

fn natural(a: &str, b: &str) -> Ordering {
    let (mut left, mut right) = (a, b);
    while !left.is_empty() && !right.is_empty() {
        let nums = left.as_bytes()[0].is_ascii_digit() && right.as_bytes()[0].is_ascii_digit();
        if nums {
            let count = |s: &str| s.bytes().take_while(u8::is_ascii_digit).count();
            let (l, ls) = left.split_at(count(left));
            let (r, rs) = right.split_at(count(right));
            let (x, y) = (l.trim_start_matches('0'), r.trim_start_matches('0'));
            let order = x.len().cmp(&y.len()).then_with(|| x.cmp(y));
            if order != Ordering::Equal {
                return order;
            }
            left = ls;
            right = rs;
        } else {
            let (x, y) = (left.chars().next().unwrap(), right.chars().next().unwrap());
            let order = x.to_lowercase().cmp(y.to_lowercase());
            if order != Ordering::Equal {
                return order;
            }
            left = &left[x.len_utf8()..];
            right = &right[y.len_utf8()..];
        }
    }
    left.len().cmp(&right.len())
}

fn placement(fp: &Footprint, origin: [f64; 2]) -> Result<Placement> {
    let mut min = [f64::INFINITY; 2];
    let mut max = [f64::NEG_INFINITY; 2];
    let mut smd = true;
    for pad in &fp.pads {
        smd &= pad.hole.is_none() && pad.layers.len() == 1;
        for (i, n) in [pad.x_mm, -pad.y_mm].into_iter().enumerate() {
            min[i] = min[i].min(n);
            max[i] = max[i].max(n);
        }
    }
    let center = std::array::from_fn(|i| (min[i] + max[i]) / 2. - origin[i]);
    let anchor = [fp.pose.x_mm - origin[0], -fp.pose.y_mm - origin[1]];
    if center.iter().chain(&anchor).any(|v| !v.is_finite()) {
        return Err(Invalid(format!(
            "Missing or invalid pad center for {}",
            fp.reference
        )));
    }
    Ok(Placement {
        center,
        anchor,
        angle: fp.pose.angle_deg.rem_euclid(360.),
        bottom: fp.side == "bottom",
        smd,
    })
}

type Fields = BTreeMap<String, String>;
fn strings(body: &Value) -> Fields {
    body.as_object()
        .into_iter()
        .flatten()
        .filter_map(|(key, v)| Some((key.clone(), v.as_str()?.into())))
        .collect()
}
fn attributes(attrs: &BTreeMap<String, Item>) -> Fields {
    attrs
        .iter()
        .filter_map(|(key, attr)| Some((key.clone(), attr.body["value"].as_str()?.into())))
        .collect()
}
fn part(
    p: &Project,
    reference: String,
    source: Value,
    props: Fields,
    pose: Option<Placement>,
) -> Result<Part> {
    if reference.trim().is_empty() || reference.contains([',', '\n', '\r']) {
        return Err(Invalid("Invalid reference".into()));
    }
    let mut fields = Fields::new();
    if let Some(id) = props.get("Device").filter(|v| !v.is_empty()) {
        fields = strings(&p.document(id)?.one("META")?.body["attributes"]);
    }
    fields.extend(props);
    let mut smd = pose.as_ref().is_some_and(|v| v.smd);
    if let Some(id) = fields.get_mut("Footprint").filter(|v| !v.is_empty()) {
        let footprint = p.document(id)?;
        if pose.is_none() {
            let pads = footprint.of("PAD")?;
            smd = !pads.is_empty();
            for pad in pads {
                match pad.body["layerId"].as_u64() {
                    Some(1 | 2) => (),
                    Some(12) => smd = false,
                    _ => return Err(Invalid(format!("Unsupported pad layer for {reference}"))),
                }
                if ["width", "height"]
                    .iter()
                    .any(|key| pad.body["hole"][key].as_f64().unwrap_or_default() != 0.)
                {
                    smd = false;
                }
            }
        }
        *id = footprint.one("META")?.body["title"]
            .as_str()
            .ok_or_else(|| Invalid(format!("Missing footprint for {reference}")))?
            .into();
    }
    let mut name = fields
        .get("Name")
        .filter(|v| !v.is_empty())
        .or_else(|| fields.get("Value"))
        .cloned()
        .unwrap_or_default();
    if name.starts_with("={") {
        let mut rest = &name[1..];
        let mut result = String::new();
        while let Some((prefix, after)) = rest.split_once('{') {
            let (key, end) = after
                .split_once('}')
                .ok_or_else(|| Invalid(format!("Invalid name {name}")))?;
            result.push_str(prefix);
            result.push_str(
                fields
                    .get(key)
                    .ok_or_else(|| Invalid(format!("Missing component field {key}")))?,
            );
            rest = end;
        }
        result.push_str(rest);
        name = result;
    }
    fields.insert("Comment".into(), name);
    let mut ids = BTreeSet::new();
    for k in ["LCSC", "LCSC Part #", "JLCPCB Part #", "Supplier Part"] {
        if let Some(id) = fields.get(k)
            && id
                .strip_prefix('C')
                .is_some_and(|v| !v.is_empty() && v.bytes().all(|c| c.is_ascii_digit()))
        {
            ids.insert(id.clone());
        }
    }
    if ids.len() > 1 {
        return Err(Invalid(format!("Conflicting LCSC fields for {reference}")));
    }
    let in_bom = match fields
        .get("Add into BOM")
        .map(|s| s.to_ascii_lowercase())
        .as_deref()
    {
        None | Some("yes") => true,
        Some("no") => false,
        _ => return Err(Invalid(format!("Invalid BOM flag for {reference}"))),
    };
    let fit = if fields
        .get("DNP")
        .is_some_and(|v| matches!(v.to_ascii_lowercase().as_str(), "true" | "yes" | "1"))
    {
        Fit::Dnp
    } else if smd {
        Fit::Smt
    } else {
        Fit::Manual
    };
    Ok(Part {
        reference,
        source,
        fields,
        lcsc: ids.pop_first().unwrap_or_default(),
        placement: pose,
        fit,
        smd,
        in_bom,
    })
}

fn schematic(p: &Project, board: Option<&str>) -> Result<Vec<Part>> {
    let graph = p.schematic_only(board)?;
    let mut result = BTreeMap::<String, Part>::new();
    for item in graph.occurrences {
        let mut props = strings(&item.owner.body["attrs"]);
        props.extend(attributes(&item.attributes));
        let mut source = json!(item.owner.source);
        source["instance"] = json!(item.instance);
        let part = part(p, item.reference, source, props, None)?;
        if let Some(prior) = result.get(&item.uid) {
            if prior.reference != part.reference || prior.fields != part.fields {
                return Err(Invalid(format!("Conflicting symbol {}", item.uid)));
            }
        } else {
            result.insert(item.uid, part);
        }
    }
    Ok(result.into_values().collect())
}

pub fn read_assembly(project: &Project, board: Option<&str>, source: &str) -> Result<Vec<Part>> {
    let mut parts = match source {
        "schematic" => schematic(project, board)?,
        "pcb" => {
            let pcb = project.pcb(board)?;
            let canvas = pcb.canvas.ok_or_else(|| Invalid("Missing canvas".into()))?;
            let origin = |key: &str| {
                canvas[key]
                    .as_f64()
                    .map(|v| v * MIL)
                    .ok_or_else(|| Invalid(format!("Invalid {key}")))
            };
            let offsets = [origin("originX")?, origin("originY")?];
            let mut attrs = BTreeMap::new();
            for row in project.document(&pcb.pcb)?.of("COMPONENT")? {
                attrs.insert(row.id()?.to_string(), strings(&row.body["attrs"]));
            }
            let mut parts = vec![];
            for fp in pcb.footprints {
                let pose = placement(&fp, offsets)?;
                let mut fields = attrs
                    .remove(&fp.uuid)
                    .ok_or_else(|| Invalid("Missing PCB component".into()))?;
                fields.extend(attributes(&fp.properties));
                parts.push(part(
                    project,
                    fp.reference,
                    json!(fp.source),
                    fields,
                    Some(pose),
                )?);
            }
            parts
        }
        _ => return Err(Invalid(format!("Unknown assembly source {source}"))),
    };
    let mut seen = BTreeSet::new();
    if parts.is_empty()
        || parts
            .iter()
            .any(|part| !seen.insert(part.reference.to_uppercase()))
    {
        return Err(Invalid("Empty assembly or duplicate designators".into()));
    }
    parts.sort_by(|a, b| natural(&a.reference, &b.reference));
    Ok(parts)
}

pub const BOM: &[&str] = &[
    "Designator",
    "Quantity",
    "Comment",
    "Footprint",
    "Value",
    "Manufacturer Part",
    "Manufacturer",
    "Supplier Part",
    "Supplier",
    "LCSC Part #",
    "Fit",
];
pub const JLC: &[&str] = &["Comment", "Designator", "Footprint", "JLCPCB Part #"];
pub const PNP: &[&str] = &[
    "Designator",
    "Comment",
    "Footprint",
    "Layer",
    "Mid X",
    "Mid Y",
    "Ref X",
    "Ref Y",
    "Rotation",
    "Units",
    "Fit",
    "SMD",
];
pub const CPL: &[&str] = &["Designator", "Layer", "Mid X", "Mid Y", "Rotation"];

impl Part {
    fn field(&self, key: &str) -> &str {
        match key {
            "Fit" => match self.fit {
                Fit::Manual => "manual",
                Fit::Dnp => "dnp",
                Fit::Smt => "smt",
            },
            "LCSC Part #" | "JLCPCB Part #" => &self.lcsc,
            _ => self.fields.get(key).map_or("", String::as_str),
        }
    }
}

pub fn bom_rows(
    parts: &[Part],
    fields: &[&str],
    group_keys: &[&str],
    include_dnp: bool,
) -> Vec<Value> {
    let mut groups = vec![];
    let mut index = BTreeMap::new();
    for part in parts
        .iter()
        .filter(|p| p.in_bom && (include_dnp || p.fit != Fit::Dnp))
    {
        let mut key = group_keys
            .iter()
            .filter(|&&k| !matches!(k, "Designator" | "Quantity"))
            .map(|k| part.field(k))
            .collect::<Vec<_>>();
        if group_keys.is_empty() {
            key.push(&part.reference);
        } else if key.iter().all(|v| v.is_empty()) {
            key = ["Value", "Footprint", "Description", "Comment"]
                .iter()
                .map(|k| part.field(k))
                .collect();
        }
        key.push(part.field("Fit"));
        let pos = index.entry(key).or_insert_with(|| {
            groups.push(Vec::new());
            groups.len() - 1
        });
        groups[*pos].push(part);
    }
    groups
        .into_iter()
        .map(|group| {
            let mut row = json!({});
            for &k in fields {
                row[k] = match k {
                    "Quantity" => json!(group.len()),
                    "Designator" => json!(
                        group
                            .iter()
                            .map(|p| p.reference.as_str())
                            .collect::<Vec<_>>()
                            .join(",")
                    ),
                    _ => {
                        let mut seen = BTreeSet::new();
                        json!(
                            group
                                .iter()
                                .map(|p| p.field(k))
                                .filter(|v| seen.insert(*v))
                                .collect::<Vec<_>>()
                                .join(", ")
                        )
                    }
                };
            }
            row
        })
        .collect()
}

fn decimal(v: f64, n: usize) -> String {
    let text = format!("{v:.n$}");
    let number = text.trim_end_matches('0').trim_end_matches('.');
    if number == "-0" {
        "0".into()
    } else {
        number.into()
    }
}

pub fn placement_rows(
    parts: &[Part],
    units: &str,
    exclude_no_bom: bool,
    jlc: bool,
) -> Result<Vec<Value>> {
    let scale = match units {
        "mm" => 1.,
        "mils" if !jlc => MIL,
        _ => return Err(Invalid("Expected mm for JLC, mm or mils for review".into())),
    };
    let mut rows = Vec::new();
    for bottom in [false, true] {
        for part in parts {
            if part.fit == Fit::Dnp || exclude_no_bom && !part.in_bom || jlc && part.fit != Fit::Smt
            {
                continue;
            }
            let p = part
                .placement
                .as_ref()
                .ok_or_else(|| Invalid("PCB required for placement".into()))?;
            if p.bottom != bottom {
                continue;
            }
            let layer = if bottom { "Bottom" } else { "Top" };
            let [x, y] = p.center;
            if jlc {
                rows.push(json!({"Designator":part.reference,"Layer":layer,"Mid X":decimal(x,4),"Mid Y":decimal(y,4),"Rotation":decimal(p.angle,2)}));
            } else {
                let [x, y, rx, ry] = [x, y, p.anchor[0], p.anchor[1]]
                    .map(|v| ((v / scale) * 1e6).round_ties_even() / 1e6);
                rows.push(json!({"Designator":part.reference,"Comment":part.field("Comment"),"Footprint":part.field("Footprint"),"Layer":layer,
 "Mid X":x,"Mid Y":y,"Ref X":rx,"Ref Y":ry,"Rotation":p.angle,"Units":units,"Fit":part.fit,"SMD":if p.smd{"Yes"}else{"No"}}));
            }
        }
    }
    Ok(rows)
}
