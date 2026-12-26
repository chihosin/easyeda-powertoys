use super::num;
use easyeda_powertoys_core::{
    Error::Invalid,
    Result,
    pcb::{MIL, Pose},
};
use serde_json::Value;
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Vertex {
    pub x: f64,
    pub y: f64,
    pub angle: f64,
}
pub type Path = Vec<Vertex>;
impl Vertex {
    pub fn new([x, y]: [f64; 2], angle: f64) -> Self {
        Self { x, y, angle }
    }
    pub fn arc(self, start: Self) -> [f64; 3] {
        let (dx, dy) = (self.x - start.x, self.y - start.y);
        let half = self.angle.to_radians() / 2.;
        let f = 0.5 / half.tan();
        [
            start.x + dx / 2. + dy * f,
            start.y + dy / 2. - dx * f,
            dx.hypot(dy) / (2. * half.abs().sin()),
        ]
    }
    fn joins(self, other: Self) -> bool {
        (self.x * 1e6).round() == (other.x * 1e6).round()
            && (self.y * 1e6).round() == (other.y * 1e6).round()
    }
}
pub fn bounds<'a>(paths: impl IntoIterator<Item = &'a Path>) -> Result<[f64; 4]> {
    let [x, y, u, v] = path_bounds(paths)?;
    if x >= u || y >= v {
        return Err(Invalid("Invalid outline".into()));
    }
    Ok([x, y, u, v])
}

/// Bounds of centerlines and filled paths, including zero-width or zero-height lines.
pub fn path_bounds<'a>(paths: impl IntoIterator<Item = &'a Path>) -> Result<[f64; 4]> {
    let mut low = [f64::INFINITY; 2];
    let mut high = [f64::NEG_INFINITY; 2];
    let mut add = |x: f64, y: f64| {
        low[0] = low[0].min(x);
        low[1] = low[1].min(y);
        high[0] = high[0].max(x);
        high[1] = high[1].max(y);
    };
    for p in paths {
        for v in p {
            add(v.x, v.y)
        }
        for pair in p.windows(2) {
            let (a, b) = (pair[0], pair[1]);
            if b.angle == 0. {
                continue;
            }
            let [x, y, r] = b.arc(a);
            let start = (y - a.y).atan2(a.x - x).to_degrees();
            for (d, dx, dy) in [(0., r, 0.), (90., 0., -r), (180., -r, 0.), (270., 0., r)] {
                if ((d - start) * b.angle.signum()).rem_euclid(360.) <= b.angle.abs() {
                    add(x + dx, y + dy)
                }
            }
        }
    }
    if low[0] > high[0] || low[1] > high[1] {
        return Err(Invalid("Invalid outline".into()));
    }
    Ok([low[0], low[1], high[0], high[1]])
}

pub fn aperture(
    [x, y]: [f64; 2],
    width: f64,
    height: f64,
    angle: f64,
    kind: &str,
    radius: f64,
) -> Result<Path> {
    let (w, h) = (width / 2., height / 2.);
    let r = match kind {
        "ROUND" | "ELLIPSE" if w == h => w,
        "OVAL" | "SLOT" => w.min(h),
        "RECT" => radius,
        _ => return Err(Invalid(format!("Invalid aperture {kind}"))),
    };
    if w.min(h) <= 0. || r < 0. || r > w.min(h) {
        return Err(Invalid("Invalid aperture dimensions".into()));
    }
    let (s, c) = angle.to_radians().sin_cos();
    let mut pts = Path::new();
    for (dx, dy, a) in [
        (-w + r, -h, 0.),
        (w - r, -h, 0.),
        (w, -h + r, -90.),
        (w, h - r, 0.),
        (w - r, h, -90.),
        (-w + r, h, 0.),
        (-w, h - r, -90.),
        (-w, -h + r, 0.),
        (-w + r, -h, -90.),
    ] {
        let v = Vertex {
            x: x + dx * c + dy * s,
            y: y - dx * s + dy * c,
            angle: a,
        };
        if pts.last().is_none_or(|p| p.x != v.x || p.y != v.y) {
            pts.push(v)
        }
    }
    Ok(pts)
}

pub fn native_path(raw: &Value, pose: Pose, scale: f64) -> Result<Path> {
    let get = |i: usize| num(&raw[i]);
    if raw[0] == "CIRCLE" {
        let d = get(3)? * 2. * MIL * scale;
        return aperture(
            pose.world(get(1)? * scale, get(2)? * scale),
            d,
            d,
            0.,
            "ROUND",
            0.,
        );
    }
    if raw[0] == "R" {
        let (w, h, angle) = (get(3)?, get(4)?, get(5)?);
        let (s, c) = angle.to_radians().sin_cos();
        return aperture(
            pose.world(
                (get(1)? + (w * c + h * s) / 2.) * scale,
                (get(2)? + (w * s - h * c) / 2.) * scale,
            ),
            w * MIL * scale,
            h * MIL * scale,
            pose.angle(angle),
            "RECT",
            get(6)? * MIL * scale,
        );
    }
    let mut pts = vec![Vertex::new(
        pose.world(get(0)? * scale, get(1)? * scale),
        0.,
    )];
    let mut i = 2;
    while i < super::array(raw)?.len() {
        let mut a = 0.;
        if raw[i] == "ARC" {
            a = get(i + 1)?;
            if a == 0. || a.abs() >= 360. {
                return Err(Invalid("Invalid arc".into()));
            }
            i += 2;
        } else if raw[i] == "L" {
            i += 1
        } else if i == 2 || raw[i].is_string() {
            return Err(Invalid("Unknown path operator".into()));
        }
        let v = Vertex::new(
            pose.world(get(i)? * scale, get(i + 1)? * scale),
            if pose.layer == 2 { -a } else { a },
        );
        let prev = pts[pts.len() - 1];
        if v.x != prev.x || v.y != prev.y {
            pts.push(v)
        } else if a != 0. {
            return Err(Invalid("Arc has zero chord".into()));
        }
        i += 2;
    }
    if pts.len() < 2 {
        return Err(Invalid("Collapsed path".into()));
    }
    Ok(pts)
}

pub fn profile(mut paths: Vec<Path>) -> Result<Vec<Path>> {
    if paths.is_empty() {
        return Err(Invalid("Missing board outline".into()));
    }
    let mut rings = vec![];
    while !paths.is_empty() {
        let mut r = paths.remove(0);
        while !r[r.len() - 1].joins(r[0]) {
            let end = r[r.len() - 1];
            let mut hits = vec![];
            for (i, p) in paths.iter().enumerate() {
                if end.joins(p[0]) {
                    hits.push((i, false))
                }
                if end.joins(p[p.len() - 1]) {
                    hits.push((i, true))
                }
            }
            let [(i, reverse)] = hits[..] else {
                return Err(Invalid(format!("Open or branched outline at {end:?}")));
            };
            let p = paths.remove(i);
            if reverse {
                r.extend(p.windows(2).rev().map(|a| Vertex {
                    angle: -a[1].angle,
                    ..a[0]
                }))
            } else {
                r.extend(p.into_iter().skip(1))
            }
        }
        rings.push((bounds([&r])?[0], r))
    }
    rings.sort_by(|a, b| a.0.total_cmp(&b.0));
    Ok(rings.into_iter().map(|(_, r)| r).collect())
}

#[cfg(test)]
mod drawing_tests {
    use super::*;
    #[test]
    fn rotated_bottom_silk_uses_the_top_left_anchor() {
        let raw = serde_json::json!(["R", 100, 200, 60, 30, 180, 0]);
        let path = native_path(&raw, Pose::new(0., 0., 0., 1).unwrap(), 1.).unwrap();
        let expected = [40., -230., 100., -200.];
        for (actual, mil) in bounds([&path]).unwrap().into_iter().zip(expected) {
            assert!((actual - mil * MIL).abs() < 1e-9);
        }
    }

    #[test]
    fn centers_and_lower_arc_extrema() {
        let horizontal = vec![Vertex::new([0., 3.], 0.), Vertex::new([2., 3.], 0.)];
        assert!(bounds([&horizontal]).is_err());
        assert_eq!(path_bounds([&horizontal]).unwrap(), [0., 3., 2., 3.]);
        let bottom = vec![Vertex::new([-1., 0.], 0.), Vertex::new([1., 0.], 180.)];
        let extents = path_bounds([&bottom]).unwrap();
        assert!((extents[3] - 1.).abs() < 1e-9);
    }
}
