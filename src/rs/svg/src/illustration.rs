//! Vector contour fitting and compositing of assembly mesh projections.
use super::*;
use easyeda_powertoys_fab::solid::projection::{Band, Rings};

pub fn kind(key: &str) -> Option<(&'static str, &'static str)> {
    for side in ["TOP", "BOTTOM"] {
        for (prefix, suffix, mode) in [
            ("ILLUSTRATION", "", "shaded"),
            ("ASSEMBLY_HLR", "", "detail"),
            ("ASSEMBLY_HLR", "_DETAIL", "detail"),
            ("ASSEMBLY_HLR", "_OUTLINE", "outline"),
            ("ASSEMBLY_BOUNDS", "_MODEL", "model"),
            ("ASSEMBLY_BOUNDS", "_PADS", "pads"),
        ] {
            if key == format!("{prefix}_{side}{suffix}") {
                return Some((side, mode));
            }
        }
    }
    None
}

#[derive(Deserialize, Clone)]
#[serde(default, deny_unknown_fields)]
pub struct ProjectionStyle {
    pub line_mode: String,
    pub arc_tolerance_mm: f64,
    pub outline_width_mm: f64,
    pub detail_width_mm: f64,
}
impl Default for ProjectionStyle {
    fn default() -> Self {
        Self {
            line_mode: "arcs".into(),
            arc_tolerance_mm: 0.005,
            outline_width_mm: 0.025,
            detail_width_mm: 0.01375,
        }
    }
}
impl ProjectionStyle {
    pub fn validate(&self) -> Result<()> {
        if !matches!(self.line_mode.as_str(), "lines" | "arcs" | "curves")
            || !(1e-6..=1.).contains(&self.arc_tolerance_mm)
            || ![self.outline_width_mm, self.detail_width_mm]
                .iter()
                .all(|n| (0.0..=10.).contains(n))
        {
            return Err(Invalid("Invalid projection style".into()));
        }
        Ok(())
    }
}

pub struct Projection<'a> {
    pub faces: &'a [Band],
    pub style: ProjectionStyle,
}

fn curve(r: &[[f64; 2]], i: usize, tolerance: f64) -> Option<(usize, f64, f64, f64, f64)> {
    if i + 4 >= r.len() {
        return None;
    }
    let [mut x, mut y] = r[i];
    let (a, b) = (r[i + 2][0] - x, r[i + 2][1] - y);
    let (c, d) = (r[i + 4][0] - x, r[i + 4][1] - y);
    let det = 2. * (a * d - b * c);
    if det.abs() < 1e-12 {
        return None;
    }
    let cx = x + ((a * a + b * b) * d - (c * c + d * d) * b) / det;
    let cy = y + ((c * c + d * d) * a - (a * a + b * b) * c) / det;
    let radius = (cx - x).hypot(cy - y);
    let mut sweep = 0.;
    let mut j = i;
    while j + 1 < r.len() {
        let [x1, y1] = r[j + 1];
        let step = ((x - cx) * (y1 - cy) - (y - cy) * (x1 - cx))
            .atan2((x - cx) * (x1 - cx) + (y - cy) * (y1 - cy));
        if step * det <= 0.
            || step.abs() > 0.55
            || (sweep + step).abs() > std::f64::consts::FRAC_PI_2
            || ((x1 - cx).hypot(y1 - cy) - radius).abs() > tolerance
            || (((x + x1) * 0.5 - cx).hypot((y + y1) * 0.5 - cy) - radius).abs() > tolerance
        {
            break;
        }
        sweep += step;
        j += 1;
        (x, y) = (x1, y1);
    }
    (j >= i + 4 && sweep.abs() > 1e-4).then_some((j, cx, cy, radius, sweep))
}
fn contour(rings: &Rings, style: &ProjectionStyle) -> Result<String> {
    let mut cmd = vec![];
    for ring in rings {
        if ring.len() < 4
            || ring.first() != ring.last()
            || ring
                .iter()
                .flatten()
                .any(|n| !n.is_finite() || n.abs() > 1e6)
        {
            return Err(Invalid("Invalid projection ring".into()));
        }
        cmd.push(format!("M {} {}", f(ring[0][0]), f(ring[0][1])));
        let mut i = 0;
        while i < ring.len() - 1 {
            let fit = if style.line_mode == "lines" {
                None
            } else {
                curve(ring, i, style.arc_tolerance_mm)
            };
            if let Some((j, cx, cy, r, theta)) = fit {
                if style.line_mode == "curves"
                    && r * theta.abs().powi(6) * 2e-5 <= style.arc_tolerance_mm
                {
                    let k = 4. / 3. * (theta / 4.).tan();
                    let [x, y] = ring[i];
                    let [u, v] = ring[j];
                    cmd.push("C".into());
                    cmd.extend(
                        [
                            x - k * (y - cy),
                            y + k * (x - cx),
                            u + k * (v - cy),
                            v - k * (u - cx),
                        ]
                        .map(f),
                    );
                } else {
                    cmd.push(format!("A {} {} 0 0 {}", f(r), f(r), u8::from(theta > 0.)));
                }
                i = j;
            } else {
                cmd.push("L".into());
                i += 1;
            }
            cmd.extend(ring[i].map(f));
        }
        cmd.push("Z".into());
    }
    Ok(cmd.join(" "))
}

impl Projection<'_> {
    pub(super) fn render(
        &self,
        view: &FabView,
        layer: &str,
        meta: bool,
        isolated: bool,
    ) -> Result<Vec<String>> {
        let (side, mode) = kind(layer).ok_or_else(|| Invalid("Unknown projection".into()))?;
        let mut out = vec![];
        self.style.validate()?;
        let mut placed = std::collections::BTreeSet::new();
        for Band(reference, back, shade, rings) in self.faces {
            placed.insert(reference);
            if mode == "pads" || mode != "shaded" && !shade.is_empty() {
                continue;
            }
            if !shade.is_empty()
                && (shade.len() != 7
                    || !shade.starts_with('#')
                    || !shade[1..].bytes().all(|b| b.is_ascii_hexdigit()))
            {
                return Err(Invalid("Invalid projection color".into()));
            }
            let bbox;
            let shapes = if mode == "model" {
                let (mut x, mut y, mut u, mut v) = (
                    f64::INFINITY,
                    f64::INFINITY,
                    f64::NEG_INFINITY,
                    f64::NEG_INFINITY,
                );
                for &[a, b] in rings.iter().flatten() {
                    x = x.min(a);
                    y = y.min(b);
                    u = u.max(a);
                    v = v.max(b);
                }
                bbox = vec![vec![[x, y], [u, y], [u, v], [x, v], [x, y]]];
                &bbox
            } else {
                rings
            };
            let mut attrs = if meta {
                format!(
                    r#" data-source="{}" data-kind="projection""#,
                    esc(reference)
                )
            } else {
                String::new()
            };
            if *back && !isolated {
                attrs.push_str(r#" mask="url(#open-space)""#);
            }
            let (stroke, fill, width) = if shade.is_empty() {
                (
                    "#18212c",
                    match mode {
                        "detail" => "#ffffff",
                        "shaded" => "#232e3c",
                        _ => "none",
                    },
                    self.style.outline_width_mm,
                )
            } else {
                (shade.as_str(), shade.as_str(), self.style.detail_width_mm)
            };
            out.push(format!(
                r#"<path{attrs} d="{}" fill="{fill}" stroke="{stroke}" stroke-width="{}"/>"#,
                contour(shapes, &self.style)?,
                f(width)
            ));
        }
        let key = format!("ASSEMBLY_OUTLINES_{side}");
        for item in view.layers.get(&key).into_iter().flatten() {
            if !placed.contains(&item.source) || mode == "pads" {
                let fallback = Item {
                    kind: "fallback",
                    width: 0.055,
                    ..item.clone()
                };
                out.push(draw(&fallback, view.origin, "#c3cfdd", meta)?);
            }
        }
        Ok(out)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn chained_circle() {
        let points = (0..64)
            .map(|i| {
                let (s, c) = (i as f64 * std::f64::consts::TAU / 64.).sin_cos();
                [c, s]
            })
            .chain([[1., 0.]])
            .collect();
        let rings = vec![points];
        for (mode, cmd) in [("lines", " L "), ("arcs", " A "), ("curves", " C ")] {
            let style = ProjectionStyle {
                line_mode: mode.into(),
                ..Default::default()
            };
            assert!(contour(&rings, &style).unwrap().contains(cmd));
        }
    }
}
