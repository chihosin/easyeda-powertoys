use super::{
    array, layer, num,
    paths::{Path, Vertex, aperture, native_path, profile},
    text,
};
use easyeda_powertoys_core::{
    Error::Invalid,
    Project, Result,
    pcb::{MIL, Pose},
};
use easyeda_powertoys_text::strokes;
use serde_json::{Value, json};
use std::collections::BTreeMap;

const KEYS: [&str; 12] = [
    "",
    "TOP",
    "BOTTOM",
    "TOP_SILK",
    "BOT_SILK",
    "TOP_SOLDER_MASK",
    "BOT_SOLDER_MASK",
    "TOP_PASTE_MASK",
    "BOT_PASTE_MASK",
    "TOP_ASSEMBLY",
    "BOT_ASSEMBLY",
    "BOARD_OUTLINE",
];

#[derive(Default, Clone, Debug)]
pub struct Item {
    pub source: String,
    pub kind: &'static str,
    pub paths: Vec<Path>,
    pub width: f64,
    pub fill: bool,
    pub net: String,
    pub pin: String,
    pub plated: Option<bool>,
    pub label: String,
}
#[derive(Default, Debug)]
pub struct FabView {
    pub layers: BTreeMap<String, Vec<Item>>,
    pub origin: [f64; 2],
    pub diagnostics: Vec<String>,
}
#[derive(Default)]
struct Builder {
    view: FabView,
    layers: BTreeMap<u32, String>,
    rules: BTreeMap<String, Value>,
    edges: Vec<Path>,
    edge_width: Option<f64>,
}

impl FabView {
    pub fn from_project(project: &Project, board: Option<&str>) -> Result<Self> {
        Self::build(project, board, false)
    }

    /// Permit unclipped artwork in a draft review when the outline is absent.
    pub fn review(project: &Project, board: Option<&str>) -> Result<Self> {
        Self::render(project, board, true, true)
    }

    pub fn build(project: &Project, board: Option<&str>, diagnostic: bool) -> Result<Self> {
        Self::render(project, board, diagnostic, false)
    }
    fn render(
        project: &Project,
        board: Option<&str>,
        diagnostic: bool,
        allow_missing_outline: bool,
    ) -> Result<Self> {
        let pcb = project.pcb(board)?;
        let doc = project.document(&pcb.pcb)?;
        let mut b = Builder::default();
        if let Some(canvas) = pcb.canvas {
            b.view.origin = [
                num(&canvas["originX"])? * MIL,
                -num(&canvas["originY"])? * MIL,
            ];
        }
        for l in pcb.layers.into_iter().filter(|l| l.enabled) {
            let n = l.ordinal;
            let key = if (1..=11).contains(&n) {
                KEYS[n as usize].to_string()
            } else if matches!(l.r#type.as_str(), "SIGNAL" | "PLANE") {
                format!("INNER_{n}")
            } else {
                continue;
            };
            b.layers.insert(n, key.clone());
            b.view.layers.insert(key, vec![]);
        }
        for k in ["DRILLS", "SLOTS", "BOARD_CUTOUTS"] {
            b.view.layers.insert(k.to_string(), vec![]);
        }
        for rule in doc.of("RULE")? {
            if rule.body["ruleState"] != "DEFAULT" {
                continue;
            }
            let id: Value = serde_json::from_str(rule.id()?)?;
            let key = text(&id[1])?;
            if matches!(key, "SOLDER" | "PASTE")
                && b.rules
                    .insert(key.into(), rule.body["ruleContext"].clone())
                    .is_some()
            {
                return Err(Invalid(format!("Ambiguous rule {key}")));
            }
        }
        for fp in pcb.footprints {
            for pad in &fp.pads {
                b.land(
                    &format!("{}/{}", fp.reference, pad.pad),
                    &pad.native,
                    fp.pose,
                    &pad.net,
                    false,
                )?
            }
            let lib = project.document(&fp.footprint)?;
            for kind in ["POLY", "LINE", "ARC", "FILL", "STRING", "IMAGE", "TEARDROP"] {
                for r in lib.of(kind)? {
                    b.draw(
                        kind,
                        &format!("{}/{}", fp.reference, r.id()?),
                        &r.body,
                        fp.pose,
                        &fp.reference,
                    )?
                }
            }
        }
        let pose = Pose::new(0., 0., 0., 1)?;
        for pad in doc.of("PAD")? {
            b.land(
                pad.id()?,
                &pad.body,
                pose,
                text(&pad.body["netName"])?,
                false,
            )?;
        }
        let mut pours = BTreeMap::new();
        for entry in doc.of("POURED")? {
            let id: Value = serde_json::from_str(entry.id()?)?;
            pours.insert(text(&id[1])?.to_string(), entry.body);
        }
        for kind in [
            "POLY", "LINE", "ARC", "FILL", "ATTR", "STRING", "IMAGE", "TEARDROP", "VIA", "POUR",
        ] {
            for r in doc.of(kind)? {
                let key = r.id()?;
                let row = &r.body;
                match kind {
                    "VIA" => b.land(key, row, pose, text(&row["netName"])?, true)?,
                    "POUR" => {
                        let saved = pours.remove(key);
                        let fills = match &saved {
                            Some(v) => array(&v["pourFill"])?,
                            None => &[],
                        };
                        if fills.is_empty() {
                            b.view
                                .diagnostics
                                .push(format!("{key}: missing saved fill"))
                        }
                        for fill in fills {
                            let solid = fill["fill"]
                                .as_bool()
                                .ok_or_else(|| Invalid(format!("Invalid fill {key}")))?;
                            let stroke = num(&fill["strokeWidth"])?;
                            let width = if solid {
                                num(&row["pourType"]["fineness"])? * MIL
                            } else {
                                stroke * 10. * MIL
                            };
                            let paths = array(&fill["path"])?
                                .iter()
                                .map(|raw| native_path(raw, pose, 10.))
                                .collect::<Result<Vec<_>>>()?;
                            if solid
                                && paths.iter().any(|p| {
                                    let (a, b) = (p[0], p[p.len() - 1]);
                                    (a.x - b.x).hypot(a.y - b.y) > 0.0001
                                })
                            {
                                return Err(Invalid(format!("Open copper contour {key}")));
                            }
                            if width <= 0. || (solid && stroke != 0.) || paths.is_empty() {
                                return Err(Invalid(format!("Invalid fill {key}")));
                            }
                            b.emit(
                                layer(&row["layerId"], pose)?,
                                Item {
                                    source: key.into(),
                                    kind: "pour",
                                    paths,
                                    width,
                                    fill: solid,
                                    net: text(&row["netName"])?.into(),
                                    ..Item::default()
                                },
                            )?
                        }
                    }
                    _ => b.draw(kind, key, row, pose, "")?,
                }
            }
        }
        if !diagnostic && !pours.is_empty() {
            return Err(Invalid("Orphaned saved fill".into()));
        }
        for key in pours.keys() {
            b.view
                .diagnostics
                .push(format!("{key}: orphaned saved fill"));
        }
        let rings = if allow_missing_outline && b.edges.is_empty() {
            b.view
                .diagnostics
                .push("No board outline. Unclipped drawing.".into());
            b.view
                .layers
                .entry("BOARD_OUTLINE".to_string())
                .or_default();
            vec![]
        } else {
            profile(std::mem::take(&mut b.edges))?
        };
        for (i, path) in rings.into_iter().enumerate() {
            let item = Item {
                kind: "outline",
                source: "profile".into(),
                paths: vec![path],
                width: b.edge_width.unwrap_or(0.1),
                ..Item::default()
            };
            if i > 0 {
                b.view.layers.get_mut("BOARD_CUTOUTS").unwrap().push(Item {
                    kind: "cutout",
                    fill: true,
                    width: 0.,
                    ..item.clone()
                })
            }
            b.emit(11, item)?
        }
        for items in b.view.layers.values_mut() {
            items.sort_by(|a, b| (&a.source, a.kind).cmp(&(&b.source, b.kind)));
        }
        Ok(b.view)
    }
}
impl Builder {
    fn emit(&mut self, n: u32, item: Item) -> Result<()> {
        let out = self
            .layers
            .get(&n)
            .and_then(|k| self.view.layers.get_mut(k))
            .ok_or_else(|| Invalid(format!("Missing layer {n} at {}", item.source)))?;
        out.push(item);
        Ok(())
    }
    fn draw(
        &mut self,
        kind: &str,
        key: &str,
        r: &Value,
        pose: Pose,
        reference: &str,
    ) -> Result<()> {
        if matches!(kind, "IMAGE" | "TEARDROP") {
            self.view
                .diagnostics
                .push(format!("{key}: unsupported {kind}"));
            return Ok(());
        }
        if kind == "ATTR" && r["keyVisible"] != true && r["valueVisible"] != true {
            return Ok(());
        }
        let n = layer(&r["layerId"], pose)?;
        if n > 12 && !self.layers.contains_key(&n) {
            return Ok(());
        }
        let mut item = Item {
            source: key.into(),
            net: r["netName"].as_str().unwrap_or_default().into(),
            ..Item::default()
        };
        if matches!(kind, "STRING" | "ATTR") {
            let label = if !reference.is_empty() && matches!(n, 9 | 10) {
                reference.to_string()
            } else if kind == "STRING" {
                text(&r["text"])?.into()
            } else {
                let mut parts = vec![];
                if r["keyVisible"] == true {
                    parts.push(text(&r["key"])?)
                }
                if r["valueVisible"] == true {
                    parts.push(text(&r["value"])?)
                }
                parts.join(": ")
            };
            let [x, y] = pose.world(num(&r["x"])?, num(&r["y"])?);
            let font = Pose::new(x, y, pose.angle(num(&r["angle"])?), pose.layer)?;
            let flag = |k: &str| r[k] == true || r[k] == 1;
            let paths = if flag("reverse") {
                Err("Reverse text".into())
            } else {
                strokes(
                    &label,
                    text(&r["origin"])?,
                    num(&r["fontSize"])?,
                    flag("mirror"),
                    flag("italic"),
                    text(&r["fontFamily"])?,
                )
            };
            match paths {
                Ok(p) => {
                    item.kind = "text";
                    item.label = label;
                    item.width =
                        num(&r["strokeWidth"])? * MIL * if flag("bold") { 1.5 } else { 1. };
                    item.paths = p
                        .into_iter()
                        .map(|path| {
                            path.into_iter()
                                .map(|[a, b]| Vertex::new(font.world(a, b), 0.))
                                .collect()
                        })
                        .collect();
                    if !item.paths.is_empty() {
                        self.emit(n, item)?
                    }
                }
                Err(e) => self.view.diagnostics.push(format!("{key}: {e}")),
            }
            return Ok(());
        }
        item.width = num(&r["width"])? * MIL;
        if kind == "FILL" {
            if r["fillStyle"] != "SOLID" {
                return Err(Invalid(format!("Non-solid fill {key}")));
            }
            item.fill = true;
            item.kind = "fill";
            let raw_paths = array(&r["path"])?;
            let paths = if raw_paths.first().is_some_and(|p| !p.is_array()) {
                std::slice::from_ref(&r["path"])
            } else {
                raw_paths
            };
            for raw in paths {
                let p = native_path(raw, pose, 1.)?;
                if n == 12 {
                    let name = if raw[0] == "CIRCLE" {
                        "DRILLS"
                    } else {
                        "SLOTS"
                    };
                    self.view.layers.get_mut(name).unwrap().push(Item {
                        kind: "cutout",
                        plated: Some(false),
                        paths: vec![p],
                        ..item.clone()
                    });
                } else {
                    item.paths.push(p)
                }
            }
            if n != 12 {
                self.emit(n, item)?
            }
            return Ok(());
        }
        let raw = match kind {
            "POLY" => r["path"].clone(),
            "LINE" => json!([r["startX"], r["startY"], "L", r["endX"], r["endY"]]),
            _ => json!([
                r["startX"],
                r["startY"],
                "ARC",
                r["angle"],
                r["endX"],
                r["endY"]
            ]),
        };
        let p = native_path(&raw, pose, 1.)?;
        if n == 11 {
            let width = if item.width == 0. { 0.1 } else { item.width };
            if let Some(w) = self.edge_width
                && w != width
                && !self
                    .view
                    .diagnostics
                    .iter()
                    .any(|x| x == "Mixed profile widths")
            {
                self.view.diagnostics.push("Mixed profile widths".into());
            }
            self.edge_width = Some(self.edge_width.unwrap_or(width).min(width));
            self.edges.push(p)
        } else {
            item.kind = if n <= 2 || n >= 15 {
                "route"
            } else {
                "graphic"
            };
            item.paths.push(p);
            if item.width == 0. {
                item.width = if matches!(n, 5 | 6) { 10. * MIL } else { 0.1 }
            }
            self.emit(n, item)?
        }
        Ok(())
    }

    fn land(&mut self, key: &str, r: &Value, pose: Pose, net: &str, via: bool) -> Result<()> {
        let (x, y) = (num(&r["centerX"])?, num(&r["centerY"])?);
        let xy = pose.world(x, y);
        let (mut specs, mut item) = (
            BTreeMap::new(),
            Item {
                source: key.into(),
                net: net.into(),
                pin: r["num"].as_str().unwrap_or_default().into(),
                fill: true,
                ..Item::default()
            },
        );
        let (base, hole, through, plated) = if via {
            if r["viaType"] != "NORMAL" || r["ruleName"].as_str().is_some_and(|s| !s.is_empty()) {
                return Err(Invalid(format!("Unresolved via span {key}")));
            }
            (
                json!({"padType":"ROUND","width":r["viaDiameter"],"height":r["viaDiameter"]}),
                json!({"holeType":"ROUND","width":r["holeDiameter"],"height":r["holeDiameter"]}),
                true,
                true,
            )
        } else {
            for entry in array(&r["specialPad"])? {
                let n = layer(&entry["startLayer"], pose)?;
                if entry["startLayer"] != entry["endLayer"]
                    || !self.layers.contains_key(&n)
                    || specs.insert(n, &entry["pad"]).is_some()
                {
                    return Err(Invalid(format!("Ambiguous pad span {key}")));
                }
            }
            (
                r["defaultPad"].clone(),
                r["hole"].clone(),
                r["layerId"] == 12,
                r["plated"] == true,
            )
        };
        let a = r["padAngle"].as_f64().unwrap_or_default();
        if !hole.is_null() && (num(&hole["width"])? != 0. || num(&hole["height"])? != 0.) {
            let at = pose.world(
                x + r["padOffsetX"].as_f64().unwrap_or_default(),
                y + r["padOffsetY"].as_f64().unwrap_or_default(),
            );
            let kind = text(&hole["holeType"])?;
            let p = aperture(
                at,
                num(&hole["width"])? * MIL,
                num(&hole["height"])? * MIL,
                pose.angle(a + r["relativeAngle"].as_f64().unwrap_or_default()),
                kind,
                0.,
            )?;
            let name = if kind == "SLOT" { "SLOTS" } else { "DRILLS" };
            self.view.layers.get_mut(name).unwrap().push(Item {
                kind: if via { "via" } else { "pad" },
                paths: vec![p],
                plated: Some(plated),
                ..item.clone()
            })
        }
        let layers = if through {
            self.layers
                .keys()
                .copied()
                .filter(|n| *n <= 2 || *n >= 15)
                .collect()
        } else {
            vec![layer(&r["layerId"], pose)?]
        };
        for n in layers {
            if r["unusedInnerLayers"]
                .as_array()
                .is_some_and(|xs| xs.iter().any(|x| *x == n))
            {
                continue;
            }
            let spec = specs.get(&n).copied().unwrap_or(&base);
            let shape = |expand: f64| -> Result<Option<(Path, f64)>> {
                let kind = text(&spec["padType"])?;
                if kind == "POLYGON" {
                    if expand < 0. {
                        let path = native_path(&spec["path"], pose, 1.)?;
                        let [x, y, u, v] = super::paths::bounds([&path])?;
                        if (u - x).min(v - y) <= -2. * expand {
                            return Ok(None);
                        }
                    }
                    if expand < 0. || a != 0. {
                        return Err(Invalid(format!(
                            "Unsupported polygon offset or angle {key}"
                        )));
                    }
                    return Ok(Some((native_path(&spec["path"], pose, 1.)?, 2. * expand)));
                }
                let width = num(&spec["width"])? * MIL;
                let height = num(&spec["height"])? * MIL;
                let w = width + 2. * expand;
                let h = height + 2. * expand;
                if w.min(h) <= 0. {
                    return Ok(None);
                }
                let radius = if kind == "RECT" && !spec["radius"].is_null() {
                    let percent = num(&spec["radius"])?;
                    if !(0.0..=100.0).contains(&percent) {
                        return Err(Invalid(format!("Invalid pad corner percentage at {key}")));
                    }
                    width.min(height) * (percent / 200.)
                } else {
                    0.
                };
                Ok(Some((
                    aperture(xy, w, h, pose.angle(a), kind, (radius + expand).max(0.))?,
                    0.,
                )))
            };
            let (p, _) = shape(0.)?.ok_or_else(|| Invalid(format!("Invalid land {key}")))?;
            item.kind = if via { "via_land" } else { "pad_land" };
            // Native films flash mechanical lands before NPTH drilling.
            self.emit(
                n,
                Item {
                    paths: vec![p],
                    ..item.clone()
                },
            )?;
            if n > 2 {
                continue;
            }
            for (film, target) in [("Solder", n + 4), ("Paste", n + 6)] {
                if !self.layers.contains_key(&target) || through && film == "Paste" {
                    continue;
                }
                let side = if layer(&json!(n), pose)? == 1 {
                    "top"
                } else {
                    "bottom"
                };
                let rule = format!(
                    "{}{}Expan",
                    if via { "via" } else { "pad" },
                    if n == 1 { "Top" } else { "Bot" }
                );
                let name = film.to_uppercase();
                let expansion = r[format!("{side}{film}Expansion")]
                    .as_f64()
                    .or_else(|| self.rules.get(&name)?[&rule].as_f64());
                if let Some(e) = expansion {
                    if let Some((p, width)) = shape(e * MIL)? {
                        self.emit(
                            target,
                            Item {
                                kind: "opening",
                                paths: vec![p],
                                width,
                                ..item.clone()
                            },
                        )?
                    }
                } else {
                    self.view
                        .diagnostics
                        .push(format!("{key}: missing {name} expansion on {n}"))
                }
            }
        }
        Ok(())
    }
}

impl FabView {
    /// Local footprint artwork, without board-level paste or mask rules.
    pub fn from_footprint(project: &Project, uuid: &str) -> Result<Self> {
        let doc = project.document(uuid)?;
        if doc.document.kind.as_deref() != Some("FOOTPRINT") {
            return Err(Invalid("Expected a footprint".into()));
        }
        let mut b = Builder::default();
        for n in [1, 2, 3, 4, 9, 10, 11] {
            let key = KEYS[n as usize].to_owned();
            b.layers.insert(n, key.clone());
            b.view.layers.insert(key, vec![]);
        }
        for key in ["DRILLS", "SLOTS"] {
            b.view.layers.insert(key.into(), vec![]);
        }
        let pose = Pose::new(0., 0., 0., 1)?;
        for pad in doc.of("PAD")? {
            b.land(pad.id()?, &pad.body, pose, "", false)?;
        }
        for kind in [
            "POLY", "LINE", "ARC", "FILL", "ATTR", "STRING", "IMAGE", "TEARDROP",
        ] {
            for item in doc.of(kind)? {
                if matches!(item.body["layerId"].as_u64(), Some(5..=8)) {
                    continue;
                }
                b.draw(kind, item.id()?, &item.body, pose, "")?;
            }
        }
        for items in b.view.layers.values_mut() {
            items.sort_by(|a, b| (&a.source, a.kind).cmp(&(&b.source, b.kind)))
        }
        Ok(b.view)
    }
}
