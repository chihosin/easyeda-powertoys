use super::{Catalog, Effective, Rules};
use crate::{
    DocumentView, Result,
    pcb::{MIL, length_mm},
};
use easyeda_powertoys_contracts::Source;
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::BTreeMap;

#[derive(Debug, Serialize, Default)]
pub struct Track {
    pub length_mm: f64,
    pub vias: usize,
    pub segments: Vec<Segment>,
}
#[derive(Debug, Serialize)]
pub struct Segment {
    pub source: Source,
    pub layer: u64,
    pub length_mm: f64,
    pub width_mm: f64,
    pub start_mm: [f64; 2],
    pub end_mm: [f64; 2],
}

type Tracks = BTreeMap<String, Track>;
pub(super) fn measure<'a>(
    doc: DocumentView<'_>,
    nets: impl Iterator<Item = &'a String>,
) -> Result<Tracks> {
    let mut tracks: Tracks = nets
        .filter(|s| !s.is_empty())
        .map(|s| (s.clone(), Track::default()))
        .collect();
    let mut rows = doc.of("LINE")?;
    rows.extend(doc.of("ARC")?);
    rows.extend(doc.of("VIA")?);
    rows.sort_by_key(|r| r.source.line);
    for row in rows {
        let Some(name) = row.body["netName"].as_str().filter(|s| !s.is_empty()) else {
            continue;
        };
        let track = tracks
            .get_mut(name)
            .ok_or_else(|| row.error(format!("unknown net {name}")))?;
        if row.source.r#type == "VIA" {
            track.vias += 1;
            continue;
        }
        let layer = row.body["layerId"]
            .as_u64()
            .ok_or_else(|| row.error("invalid layer"))?;
        if !matches!(layer, 1 | 2) {
            continue;
        }
        let length_mm = length_mm(&row)?;
        let width_mm = row.number("width")? * MIL;
        if length_mm <= 0. || width_mm <= 0. {
            return Err(row.error("invalid track"));
        }
        track.length_mm += length_mm;
        track.segments.push(Segment {
            layer,
            length_mm,
            width_mm,
            start_mm: [row.number("startX")? * MIL, -row.number("startY")? * MIL],
            end_mm: [row.number("endX")? * MIL, -row.number("endY")? * MIL],
            source: row.source,
        });
    }
    Ok(tracks)
}

fn spread(tracks: &Tracks, names: &[String], rule: Option<&Effective>) -> Value {
    let limit = rule.and_then(|r| r.limits_mm["tolerance"].as_f64());
    let target = rule.and_then(|r| r.target.as_ref());
    let mut result =
        json!({"nets":names,"tolerance_mm":limit,"target":target,"status":"unresolved"});
    if names.len() < 2
        || names
            .iter()
            .any(|n| tracks.get(n).is_none_or(|t| t.segments.is_empty()))
    {
        return result;
    }
    let values = names.iter().map(|n| tracks[n].length_mm);
    let difference = match target {
        Some(n) if names.contains(n) => values
            .map(|v| (tracks[n].length_mm - v).abs())
            .fold(0., f64::max),
        Some(_) => return result,
        None => values.clone().fold(0., f64::max) - values.fold(f64::INFINITY, f64::min),
    };
    result["difference_mm"] = json!(difference);
    if let Some(max) = limit {
        result["status"] = json!(if difference <= max {
            "within"
        } else {
            "outside"
        });
    }
    result
}

fn parallel(t: &Segment, u: &Segment, rule: Option<&Effective>) -> Option<Value> {
    if t.layer != u.layer || t.source.r#type != "LINE" || u.source.r#type != "LINE" {
        return None;
    }
    let [x, y] = t.start_mm;
    let ux = (t.end_mm[0] - x) / t.length_mm;
    let uy = (t.end_mm[1] - y) / t.length_mm;
    let offset = |[i, j]: [f64; 2]| (i - x) * uy - (j - y) * ux;
    let dist = |[i, j]: [f64; 2]| (i - x) * ux + (j - y) * uy;
    let d = offset(u.start_mm);
    if (d - offset(u.end_mm)).abs() > 1e-5 {
        return None;
    }
    let (a, b) = (dist(u.start_mm), dist(u.end_mm));
    let lo = a.min(b).max(0.);
    let hi = a.max(b).min(t.length_mm);
    if hi <= lo {
        return None;
    }
    let gap = d.abs() - (t.width_mm + u.width_mm) / 2.;
    let min = rule.and_then(|r| {
        r.limits_mm["gap"]
            .as_array()?
            .iter()
            .find(|v| v["layer"] == t.layer)?["min"]
            .as_f64()
    });
    let status = match min {
        Some(m) if gap < m => "below",
        Some(_) => "within",
        None => "unresolved",
    };
    Some(
        json!({"layer":t.layer,"first":t.source.id,"second":u.source.id,
        "a":[x+ux*lo,y+uy*lo],"b":[x+ux*hi,y+uy*hi],"length":hi-lo,"gap":gap,"minimum_mm":min,"status":status}),
    )
}

fn pair(tracks: &Tracks, a: &str, b: &str, rule: Option<&Effective>, declared: bool) -> Value {
    let mut intervals = vec![];
    for t in &tracks[a].segments {
        for u in &tracks[b].segments {
            if let Some(interval) = parallel(t, u, rule) {
                intervals.push(interval)
            }
        }
    }
    json!({"declared":declared,"length":spread(tracks,&[a.into(),b.into()],rule),"parallel_straights_mm":intervals,"rule":rule})
}

pub(super) fn compare(
    c: &Catalog,
    r: &mut Rules,
    net: Option<&str>,
    peer: Option<&str>,
    regions: &[&str],
) -> Result<()> {
    for (group, names) in &c.pairs {
        if net.is_some_and(|n| !names.iter().any(|s| s == n)) {
            continue;
        }
        let pos = names
            .iter()
            .find(|n| c.settings[*n].body["isPositiveNet"] == true);
        let neg = names
            .iter()
            .find(|n| c.settings[*n].body["isPositiveNet"] == false);
        let (Some(a), Some(b), 2) = (pos, neg, names.len()) else {
            r.unresolved.push(
                json!({"pair":group,"reason":"expected one positive and one negative network"}),
            );
            continue;
        };
        let first = c.resolve(Some(a), Some(b), regions, &mut vec![])?;
        let second = c.resolve(Some(b), Some(a), regions, &mut vec![])?;
        let rule = first.get("DIFFER_ENTAIL").filter(|x| {
            second
                .get("DIFFER_ENTAIL")
                .is_some_and(|y| x.rule == y.rule)
        });
        if rule.is_none() {
            r.unresolved
                .push(json!({"pair":group,"reason":"missing or conflicting pair rule"}))
        }
        let result = pair(&r.tracks, a, b, rule, true);
        if peer.is_some_and(|n| n == a || n == b) {
            r.comparison = Some(result.clone())
        }
        r.pairs.insert(group.clone(), result);
    }
    for (group, names) in &c.groups {
        if net.is_some_and(|n| !names.iter().any(|s| s == n)) {
            continue;
        }
        let mut entries = vec![];
        for n in names {
            entries.push(
                c.resolve(Some(n), None, regions, &mut vec![])?
                    .remove("NET_LENGTH_TOLERANCE"),
            );
        }
        let rule = entries.first().and_then(|r| r.as_ref()).filter(|x| {
            entries.iter().all(|e| {
                e.as_ref()
                    .is_some_and(|y| y.rule == x.rule && y.target == x.target)
            })
        });
        if rule.is_none() {
            r.unresolved
                .push(json!({"group":group,"reason":"missing or conflicting length rule"}))
        }
        let mut result = spread(&r.tracks, names, rule);
        result["rule"] = json!(rule);
        r.equal_length.insert(group.clone(), result);
    }
    if let (Some(a), Some(b), None) = (net, peer, &r.comparison) {
        r.comparison = Some(pair(&r.tracks, a, b, None, false));
    }
    Ok(())
}
