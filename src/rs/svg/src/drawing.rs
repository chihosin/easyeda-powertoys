//! Saved sheet and local library plots, with bounds in SVG user coordinates.
mod assets;
mod table;
use super::{Options, esc, f, write_svg_board};
use easyeda_powertoys_core::{DocumentView, Error::Invalid, Item, Project, Result};
use easyeda_powertoys_fab::{FabView, paths::bounds};
use serde_json::{Value, json};
use std::collections::BTreeMap;
pub struct Drawing {
    pub svg: String,
    pub layout: Value,
}
type Point = [f64; 2];
fn num(v: &Value) -> Result<f64> {
    v.as_f64()
        .filter(|n| n.is_finite())
        .ok_or_else(|| Invalid(format!("Invalid coordinate {v}")))
}
fn optional(v: &Value, default: f64) -> Result<f64> {
    if v.is_null() { Ok(default) } else { num(v) }
}
fn axis(body: &Value) -> Result<f64> {
    match body.get("yAxisDirection").and_then(Value::as_str) {
        None | Some("down") => Ok(-1.),
        Some("up") => Ok(1.),
        _ => Err(Invalid("Invalid drawing axis".into())),
    }
}
fn coords(p: &[f64]) -> String {
    p.iter().copied().map(f).collect::<Vec<_>>().join(" ")
}
fn bbox(points: &[Point], margin: f64) -> [f64; 4] {
    let [mut x, mut y] = points.first().copied().unwrap_or_default();
    let (mut w, mut h) = (x, y);
    for &[a, b] in points {
        x = x.min(a);
        y = y.min(b);
        w = w.max(a);
        h = h.max(b);
    }
    [
        x - margin,
        y - margin,
        w - x + 2. * margin,
        h - y + 2. * margin,
    ]
}
#[derive(Default, Copy, Clone)]
struct Pose {
    x: f64,
    y: f64,
    rotation: f64,
    mirror: bool,
}
impl Pose {
    fn point(self, x: f64, y: f64) -> Point {
        let x = if self.mirror { -x } else { x };
        let (s, c) = self.rotation.to_radians().sin_cos();
        [self.x + x * c - y * s, -self.y - x * s - y * c]
    }
}
fn arc(start: Point, middle: Point, end: Point) -> Result<String> {
    let [a, b] = [middle[0] - start[0], middle[1] - start[1]];
    let [c, d] = [end[0] - start[0], end[1] - start[1]];
    let cross = a * d - b * c;
    if cross == 0. {
        return Err(Invalid("Collinear schematic arc".into()));
    }
    let radius = f(a.hypot(b) * c.hypot(d) * (a - c).hypot(b - d) / (2. * cross.abs()));
    Ok(format!(
        "A {radius} {radius} 0 {} {} {}",
        u8::from(a * (a - c) + b * (b - d) < 0.),
        u8::from(cross > 0.),
        coords(&end)
    ))
}
fn label(key: &str) -> bool {
    matches!(
        key,
        "Designator"
            | "Value"
            | "Name"
            | "NET"
            | "_NETLABEL_"
            | "Pin Name"
            | "Pin Number"
            | "Title"
            | "Rev"
            | "Revision"
            | "CompanyName"
            | "Comp"
            | "Date"
            | "SheetNumber"
            | "SheetTotal"
            | "DocumentNumber"
            | "DrawnBy"
            | "CheckedBy"
            | "ApprovedBy"
            | "File"
            | "Sheet"
            | "Size"
            | "Id"
            | "Type"
            | "Comment1"
            | "Comment2"
            | "Comment3"
            | "Comment4"
    )
}
#[derive(Default)]
struct Plot<'a> {
    project: Option<&'a Project>,
    elements: Vec<String>,
    points: Vec<Point>,
    labels: Vec<Value>,
    pins: Vec<Value>,
    components: Vec<Value>,
    warnings: Vec<String>,
}
impl Plot<'_> {
    fn text(&mut self, row: &Item, pose: Pose, replacement: Option<&String>) -> Result<()> {
        let body = &row.body;
        let mut text = body["value"].as_str().unwrap_or("").to_owned();
        if row.source.r#type == "ATTR" {
            let key = body["key"].as_str().unwrap_or("");
            if !label(key) {
                return Ok(());
            }
            if body["valueVisible"] != true {
                text.clear()
            }
            if body["keyVisible"] == true {
                text = if text.is_empty() {
                    key.into()
                } else {
                    format!("{key}: {text}")
                }
            }
            if body["keyVisible"] != true && body["valueVisible"] != true {
                return Ok(());
            }
        }
        let text = replacement.unwrap_or(&text);
        if text.is_empty() || body["x"].is_null() || body["y"].is_null() {
            return Ok(());
        }
        let [x, y] = pose.point(num(&body["x"])?, num(&body["y"])? * axis(body)?);
        let size = optional(&body["fontSize"], 5.)? * 1.3;
        if size <= 0. {
            return Err(Invalid("Invalid text size".into()));
        }
        let (align, vertical) = body["align"]
            .as_str()
            .and_then(|s| s.split_once('_'))
            .unwrap_or(("LEFT", "BOTTOM"));
        let mut anchor = match align {
            "LEFT" => "start",
            "CENTER" => "middle",
            "RIGHT" => "end",
            _ => return Err(Invalid("Invalid text anchor".into())),
        };
        let rotation = optional(&body["rotation"], 0.)?;
        let mut angle =
            (pose.rotation + if pose.mirror { -rotation } else { rotation }).rem_euclid(360.);
        let flip = angle > 90. && angle <= 270.;
        if flip {
            angle -= 180.
        }
        if flip != pose.mirror {
            anchor = match anchor {
                "start" => "end",
                "end" => "start",
                _ => "middle",
            }
        }
        let baseline = match vertical {
            "TOP" => 0.85,
            "MIDDLE" => 0.35,
            "BOTTOM" => -0.2,
            _ => 0.,
        };
        for (i, line) in text.split('\n').enumerate() {
            let offset = (baseline + 1.2 * i as f64) * size;
            let width = line.chars().count().max(1) as f64 * size;
            let left = match anchor {
                "start" => 0.,
                "middle" => -0.5,
                _ => -1.,
            } * width;
            let origin = Pose {
                x,
                y: -y,
                rotation: angle,
                mirror: false,
            };
            let mut corners = vec![];
            for a in [left, left + width] {
                for b in [offset - size, offset + 0.25 * size] {
                    corners.push(origin.point(a, -b));
                }
            }
            self.points.extend_from_slice(&corners);
            self.labels
                .push(json!({"source":row.source,"text":line,"bbox":bbox(&corners,0.)}));
            let mut style = String::new();
            for (key, attr) in [
                ("fontWeight", r#" font-weight="bold""#),
                ("italic", r#" font-style="italic""#),
                ("underline", r#" text-decoration="underline""#),
            ] {
                if body[key] == true {
                    style.push_str(attr)
                }
            }
            self.elements.push(format!(r##"<text transform="translate({}) rotate({})" y="{}" font-size="{}" text-anchor="{anchor}" stroke="white" stroke-width="0.8" paint-order="stroke" fill="#171b20"{style}>{}</text>"##,coords(&[x,y]),f(-angle),f(offset),f(size),esc(line)));
        }
        Ok(())
    }

    fn draw(
        &mut self,
        items: &[Item],
        pose: Pose,
        part: Option<&str>,
        owner: Option<&str>,
        replacements: &BTreeMap<(String, u32), String>,
        values: Option<&BTreeMap<&str, &str>>,
    ) -> Result<()> {
        for row in items {
            let r = &row.body;
            if let Some(part) = part
                && r["partId"]
                    .as_str()
                    .is_some_and(|id| !id.is_empty() && id != part)
            {
                continue;
            }
            let kind = row.source.r#type.as_str();
            let xy = |x: &str, y: &str| -> Result<Point> {
                Ok(pose.point(num(&r[x])?, num(&r[y])? * axis(r)?))
            };
            let fill = if r["fillStyle"] == "SOLID" {
                "#24282c"
            } else {
                "none"
            };
            let width = f(match optional(&r["strokeWidth"], 1.)? {
                0. => 1.,
                w => w,
            });
            let path = match kind {
                "TEXT" | "ATTR" => {
                    if kind == "ATTR"
                        && owner.is_some()
                        && !matches!(r["key"].as_str(), Some("Pin Name" | "Pin Number"))
                    {
                        continue;
                    }
                    self.text(
                        row,
                        pose,
                        replacements.get(&(row.source.path.clone(), row.source.line)),
                    )?;
                    continue;
                }
                "PIN" => {
                    let (x, y) = (num(&r["x"])?, num(&r["y"])? * axis(r)?);
                    let (s, c) = optional(&r["rotation"], 0.)?.to_radians().sin_cos();
                    let len = optional(&r["length"], 0.)?;
                    let start = pose.point(x, y);
                    let end = pose.point(x + c * len, y + s * len);
                    self.pins
                        .push(json!({"point":start,"owner":owner,"source":row.source}));
                    self.points.extend([start, end]);
                    if r["display"] == false {
                        continue;
                    }
                    format!("M {} L {}", coords(&start), coords(&end))
                }
                "LINE" | "ARC" => {
                    let start = xy("startX", "startY")?;
                    let end = xy("endX", "endY")?;
                    self.points.extend([start, end]);
                    let cmd = if kind == "ARC" {
                        let middle = xy("referX", "referY")?;
                        self.points.push(middle);
                        arc(start, middle, end)?
                    } else {
                        format!("L {}", coords(&end))
                    };
                    format!("M {} {cmd}", coords(&start))
                }
                "RECT" | "POLY" => {
                    let sign = axis(r)?;
                    let points = if kind == "RECT" {
                        let (u, v, w, t) = (
                            num(&r["dotX1"])?,
                            num(&r["dotY1"])?,
                            num(&r["dotX2"])?,
                            num(&r["dotY2"])?,
                        );
                        if optional(&r["rotation"], 0.)? != 0. {
                            return Err(Invalid("Unsupported rotated rectangle".into()));
                        }
                        vec![[u, v], [w, v], [w, t], [u, t]]
                    } else {
                        r["points"]
                            .as_array()
                            .ok_or_else(|| Invalid("Empty polyline".into()))?
                            .iter()
                            .map(|p| Ok([num(&p["x"])?, num(&p["y"])?]))
                            .collect::<Result<Vec<_>>>()?
                    };
                    if points.is_empty() {
                        return Err(Invalid("Empty polyline".into()));
                    }
                    let pts = points
                        .into_iter()
                        .map(|[x, y]| pose.point(x, y * sign))
                        .collect::<Vec<_>>();
                    self.points.extend_from_slice(&pts);
                    format!(
                        "M {}{}",
                        pts.iter()
                            .map(|p| coords(p))
                            .collect::<Vec<_>>()
                            .join(" L "),
                        if kind == "RECT" || r["closed"] == true {
                            " Z"
                        } else {
                            ""
                        }
                    )
                }
                "TABLE" => {
                    table::draw(self, row, pose, values)?;
                    continue;
                }
                "OBJ" => {
                    let Some((frame, art)) =
                        assets::embedded_art(self.project, r["content"].as_str())?
                    else {
                        self.warnings
                            .push(format!("{}: unsupported OBJ", row.source.document));
                        continue;
                    };
                    let [x, y] = xy("startX", "startY")?;
                    let (w, h) = (num(&r["width"])?, num(&r["height"])?);
                    if w <= 0. || h <= 0. {
                        return Err(Invalid("Invalid artwork dimensions".into()));
                    }
                    let angle = optional(&r["rotation"], 0.)?;
                    let angle = pose.rotation + if pose.mirror { -angle } else { angle };
                    let local = Pose {
                        x,
                        y: -y,
                        rotation: angle,
                        mirror: pose.mirror,
                    };
                    for u in [0., w] {
                        for v in [0., -h] {
                            self.points.push(local.point(u, v));
                        }
                    }
                    let sign = if pose.mirror { -1 } else { 1 };
                    let mirror = if r["isMirror"] == true {
                        format!(" translate({} 0) scale(-1 1)", f(w))
                    } else {
                        String::new()
                    };
                    self.elements.push(format!(r#"<g transform="translate({}) rotate({}) scale({sign} 1){mirror}" stroke="none"><svg viewBox="{frame}" width="{}" height="{}" preserveAspectRatio="none">{art}</svg></g>"#,coords(&[x,y]),f(-angle),f(w),f(h)));
                    continue;
                }
                "ELLIPSE" => {
                    let [x, y] = xy("centerX", "centerY")?;
                    let rx = num(&r["radiusX"])?.abs();
                    let ry = num(&r["radiusY"])?.abs();
                    if rx == 0. || ry == 0. {
                        return Err(Invalid("Degenerate ellipse".into()));
                    }
                    let angle = optional(&r["rotation"], 0.)?;
                    let angle = pose.rotation + if pose.mirror { -angle } else { angle };
                    let (s, c) = angle.to_radians().sin_cos();
                    let (w, h) = ((rx * c).hypot(ry * s), (rx * s).hypot(ry * c));
                    self.points.extend([[x - w, y - h], [x + w, y + h]]);
                    self.elements.push(format!(r#"<ellipse transform="translate({}) rotate({})" rx="{}" ry="{}" fill="{fill}" stroke-width="{width}"/>"#,coords(&[x,y]),f(-angle),f(rx),f(ry)));
                    continue;
                }
                "CIRCLE" => {
                    let [x, y] = xy("centerX", "centerY")?;
                    let radius = num(&r["radius"])?;
                    self.points
                        .extend([[x - radius, y - radius], [x + radius, y + radius]]);
                    self.elements.push(format!(
                        r#"<circle cx="{}" cy="{}" r="{}" fill="{fill}" stroke-width="{width}"/>"#,
                        f(x),
                        f(y),
                        f(radius)
                    ));
                    continue;
                }
                "DOCHEAD" | "META" | "CANVAS" | "PART" | "ELE_PLACEHOLDER" | "WIRE"
                | "COMPONENT" => continue,
                _ => {
                    self.warnings
                        .push(format!("{}: unsupported {kind}", row.source.document));
                    continue;
                }
            };
            let dash = if r["strokeStyle"].is_null() || r["strokeStyle"] == "SOLID" {
                ""
            } else {
                r#" stroke-dasharray="4 2""#
            };
            self.elements.push(format!(
                r#"<path d="{path}" fill="{fill}" stroke-width="{width}"{dash}/>"#
            ));
        }
        Ok(())
    }
    fn finish(mut self, uid: &str) -> Drawing {
        if self.points.is_empty() {
            self.warnings.push(format!("{uid}: no drawable geometry"))
        }
        self.warnings.sort();
        self.warnings.dedup();
        let frame = bbox(&self.points, 10.);
        let svg = format!(
            r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="{}" width="{}" height="{}" stroke="#171b20" fill="none" font-family="sans-serif" stroke-linejoin="round" stroke-linecap="round">
{}
</svg>
"##,
            coords(&frame),
            f(frame[2] * 2.),
            f(frame[3] * 2.),
            self.elements.join("\n")
        );
        Drawing {
            svg,
            layout: json!({"document":uid,"viewBox":frame,"coordinates":"0.01 inch, SVG, Y down","components":self.components,"pins":self.pins,"texts":self.labels,"diagnostics":self.warnings}),
        }
    }
}

pub fn draw_symbol(doc: DocumentView<'_>, part: &str) -> Result<Drawing> {
    draw_symbol_in(None, doc, part)
}

pub fn draw_symbol_in(
    project: Option<&Project>,
    doc: DocumentView<'_>,
    part: &str,
) -> Result<Drawing> {
    if doc.document.kind.as_deref() != Some("SYMBOL")
        || !doc
            .of("PART")?
            .iter()
            .any(|x| x.source.id.as_deref() == Some(part))
    {
        return Err(Invalid("Expected a symbol part".into()));
    }
    let mut plot = Plot {
        project,
        ..Default::default()
    };
    plot.draw(
        &doc.items()?,
        Pose::default(),
        Some(part),
        None,
        &BTreeMap::new(),
        None,
    )?;
    Ok(plot.finish(&doc.document.uuid))
}

pub fn draw_page(
    project: &Project,
    instance: &str,
    references: &BTreeMap<String, String>,
    texts: &BTreeMap<u32, String>,
) -> Result<Drawing> {
    let uid = instance
        .rsplit_once("_$")
        .ok_or_else(|| Invalid("Invalid sheet instance".into()))?
        .1;
    let doc = project.document(uid)?;
    if doc.document.kind.as_deref() != Some("SCH_PAGE") {
        return Err(Invalid("Expected sheet".into()));
    }
    let mut rows = doc.items()?;
    let mut replacements = texts
        .iter()
        .map(|(n, s)| ((doc.document.path.clone(), *n), s.clone()))
        .collect::<BTreeMap<_, _>>();
    let mut attrs = BTreeMap::new();
    let key = |item: &Item| {
        (
            item.body["parentId"].as_str().unwrap_or("").to_string(),
            item.body["key"].as_str().unwrap_or("").to_string(),
        )
    };
    let mut overrides = BTreeMap::new();
    if let Ok(overlay) = project.document(instance) {
        for attr in overlay.of("ATTR")? {
            overrides.insert(key(&attr), attr);
        }
    }
    for row in &mut rows {
        if row.source.r#type == "ATTR" {
            let k = key(row);
            if let Some(rev) = overrides.remove(&k) {
                *row = rev
            }
            attrs.insert(k, row.clone());
        }
    }
    for (k, row) in overrides {
        rows.push(row.clone());
        attrs.insert(k, row);
    }
    let mut plot = Plot {
        project: Some(project),
        ..Default::default()
    };
    for row in doc.of("COMPONENT")? {
        let id = row.id()?;
        let field = |k: &str| attrs.get(&(id.to_owned(), k.to_owned()));
        let symbol = field("Symbol")
            .and_then(|r| r.body["value"].as_str())
            .ok_or_else(|| Invalid("Missing symbol".into()))?;
        let lib = project.local_document(symbol, &row.source.path, "SYMBOL")?;
        let parts = lib.of("PART")?;
        let part = match row.body["partId"].as_str().filter(|v| !v.is_empty()) {
            Some(p) => p,
            None if parts.len() == 1 => parts[0].id()?,
            _ => return Err(Invalid("Missing symbol part".into())),
        };
        let start = plot.points.len();
        let body = &row.body;
        let pose = Pose {
            x: num(&body["x"])?,
            y: num(&body["y"])? * axis(body)?,
            rotation: num(&body["rotation"])?,
            mirror: body["isMirror"] == true,
        };
        let items = lib.items()?;
        let fields = if items.iter().any(|item| item.source.r#type == "TABLE") {
            Some(
                attrs
                    .iter()
                    .filter(|((k, _), _)| k == id)
                    .filter_map(|((_, k), a)| Some((k.as_str(), a.body["value"].as_str()?)))
                    .collect::<BTreeMap<_, _>>(),
            )
        } else {
            None
        };
        plot.draw(
            &items,
            pose,
            Some(part),
            Some(id),
            &BTreeMap::new(),
            fields.as_ref(),
        )?;
        let reference = references
            .get(id)
            .map(String::as_str)
            .or_else(|| field("Designator")?.body["value"].as_str());
        if let (Some(reference), Some(attr)) = (reference, field("Designator")) {
            replacements.insert(
                (attr.source.path.clone(), attr.source.line),
                reference.to_owned(),
            );
        }
        let anchor = [pose.point(0., 0.)];
        let bounds = if plot.points.len() == start {
            &anchor[..]
        } else {
            &plot.points[start..]
        };
        plot.components.push(json!({"source":row.source,"ref":reference,"symbol":symbol,"part":part,"bbox":bbox(bounds,1.)}));
    }
    plot.draw(&rows, Pose::default(), None, None, &replacements, None)?;
    let mut result = plot.finish(uid);
    result.layout["instance"] = json!(instance);
    Ok(result)
}

pub fn draw_footprint(project: &Project, uuid: &str) -> Result<String> {
    let view = FabView::from_footprint(project, uuid)?;
    let layers = [
        "BOTTOM",
        "TOP",
        "BOT_SILK",
        "TOP_SILK",
        "BOT_ASSEMBLY",
        "TOP_ASSEMBLY",
        "DRILLS",
        "SLOTS",
    ]
    .into_iter()
    .filter(|k| view.layers.get(*k).is_some_and(|rows| !rows.is_empty()))
    .map(str::to_owned)
    .collect::<Vec<_>>();
    let frame = bounds(
        layers
            .iter()
            .flat_map(|k| &view.layers[k])
            .flat_map(|i| &i.paths),
    )?;
    write_svg_board(
        &view,
        &layers,
        &Options {
            frame_mm: Some(frame),
            scale: 40.,
            size_unit: "px".into(),
            margin_mm: 1.,
            clip_to_outline: false,
            ..Options::default()
        },
    )
}
