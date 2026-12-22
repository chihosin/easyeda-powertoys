//! Camera-facing facets of verified OBJ assemblies. Orthographic projection,
//! with separate paths on either side of the viewed board plane.
use super::*;
use crate::{paths::Vertex, virtual_layers::virtual_view};

pub type Rings = Vec<Vec<[f64; 2]>>;
#[derive(Deserialize, Serialize, Debug, Clone)]
pub struct Band(pub String, pub bool, pub String, pub Rings);
pub struct Assembly {
    pub view: FabView,
    pub rows: Value,
    placed: Vec<Model>,
    height: f64,
}

impl Assembly {
    pub fn read(
        project: &Project,
        board: Option<&str>,
        plan: Option<&Plan>,
        models: Option<&Path>,
        opt: &Options,
        footprint: Option<&str>,
    ) -> Result<Self> {
        if footprint.is_none() && plan.is_none() && project.pcb(board)?.footprints.is_empty() {
            let mut view = FabView::from_project(project, board)?;
            for key in crate::virtual_layers::KEYS {
                view.layers.insert(key.into(), vec![]);
            }
            return Ok(Self {
                view,
                rows: json!([]),
                placed: vec![],
                height: 0.,
            });
        }
        let view = virtual_view(project, board, plan, BTreeMap::new())?;
        let mut parts = read_assembly(project, board, "pcb")?;
        if let Some(p) = plan {
            parts = p.apply(&parts)?;
        }
        if let Some(reference) = footprint {
            parts.retain(|p| p.reference == reference);
            if parts.len() != 1 {
                return Err(Invalid("Select exactly one footprint".into()));
            }
        }
        let path = models.filter(|_| !opt.embedded_only);
        let mut height = 0.;
        if path.is_some() {
            let pcb = project.pcb(board)?;
            let stack = project.stackup(board, None)?;
            let mut mask = [-1.; 2];
            for item in project.document(&pcb.pcb)?.of("LAYER_PHYS")? {
                let (_, id): (String, u32) = serde_json::from_str(item.id()?)?;
                if matches!(id, 5 | 6) {
                    mask[id as usize - 5] = crate::num(&item.body["thickness"])? * MIL;
                }
            }
            if mask.iter().any(|x| *x < 0.) {
                return Err(Invalid("Invalid mask thickness".into()));
            }
            height = stack.copper_mm.iter().sum::<f64>()
                + stack.dielectric_mm.iter().sum::<f64>()
                + mask[0]
                + mask[1];
        }
        let mut scene = Scene {
            manifest: json!({}),
            ..Default::default()
        };
        models::components(&mut scene, &parts, height, path, opt)?;
        Ok(Self {
            view,
            rows: scene.manifest["components"].take(),
            placed: scene.components,
            height,
        })
    }

    pub fn fit_labels(&mut self, font: &str) -> Result<()> {
        for side in ["TOP", "BOTTOM"] {
            let mut frames = BTreeMap::new();
            for i in &self.view.layers[&format!("ASSEMBLY_OUTLINES_{side}")] {
                frames.insert(i.source.clone(), paths::bounds(&i.paths)?);
            }
            for item in self
                .view
                .layers
                .get_mut(&format!("ASSEMBLY_DESIGNATORS_{side}"))
                .into_iter()
                .flatten()
            {
                let Some(&[x, y, u, v]) = frames.get(&item.source) else {
                    continue;
                };
                let draw = |size: f64| -> Result<Vec<paths::Path>> {
                    Ok(easyeda_powertoys_text::strokes(
                        &item.label,
                        "CENTER_MIDDLE",
                        size / MIL,
                        side == "BOTTOM",
                        false,
                        font,
                    )
                    .map_err(Invalid)?
                    .into_iter()
                    .map(|p| {
                        p.into_iter()
                            .map(|[a, b]| {
                                Vertex::new([(x + u) * 0.5 + a * MIL, (y + v) * 0.5 - b * MIL], 0.)
                            })
                            .collect()
                    })
                    .collect())
                };
                let [a, b, c, d] = paths::bounds(&draw(1.)?)?;
                let size = 2.5_f64
                    .min(0.78 * (u - x) / (c - a))
                    .min(0.72 * (v - y) / (d - b));
                item.paths = draw(size)?;
                item.width = size * 0.135;
            }
        }
        Ok(())
    }

    pub fn isolate(&mut self, reference: &str) -> Result<[f64; 4]> {
        for (key, items) in &mut self.view.layers {
            if key != "BOARD_OUTLINE" {
                items.retain(|i| i.source.split('/').next() == Some(reference));
            }
        }
        paths::bounds(
            self.view
                .layers
                .iter()
                .filter(|(k, _)| k.as_str() != "BOARD_OUTLINE")
                .flat_map(|(_, items)| items)
                .flat_map(|item| &item.paths),
        )
    }

    pub fn accepts(&self, faces: &[Band]) -> bool {
        self.placed
            .iter()
            .all(|m| faces.iter().any(|b| b.0 == m.name))
            && faces.iter().all(|Band(r, _, shade, rings)| {
                !rings.is_empty()
                    && self.placed.iter().any(|m| m.name == *r)
                    && (shade.is_empty() || valid_color(shade))
                    && rings.iter().all(|ring| {
                        ring.len() >= 4
                            && ring.first() == ring.last()
                            && ring
                                .iter()
                                .flatten()
                                .all(|v| v.is_finite() && v.abs() <= 1e6)
                    })
            })
    }

    pub fn project(&self, top: bool) -> Vec<Band> {
        let mut pieces = vec![];
        for model in &self.placed {
            for shell in &model.shells {
                for (back, z, bands) in surface(shell, top, self.height, color(&model.color)) {
                    pieces.push((!back, z, &model.name, bands));
                }
            }
        }
        pieces.sort_by(|a, b| {
            a.0.cmp(&b.0)
                .then_with(|| a.1.total_cmp(&b.1))
                .then_with(|| a.2.cmp(b.2))
        });
        let mut output = vec![];
        for (front, _, name, bands) in pieces {
            for (shade, rings) in bands {
                if !rings.is_empty() {
                    output.push(Band(name.clone(), !front, shade, rings));
                }
            }
        }
        output
    }
}

fn clip(points: &[Point; 3], back: bool) -> Vec<(f64, f64)> {
    let mut out = Vec::new();
    let mut a = points[2];
    for &b in points {
        if (a[2] < 0.) != (b[2] < 0.) {
            let t = a[2] / (a[2] - b[2]);
            out.push((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t));
        }
        if (b[2] < 0.) == back {
            out.push((b[0], b[1]));
        }
        a = b;
    }
    out
}

fn rings(polys: Vec<Polygon>) -> Rings {
    let united = merge([MultiPolygon(polys)]);
    united
        .iter()
        .flat_map(|p| std::iter::once(p.exterior()).chain(p.interiors()))
        .map(|ring| {
            ring.0
                .iter()
                .map(|p| [p.x, p.y].map(|n| (n * 1e6).round() / 1e6))
                .collect()
        })
        .collect()
}

type Surface = (bool, f64, Vec<(String, Rings)>);
fn surface(shell: &Shell, top: bool, height: f64, rgb: [u8; 3]) -> Vec<Surface> {
    let dir = if top { 1. } else { -1. };
    let z0 = if top { height } else { 0. };
    let mut polygons = BTreeMap::<(bool, String), Vec<(f64, Polygon)>>::new();
    for face in shell {
        let triangle = &face[0];
        let [a, b, c] = [triangle[0], triangle[1], triangle[2]];
        let [x, y, z]: Point = std::array::from_fn(|i| b[i] - a[i]);
        let [u, v, w]: Point = std::array::from_fn(|i| c[i] - a[i]);
        let (nx, ny, nz) = (y * w - z * v, z * u - x * w, (x * v - y * u) * dir);
        if nz <= 1e-12 {
            continue;
        }
        let light = (-0.45 * dir * nx + 0.55 * ny + 0.7 * nz) / nx.hypot(ny).hypot(nz);
        let tone = (light * 10.).trunc().clamp(0., 10.);
        let [r, g, b_] =
            rgb.map(|c| ((c as f64) * (0.53 + 0.08 * tone) + tone * 3.).round_ties_even() as u8);
        let shade = format!("#{r:02x}{g:02x}{b_:02x}");
        let points = [a, b, c].map(|[x, y, z]| [x, -y, (z - z0) * dir]);
        for back in [true, false] {
            if !points.iter().any(|p| (p[2] < 0.) == back) {
                continue;
            }
            let ring = clip(&points, back);
            if ring.len() >= 3 {
                let poly = Polygon::new(ring.into(), vec![]);
                polygons
                    .entry((back, shade.clone()))
                    .or_default()
                    .push((points.iter().map(|p| p[2]).sum::<f64>() / 3., poly));
            }
        }
    }
    let mut output = vec![];
    for back in [true, false] {
        let mut all = vec![];
        let mut buckets = vec![];
        for ((hidden, shade), pieces) in &polygons {
            if *hidden != back {
                continue;
            }
            let depth = pieces.iter().map(|p| p.0).sum::<f64>() / pieces.len() as f64;
            let shapes = pieces.iter().map(|p| p.1.clone()).collect::<Vec<_>>();
            all.extend(shapes.iter().cloned());
            buckets.push((depth, shade.clone(), rings(shapes)));
        }
        if !all.is_empty() {
            buckets.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
            let depth = buckets.last().unwrap().0;
            let mut bands = vec![(String::new(), rings(all))];
            bands.extend(buckets.into_iter().map(|(_, s, r)| (s, r)));
            output.push((back, depth, bands));
        }
    }
    output
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn triangle_straddles_plane() {
        let tri = [[0., 0., -1.], [1., 0., 1.], [0., 1., 1.]];
        assert_eq!(clip(&tri, true), vec![(0., 0.5), (0., 0.), (0.5, 0.)]);
        assert_eq!(clip(&tri, false).len(), 4);
        let shell = vec![vec![tri.to_vec()]];
        assert_eq!(surface(&shell, true, 0., [128; 3]).len(), 2);
        assert!(surface(&shell, false, 0., [128; 3]).is_empty());
    }
}
