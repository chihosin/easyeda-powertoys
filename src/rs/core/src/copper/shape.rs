use crate::{
    Error,
    Error::Invalid,
    Result,
    pcb::{MIL, Pose},
};
use geos::{CoordSeq, Geom, Geometry as G};
use serde_json::Value;
use std::f64::consts::FRAC_PI_4;

impl From<geos::Error> for Error {
    fn from(e: geos::Error) -> Self {
        Invalid(e.to_string())
    }
}
pub(super) type XY = [f64; 2];
pub(super) fn number(v: &Value) -> Result<f64> {
    v.as_f64()
        .filter(|x| x.is_finite())
        .ok_or_else(|| Invalid(format!("Expected finite number, got {v}")))
}
pub(super) fn array(v: &Value) -> Result<&[Value]> {
    v.as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| Invalid("Expected array of geometry records".into()))
}
pub(super) fn line(points: &[XY]) -> Result<G> {
    Ok(G::create_line_string(CoordSeq::new_from_vec(points)?)?)
}
pub(super) fn circle(at: XY, r: f64, n: i32) -> Result<G> {
    if r <= 0. {
        return Err(Invalid("Invalid radius".into()));
    }
    Ok(G::create_point(CoordSeq::new_from_vec(&[at])?)?.buffer(r, n)?)
}
fn rect(x: f64, y: f64, w: f64, h: f64, r: f64) -> Result<G> {
    if r < 0. || 2. * r >= w.min(h) {
        return Err(Invalid("Invalid rounded rectangle".into()));
    }
    Ok(G::create_rectangle(x + r, y + r, x + w - r, y + h - r)?.buffer(r, 96)?)
}
pub(super) fn union(parts: Vec<G>) -> Result<G> {
    Ok(G::create_geometry_collection(parts)?.unary_union()?)
}
pub(super) fn path(row: &Value, scale: f64) -> Result<Vec<XY>> {
    let vals = array(row)?;
    if vals.len() < 4 {
        return Err(Invalid("Incomplete path".into()));
    }
    let mut pts = vec![[number(&vals[0])?, number(&vals[1])?]];
    let mut tail = &vals[2..];
    while let Some((op, mut rest)) = tail.split_first() {
        match op.as_str() {
            Some("L") => {
                let mut n = 0;
                while let [x, y, more @ ..] = rest {
                    if !x.is_number() {
                        break;
                    }
                    pts.push([number(x)?, number(y)?]);
                    rest = more;
                    n += 1;
                }
                if n == 0 {
                    return Err(Invalid("Empty line".into()));
                }
            }
            Some("ARC") if rest.len() >= 3 => {
                let theta = number(&rest[0])?;
                let x = number(&rest[1])?;
                let y = number(&rest[2])?;
                let [a, b] = *pts.last().unwrap();
                if !(1e-6..359.999999).contains(&theta.abs()) || (x == a && y == b) {
                    return Err(Invalid("Invalid arc".into()));
                }
                let sweep = theta.to_radians();
                let off = 0.5 / (sweep / 2.).tan();
                let cx = (a + x) / 2. - (y - b) * off;
                let cy = (b + y) / 2. + (x - a) * off;
                let radius = (x - cx).hypot(y - cy);
                let step = FRAC_PI_4.min(2. * (1. - 0.01 / radius).max(-1.).acos());
                let n = (sweep.abs() / step).ceil() as usize;
                if !(1..=4096).contains(&n) {
                    return Err(Invalid("Arc subdivision out of range".into()));
                }
                for i in 1..n {
                    let (s, c) = (sweep * i as f64 / n as f64).sin_cos();
                    pts.push([
                        cx + (a - cx) * c - (b - cy) * s,
                        cy + (a - cx) * s + (b - cy) * c,
                    ]);
                }
                pts.push([x, y]);
                rest = &rest[3..];
            }
            _ => return Err(Invalid(format!("Unsupported path operation {op}"))),
        }
        tail = rest;
    }
    Ok(pts
        .into_iter()
        .map(|[x, y]| [x * scale, -y * scale])
        .collect())
}
fn ring(mut pts: Vec<XY>) -> Result<G> {
    if pts.len() < 4 {
        return Err(Invalid("Incomplete contour".into()));
    }
    let [x, y] = pts[0];
    let end = pts.last_mut().unwrap();
    if (end[0] - x).hypot(end[1] - y) > 1e-4 {
        return Err(Invalid("Open contour".into()));
    }
    *end = [x, y];
    let g = G::create_polygon(
        G::create_linear_ring(CoordSeq::new_from_vec(&pts)?)?,
        vec![],
    )?;
    if !g.is_valid()? || g.is_empty()? {
        return Err(Invalid("Invalid polygon".into()));
    }
    Ok(g)
}

pub(super) fn outline(paths: Vec<&Value>) -> Result<G> {
    let mut lines = vec![];
    let mut edge = G::create_empty_polygon()?;
    for row in paths {
        if row[0] == "R" {
            if array(row)?.len() != 7 || number(&row[5])? != 0. {
                return Err(Invalid("Unsupported board rectangle".into()));
            }
            let rect = rect(
                number(&row[1])? * MIL,
                -number(&row[2])? * MIL,
                number(&row[3])? * MIL,
                number(&row[4])? * MIL,
                number(&row[6])? * MIL,
            )?;
            edge = edge.sym_difference(&rect)?;
        } else if row[0] == "CIRCLE" {
            edge = edge.sym_difference(&circle(
                [number(&row[1])? * MIL, -number(&row[2])? * MIL],
                number(&row[3])? * MIL,
                96,
            )?)?;
        } else {
            lines.push(line(&path(row, MIL)?)?);
        }
    }
    if !lines.is_empty() {
        let (polys, cut, dangles, bad) = G::create_multiline_string(lines)?.polygonize_full()?;
        for g in [cut, dangles, bad].into_iter().flatten() {
            if !g.is_empty()? {
                return Err(Invalid("Incomplete board outline".into()));
            }
        }
        for n in 0..polys.get_num_geometries()? {
            let ext = polys.get_geometry_n(n)?.get_exterior_ring()?.clone()?;
            edge = edge.sym_difference(&G::create_polygon(ext, vec![])?)?;
        }
    }
    if edge.is_empty()? || !edge.is_valid()? {
        return Err(Invalid("Invalid outline".into()));
    }
    Ok(edge)
}
pub(super) fn pad(kind: &str, [x, y]: XY, w: f64, h: f64, angle: f64) -> Result<G> {
    if w.min(h) <= 0. {
        return Err(Invalid("Invalid pad size".into()));
    }
    let (s, c) = angle.to_radians().sin_cos();
    let local = match kind {
        "RECT" => rect(-w / 2., -h / 2., w, h, 0.)?,
        "SLOT" | "OVAL" => {
            let r = w.min(h) / 2.;
            let (a, b) = (w / 2. - r, h / 2. - r);
            line(&[[-a, -b], [a, b]])?.buffer(r, 48)?
        }
        "ROUND" | "ELLIPSE" => circle([0., 0.], 1., 48)?
            .transform_xy(|u, v| Ok::<_, geos::Error>((u * w / 2., v * h / 2.)))?,
        _ => return Err(Invalid(format!("Unsupported pad shape {kind}"))),
    };
    local.transform_xy(|u, v| Ok::<_, Error>((x + u * c + v * s, y - u * s + v * c)))
}
pub(super) fn land(spec: &Value, pose: Pose, center: XY, angle: f64) -> Result<G> {
    if spec["padType"] == "POLYGON" {
        let pts = path(&spec["path"], 1.)?;
        return ring(pts.into_iter().map(|[x, y]| pose.world(x, -y)).collect());
    }
    if spec["radius"].as_f64().is_some_and(|r| r != 0.) {
        return Err(Invalid("Rounded land unsupported".into()));
    }
    pad(
        spec["padType"].as_str().unwrap_or(""),
        center,
        number(&spec["width"])? * MIL,
        number(&spec["height"])? * MIL,
        angle,
    )
}
pub(super) fn poured(fills: &Value, width: f64) -> Result<G> {
    if width <= 0. {
        return Err(Invalid("Invalid pour fineness".into()));
    }
    let mut shapes = vec![];
    for fill in array(fills)? {
        let thickness = number(&fill["strokeWidth"])?;
        let solid = fill["fill"] == true && thickness == 0.;
        if !solid && !(fill["fill"] == false && thickness > 0.) {
            return Err(Invalid("Unsupported fill".into()));
        }
        let mut g = G::create_empty_polygon()?;
        for p in array(&fill["path"])? {
            let pts = path(p, MIL * 10.)?;
            if solid {
                g = g.sym_difference(&ring(pts)?)?;
            } else {
                shapes.push(line(&pts)?.buffer(thickness * 5. * MIL, 32)?);
            }
        }
        if solid {
            if g.is_empty()? {
                return Err(Invalid("Empty pour contour".into()));
            }
            shapes.push(g.buffer(width / 2., 32)?);
        }
    }
    if shapes.is_empty() {
        return Err(Invalid("Missing pour geometry".into()));
    }
    union(shapes)
}
