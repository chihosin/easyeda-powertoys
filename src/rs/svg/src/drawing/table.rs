//! Render native, potentially merged cells in table-local coordinates.
use super::{Invalid, Item, Plot, Pose, Result, Value, axis, coords, num, optional};
use std::collections::{BTreeMap, BTreeSet};

fn offsets(sizes: &Value) -> Result<Vec<f64>> {
    let mut total = 0.;
    let mut positions = vec![0.];
    for size in sizes
        .as_array()
        .ok_or_else(|| Invalid("Invalid table size".into()))?
    {
        let d = num(size)?;
        if d <= 0. {
            return Err(Invalid("Invalid table cell size".into()));
        }
        total += d;
        positions.push(total);
    }
    Ok(positions)
}
fn index(c: &Value, k: &str) -> Result<usize> {
    c[k].as_u64()
        .and_then(|n| usize::try_from(n).ok())
        .ok_or_else(|| Invalid("Invalid table span".into()))
}

fn cell_text(text: &str, values: Option<&BTreeMap<&str, &str>>) -> String {
    let (Some(mut rest), Some(values)) = (text.strip_prefix('='), values) else {
        return text.into();
    };
    let mut out = String::new();
    while let Some((before, expr)) = rest.split_once('{') {
        let Some((key, tail)) = expr.split_once('}') else {
            break;
        };
        out.push_str(before);
        if let Some(value) = values.get(key) {
            out.push_str(value);
        } else {
            out.push('{');
            out.push_str(key);
            out.push('}');
        }
        rest = tail;
    }
    out.push_str(rest);
    out
}

pub(super) fn draw(
    plot: &mut Plot,
    row: &Item,
    pose: Pose,
    values: Option<&BTreeMap<&str, &str>>,
) -> Result<()> {
    let r = &row.body;
    let [x, y] = pose.point(num(&r["startX"])?, num(&r["startY"])? * axis(r)?);
    let theta = optional(&r["rotation"], 0.)?;
    let local = Pose {
        x,
        y: -y,
        rotation: pose.rotation + if pose.mirror { -theta } else { theta },
        mirror: pose.mirror,
    };
    let cols = offsets(&r["colSizes"])?;
    let rows = offsets(&r["rowSizes"])?;
    let raw = r["tableCell"]
        .as_array()
        .ok_or_else(|| Invalid("Invalid table cells".into()))?;
    let mut cells = vec![];
    for c in raw {
        cells.push((index(c, "rowIndex")?, index(c, "columnIndex")?, c));
    }
    cells.sort_by_key(|c| (c.0, c.1));
    let mut covered = BTreeSet::new();
    for (i, j, c) in cells {
        let end_i = i.saturating_add(index(c, "rowSpan")?);
        let end_j = j.saturating_add(index(c, "colSpan")?);
        if end_i <= i
            || end_i >= rows.len()
            || end_j <= j
            || end_j >= cols.len()
            || (end_i - i).saturating_mul(end_j - j) > raw.len()
        {
            return Err(Invalid("Invalid table span".into()));
        }
        if covered.contains(&(i, j)) {
            continue;
        }
        for a in i..end_i {
            for b in j..end_j {
                if !covered.insert((a, b)) {
                    return Err(Invalid("Overlapping cells".into()));
                }
            }
        }
        let (u, v, w, h) = (cols[j], rows[i], cols[end_j], rows[end_i]);
        let pts = [(u, v), (w, v), (w, h), (u, h)].map(|(a, b)| local.point(a, -b));
        plot.points.extend(pts);
        let path = pts
            .iter()
            .map(|p| coords(p))
            .collect::<Vec<_>>()
            .join(" L ");
        plot.elements
            .push(format!(r#"<path d="M {path} Z" stroke-width="0.5"/>"#));
        let value = cell_text(c["value"].as_str().unwrap_or(""), values);
        if value.is_empty() {
            continue;
        }
        let mut body = c["fontStyle"].clone();
        let align = body["hAlign"].as_str().unwrap_or("LEFT");
        let vertical = body["vAlign"].as_str().unwrap_or("MIDDLE");
        let left = match align {
            "LEFT" => u + 1.,
            "CENTER" => (u + w) / 2.,
            "RIGHT" => w - 1.,
            _ => return Err(Invalid("Invalid table alignment".into())),
        };
        let top = match vertical {
            "TOP" => v + 1.,
            "MIDDLE" => (v + h) / 2.,
            "BOTTOM" => h - 1.,
            _ => return Err(Invalid("Invalid table alignment".into())),
        };
        let size = optional(&body["fontSize"], 5.)?.min((h - v) * 0.8);
        let anchor = format!("{align}_{vertical}");
        if !body.is_null() && !body.is_object() {
            return Err(Invalid("Invalid table style".into()));
        }
        body["align"] = anchor.into();
        body["value"] = value.into();
        body["x"] = left.into();
        body["y"] = top.into();
        body["fontSize"] = (size / 1.3).into();
        body["yAxisDirection"] = "down".into();
        let cell = Item {
            source: row.source.clone(),
            body,
        };
        plot.text(&cell, local, None)?;
    }
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn title_substitutions_use_the_instance() {
        let fields = BTreeMap::from([("@Page No", "2"), ("@Page Count", "4")]);
        assert_eq!(
            cell_text("=Page  {@Page No}  Total  {@Page Count}", Some(&fields)),
            "Page  2  Total  4"
        );
        assert_eq!(cell_text("={@Page No}", None), "={@Page No}");
        assert_eq!(cell_text("={unknown}", Some(&fields)), "{unknown}");
    }
}
