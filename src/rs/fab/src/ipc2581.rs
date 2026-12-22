//! IPC-2581 revision B fabrication output. Coordinates are mm, Y up.
use crate::{
    FabView, Item,
    assembly::{Fit, Part},
    films::{artwork_layers, drill},
    paths::{Path, Vertex, aperture, bounds},
};
use easyeda_powertoys_core::{Error::Invalid, Result, stackup::Stackup};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt::Write,
};

fn id(s: &str) -> String {
    if !s.starts_with("Z_")
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(&b))
    {
        return s.into();
    }
    let mut name = "Z_".to_owned();
    for b in s.bytes() {
        write!(name, "{b:02x}").unwrap()
    }
    name
}
fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\n', "&#10;")
        .replace('\r', "&#13;")
        .replace('\t', "&#9;")
}
fn n(x: f64) -> String {
    if x.abs() < 5e-10 {
        return "0".into();
    }
    format!("{x:.9}")
        .trim_end_matches('0')
        .trim_end_matches('.')
        .into()
}
// HistoryRecord dates are the saved PCB revision timestamp, never the build time.
pub(crate) fn date(updated_ms: u64) -> Result<String> {
    let t = updated_ms / 1000;
    let mut days = t / 86400;
    let mut year = 1970;
    let leap = |y: u32| y.is_multiple_of(4) && (!y.is_multiple_of(100) || y.is_multiple_of(400));
    loop {
        let len = 365 + u64::from(leap(year));
        if days < len {
            break;
        }
        days -= len;
        year += 1;
        if year > 9999 {
            return Err(Invalid("Invalid PCB revision date".into()));
        }
    }
    let mut month = 1;
    for len in [
        31,
        28 + u64::from(leap(year)),
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ] {
        if days < len {
            break;
        }
        days -= len;
        month += 1
    }
    Ok(format!(
        "{year:04}-{month:02}-{:02}T{:02}:{:02}:{:02}Z",
        days + 1,
        t / 3600 % 24,
        t / 60 % 60,
        t % 60
    ))
}

fn curve(a: Vertex, b: Vertex, o: [f64; 2]) -> String {
    let [x, y, _] = b.arc(a);
    format!(
        r#" centerX="{}" centerY="{}" clockwise="{}""#,
        n(x - o[0]),
        n(o[1] - y),
        b.angle < 0.
    )
}
fn segments(out: &mut String, p: &Path, o: [f64; 2]) {
    write!(
        out,
        r#"<PolyBegin x="{}" y="{}"/>"#,
        n(p[0].x - o[0]),
        n(o[1] - p[0].y)
    )
    .unwrap();
    for pair in p.windows(2) {
        let b = pair[1];
        let (tag, attrs) = if b.angle == 0. {
            ("Segment", String::new())
        } else {
            ("Curve", curve(pair[0], b, o))
        };
        write!(
            out,
            r#"<PolyStep{tag} x="{}" y="{}"{attrs}/>"#,
            n(b.x - o[0]),
            n(o[1] - b.y)
        )
        .unwrap()
    }
}
fn contour<'a>(out: &mut String, paths: impl IntoIterator<Item = &'a Path>, o: [f64; 2]) {
    for (i, p) in paths.into_iter().enumerate() {
        let tag = if i == 0 { "Polygon" } else { "Cutout" };
        write!(out, "<{tag}>").unwrap();
        segments(out, p, o);
        write!(out, "</{tag}>").unwrap()
    }
}
fn stroke(out: &mut String, p: &Path, width: f64, o: [f64; 2]) {
    let tag = if p.len() > 2 {
        out.push_str("<Polyline>");
        segments(out, p, o);
        "Polyline"
    } else {
        let a = p[0];
        let b = p[1];
        let (tag, attr) = if b.angle == 0. {
            ("Line", String::new())
        } else {
            ("Arc", curve(a, b, o))
        };
        write!(
            out,
            r#"<{tag} startX="{}" startY="{}" endX="{}" endY="{}"{attr}>"#,
            n(a.x - o[0]),
            n(o[1] - a.y),
            n(b.x - o[0]),
            n(o[1] - b.y)
        )
        .unwrap();
        tag
    };
    write!(
        out,
        r#"<LineDesc lineEnd="ROUND" lineWidth="{}"/></{tag}>"#,
        n(width)
    )
    .unwrap()
}

fn components(out: &mut String, v: &FabView, parts: &[Part], o: [f64; 2]) -> Result<()> {
    let mut pads: BTreeMap<&str, BTreeMap<&str, &Item>> = BTreeMap::new();
    let mut nets: BTreeMap<&str, BTreeSet<(&str, &str)>> = BTreeMap::new();
    let holes = ["DRILLS", "SLOTS"]
        .iter()
        .flat_map(|k| v.layers[*k].iter().map(|i| &i.source))
        .collect::<BTreeSet<_>>();
    for layer in ["TOP", "BOTTOM"] {
        for i in &v.layers[layer] {
            if i.kind == "pad_land"
                && let Some((r, _)) = i.source.split_once('/')
            {
                pads.entry(r).or_default().entry(&i.source).or_insert(i);
                if !i.net.is_empty() && !i.pin.is_empty() {
                    nets.entry(&i.net).or_default().insert((r, &i.pin));
                }
            }
        }
    }
    for p in parts {
        let pose = p
            .placement
            .as_ref()
            .ok_or_else(|| Invalid("Missing placement".into()))?;
        let sign = if pose.bottom { -1. } else { 1. };
        let (s, c) = pose.angle.to_radians().sin_cos();
        let mut lands = vec![];
        let selected = pads
            .get(p.reference.as_str())
            .ok_or_else(|| Invalid(format!("Missing lands for {}", p.reference)))?;
        for item in selected.values() {
            let path = item.paths[0]
                .iter()
                .map(|q| {
                    let x = q.x - v.origin[0] - pose.anchor[0];
                    let y = v.origin[1] - q.y - pose.anchor[1];
                    Vertex::new([x * c + y * s, (x * s - y * c) * sign], q.angle * sign)
                })
                .collect::<Path>();
            lands.push((item, path))
        }
        let [x, y, u, w] = bounds(lands.iter().map(|(_, p)| p))?;
        let outline = aperture([(x + u) / 2., (y + w) / 2.], u - x, w - y, 0., "RECT", 0.)?;
        write!(out,r#"<Package name="PKG_{}" type="OTHER" pinOneOrientation="OTHER" comment="Pad envelope of {}"><Outline>"#,id(&p.reference),esc(&p.fields["Footprint"])).unwrap();
        contour(out, [&outline], [0., 0.]);
        out.push_str(r#"<LineDesc lineEnd="ROUND" lineWidth="0"/></Outline>"#);
        for (item, path) in lands {
            if !item.pin.is_empty() {
                write!(
                    out,
                    r#"<Pin number="{}" type="{}"><Contour>"#,
                    id(&item.pin),
                    if holes.contains(&item.source) {
                        "THRU"
                    } else {
                        "SURFACE"
                    }
                )
                .unwrap();
                contour(out, [&path], [0., 0.]);
                out.push_str("</Contour></Pin>");
            }
        }
        out.push_str("</Package>");
    }
    for p in parts {
        let pose = p.placement.as_ref().unwrap();
        let r = id(&p.reference);
        let side = if pose.bottom { "BOTTOM" } else { "TOP" };
        let mount = if pose.smd { "SMT" } else { "THMT" };
        write!(out,r#"<Component refDes="{r}" packageRef="PKG_{r}" part="{}" layerRef="{side}" mountType="{mount}"><Xform rotation="{}" mirror="{}"/><Location x="{}" y="{}"/></Component>"#,esc(&p.fields["Comment"]),n(pose.angle),pose.bottom,n(pose.anchor[0]+v.origin[0]-o[0]),n(pose.anchor[1]-v.origin[1]+o[1])).unwrap();
    }
    for (net, pins) in nets {
        write!(out, r#"<LogicalNet name="{}">"#, id(net)).unwrap();
        for (r, pin) in pins {
            write!(
                out,
                r#"<PinRef componentRef="{}" pin="{}"/>"#,
                id(r),
                id(pin)
            )
            .unwrap()
        }
        out.push_str("</LogicalNet>");
    }
    Ok(())
}

fn features(out: &mut String, key: &str, role: &str, items: &[Item], o: [f64; 2]) -> Result<()> {
    write!(out, r#"<LayerFeature layerRef="{key}">"#).unwrap();
    for (i, item) in items.iter().enumerate() {
        if item.net.is_empty() {
            out.push_str("<Set>")
        } else {
            write!(out, r#"<Set net="{}">"#, id(&item.net)).unwrap()
        }
        if matches!(role, "ROUT" | "DRILL") {
            let (d, ends) = drill(item)?;
            let plate = if item.kind == "via" {
                "VIA"
            } else if item.plated == Some(true) {
                "PLATED"
            } else {
                "NONPLATED"
            };
            let attr = format!(
                r#"name="{key}_{}" platingStatus="{plate}" plusTol="0" minusTol="0""#,
                i + 1
            );
            if let [[x, y]] = ends.as_slice() {
                write!(
                    out,
                    r#"<Hole {attr} x="{}" y="{}" diameter="{}"/>"#,
                    n(x - o[0]),
                    n(o[1] - y),
                    n(d)
                )
                .unwrap()
            } else {
                write!(out, "<SlotCavity {attr}>").unwrap();
                stroke(out, &item.paths[0], 0., o);
                out.push_str("</SlotCavity>")
            }
        } else {
            if item.fill {
                out.push_str("<Features><Contour>");
                contour(out, &item.paths, o);
                out.push_str("</Contour></Features>");
            }
            if item.width > 0. {
                for p in &item.paths {
                    out.push_str("<Features>");
                    stroke(out, p, item.width, o);
                    out.push_str("</Features>")
                }
            }
        }
        out.push_str("</Set>");
    }
    out.push_str("</LayerFeature>");
    Ok(())
}

pub fn write_ipc2581(
    v: &FabView,
    stack: &Stackup,
    parts: &[Part],
    updated_ms: u64,
    o: [f64; 2],
) -> Result<String> {
    let layers = artwork_layers(v, stack.layers())?;
    for items in v.layers.values() {
        if items.iter().any(|i| {
            i.paths.is_empty()
                || i.paths.iter().any(|p| {
                    p.len() < 2
                        || p.iter()
                            .any(|q| !q.x.is_finite() || !q.y.is_finite() || !q.angle.is_finite())
                })
                || !i.width.is_finite()
                || i.width < 0.
        }) {
            return Err(Invalid("Invalid IPC geometry".into()));
        }
    }
    let mut names = layers
        .iter()
        .map(|l| (l.key.clone(), l.role, l.side))
        .collect::<Vec<_>>();
    for (k, role) in [("DRILLS", "DRILL"), ("SLOTS", "ROUT")] {
        if !v
            .layers
            .get(k)
            .ok_or_else(|| Invalid(format!("Missing {k}")))?
            .is_empty()
        {
            names.push((k.into(), role, "ALL"))
        }
    }
    for k in crate::virtual_layers::KEYS {
        if v.layers.get(k).is_some_and(|items| !items.is_empty()) {
            let side = k.rsplit_once('_').map_or("ALL", |(_, s)| s);
            names.push((k.into(), "DOCUMENT", side));
        }
    }
    let mut physical = vec![];
    for (i, &t) in stack.copper_mm.iter().enumerate() {
        physical.push((layers[i].key.clone(), t));
        if let Some(&thickness) = stack.dielectric_mm.get(i) {
            let k = format!("DIEL_{}", i + 1);
            names.push((k.clone(), "DIELBASE", "INTERNAL"));
            physical.push((k, thickness))
        }
    }
    let mut out = String::from(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<IPC-2581 revision="B" xmlns="http://webstds.ipc.org/2581"><Content roleRef="Owner"><FunctionMode mode="FABRICATION" level="1"/><StepRef name="Board"/>"#,
    );
    for (k, _, _) in &names {
        write!(out, r#"<LayerRef name="{k}"/>"#).unwrap()
    }
    let bom = parts.iter().filter(|p| p.in_bom).collect::<Vec<_>>();
    if !bom.is_empty() {
        out.push_str(r#"<BomRef name="BOM"/><AvlRef name="Parts"/>"#)
    }
    let when = date(updated_ms)?;
    write!(out,r#"</Content><LogisticHeader><Role id="Owner" roleFunction="DESIGNER"/><Enterprise id="SDK" code="EDA"/><Person name="easyeda-powertoys" enterpriseRef="SDK" roleRef="Owner"/></LogisticHeader>
<HistoryRecord number="1" origination="{when}" lastChange="{when}" software="easyeda-powertoys"><FileRevision fileRevisionId="1" comment="Saved board revision"><SoftwarePackage name="easyeda-powertoys" vendor="SDK" revision="1"><Certification certificationStatus="BETA"/></SoftwarePackage></FileRevision></HistoryRecord>"#).unwrap();
    if !bom.is_empty() {
        out.push_str(r#"<Bom name="BOM"><BomHeader assembly="Board" revision="1"/>"#);
        for p in &bom {
            let fitted = p.fit != Fit::Dnp;
            let r = id(&p.reference);
            write!(out,r#"<BomItem OEMDesignNumberRef="{r}" quantity="{}" category="ELECTRICAL" description="{}" internalPartNumber="{}"><RefDes name="{r}" populate="{fitted}"/><Characteristics category="ELECTRICAL"/></BomItem>"#,u8::from(fitted),esc(&p.fields["Comment"]),esc(&p.lcsc)).unwrap()
        }
        out.push_str("</Bom>");
    }
    out.push_str(r#"<Ecad name="ECAD"><CadHeader units="MILLIMETER"/><CadData>"#);
    for (k, role, side) in &names {
        write!(
            out,
            r#"<Layer name="{k}" layerFunction="{role}" side="{side}" polarity="POSITIVE">"#
        )
        .unwrap();
        if matches!(*role, "DRILL" | "ROUT") {
            out.push_str(r#"<Span fromLayer="TOP" toLayer="BOTTOM"/>"#)
        }
        out.push_str("</Layer>")
    }
    let total = n(physical.iter().map(|(_, t)| t).sum());
    write!(out,r#"<Stackup name="PCB" overallThickness="{total}" tolPlus="0" tolMinus="0" whereMeasured="METAL"><StackupGroup name="Board" thickness="{total}" tolPlus="0" tolMinus="0">"#).unwrap();
    for (j, (k, t)) in physical.iter().enumerate() {
        write!(out,r#"<StackupLayer layerOrGroupRef="{k}" thickness="{}" tolPlus="0" tolMinus="0" sequence="{}"/>"#,n(*t),j+1).unwrap()
    }
    out.push_str(r#"</StackupGroup></Stackup><Step name="Board"><Datum x="0" y="0"/><Profile>"#);
    contour(
        &mut out,
        v.layers["BOARD_OUTLINE"].iter().map(|i| &i.paths[0]),
        o,
    );
    out.push_str("</Profile>");
    components(&mut out, v, parts, o)?;
    for (k, role, _) in &names {
        if *role != "DIELBASE" {
            features(&mut out, k, role, &v.layers[k], o)?
        }
    }
    out.push_str("</Step></CadData></Ecad>");
    if !bom.is_empty() {
        write!(out,r#"<Avl name="Parts"><AvlHeader title="Part identities" source="PCB" author="easyeda-powertoys" datetime="{when}" version="1"/>"#).unwrap();
        for p in bom {
            write!(out, r#"<AvlItem OEMDesignNumber="{}"/>"#, id(&p.reference)).unwrap()
        }
        out.push_str("</Avl>");
    }
    out.push_str("</IPC-2581>");
    if out
        .chars()
        .any(|c| c < ' ' && !matches!(c, '\n' | '\t' | '\r'))
    {
        return Err(Invalid("Invalid XML controls".into()));
    }
    Ok(out)
}
