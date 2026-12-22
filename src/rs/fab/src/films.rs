//! Analytic Gerber X1/X2 films and Excellon drill/rout data, mm, positive Y up.
use crate::{
    FabView, Item,
    paths::{Path, Vertex, bounds},
};
use easyeda_powertoys_core::{Error::Invalid, Result};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt::Write,
};

#[derive(Debug)]
pub struct Layer {
    pub key: String,
    pub extension: String,
    pub function: String,
    pub role: &'static str,
    pub side: &'static str,
}

pub fn artwork_layers(view: &FabView, copper: &[u32]) -> Result<Vec<Layer>> {
    if copper.first() != Some(&1)
        || copper.last() != Some(&2)
        || copper.iter().collect::<BTreeSet<_>>().len() != copper.len()
    {
        return Err(Invalid("Invalid stack order".into()));
    }
    let mut layers = vec![];
    let has = |name: &str| view.layers.get(name).is_some_and(|x| !x.is_empty());
    for (i, &n) in copper.iter().enumerate() {
        let (key, extension, face, side) = match n {
            1 => ("TOP".into(), "GTL".into(), "Top", "TOP"),
            2 => ("BOTTOM".into(), "GBL".into(), "Bot", "BOTTOM"),
            _ => (format!("INNER_{n}"), format!("G{i}"), "Inr", "INTERNAL"),
        };
        if !has(&key) {
            return Err(Invalid(format!("Missing copper {key}")));
        }
        layers.push(Layer {
            key,
            extension,
            function: format!("Copper,L{},{face}", i + 1),
            role: "CONDUCTOR",
            side,
        })
    }
    if view
        .layers
        .keys()
        .any(|k| k.starts_with("INNER_") && !layers.iter().any(|l| l.key == *k))
    {
        return Err(Invalid("Unmapped inner copper".into()));
    }
    for (prefix, face, side) in [("TOP", "Top", "TOP"), ("BOT", "Bot", "BOTTOM")] {
        for (suffix, ext, function, role) in [
            ("SOLDER_MASK", "S", "Soldermask", "SOLDERMASK"),
            ("PASTE_MASK", "P", "Paste", "PASTEMASK"),
            ("SILK", "O", "Legend", "SILKSCREEN"),
        ] {
            let key = format!("{prefix}_{suffix}");
            if has(&key) {
                layers.push(Layer {
                    key,
                    extension: format!("G{}{ext}", &face[..1]),
                    function: format!("{function},{face}"),
                    role,
                    side,
                })
            }
        }
    }
    if !has("BOARD_OUTLINE") {
        return Err(Invalid("Missing board profile".into()));
    }
    layers.push(Layer {
        key: "BOARD_OUTLINE".into(),
        extension: "GM1".into(),
        function: "Profile,NP".into(),
        role: "BOARD_OUTLINE",
        side: "ALL",
    });
    Ok(layers)
}

/// The centers of the four quarter arcs define the drill or the two slot endpoints.
pub fn drill(item: &Item) -> Result<(f64, Vec<[f64; 2]>)> {
    let invalid = || Invalid(format!("Unsupported drill or route {}", item.source));
    let [path] = item.paths.as_slice() else {
        return Err(invalid());
    };
    let arcs = path
        .windows(2)
        .filter(|p| p[1].angle != 0.)
        .map(|p| p[1].arc(p[0]))
        .collect::<Vec<_>>();
    if item.plated.is_none()
        || !matches!(path.len(), 5 | 7)
        || arcs.len() != 4
        || path.iter().any(|p| p.angle != 0. && p.angle.abs() != 90.)
        || arcs.iter().any(|a| (a[2] - arcs[0][2]).abs() > 1e-7)
    {
        return Err(invalid());
    }
    let mut ends: Vec<[f64; 2]> = vec![];
    for &[x, y, _] in &arcs {
        if !ends.iter().any(|[a, b]| (x - a).hypot(y - b) < 1e-7) {
            ends.push([x, y])
        }
    }
    if ends.len() != 1 + usize::from(path.len() == 7) {
        return Err(invalid());
    }
    Ok((arcs[0][2] * 2., ends))
}

pub fn write_excellon(view: &FabView, origin: [f64; 2]) -> Result<BTreeMap<String, String>> {
    let mut tools: BTreeMap<&str, BTreeMap<String, Vec<String>>> = BTreeMap::new();
    for key in ["DRILLS", "SLOTS"] {
        for item in view
            .layers
            .get(key)
            .ok_or_else(|| Invalid(format!("Missing {key}")))?
        {
            let (d, ends) = drill(item)?;
            if !(0.000001..10000.).contains(&d) {
                return Err(Invalid("Invalid drill diameter".into()));
            }
            let cmd = ends
                .iter()
                .map(|[x, y]| format!("X{:.6}Y{:.6}", x - origin[0], origin[1] - y))
                .collect::<Vec<_>>()
                .join("G85");
            tools
                .entry(if item.plated == Some(true) {
                    "PTH"
                } else {
                    "NPTH"
                })
                .or_default()
                .entry(format!("{d:.6}"))
                .or_default()
                .push(cmd)
        }
    }
    let mut files = BTreeMap::new();
    for (kind, hits) in tools {
        let mut out = format!(
            "M48\n;TYPE={}PLATED\nMETRIC\n",
            if kind == "PTH" { "" } else { "NON_" }
        );
        for (i, d) in hits.keys().enumerate() {
            writeln!(out, "T{:02}C{d}", i + 1).unwrap()
        }
        out.push_str("G90\n%\nG05\n");
        for (i, cmds) in hits.values().enumerate() {
            writeln!(out, "T{:02}\n{}", i + 1, cmds.join("\n")).unwrap()
        }
        out.push_str("M30\n");
        files.insert(kind.into(), out);
    }
    Ok(files)
}

fn field(s: &str) -> String {
    let mut out = String::new();
    for c in s.chars() {
        if c.is_ascii() && !c.is_ascii_control() && !",*%\\".contains(c) {
            out.push(c)
        } else if u32::from(c) < 65536 {
            write!(out, "\\u{:04X}", u32::from(c)).unwrap()
        } else {
            write!(out, "\\U{:08X}", u32::from(c)).unwrap()
        }
    }
    out
}

fn n(x: f64) -> Result<i64> {
    if !x.is_finite() || x.abs() >= 9999.9999995 {
        return Err(Invalid("Outside 4.6 format".into()));
    }
    // Stabilize floating point roundoff at half-grid ties before rounding to nm.
    Ok(((x * 1e12).round_ties_even() / 1e6).round_ties_even() as i64)
}
fn draw(out: &mut String, path: &Path, origin: [f64; 2], region: bool) -> Result<()> {
    let point =
        |p: Vertex| -> Result<(i64, i64)> { Ok((n(p.x - origin[0])?, n(origin[1] - p.y)?)) };
    let first = point(*path.first().ok_or_else(|| Invalid("Empty path".into()))?)?;
    let (mut x, mut y) = first;
    writeln!(out, "X{x}Y{y}D02*").unwrap();
    let mut count = 0;
    for p in path.windows(2) {
        let b = p[1];
        let (u, v) = point(b)?;
        if (u, v) == (x, y) {
            if b.angle.abs() > 180. {
                return Err(Invalid("Arc collapsed on film grid".into()));
            }
            continue;
        }
        if b.angle != 0. {
            let [cx, cy, _] = b.arc(p[0]);
            let i = n(cx - origin[0])? - x;
            let j = n(origin[1] - cy)? - y;
            if i == 0 && j == 0 {
                return Err(Invalid("Arc radius below film resolution".into()));
            }
            writeln!(
                out,
                "G0{}*\nX{u}Y{v}I{i}J{j}D01*\nG01*",
                if b.angle > 0. { 3 } else { 2 }
            )
            .unwrap()
        } else {
            writeln!(out, "X{u}Y{v}D01*").unwrap()
        }
        (x, y) = (u, v);
        count += 1;
    }
    if count == 0 || region && (count < 2 || (x, y) != first) {
        return Err(Invalid("Degenerate or open film contour".into()));
    }
    Ok(())
}

pub fn write_gerber(view: &FabView, layer: &Layer, x2: bool, origin: [f64; 2]) -> Result<String> {
    write_gerber_at(view, layer, x2, origin, None)
}
pub fn write_gerber_at(
    view: &FabView,
    layer: &Layer,
    x2: bool,
    origin: [f64; 2],
    updated_ms: Option<u64>,
) -> Result<String> {
    let mut out = "G04 EasyEDA PowerToys*\n%FSLAX46Y46*%\n%MOMM*%\n".to_owned();
    if x2 {
        let polarity = if layer.role == "SOLDERMASK" {
            "Negative"
        } else {
            "Positive"
        };
        writeln!(out,"%TF.GenerationSoftware,EasyEDA-PowerToys,EasyEDA-PowerToys*%\n%TF.FileFunction,{}*%\n%TF.FilePolarity,{polarity}*%",layer.function).unwrap();
        out.push_str("%TF.SameCoordinates*%\n");
        if let Some(ms) = updated_ms {
            writeln!(out, "%TF.CreationDate,{}*%", crate::ipc2581::date(ms)?).unwrap();
        }
    }
    let mut items = vec![];
    for item in view
        .layers
        .get(&layer.key)
        .filter(|items| !items.is_empty())
        .ok_or_else(|| Invalid(format!("Missing artwork {}", layer.key)))?
    {
        if item.paths.is_empty() || item.paths.iter().any(|p| p.len() < 2) {
            return Err(Invalid(format!("Empty artwork at {}", item.source)));
        }
        // Clear holes before adding embedded islands, traces and lands.
        let rank = if item.fill && item.paths.len() > 1 {
            let [x, y, u, v] = bounds([&item.paths[0]])?;
            -(u - x) * (v - y)
        } else {
            0.
        };
        items.push((rank, item));
    }
    items.sort_by(|a, b| a.0.total_cmp(&b.0));
    let copper = layer.role == "CONDUCTOR";
    let function = match layer.role {
        "CONDUCTOR" => "Conductor",
        "BOARD_OUTLINE" => "Profile",
        _ => "Material",
    };
    let mut tools = BTreeMap::new();
    for &(_, item) in &items {
        let w = n(item.width)?;
        if item.width < 0. || (!item.fill || item.width != 0.) && w <= 0 {
            return Err(Invalid(format!(
                "Invalid aperture width at {}",
                item.source
            )));
        }
        if w > 0 && !tools.contains_key(&w) {
            let d = 10 + tools.len();
            tools.insert(w, d);
            if x2 {
                writeln!(out, "%TA.AperFunction,{function}*%").unwrap()
            }
            writeln!(out, "%ADD{d}C,{:.6}*%", item.width).unwrap();
            if x2 {
                out.push_str("%TD*%\n")
            }
        }
    }
    out.push_str("%LPD*%\nG75*\nG01*\n");
    for (_, item) in items {
        let component = matches!(item.kind, "pad_land" | "opening") && item.source.contains('/');
        if x2 && copper {
            writeln!(out, "%TO.N,{}*%", field(&item.net)).unwrap()
        }
        if x2 && component {
            let reference = field(item.source.split('/').next().unwrap());
            if !item.pin.is_empty() && copper && layer.side != "INTERNAL" {
                writeln!(out, "%TO.P,{reference},{}*%", field(&item.pin)).unwrap()
            }
            writeln!(out, "%TO.C,{reference}*%").unwrap();
        }
        if item.fill {
            if x2 {
                writeln!(
                    out,
                    "%TA.AperFunction,{}*%",
                    if item.kind == "via_land" {
                        "ViaPad"
                    } else {
                        function
                    }
                )
                .unwrap()
            }
            for (i, p) in item.paths.iter().enumerate() {
                if i == 1 {
                    out.push_str("%LPC*%\n")
                }
                out.push_str("G36*\n");
                draw(&mut out, p, origin, true)?;
                out.push_str("G37*\n")
            }
            if item.paths.len() > 1 {
                out.push_str("%LPD*%\n")
            }
        }
        if item.width > 0. {
            writeln!(out, "D{}*", tools[&n(item.width)?]).unwrap();
            for p in &item.paths {
                draw(&mut out, p, origin, false)?
            }
        }
        if x2 && (copper || component || item.fill) {
            out.push_str("%TD*%\n")
        }
    }
    out.push_str("M02*\n");
    Ok(out)
}
