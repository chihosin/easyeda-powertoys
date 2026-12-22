//! Assembly drawings derived from component placements and symbolic pin identities.
use crate::{
    FabView, Item,
    assembly::{Fit, Plan, read_assembly},
    paths::{Path, Vertex, aperture, bounds},
};
use easyeda_powertoys_core::{
    Error::Invalid,
    Project, Result,
    pcb::{Footprint, MIL},
};
use std::collections::{BTreeMap, BTreeSet};

pub const KEYS: [&str; 17] = [
    "CUTOUTS",
    "PIN1_TOP",
    "PIN1_BOTTOM",
    "DIODES_TOP",
    "DIODES_BOTTOM",
    "CAPACITORS_TOP",
    "CAPACITORS_BOTTOM",
    "INDUCTORS_TOP",
    "INDUCTORS_BOTTOM",
    "RESISTORS_TOP",
    "RESISTORS_BOTTOM",
    "ASSEMBLY_OUTLINES_TOP",
    "ASSEMBLY_OUTLINES_BOTTOM",
    "ASSEMBLY_DESIGNATORS_TOP",
    "ASSEMBLY_DESIGNATORS_BOTTOM",
    "PAD_LABELS_TOP",
    "PAD_LABELS_BOTTOM",
];

fn marks(project: &Project, fp: &Footprint) -> Result<BTreeMap<String, String>> {
    let mut out = BTreeMap::new();
    let Some(dev) = fp
        .properties
        .get("Device")
        .and_then(|a| a.body["value"].as_str())
        .filter(|s| !s.is_empty())
    else {
        return Ok(out);
    };
    let meta = project.document(dev)?.one("META")?;
    let Some(symbol) = meta.body["attributes"]["Symbol"]
        .as_str()
        .filter(|s| !s.is_empty())
    else {
        return Ok(out);
    };
    let mut fields = BTreeMap::<String, BTreeMap<String, String>>::new();
    for a in project.document(symbol)?.of("ATTR")? {
        let b = a.body;
        if let Some(k @ ("Pin Name" | "Pin Number")) = b["key"].as_str() {
            fields.entry(b["parentId"].to_string()).or_default().insert(
                k.into(),
                b["value"]
                    .as_str()
                    .unwrap_or_default()
                    .trim()
                    .to_uppercase(),
            );
        }
    }
    for pair in fields.values() {
        if let (Some(pin), Some(name)) = (pair.get("Pin Number"), pair.get("Pin Name"))
            && out
                .insert(pin.clone(), name.clone())
                .is_some_and(|v| v != *name)
        {
            return Err(Invalid(format!(
                "Conflicting symbol names for {symbol}/{pin}"
            )));
        }
    }
    Ok(out)
}

fn passive(
    family: &str,
    pins: &[(String, [f64; 2])],
    names: &BTreeMap<String, String>,
    mark: Option<&String>,
) -> Result<Vec<Path>> {
    if pins.len() != 2 || pins[0].0 == pins[1].0 {
        return Ok(vec![]);
    }
    if let Some(n) = mark
        && (!matches!(family, "D" | "C") || !pins.iter().any(|p| &p.0 == n))
    {
        return Err(Invalid("Invalid polarity override".into()));
    }
    let marked = |pin: &String| {
        if let Some(n) = mark {
            return pin == n;
        }
        let name = names.get(pin).unwrap_or(pin).as_str();
        if family == "D" {
            matches!(name, "K" | "CATHODE" | "-" | "NEG")
        } else {
            matches!(name, "+" | "POS" | "POSITIVE")
        }
    };
    let polarized = marked(&pins[0].0) != marked(&pins[1].0);
    if family == "D" && !polarized {
        return Ok(vec![]);
    }
    let i = usize::from(polarized && marked(&pins[1].0));
    let [x, y] = pins[i].1;
    let [u, v] = pins[1 - i].1;
    let d = (u - x).hypot(v - y);
    if d <= 1e-6 {
        return Ok(vec![]);
    }
    let h = 0.48f64.min(d * 0.21) / d;
    let vertex = |t: f64, b: f64, angle| Vertex {
        x: x + t * (u - x) - b * h * (v - y),
        y: y + t * (v - y) + b * h * (u - x),
        angle,
    };
    let line = |points: &[(f64, f64)]| points.iter().map(|(t, b)| vertex(*t, *b, 0.)).collect();
    Ok(match family {
        "R" => vec![line(&[
            (0., 0.),
            (0.2, 0.),
            (0.27, -1.),
            (0.38, 1.),
            (0.5, -1.),
            (0.62, 1.),
            (0.73, -1.),
            (0.8, 0.),
            (1., 0.),
        ])],
        "D" => vec![
            line(&[(0., 0.), (1., 0.)]),
            line(&[(0.34, -1.), (0.34, 1.)]),
            line(&[(0.34, 0.), (0.68, -1.), (0.68, 1.), (0.34, 0.)]),
        ],
        "L" => vec![vec![
            vertex(0., 0., 0.),
            vertex(0.125, 0., 0.),
            vertex(0.375, 0., 180.),
            vertex(0.625, 0., 180.),
            vertex(0.875, 0., 180.),
            vertex(1., 0., 0.),
        ]],
        "C" => {
            let mut p = vec![
                line(&[(0., 0.), (0.42, 0.)]),
                line(&[(0.42, -1.), (0.42, 1.)]),
                line(&[(0.58, -1.), (0.58, 1.)]),
                line(&[(0.58, 0.), (1., 0.)]),
            ];
            if polarized {
                p.push(line(&[(0.18, -0.72), (0.34, -0.72)]));
                p.push(line(&[(0.26, -1.05), (0.26, -0.39)]));
            }
            p
        }
        _ => return Err(Invalid("Unknown passive".into())),
    })
}

fn label(text: &str, [x, y]: [f64; 2], size: f64, mirror: bool) -> Result<Vec<Path>> {
    Ok(
        easyeda_powertoys_text::strokes(
            text,
            "CENTER_MIDDLE",
            size / MIL,
            mirror,
            false,
            "default",
        )
        .map_err(Invalid)?
        .into_iter()
        .map(|path| {
            path.into_iter()
                .map(|[dx, dy]| Vertex::new([x + dx * MIL, y - dy * MIL], 0.))
                .collect()
        })
        .collect(),
    )
}

pub fn virtual_view(
    project: &Project,
    board: Option<&str>,
    plan: Option<&Plan>,
    polarity: BTreeMap<String, String>,
) -> Result<FabView> {
    selected_view(project, board, plan, polarity, &Selection::default())
}

#[derive(Default)]
pub struct Selection {
    pub references: Option<BTreeSet<String>>,
    pub classification: Option<String>,
    pub pin1_pad: Option<String>,
}

pub fn selected_view(
    project: &Project,
    board: Option<&str>,
    plan: Option<&Plan>,
    mut polarity: BTreeMap<String, String>,
    selection: &Selection,
) -> Result<FabView> {
    let parts = read_assembly(project, board, "pcb")?;
    let parts = if let Some(plan) = plan {
        plan.apply(&parts)?
    } else {
        parts
    };
    let mut fitted: BTreeSet<_> = parts
        .into_iter()
        .filter(|p| p.fit != Fit::Dnp)
        .map(|p| p.reference)
        .collect();
    if let Some(refs) = &selection.references {
        if refs.is_empty() || !refs.is_subset(&fitted) {
            return Err(Invalid("Select fitted footprints".into()));
        }
        fitted.retain(|r| refs.contains(r));
    }
    if (selection.classification.is_some() || selection.pin1_pad.is_some())
        && selection.references.as_ref().is_none_or(|r| r.len() != 1)
    {
        return Err(Invalid("Overrides require one selected footprint".into()));
    }
    let mut view = FabView::from_project(project, board)?;
    let mut pcb = project.pcb(board)?;
    let mut drawings: BTreeMap<String, Vec<Item>> =
        KEYS.into_iter().map(|k| (k.to_string(), vec![])).collect();
    for key in ["BOARD_CUTOUTS", "SLOTS"] {
        for item in &view.layers[key] {
            drawings.get_mut("CUTOUTS").unwrap().push(Item {
                source: item.source.clone(),
                kind: "cutout",
                width: 0.1,
                paths: item.paths.clone(),
                ..Item::default()
            });
        }
    }
    let mut bodies: BTreeMap<&str, Vec<&Path>> = BTreeMap::new();
    for layer in [
        "TOP",
        "BOTTOM",
        "TOP_ASSEMBLY",
        "BOT_ASSEMBLY",
        "TOP_SILK",
        "BOT_SILK",
    ] {
        for item in view.layers.get(layer).into_iter().flatten() {
            if let Some((reference, id)) = item.source.split_once('/')
                && matches!(item.kind, "pad_land" | "graphic" | "fill")
                && !(id.starts_with("emv1") && item.kind == "graphic")
            {
                bodies.entry(reference).or_default().extend(&item.paths);
            }
        }
    }
    pcb.footprints.sort_by(|a, b| a.reference.cmp(&b.reference));
    for mut fp in pcb.footprints {
        let name = &fp.reference;
        if !fitted.contains(name) {
            continue;
        }
        let bottom = fp.pose.layer == 2;
        let side = if bottom { "BOTTOM" } else { "TOP" };
        let mut add =
            |key: &str, source: &str, paths: Vec<Path>, pin: &str, label: &str, width: f64| {
                if !paths.is_empty() {
                    drawings
                        .get_mut(&format!("{key}_{side}"))
                        .unwrap()
                        .push(Item {
                            source: source.into(),
                            kind: "virtual",
                            paths,
                            width,
                            pin: pin.into(),
                            label: label.into(),
                            ..Item::default()
                        });
                }
            };
        let mut pins = vec![];
        fp.pads.sort_by(|a, b| a.pad.cmp(&b.pad));
        for pad in &fp.pads {
            if pad.pin.is_empty() {
                continue;
            }
            let source = format!("{name}/{}", pad.pad);
            let center = [pad.x_mm, pad.y_mm];
            if pad.pin == selection.pin1_pad.as_deref().unwrap_or("1") {
                add(
                    "PIN1",
                    &source,
                    vec![aperture(center, 0.32, 0.32, 0., "ROUND", 0.)?],
                    &pad.pin,
                    "",
                    0.1,
                );
            }
            add(
                "PAD_LABELS",
                &source,
                label(&pad.pin, center, 0.28, bottom)?,
                &pad.pin,
                &pad.pin,
                0.05,
            );
            pins.push((pad.pin.clone(), center));
        }
        if let Some(pin) = &selection.pin1_pad
            && pins.iter().filter(|(n, _)| n == pin).count() != 1
        {
            return Err(Invalid("Expected one matching Pin 1 pad".into()));
        }
        let center = if let Some(paths) = bodies.get(name.as_str()) {
            let [x, y, u, v] = bounds(paths.iter().copied())?;
            let center = [(x + u) / 2., (y + v) / 2.];
            add(
                "ASSEMBLY_OUTLINES",
                name,
                vec![aperture(center, u - x + 0.3, v - y + 0.3, 0., "RECT", 0.)?],
                "",
                "",
                0.1,
            );
            center
        } else {
            view.diagnostics
                .push(format!("{name}: missing body geometry"));
            [fp.pose.x_mm, fp.pose.y_mm]
        };
        add(
            "ASSEMBLY_DESIGNATORS",
            name,
            label(name, center, 0.64, bottom)?,
            "",
            name,
            0.1,
        );
        let family = selection
            .classification
            .as_ref()
            .unwrap_or(name)
            .trim_end_matches(|c: char| c.is_ascii_digit());
        let key = match family {
            "D" => "DIODES",
            "R" => "RESISTORS",
            "C" => "CAPACITORS",
            "L" => "INDUCTORS",
            _ => continue,
        };
        let names = if matches!(family, "D" | "C") {
            marks(project, &fp)?
        } else {
            BTreeMap::new()
        };
        let mark = polarity.remove(name);
        let paths = passive(family, &pins, &names, mark.as_ref())?;
        if mark.is_some() && paths.is_empty() {
            return Err(Invalid("Polarity requires two distinct terminals".into()));
        }
        if paths.is_empty() {
            view.diagnostics
                .push(format!("{name}: unresolved terminals or polarity"))
        } else {
            add(key, name, paths, "", "", 0.1);
        }
    }
    if !polarity.is_empty() {
        return Err(Invalid("Unused polarity overrides".into()));
    }
    view.layers.extend(drawings);
    Ok(view)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn pin_one_is_not_always_the_cathode() -> Result<()> {
        let ends = vec![("1".to_string(), [0., 0.]), ("2".to_string(), [3., 0.])];
        let names = BTreeMap::from([("2".into(), "K".into())]);
        let paths = passive("D", &ends, &names, None)?;
        assert_eq!(paths[0][0].x, 3.);
        assert!(passive("D", &ends, &BTreeMap::new(), None)?.is_empty());
        assert!(passive("C", &ends, &names, Some(&"3".into())).is_err());
        assert_eq!(KEYS.into_iter().collect::<BTreeSet<_>>().len(), 17);
        Ok(())
    }
}
