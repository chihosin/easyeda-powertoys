//! SVG fabrication views in mm, preserving profile arcs, local source IDs and film polarity.
pub mod illustration;
use easyeda_powertoys_core::{Error::Invalid, Result};
use easyeda_powertoys_fab::{
    FabView, Item,
    paths::{Path, bounds},
};
use serde::Deserialize;
use std::collections::BTreeMap;
#[derive(Deserialize, Default, Clone)]
#[serde(deny_unknown_fields)]
pub struct Style {
    pub color: Option<String>,
    pub opacity: Option<f64>,
}
#[derive(Deserialize, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct Options {
    pub mirror: bool,
    pub scale: f64,
    pub size_unit: String,
    pub margin_mm: f64,
    pub clip_to_outline: bool,
    pub clip_holes_from_copper: bool,
    pub styles: BTreeMap<String, Style>,
    pub include_metadata: bool,
    pub frame_mm: Option<[f64; 4]>,
}
impl Default for Options {
    fn default() -> Self {
        Self {
            mirror: false,
            scale: 1.,
            size_unit: "mm".into(),
            margin_mm: 0.,
            clip_to_outline: true,
            clip_holes_from_copper: true,
            styles: BTreeMap::new(),
            include_metadata: true,
            frame_mm: None,
        }
    }
}
fn color(key: &str) -> &'static str {
    match key {
        "BOARD_SUBSTRATE" => "#16382f",
        "BOARD_OUTLINE" => "#293b42",
        "DRILLS" | "SLOTS" => "#faf8f0",
        "TOP" => "#ffb969",
        "BOTTOM" => "#c7a077",
        "TOP_SILK" | "BOT_SILK" => "#fffdec",
        "TOP_ASSEMBLY" | "BOT_ASSEMBLY" => "#49ddd9",
        "SOLDERMASK_FILM_TOP" | "SOLDERMASK_FILM_BOTTOM" => "#106249",
        _ => "#cf763f",
    }
}
fn film(key: &str) -> Option<&'static str> {
    match key {
        "SOLDERMASK_FILM_TOP" => Some("TOP_SOLDER_MASK"),
        "SOLDERMASK_FILM_BOTTOM" => Some("BOT_SOLDER_MASK"),
        _ => None,
    }
}
fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#x27;")
}
fn f(v: f64) -> String {
    if v.abs() < 0.0000005 {
        return "0".into();
    }
    format!("{v:.6}")
        .trim_end_matches('0')
        .trim_end_matches('.')
        .into()
}
fn path<'a>(
    paths: impl IntoIterator<Item = &'a Path>,
    [ox, oy]: [f64; 2],
    closed: bool,
) -> Result<String> {
    let mut parts = Vec::new();
    for p in paths {
        let start = p.first().ok_or_else(|| Invalid("Empty path".into()))?;
        parts.push(format!("M {} {}", f(start.x - ox), f(start.y - oy)));
        for pair in p.windows(2) {
            let end = pair[1];
            if end.angle != 0. {
                let radius = f(end.arc(pair[0])[2]);
                parts.push(format!(
                    "A {radius} {radius} 0 {} {}",
                    u8::from(end.angle.abs() > 180.),
                    u8::from(end.angle < 0.)
                ))
            } else {
                parts.push("L".into())
            }
            parts.push(format!("{} {}", f(end.x - ox), f(end.y - oy)))
        }
        if closed {
            parts.push("Z".into())
        }
    }
    Ok(parts.join(" "))
}
fn draw(item: &Item, origin: [f64; 2], color: &str, meta: bool) -> Result<String> {
    let mut attrs = String::new();
    if meta {
        for (k, v) in [
            ("source", item.source.as_str()),
            ("kind", item.kind),
            ("net", &item.net),
            ("pin", &item.pin),
            ("label", &item.label),
        ] {
            if !v.is_empty() {
                attrs.push_str(&format!(r#" data-{k}="{}""#, esc(v)))
            }
        }
        if let Some(plated) = item.plated {
            attrs.push_str(&format!(r#" data-plated="{plated}""#))
        }
    }
    let d = path(&item.paths, origin, item.fill)?;
    Ok(format!(
        r#"<path{attrs} d="{d}" fill="{}" stroke="{}" stroke-width="{}"/>"#,
        if item.fill { color } else { "none" },
        if item.width > 0. { color } else { "none" },
        f(item.width)
    ))
}
pub fn write_svg_board(view: &FabView, layers: &[String], options: &Options) -> Result<String> {
    write_svg_assembly(view, layers, options, &BTreeMap::new(), false)
}

pub fn write_svg_assembly(
    view: &FabView,
    layers: &[String],
    options: &Options,
    projections: &BTreeMap<String, illustration::Projection<'_>>,
    isolated: bool,
) -> Result<String> {
    let layer = |k: &str| {
        view.layers
            .get(k)
            .ok_or_else(|| Invalid(format!("Missing layer {k}")))
    };
    let o = options;
    if layers.is_empty()
        || layers
            .iter()
            .enumerate()
            .any(|(i, k)| layers[..i].contains(k))
    {
        return Err(Invalid("Select distinct layers".into()));
    }
    if o.scale <= 0.
        || o.margin_mm < 0.
        || !matches!(o.size_unit.as_str(), "" | "px" | "mm" | "in" | "mil")
    {
        return Err(Invalid("Invalid SVG scale, margin or size unit".into()));
    }
    let contours = layer("BOARD_OUTLINE")?.iter().flat_map(|i| &i.paths);
    let [x, y, u, v] = match o.frame_mm {
        Some(frame) => frame,
        None => bounds(contours.clone())?,
    };
    let [ox, oy] = view.origin;
    let w = u - x + 2. * o.margin_mm;
    let h = v - y + 2. * o.margin_mm;
    if u <= x
        || v <= y
        || ![x, y, u, v, w * o.scale, h * o.scale]
            .iter()
            .all(|n| n.is_finite())
    {
        return Err(Invalid("Invalid SVG frame".into()));
    }
    let [left, top, width, height] = [x - ox - o.margin_mm, y - oy - o.margin_mm, w, h].map(f);
    let unit = &o.size_unit;
    let profile = path(contours, view.origin, true)?;
    let mut out = vec![format!(
        r#"<svg xmlns="http://www.w3.org/2000/svg" viewBox="{left} {top} {width} {height}" width="{}{unit}" height="{}{unit}" data-layer="Board" data-unit-nm="1000000" data-origin-nm="{} {}" fill-rule="evenodd" stroke-linejoin="round" stroke-linecap="round">"#,
        f(w * o.scale),
        f(h * o.scale),
        f(ox * 1e6),
        f(-oy * 1e6)
    )];
    if o.mirror {
        out.push(format!(
            r#"<g transform="matrix(-1 0 0 1 {} 0)">"#,
            f(x + u - 2. * ox)
        ))
    }
    out.push(format!(
        r#"<defs><clipPath id="profile"><path d="{profile}" clip-rule="evenodd"/></clipPath>"#
    ));
    let mut mask = |name: &str, keys: &[&str]| -> Result<()> {
        let attrs = format!(r#"x="{left}" y="{top}" width="{width}" height="{height}""#);
        out.push(format!(
            r#"<mask id="{name}" maskUnits="userSpaceOnUse" {attrs}><rect {attrs} fill="white"/>"#
        ));
        for k in keys {
            for item in layer(k)? {
                out.push(draw(item, view.origin, "black", false)?)
            }
        }
        out.push("</mask>".into());
        Ok(())
    };
    if o.clip_holes_from_copper {
        mask("holes", &["DRILLS", "SLOTS"])?
    }
    for key in layers {
        if let Some(k) = film(key) {
            mask(key, &[k])?
        }
    }
    if !isolated && !projections.is_empty() {
        let attrs = format!(r#"x="{left}" y="{top}" width="{width}" height="{height}""#);
        out.push(format!(r#"<mask id="open-space" maskUnits="userSpaceOnUse" {attrs}><rect {attrs} fill="white"/><path d="{profile}" fill="black" fill-rule="evenodd"/>"#));
        for key in ["DRILLS", "SLOTS"] {
            for item in layer(key)?.iter().filter(|i| i.kind != "via") {
                out.push(draw(item, view.origin, "white", false)?);
            }
        }
        out.push("</mask>".into());
    }
    out.push("</defs>".into());
    for key in layers {
        let style = o.styles.get(key).cloned().unwrap_or_default();
        let color = style.color.as_deref().unwrap_or_else(|| color(key));
        let opacity = style
            .opacity
            .unwrap_or(if film(key).is_some() { 0.75 } else { 1. });
        if !matches!(color.len(), 7 | 9)
            || !color.starts_with('#')
            || !color[1..].bytes().all(|c| c.is_ascii_hexdigit())
            || !(0.0..=1.0).contains(&opacity)
        {
            return Err(Invalid(format!("Invalid style for {key}")));
        }
        let mut attrs = String::new();
        if o.clip_to_outline
            && !projections.contains_key(key)
            && !matches!(key.as_str(), "BOARD_OUTLINE" | "BOARD_CUTOUTS")
        {
            attrs.push_str(r#" clip-path="url(#profile)""#)
        }
        if film(key).is_some() {
            attrs.push_str(&format!(r#" mask="url(#{key})""#))
        } else if o.clip_holes_from_copper
            && (matches!(key.as_str(), "TOP" | "BOTTOM") || key.starts_with("INNER_"))
        {
            attrs.push_str(r#" mask="url(#holes)""#)
        }
        let polarity = if film(key).is_some() {
            "negative"
        } else {
            "positive"
        };
        out.push(format!(
            r#"<g data-key="{}" data-polarity="{polarity}" opacity="{}"{attrs}>"#,
            esc(key),
            f(opacity)
        ));
        if key == "BOARD_SUBSTRATE" || film(key).is_some() {
            out.push(format!(r#"<path d="{profile}" fill="{color}"/>"#))
        } else if let Some(p) = projections.get(key) {
            out.extend(p.render(view, key, o.include_metadata, isolated)?);
        } else {
            for item in layer(key)? {
                out.push(draw(item, view.origin, color, o.include_metadata)?)
            }
        }
        out.push("</g>".into())
    }
    if o.mirror {
        out.push("</g>".into())
    }
    out.push("</svg>\n".into());
    Ok(out.join("\n"))
}
pub mod drawing;
