//! Rebuild static paths with literal colors. Never emit raw embedded XML or styles.
use super::{coords, esc};
use base64::{Engine, engine::general_purpose::STANDARD};
use easyeda_powertoys_core::{Project, Result};
use std::collections::BTreeMap;

fn static_svg(encoded: &str) -> Option<(String, String)> {
    let bytes = STANDARD.decode(encoded).ok()?;
    let data = std::str::from_utf8(&bytes).ok()?;
    if data.replace("<!--", "").contains("<!") {
        return None;
    }
    let doc = roxmltree::Document::parse(data).ok()?;
    let root = doc.root_element();
    if !root.has_tag_name(("http://www.w3.org/2000/svg", "svg")) {
        return None;
    }
    let frame = root
        .attribute("viewBox")?
        .split_whitespace()
        .map(str::parse::<f64>)
        .collect::<std::result::Result<Vec<_>, _>>()
        .ok()?;
    if frame.len() != 4 || !frame.iter().all(|x| x.is_finite()) || frame[2] <= 0. || frame[3] <= 0.
    {
        return None;
    }
    let mut palette = BTreeMap::new();
    let mut shapes = String::new();
    for item in root.descendants().filter(|e| e.is_element()) {
        if item.has_attribute("transform") {
            return None;
        }
        let tag = item.tag_name().name();
        if item == root || tag == "g" {
            continue;
        }
        if tag == "style" {
            for rule in item.text()?.split('}').filter(|s| !s.trim().is_empty()) {
                let (selector, body) = rule.split_once('{')?;
                let (key, color) = body.trim().trim_end_matches(';').split_once(':')?;
                if key.trim() != "fill" {
                    return None;
                }
                palette.insert(selector.trim().strip_prefix('.')?, color.trim());
            }
            continue;
        }
        let key = match tag {
            "path" => "d",
            "polygon" => "points",
            _ => return None,
        };
        if item
            .attributes()
            .any(|a| ![key, "fill", "class", "id"].contains(&a.name()))
        {
            return None;
        }
        let fill = if let Some(fill) = item.attribute("fill") {
            fill
        } else if let Some(class) = item.attribute("class") {
            palette.get(class)?
        } else {
            "#000000"
        };
        if fill.len() != 7
            || !fill
                .strip_prefix('#')?
                .chars()
                .all(|c| c.is_ascii_hexdigit())
        {
            return None;
        }
        let value = esc(item.attribute(key)?);
        shapes.push_str(&format!(r#"<{tag} {key}="{value}" fill="{fill}"/>"#));
    }
    (!shapes.is_empty()).then(|| (coords(&frame), shapes))
}

pub(super) fn embedded_art(
    project: Option<&Project>,
    reference: Option<&str>,
) -> Result<Option<(String, String)>> {
    let (Some(project), Some(key)) = (project, reference.and_then(|s| s.strip_prefix("blob:")))
    else {
        return Ok(None);
    };
    for (uuid, asset) in project.library()? {
        if asset.kind != "BLOB" {
            continue;
        }
        for row in project.document(&uuid)?.of("BLOB")? {
            if row.source.id.as_deref() == Some(key) {
                return Ok(row.body["content"]
                    .as_str()
                    .and_then(|s| s.strip_prefix("data:image/svg+xml;base64,"))
                    .and_then(static_svg));
            }
        }
    }
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rebuilds_only_static_paths() {
        let wrap = |s: &str| {
            STANDARD.encode(format!(
                r#"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 8">{s}</svg>"#
            ))
        };
        let ok = wrap(r##"<style>.ink{fill:#1234AB;}</style><path class="ink" d="M1 2"/>"##);
        assert_eq!(
            static_svg(&ok).unwrap().1,
            r##"<path d="M1 2" fill="#1234AB"/>"##
        );
        for s in [
            r#"<script/>"#,
            r#"<image href="x"/>"#,
            r#"<path d="M1 2" onclick="x"/>"#,
            r#"<path fill="url(x)" d="M1 2"/>"#,
        ] {
            assert!(static_svg(&wrap(s)).is_none());
        }
    }
}
