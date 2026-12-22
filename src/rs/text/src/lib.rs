//! Newstroke, CC0-1.0 by Vladimir Uryvaev. See fab/NOTICE.txt.
//! Coordinates are relative to the requested label anchor, with positive Y up.
use std::sync::LazyLock;

static GLYPHS: LazyLock<Vec<String>> = LazyLock::new(|| {
    serde_json::from_str(include_str!(
        "../../../../src/py/easyeda_powertoys/fab/newstroke.json"
    ))
    .expect("invalid bundled Newstroke data")
});

pub fn strokes(
    text: &str,
    origin: &str,
    size: f64,
    mirror: bool,
    italic: bool,
    family: &str,
) -> Result<Vec<Vec<[f64; 2]>>, String> {
    if !matches!(family, "default" | "Newstroke" | "Newstroke Mono") {
        return Err(format!("Missing font {family}"));
    }
    let (h, v) = origin.split_once('_').ok_or("Missing alignment")?;
    let mut rows = Vec::new();
    for ch in text.chars() {
        let code = GLYPHS
            .get((ch as usize).wrapping_sub(32))
            .ok_or_else(|| format!("Missing glyph U+{:04X}", ch as u32))?
            .as_bytes();
        let width = code[1] as f64 - code[0] as f64;
        rows.push((
            code,
            width,
            if family == "Newstroke Mono" {
                22.
            } else {
                width
            },
        ));
    }
    let mut cursor = -rows.iter().map(|r| r.2).sum::<f64>()
        * match h {
            "LEFT" => 0.,
            "CENTER" => 0.5,
            "RIGHT" => 1.,
            _ => return Err("Invalid alignment".into()),
        };
    let baseline = match v {
        "TOP" => 21.,
        "MIDDLE" => 10.5,
        "BOTTOM" => 0.,
        _ => return Err("Invalid alignment".into()),
    };
    let mut paths = vec![];
    for (code, width, advance) in rows {
        let mut path = vec![];
        for p in code[2..].as_chunks::<2>().0 {
            if p == b" R" {
                if path.len() > 1 {
                    paths.push(path)
                }
                path = vec![];
                continue;
            }
            let y = p[1] as f64 - 82. - 8.;
            let x = cursor + (advance - width) / 2. + p[0] as f64
                - code[0] as f64
                - if italic { y / 8. } else { 0. };
            path.push([
                (if mirror { -x } else { x }) * (size / 21.),
                -(y + baseline) * (size / 21.),
            ]);
        }
        if path.len() > 1 {
            paths.push(path)
        }
        cursor += advance;
    }
    Ok(paths)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn mirror_and_font() {
        let draw = |m, f| strokes("R7", "LEFT_MIDDLE", 20., m, false, f);
        let a = draw(false, "default").unwrap();
        assert!(!a.is_empty());
        assert_eq!(a[0][0][0], -draw(true, "default").unwrap()[0][0][0]);
        assert_ne!(a, draw(false, "Newstroke Mono").unwrap());
        assert!(draw(false, "unknown").is_err());
    }
}
