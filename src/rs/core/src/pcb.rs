//! Saved PCB instances. World coordinates are document mm, Y down, angle CCW.
//! Source geometry stays in native units. Centerlines never establish continuity.
use crate::{DocumentView, Error::Invalid, Item, Project, Result, project::pad_key};
use easyeda_powertoys_contracts::Source;
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

pub const MIL: f64 = 0.0254;

#[derive(Clone, Copy, Debug, Serialize)]
pub struct Pose {
    pub x_mm: f64,
    pub y_mm: f64,
    pub angle_deg: f64,
    pub layer: u32,
}
impl Pose {
    pub fn new(x_mm: f64, y_mm: f64, angle_deg: f64, layer: u32) -> Result<Self> {
        if ![x_mm, y_mm, angle_deg].iter().all(|n| n.is_finite()) || !matches!(layer, 1 | 2) {
            return Err(Invalid("Invalid footprint pose".into()));
        }
        Ok(Self {
            x_mm,
            y_mm,
            angle_deg,
            layer,
        })
    }
    pub fn flipped(self) -> Self {
        Self {
            layer: if self.layer == 1 { 2 } else { 1 },
            ..self
        }
    }
    fn sign(&self) -> f64 {
        if self.layer == 2 { -1.0 } else { 1.0 }
    }
    /// Convert local footprint mil (Y up) to document mm.
    pub fn world(&self, x: f64, y: f64) -> [f64; 2] {
        let (s, c) = self.angle_deg.to_radians().sin_cos();
        let y = y * self.sign();
        [
            self.x_mm + MIL * (x * c - y * s),
            self.y_mm - MIL * (x * s + y * c),
        ]
    }
    pub fn angle(&self, local: f64) -> f64 {
        (self.angle_deg + self.sign() * local).rem_euclid(360.)
    }
    fn outer(&self, l: u32) -> Result<Vec<u32>> {
        match l {
            12 => Ok(vec![1, 2]),
            1 | 2 => Ok(vec![if self.layer == 1 { l } else { 3 - l }]),
            _ => Err(Invalid(format!("Unsupported pad layer {l}"))),
        }
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct Hole {
    pub kind: String,
    pub x_mm: f64,
    pub y_mm: f64,
    pub angle_deg: f64,
    pub width_mm: f64,
    pub height_mm: f64,
    pub bounds_mm: [f64; 4],
}
#[derive(Clone, Debug, Serialize)]
pub struct Pad {
    pub pad: String,
    pub pin: String,
    pub net: String,
    pub layers: Vec<u32>,
    pub x_mm: f64,
    pub y_mm: f64,
    pub angle_deg: f64,
    pub source: Source,
    pub definition: Source,
    pub plated: bool,
    pub hole: Option<Hole>,
    /// The raw pad stack, including any layer overrides and process fields.
    pub native: Value,
}

#[derive(Clone, Debug, Serialize)]
pub struct Footprint {
    pub reference: String,
    pub uuid: String,
    pub component: Option<String>,
    pub value: Value,
    pub footprint: String,
    pub side: &'static str,
    #[serde(flatten)]
    pub pose: Pose,
    pub locked: bool,
    pub properties: BTreeMap<String, Item>,
    pub models: Vec<Value>,
    pub source: Source,
    pub pads: Vec<Pad>,
    pub pad_count: usize,
}
#[derive(Debug, Serialize)]
pub struct Layer {
    pub ordinal: u32,
    pub name: String,
    pub r#type: String,
    pub enabled: bool,
    pub locked: bool,
    pub source: Source,
}
#[derive(Debug, Serialize)]
pub struct Object {
    pub source: Source,
    pub layers: Vec<u32>,
    pub net: Option<String>,
    pub native: Value,
    pub length_mm: Option<f64>,
}

#[derive(Debug, Serialize)]
pub struct Pcb {
    pub source: &'static str,
    pub board: String,
    pub pcb: String,
    pub sha256: String,
    pub version: Option<String>,
    pub canvas: Option<Value>,
    pub layers: Vec<Layer>,
    pub nets: BTreeMap<String, Item>,
    pub footprints: Vec<Footprint>,
    pub objects: Vec<Object>,
}
fn layer(item: &Item) -> Result<u32> {
    item.body["layerId"]
        .as_u64()
        .and_then(|n| u32::try_from(n).ok())
        .ok_or_else(|| item.error("invalid layer"))
}

fn drill(pad: &Item, pose: Pose, x: f64, y: f64, a: f64) -> Result<Option<Hole>> {
    let spec = &pad.body["hole"];
    if spec.is_null() {
        return Ok(None);
    }
    let size = |k: &str| {
        spec[k]
            .as_f64()
            .filter(|v| *v >= 0.)
            .ok_or_else(|| pad.error("invalid drill dimension"))
    };
    let w = size("width")? * MIL;
    let h = size("height")? * MIL;
    if w == 0. && h == 0. {
        return Ok(None);
    }
    let kind = spec["holeType"].as_str().unwrap_or_default();
    if w.min(h) == 0. || !matches!(kind, "ROUND" | "SLOT") || (kind == "ROUND" && w != h) {
        return Err(pad.error("unsupported drill"));
    }
    let [x_mm, y_mm] = pose.world(x + pad.number("padOffsetX")?, y + pad.number("padOffsetY")?);
    let angle_deg = pose.angle(a + pad.number("relativeAngle")?);
    let (s, c) = angle_deg.to_radians().sin_cos();
    let d = w.min(h);
    let rx = (d + (w - d) * c.abs() + (h - d) * s.abs()) / 2.;
    let ry = (d + (w - d) * s.abs() + (h - d) * c.abs()) / 2.;
    Ok(Some(Hole {
        kind: kind.into(),
        x_mm,
        y_mm,
        angle_deg,
        width_mm: w,
        height_mm: h,
        bounds_mm: [x_mm - rx, y_mm - ry, x_mm + rx, y_mm + ry],
    }))
}

fn physical_pad(def: Item, link: Item, pose: Pose) -> Result<Pad> {
    let x = def.number("centerX")?;
    let y = def.number("centerY")?;
    let a = def.number("padAngle")?;
    let [x_mm, y_mm] = pose.world(x, y);
    Ok(Pad {
        pad: def.id()?.into(),
        pin: def.text("num")?.into(),
        net: link.text("padNet")?.into(),
        layers: pose.outer(layer(&def)?)?,
        x_mm,
        y_mm,
        angle_deg: pose.angle(a),
        plated: def.boolean("plated")?,
        hole: drill(&def, pose, x, y, a)?,
        source: link.source,
        definition: def.source,
        native: def.body,
    })
}

fn footprints(p: &Project, doc: DocumentView<'_>) -> Result<Vec<Footprint>> {
    for pad in doc.of("PAD")? {
        if pad.boolean("plated")?
            || !pad.text("netName")?.is_empty()
            || layer(&pad)? != 12
            || pad.body["hole"].is_null()
        {
            return Err(pad.error("Unsupported standalone pad"));
        }
    }
    let mut attrs = doc.attributes()?;
    let mut links = BTreeMap::new();
    for a in doc.of("PAD_NET")? {
        let [_, owner, pin, id] = pad_key(&a.source)?;
        if links.insert((owner, pin, id), a).is_some() {
            return Err(Invalid("Ambiguous pad mapping".into()));
        }
    }
    let mut refs = BTreeSet::new();
    let mut out = vec![];
    for a in doc.of("COMPONENT")? {
        let uuid = a.id()?.to_owned();
        let reference = attrs.text(&uuid, "Designator")?.to_owned();
        if reference.is_empty() || !refs.insert(reference.to_uppercase()) {
            return Err(a.error("missing or ambiguous reference"));
        }
        let footprint = attrs.text(&uuid, "Footprint")?.to_owned();
        let properties = attrs.0.remove(&uuid).unwrap();
        let lib = p.typed(&footprint, "FOOTPRINT")?;
        let pose = Pose::new(
            a.number("x")? * MIL,
            -a.number("y")? * MIL,
            a.number("angle")?,
            layer(&a)?,
        )?;
        let mut pads = vec![];
        for pad in lib.of("PAD")? {
            let key = (uuid.clone(), pad.text("num")?.into(), pad.id()?.into());
            let link = links
                .remove(&key)
                .ok_or_else(|| pad.error(format!("no PAD_NET for {reference}")))?;
            pads.push(physical_pad(pad, link, pose)?);
        }
        let mut models = vec![];
        let mut value = Value::Null;
        for kind in ["Device", "Footprint"] {
            if let Some(id) = properties
                .get(kind)
                .and_then(|r| r.body["value"].as_str())
                .filter(|s| !s.is_empty())
            {
                for meta in p.document(id)?.of("META")? {
                    let props = &meta.body["attributes"];
                    if kind == "Device" {
                        value = props["Value"].clone()
                    }
                    if props["3D Model"].as_str().is_some_and(|s| !s.is_empty()) {
                        models.push(json!({"id":props["3D Model"],"title":props["3D Model Title"],"transform":props["3D Model Transform"],"source":meta.source}));
                    }
                }
            }
        }
        if let Some(v) = properties.get("Value") {
            value = v.body["value"].clone()
        }
        if let Some(m) = properties.get("3D Model") {
            models.push(json!({"id":m.body["value"],"source":m.source}));
        }
        let component = a.body["attrs"]["Unique ID"]
            .as_str()
            .or_else(|| properties.get("Unique ID")?.body["value"].as_str())
            .map(String::from);
        out.push(Footprint {
            reference,
            uuid,
            component,
            value,
            footprint,
            side: if pose.layer == 1 { "top" } else { "bottom" },
            pose,
            locked: a.boolean("locked")?,
            properties,
            models,
            source: a.source,
            pad_count: pads.len(),
            pads,
        });
    }
    if !links.is_empty() {
        return Err(Invalid("Unused pad mappings".into()));
    }
    Ok(out)
}

/// Exact centerline length in mm, excluding vias and all end-cap corrections.
pub fn length_mm(item: &Item) -> Result<f64> {
    let dx = item.number("endX")? - item.number("startX")?;
    let dy = item.number("endY")? - item.number("startY")?;
    let chord = dx.hypot(dy) * MIL;
    match item.source.r#type.as_str() {
        "LINE" if chord.is_finite() => Ok(chord),
        "ARC" => {
            let a = item.number("angle")?.abs();
            if a <= 0. || a >= 360. || chord == 0. || !chord.is_finite() {
                return Err(item.error("invalid arc"));
            }
            let half = a.to_radians() / 2.;
            Ok(chord * half / half.sin())
        }
        _ => Err(item.error("expected a finite line or arc")),
    }
}

fn objects(doc: DocumentView<'_>, ids: &[u32]) -> Result<Vec<Object>> {
    let mut out = vec![];
    let mut pours = BTreeMap::new();
    for kind in [
        "LINE", "ARC", "VIA", "REGION", "FILL", "POLY", "STRING", "POUR", "POURED", "PAD",
    ] {
        for a in doc.of(kind)? {
            let length_mm = matches!(kind, "LINE" | "ARC")
                .then(|| length_mm(&a))
                .transpose()?;
            let (layers, net, native) = if kind == "POURED" {
                let [_, id] = a.key()?;
                let Some((layers, net)) = pours.get(&id).cloned() else {
                    continue;
                };
                let fills = a.body["pourFill"]
                    .as_array()
                    .ok_or_else(|| a.error("invalid pour fills"))?;
                (layers, net, json!({"fill_count":fills.len()}))
            } else {
                let layers = if kind == "VIA" {
                    crate::stackup::through(&a)?;
                    ids.to_vec()
                } else {
                    vec![layer(&a)?]
                };
                let net = a.body["netName"].as_str().map(String::from);
                if kind == "POUR" {
                    pours.insert(a.id()?.to_owned(), (layers.clone(), net.clone()));
                }
                (layers, net, a.body)
            };
            out.push(Object {
                layers,
                net,
                source: a.source,
                native,
                length_mm,
            });
        }
    }
    out.sort_by_key(|o| o.source.line);
    Ok(out)
}

impl Project {
    pub(crate) fn pcb_document(&self, board: Option<&str>) -> Result<DocumentView<'_>> {
        let [id] = self.board(board)?.pcbs.as_slice() else {
            return Err(Invalid("Expected exactly one PCB".into()));
        };
        self.typed(id, "PCB")
    }
    pub fn pcb(&self, board: Option<&str>) -> Result<Pcb> {
        let doc = self.pcb_document(board)?;
        let mut layers = vec![];
        let mut ids = BTreeSet::new();
        for a in doc.of("LAYER")? {
            let (kind, ordinal): (String, u32) = serde_json::from_str(a.id()?)?;
            if kind != "LAYER"
                || !ids.insert(ordinal)
                || (a.body.get("layerId").is_some() && layer(&a)? != ordinal)
            {
                return Err(a.error("conflicting layer"));
            }
            let enabled = a.boolean("use")?;
            let ty = a.text("layerType")?;
            if enabled && ty.starts_with("INNER") {
                return Err(a.error("inner layers require a stackup"));
            }
            layers.push(Layer {
                ordinal,
                name: a.text("layerName")?.into(),
                r#type: ty.into(),
                enabled,
                locked: a.boolean("locked")?,
                source: a.source,
            });
        }
        let mut nets = BTreeMap::new();
        for net in doc.of("NET")? {
            let [_, name] = net.key()?;
            if nets.insert(name.clone(), net).is_some() {
                return Err(Invalid(format!("Ambiguous net {name}")));
            }
        }
        let ids: Vec<u32> = std::iter::once(1)
            .chain(
                layers
                    .iter()
                    .filter(|l| l.enabled && matches!(l.r#type.as_str(), "SIGNAL" | "PLANE"))
                    .map(|l| l.ordinal),
            )
            .chain(std::iter::once(2))
            .collect();
        let mut footprints = footprints(self, doc)?;
        for pad in footprints.iter_mut().flat_map(|part| &mut part.pads) {
            if pad.native["layerId"] == 12 {
                pad.layers = crate::stackup::land_layers(&pad.native, &ids)?;
            }
        }
        for pad in footprints.iter().flat_map(|part| &part.pads) {
            if !pad.net.is_empty() && !nets.contains_key(&pad.net) {
                return Err(Invalid(format!(
                    "Unknown pad network {} at {:?}",
                    pad.net, pad.source
                )));
            }
        }
        let mut canvas = doc.of("CANVAS")?;
        if canvas.len() > 1 {
            return Err(Invalid("Ambiguous canvas".into()));
        }
        Ok(Pcb {
            source: "saved files",
            sha256: self.index.sha256.clone(),
            board: self.board(board)?.uuid.clone(),
            pcb: doc.document.uuid.clone(),
            version: doc.document.version.clone(),
            canvas: canvas.pop().map(|r| r.body),
            layers,
            nets,
            footprints,
            objects: objects(doc, &ids)?,
        })
    }
}

impl Pcb {
    pub fn select(&self, reference: &str) -> Result<&Footprint> {
        self.footprints
            .iter()
            .find(|p| p.reference.to_uppercase() == reference.to_uppercase())
            .ok_or_else(|| Invalid(format!("Unknown reference {reference}")))
    }
    pub fn pads(
        &self,
        reference: Option<&str>,
        net: Option<&str>,
        layer: Option<u32>,
    ) -> Result<Vec<&Pad>> {
        if let Some(n) = net
            && !self.nets.contains_key(n)
        {
            return Err(Invalid(format!("Unknown net {n}")));
        }
        if let Some(l) = layer
            && !self.layers.iter().any(|i| i.ordinal == l)
        {
            return Err(Invalid(format!("Unknown layer {l}")));
        }
        let parts = if let Some(r) = reference {
            std::slice::from_ref(self.select(r)?)
        } else {
            &self.footprints
        };
        Ok(parts
            .iter()
            .flat_map(|p| &p.pads)
            .filter(|p| {
                net.is_none_or(|n| p.net == n) && layer.is_none_or(|l| p.layers.contains(&l))
            })
            .collect())
    }
}

impl Pcb {
    /// Preview one visible designator in document coordinates. The original
    /// native row (including unknown fields) and world pose stay unchanged.
    pub fn preview_silk(
        &self,
        reference: &str,
        digest: &str,
        offset_mm: [f64; 2],
        angle_deg: Option<f64>,
    ) -> Result<Item> {
        if digest != self.sha256 {
            return Err(Invalid("Stale project digest".into()));
        }
        let component = self.select(reference)?;
        let mut row = component
            .properties
            .get("Designator")
            .ok_or_else(|| Invalid("No designator".into()))?
            .clone();
        let silk = layer(&row)?;
        if component.locked
            || row.boolean("locked")?
            || !row.boolean("valueVisible")?
            || !matches!(silk, 3 | 4)
            || [component.pose.layer, silk]
                .iter()
                .any(|id| !self.layers.iter().any(|l| l.ordinal == *id && !l.locked))
        {
            return Err(row.error("locked or hidden designator"));
        }
        for (key, d) in [("x", offset_mm[0]), ("y", -offset_mm[1])] {
            let value = row.number(key)? + d / MIL;
            if !value.is_finite() {
                return Err(row.error("invalid displacement"));
            }
            if d != 0. {
                row.body[key] = json!(value)
            }
        }
        if let Some(a) = angle_deg {
            if !a.is_finite() {
                return Err(row.error("invalid angle"));
            }
            if a.rem_euclid(360.) != row.number("angle")?.rem_euclid(360.) {
                row.body["angle"] = json!(a.rem_euclid(360.));
            }
        }
        Ok(row)
    }
}
