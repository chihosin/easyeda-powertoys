//! Drilled copper from saved geometry. Require a complete stack and linked fills.
mod readback;
mod shape;
use crate::{
    Error::Invalid,
    Project, Result,
    pcb::{MIL, Pose},
    stackup::{Stackup, land_layers},
};
use geos::{Geom, Geometry as G};
use serde::Serialize;
use serde_json::{Value, json};
use shape::{XY, array, circle, line, number, union};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Pad,
    Via,
    Trace,
    Pour,
}
pub struct Feature {
    pub name: String,
    pub net: String,
    pub layer: u32,
    pub shape: G,
    pub kind: Kind,
}
pub struct Hole {
    pub name: String,
    pub net: String,
    pub shape: G,
    pub plated: bool,
}
pub struct CopperBoard {
    pub stack: Stackup,
    pub edge: G,
    pub holes: Vec<Hole>,
    pub conductors: Vec<Feature>,
}
#[derive(Serialize)]
pub struct Audit {
    pub disconnected: BTreeMap<String, Vec<Vec<String>>>,
    pub isolated_fills: Vec<(String, Vec<String>)>,
    pub shorts: Vec<(String, String)>,
}
fn cutout(row: &Value, pose: Pose) -> Result<G> {
    let mut p = &row["path"];
    if array(p)?.len() == 1 {
        p = &p[0]
    }
    if p[0] != "CIRCLE"
        || array(p)?.len() != 4
        || row["netName"].as_str().is_some_and(|s| !s.is_empty())
    {
        return Err(Invalid("Unsupported cutout".into()));
    }
    circle(
        pose.world(number(&p[1])?, number(&p[2])?),
        number(&p[3])? * MIL,
        96,
    )
}
fn bounds(g: &G) -> Result<[f64; 4]> {
    Ok([
        g.get_x_min()?,
        g.get_y_min()?,
        g.get_x_max()?,
        g.get_y_max()?,
    ])
}
fn overlap(a: [f64; 4], b: [f64; 4]) -> bool {
    a[0] <= b[2] && b[0] <= a[2] && a[1] <= b[3] && b[1] <= a[3]
}
impl Project {
    /// The optional argument is the unmodified getStackup() object, in mil.
    pub fn copper(&self, board: Option<&str>, native: Option<&Value>) -> Result<CopperBoard> {
        self.build_copper(board, native, None)
    }

    pub fn copper_from_report(&self, board: Option<&str>, evidence: &Value) -> Result<CopperBoard> {
        let report = evidence.get("report").unwrap_or(evidence);
        if report["board"] != self.board(board)?.title {
            return Err(Invalid("Wrong Board".into()));
        }
        self.build_copper(board, Some(&report["stackup"]), Some(report))
    }

    fn build_copper(
        &self,
        board: Option<&str>,
        native: Option<&Value>,
        report: Option<&Value>,
    ) -> Result<CopperBoard> {
        let stack = self.stackup(board, native)?;
        let ids = stack.layers();
        let pcb = self.pcb(board)?;
        let doc = self.pcb_document(board)?;
        let edge_rows = pcb
            .objects
            .iter()
            .filter(|o| o.source.r#type == "POLY" && o.layers == [11])
            .map(|o| &o.native["path"])
            .collect();
        let mut edge = shape::outline(edge_rows)?;
        let mut holes = vec![];
        let mut features = vec![];
        for part in &pcb.footprints {
            let pose = part.pose;
            let lib = self.typed(&part.footprint, "FOOTPRINT")?;
            for kind in ["VIA", "LINE", "ARC", "POUR", "FILL", "STRING", "POLY"] {
                for f in lib.of(kind)? {
                    if kind == "FILL" && f.body["layerId"] == 12 {
                        holes.push(Hole {
                            name: format!("{}.{}", part.reference, f.id()?),
                            net: String::new(),
                            shape: cutout(&f.body, pose)?,
                            plated: false,
                        });
                    } else if kind == "VIA" || ids.iter().any(|&id| f.body["layerId"] == id) {
                        return Err(f.error("Unsupported footprint copper"));
                    }
                }
            }
            for p in &part.pads {
                let name = format!("{}.{}", part.reference, p.pin);
                if let Some(h) = &p.hole {
                    holes.push(Hole {
                        name: name.clone(),
                        net: p.net.clone(),
                        plated: p.plated,
                        shape: shape::pad(
                            &h.kind,
                            [h.x_mm, h.y_mm],
                            h.width_mm,
                            h.height_mm,
                            h.angle_deg,
                        )?,
                    });
                    if !p.plated {
                        continue;
                    }
                }
                let mut specs = BTreeMap::new();
                for spec in array(&p.native["specialPad"])? {
                    let layer: u32 = serde_json::from_value(spec["startLayer"].clone())?;
                    let pos = ids
                        .iter()
                        .position(|&l| l == layer)
                        .ok_or_else(|| Invalid(format!("Unknown layer at {name}")))?;
                    let target = if pose.layer == 2 {
                        ids[ids.len() - pos - 1]
                    } else {
                        layer
                    };
                    if spec["endLayer"] != layer
                        || p.native["layerId"] != 12
                        || specs.insert(target, &spec["pad"]).is_some()
                    {
                        return Err(Invalid(format!("Unsupported pad span {name}")));
                    }
                }
                for &layer in &p.layers {
                    let spec = specs
                        .get(&layer)
                        .copied()
                        .unwrap_or(&p.native["defaultPad"]);
                    if spec["padType"] == "POLYGON" && number(&p.native["padAngle"])? != 0. {
                        return Err(Invalid(format!("Rotated custom pad {name}")));
                    }
                    let shape = shape::land(spec, pose, [p.x_mm, p.y_mm], p.angle_deg)?;
                    features.push(Feature {
                        name: name.clone(),
                        net: p.net.clone(),
                        shape,
                        kind: Kind::Pad,
                        layer,
                    });
                }
            }
        }
        let mut fills = if let Some(report) = report {
            readback::verify(&pcb, report, ids)?
        } else {
            let mut fills = BTreeMap::new();
            for f in doc.of("POURED")? {
                let [_, id] = f.key()?;
                fills.insert(id, f.body["pourFill"].clone());
            }
            fills
        };
        for o in &pcb.objects {
            let row = &o.native;
            let name = o.source.id.clone().unwrap_or_default();
            let net = o.net.clone().unwrap_or_default();
            let layer = o.layers[0];
            let at = |x: &str, y: &str| -> Result<XY> {
                Ok([number(&row[x])? * MIL, -number(&row[y])? * MIL])
            };
            let kind = o.source.r#type.as_str();
            if matches!(kind, "LINE" | "ARC") && !ids.contains(&layer) && !net.is_empty() {
                return Err(Invalid(format!("Route on disabled copper layer {name}")));
            }
            match kind {
                "LINE" | "ARC" if ids.contains(&layer) => {
                    let width = number(&row["width"])? * MIL;
                    if width <= 0. || net.is_empty() {
                        return Err(Invalid(format!("Invalid trace {name}")));
                    }
                    let points = if kind == "LINE" {
                        vec![at("startX", "startY")?, at("endX", "endY")?]
                    } else {
                        if row["arcType"] != "DOT" {
                            return Err(Invalid(format!("Unknown arc {name}")));
                        }
                        shape::path(
                            &json!([
                                row["startX"],
                                row["startY"],
                                "ARC",
                                row["angle"],
                                row["endX"],
                                row["endY"]
                            ]),
                            MIL,
                        )?
                    };
                    for (i, pts) in points.windows(2).enumerate() {
                        if pts[0] == pts[1] {
                            return Err(Invalid(format!("Zero length {name}")));
                        }
                        let tag = if kind == "ARC" {
                            format!("{name}/{i}")
                        } else {
                            name.clone()
                        };
                        features.push(Feature {
                            name: tag,
                            net: net.clone(),
                            kind: Kind::Trace,
                            layer,
                            shape: line(pts)?.buffer(width / 2., 32)?,
                        });
                    }
                }
                "VIA" => {
                    let center = at("centerX", "centerY")?;
                    let drill = number(&row["holeDiameter"])? * MIL;
                    let pad = number(&row["viaDiameter"])? * MIL;
                    if pad <= drill || net.is_empty() {
                        return Err(Invalid(format!("Invalid via {name}")));
                    }
                    holes.push(Hole {
                        name: name.clone(),
                        net: net.clone(),
                        plated: true,
                        shape: circle(center, drill / 2., 32)?,
                    });
                    for layer in land_layers(row, ids)? {
                        features.push(Feature {
                            name: name.clone(),
                            net: net.clone(),
                            layer,
                            kind: Kind::Via,
                            shape: circle(center, pad / 2., 32)?,
                        });
                    }
                }
                "PAD" => {
                    let spec = &row["hole"];
                    let angle = number(&row["padAngle"])? + number(&row["relativeAngle"])?;
                    let [x, y] = at("centerX", "centerY")?;
                    let center = [
                        x + number(&row["padOffsetX"])? * MIL,
                        y - number(&row["padOffsetY"])? * MIL,
                    ];
                    let shape = shape::pad(
                        spec["holeType"].as_str().unwrap_or(""),
                        center,
                        number(&spec["width"])? * MIL,
                        number(&spec["height"])? * MIL,
                        angle,
                    )?;
                    holes.push(Hole {
                        name,
                        net,
                        plated: false,
                        shape,
                    });
                }
                "POUR" => {
                    let fill = fills
                        .remove(&name)
                        .ok_or_else(|| Invalid(format!("Missing POURED for {name}")))?;
                    if row["pourType"]["pourType"] != "SOLID" || !ids.contains(&layer) {
                        return Err(Invalid(format!("Unsupported pour {name}")));
                    }
                    let shape = shape::poured(&fill, number(&row["pourType"]["fineness"])? * MIL)?;
                    if !edge.buffer(0.01, 16)?.covers(&shape)? {
                        return Err(Invalid(format!("Fill outside board {name}")));
                    }
                    features.push(Feature {
                        name,
                        net,
                        layer,
                        shape,
                        kind: Kind::Pour,
                    });
                }
                "FILL" if layer == 12 => {
                    edge = edge.difference(&cutout(row, Pose::new(0., 0., 0., 1)?)?)?
                }
                "FILL" | "POLY" | "STRING" if ids.contains(&layer) => {
                    return Err(Invalid(format!("Unsupported copper {name}")));
                }
                "LINE" | "ARC" if layer == 11 => {
                    return Err(Invalid(format!("Non-POLY edge {name}")));
                }
                _ => (),
            }
        }
        CopperBoard::drill(stack, edge, holes, features)
    }
}

impl CopperBoard {
    pub fn drill(
        stack: Stackup,
        edge: G,
        holes: Vec<Hole>,
        features: Vec<Feature>,
    ) -> Result<Self> {
        let mut conductors = vec![];
        let limits = holes
            .iter()
            .map(|h| bounds(&h.shape))
            .collect::<Result<Vec<_>>>()?;
        for item in features {
            if !stack.layers().contains(&item.layer)
                || !item.shape.is_valid()?
                || item.shape.is_empty()?
            {
                return Err(Invalid(format!("Invalid geometry {}", item.name)));
            }
            let mut shape = if edge.covers(&item.shape)? {
                item.shape
            } else {
                edge.intersection(&item.shape)?
            };
            let mut hits = vec![];
            let mut covered = false;
            let bbox = bounds(&shape)?;
            for (hole, &limit) in holes.iter().zip(&limits) {
                if overlap(bbox, limit) && shape.intersects(&hole.shape)? {
                    covered |= hole.plated && hole.net == item.net && hole.shape.covers(&shape)?;
                    hits.push(Clone::clone(&hole.shape));
                }
            }
            if !hits.is_empty() {
                shape = shape.difference(&union(hits)?)?;
            }
            let count = conductors.len();
            for n in 0..shape.get_num_geometries()? {
                let part = shape.get_geometry_n(n)?;
                if part.area()? > 0. {
                    conductors.push(Feature {
                        name: item.name.clone(),
                        net: item.net.clone(),
                        kind: item.kind,
                        layer: item.layer,
                        shape: part.clone()?,
                    });
                }
            }
            if conductors.len() == count && !(covered && item.kind == Kind::Trace) {
                return Err(Invalid(format!("No remaining copper {}", item.name)));
            }
        }
        Ok(Self {
            stack,
            edge,
            holes,
            conductors,
        })
    }

    pub fn metal(&self, layer: u32, net: Option<&str>) -> Result<G> {
        if !self.stack.layers().contains(&layer) {
            return Err(Invalid(format!("Unknown layer {layer}")));
        }
        union(
            self.conductors
                .iter()
                .filter(|f| f.layer == layer && net.is_none_or(|s| s == f.net))
                .map(|f| Clone::clone(&f.shape))
                .collect(),
        )
    }
    pub fn reference_gap(&self, signal: u32, reference: u32, net: &str) -> Result<G> {
        if signal == reference || !self.stack.layers().contains(&signal) || net.is_empty() {
            return Err(Invalid("Invalid reference layer".into()));
        }
        let traces = union(
            self.conductors
                .iter()
                .filter(|f| f.layer == signal && f.net != net && f.kind == Kind::Trace)
                .map(|f| Clone::clone(&f.shape))
                .collect(),
        )?;
        Ok(traces.difference(&self.metal(reference, Some(net))?)?)
    }

    pub fn audit(&self) -> Result<Audit> {
        let parts = &self.conductors;
        let mut parent: Vec<_> = (0..parts.len()).collect();
        let mut shorts = vec![];
        let limits = parts
            .iter()
            .map(|f| bounds(&f.shape))
            .collect::<Result<Vec<_>>>()?;
        for (i, a) in parts.iter().enumerate() {
            for (j, b) in parts.iter().enumerate().skip(i + 1) {
                if a.layer != b.layer
                    || !overlap(limits[i], limits[j])
                    || !a.shape.intersects(&b.shape)?
                {
                    continue;
                }
                if a.net != b.net || a.net.is_empty() {
                    shorts.push((a.name.clone(), b.name.clone()));
                } else {
                    let common = a.shape.intersection(&b.shape)?;
                    if common.area()? > 0. || common.length()? > 1e-8 {
                        join(&mut parent, i, j);
                    }
                }
            }
        }
        for (i, hole) in self.holes.iter().enumerate() {
            if !hole.plated {
                continue;
            }
            if !self.edge.covers(&hole.shape)? {
                return Err(Invalid(format!("Plated hole outside board {}", hole.name)));
            }
            for (j, other) in self.holes.iter().enumerate() {
                if i != j && hole.shape.intersects(&other.shape)? {
                    return Err(Invalid(format!("Interrupted wall {}", hole.name)));
                }
            }
            let mut linked = vec![];
            let mut layers = BTreeSet::new();
            let bbox = bounds(&hole.shape)?;
            let boundary = hole.shape.boundary()?;
            for (j, f) in parts.iter().enumerate() {
                if !overlap(bbox, limits[j])
                    || !hole.shape.intersects(&f.shape)?
                    || f.shape.intersection(&boundary)?.length()? < 1e-8
                {
                    continue;
                }
                if hole.net != f.net {
                    shorts.push((hole.name.clone(), f.name.clone()));
                } else {
                    linked.push(j);
                    layers.insert(f.layer);
                }
            }
            if !layers.contains(&1) || !layers.contains(&2) {
                return Err(Invalid(format!("Incomplete plated wall {}", hole.name)));
            }
            for &j in &linked[1..] {
                join(&mut parent, linked[0], j);
            }
        }
        let mut by_net: BTreeMap<String, BTreeMap<usize, Vec<&Feature>>> = BTreeMap::new();
        for (i, part) in parts.iter().enumerate().filter(|(_, f)| !f.net.is_empty()) {
            by_net
                .entry(part.net.clone())
                .or_default()
                .entry(root(&mut parent, i))
                .or_default()
                .push(part);
        }
        let mut disconnected = BTreeMap::new();
        let mut isolated_fills = vec![];
        for (net, groups) in by_net {
            let mut entries = vec![];
            for group in groups.values() {
                let names: Vec<_> = group.iter().map(|f| f.name.clone()).collect();
                if group.iter().all(|f| f.kind == Kind::Pour) {
                    isolated_fills.push((net.clone(), names.clone()));
                }
                entries.push(names);
            }
            if entries.len() > 1 {
                disconnected.insert(net, entries);
            }
        }
        Ok(Audit {
            disconnected,
            isolated_fills,
            shorts,
        })
    }
}
fn root(parent: &mut [usize], mut i: usize) -> usize {
    while parent[i] != i {
        parent[i] = parent[parent[i]];
        i = parent[i];
    }
    i
}
fn join(parent: &mut [usize], a: usize, b: usize) {
    let (a, b) = (root(parent, a), root(parent, b));
    parent[a] = b;
}
