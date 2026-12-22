//! Board and fixture solids in mm, Y up, canvas origin. No CAD runtime required.
mod glb;
mod models;
pub mod projection;
mod step;
use crate::{
    FabView, Item,
    assembly::{Plan, read_assembly},
    paths,
};
use easyeda_powertoys_core::{
    Error::Invalid, Project, Result, decode_json, pcb::MIL, stackup::Stackup,
};
use geo::{
    Area, BooleanOps, BoundingRect, Buffer, Coord, LineString, MapCoords, MultiPolygon, Orient,
    Polygon, Validation,
    algorithm::{bool_ops::unary_union, orient::Direction},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{collections::BTreeMap, path::Path};

type Point = [f64; 3];
type Shell = Vec<Vec<Vec<Point>>>;
type Shape = MultiPolygon<f64>;
struct Model {
    name: String,
    color: String,
    shells: Vec<Shell>,
}
struct Layer {
    name: String,
    color: String,
    opacity: f64,
    geom: Shape,
    z: f64,
    top: f64,
}
#[derive(Default)]
struct Scene {
    layers: Vec<Layer>,
    components: Vec<Model>,
    manifest: Value,
}

fn valid_color(v: &str) -> bool {
    v.starts_with('#') && v.len() == 7 && v[1..].bytes().all(|b| b.is_ascii_hexdigit())
}
fn color(v: &str) -> [u8; 3] {
    std::array::from_fn(|i| u8::from_str_radix(&v[2 * i + 1..2 * i + 3], 16).unwrap())
}

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(default, deny_unknown_fields)]
pub struct Options {
    pub layer: String,
    pub thickness_mm: f64,
    pub z_mm: f64,
    pub arc_segments: usize,
    pub copper_color: String,
    pub outline_color: String,
    pub board_cutout_color: String,
    pub outline_width_mm: f64,
    pub include_copper: bool,
    pub include_board_outline: bool,
    pub include_board_cutouts: bool,
    pub drill_hole_mode: String,
    pub max_boolean_drill_cuts: usize,
    pub drill_hole_color: String,
    pub drill_plated_hole_color: String,
    pub drill_non_plated_hole_color: String,
    pub drill_overlay_thickness_mm: f64,
    pub drill_minimum_diameter_mm: f64,
    pub drill_hole_shape: String,
    pub drill_plated_ring_shape: String,
    pub drill_ring_width_mm: f64,
    pub fuse_copper: bool,
    pub drills: String,
    pub via_barrels: bool,
    pub outer_copper: bool,
    pub inner_copper: bool,
    pub component_copper: bool,
    pub board_copper: bool,
    pub copper_polygons: bool,
    pub silkscreen: bool,
    pub designators: bool,
    pub footprint_graphics: bool,
    pub board_graphics: bool,
    pub component_models: bool,
    pub embedded_only: bool,
    pub require_models: bool,
    pub exclude_component_models: Vec<String>,
    pub mask_color: String,
    pub mask_opacity: f64,
    pub step_schema: String,
    pub compression: String,
    pub surface_mode: String,
    pub texture_ppm: f64,
    pub texture_max_size: usize,
    pub metadata: String,
    pub html_viewer: bool,
}
impl Default for Options {
    fn default() -> Self {
        Self {
            layer: "BOTTOM".into(),
            thickness_mm: 0.035,
            z_mm: 0.0,
            arc_segments: 32,
            copper_color: "#B87333".into(),
            outline_color: "#FFFF00".into(),
            board_cutout_color: "#FFFF00".into(),
            outline_width_mm: 0.2,
            include_copper: true,
            include_board_outline: true,
            include_board_cutouts: true,
            drill_hole_mode: "cut".into(),
            max_boolean_drill_cuts: 128,
            drill_hole_color: "#FFFFFF".into(),
            drill_plated_hole_color: "".into(),
            drill_non_plated_hole_color: "".into(),
            drill_overlay_thickness_mm: 0.001,
            drill_minimum_diameter_mm: 0.0,
            drill_hole_shape: "solid".into(),
            drill_plated_ring_shape: "annulus".into(),
            drill_ring_width_mm: 0.1,
            fuse_copper: true,
            drills: "cut".into(),
            via_barrels: false,
            outer_copper: true,
            inner_copper: false,
            component_copper: true,
            board_copper: true,
            copper_polygons: true,
            silkscreen: true,
            designators: false,
            footprint_graphics: true,
            board_graphics: true,
            component_models: true,
            embedded_only: false,
            require_models: false,
            exclude_component_models: vec![],
            mask_color: "#126043".into(),
            mask_opacity: 0.85,
            step_schema: "ap242".into(),
            compression: "plain".into(),
            surface_mode: "texture".into(),
            texture_ppm: 40.0,
            texture_max_size: 4096,
            metadata: "component".into(),
            html_viewer: false,
        }
    }
}
impl Options {
    fn validate(&self) -> Result<()> {
        if self.compression != "plain" {
            return Err(Invalid("Draco compression is unavailable".into()));
        }
        let sizes = [
            self.thickness_mm,
            self.outline_width_mm,
            self.drill_ring_width_mm,
            self.drill_overlay_thickness_mm,
        ];
        if !sizes.iter().all(|d| (1e-5..=1e6).contains(d))
            || !(0.0..=1e6).contains(&self.drill_minimum_diameter_mm)
            || !(0.0..=1e6).contains(&self.z_mm.abs())
            || !(8..=512).contains(&self.arc_segments)
            || !(0.0..=1.0).contains(&self.mask_opacity)
            || !(25. / 25.4..=500.).contains(&self.texture_ppm)
            || !(16..=8192).contains(&self.texture_max_size)
            || !matches!(self.drills.as_str(), "cut" | "none")
            || !matches!(
                self.drill_hole_mode.as_str(),
                "cut" | "overlay" | "none" | "auto"
            )
            || !matches!(self.drill_hole_shape.as_str(), "solid" | "ring")
            || !matches!(self.drill_plated_ring_shape.as_str(), "annulus" | "pad")
            || !matches!(self.metadata.as_str(), "component" | "minimal")
            || !matches!(self.surface_mode.as_str(), "texture" | "geometry")
            || !matches!(self.step_schema.as_str(), "ap214" | "ap242")
            || self.exclude_component_models.iter().any(String::is_empty)
            || [
                &self.copper_color,
                &self.mask_color,
                &self.drill_hole_color,
                &self.outline_color,
                &self.board_cutout_color,
            ]
            .iter()
            .any(|c| !valid_color(c))
            || [
                &self.drill_plated_hole_color,
                &self.drill_non_plated_hole_color,
            ]
            .iter()
            .any(|c| !c.is_empty() && !valid_color(c))
        {
            return Err(Invalid("Invalid 3D option".into()));
        }
        Ok(())
    }
}
fn merge(items: impl IntoIterator<Item = Shape>) -> Shape {
    let regions = items
        .into_iter()
        .flat_map(|s| s.0)
        .map(|p| p.orient(Direction::Default))
        .collect::<Vec<_>>();
    if regions.is_empty() {
        Shape::new(vec![])
    } else {
        unary_union(&regions)
    }
}
struct Layout<'a> {
    view: &'a FabView,
    opt: &'a Options,
    outer: Polygon,
    board: Shape,
    holes: Vec<(bool, Shape)>,
    cuts: Vec<Polygon>,
}
fn path(v: &FabView, p: &paths::Path, n: usize) -> LineString {
    let [ox, oy] = v.origin;
    let mut coords = vec![(p[0].x - ox, oy - p[0].y)];
    for pair in p.windows(2) {
        let (a, b) = (pair[0], pair[1]);
        if b.angle != 0. {
            let [x, y, r] = b.arc(a);
            let start = (y - a.y).atan2(a.x - x);
            let count = (b.angle.abs() * n as f64 / 360.).ceil() as usize;
            for i in 1..count {
                let (s, c) = (start + b.angle.to_radians() * i as f64 / count as f64).sin_cos();
                coords.push((x - ox + c * r, oy - y + s * r));
            }
        }
        coords.push((b.x - ox, oy - b.y));
    }
    coords.into()
}
fn geometry(v: &FabView, i: &Item, n: usize) -> Shape {
    let lines = i
        .paths
        .iter()
        .filter(|p| p.len() >= 2)
        .map(|p| path(v, p, n));
    if !i.fill {
        return merge(lines.map(|l| l.buffer(i.width / 2.)));
    }
    let shape = lines.fold(Shape::new(vec![]), |res, l| {
        res.xor(&Polygon::new(l, vec![]))
    });
    if i.width > 0. && i.kind != "cutout" {
        shape.buffer(i.width / 2.)
    } else {
        shape
    }
}
// Snap to the same 1 nm grid as the Python exporter. Coincident drill and
// land edges can otherwise leave zero-width islands after Boolean overlay.
fn snap(shape: &Shape) -> Shape {
    shape.map_coords(|Coord { x, y }| Coord {
        x: (x * 1e6).round() / 1e6,
        y: (y * 1e6).round() / 1e6,
    })
}
impl Scene {
    fn add(&mut self, key: &str, rgb: &str, shape: Shape, z: f64, t: f64, opacity: f64) {
        let mut shape = merge([snap(&shape)]);
        shape.0.retain(|p| {
            let perimeter = p
                .exterior()
                .0
                .windows(2)
                .map(|e| (e[0].x - e[1].x).hypot(e[0].y - e[1].y))
                .sum::<f64>();
            p.unsigned_area() > perimeter * 0.5e-6
        });
        if !shape.0.is_empty() && t > 0. {
            self.layers.push(Layer {
                name: key.into(),
                color: rgb.into(),
                geom: shape.orient(Direction::Default),
                z,
                top: z + t,
                opacity,
            });
        }
    }
}
impl<'a> Layout<'a> {
    fn new(view: &'a FabView, opt: &'a Options) -> Result<Self> {
        let mut rings = view.layers["BOARD_OUTLINE"]
            .iter()
            .map(|i| Polygon::new(path(view, &i.paths[0], opt.arc_segments), vec![]));
        let outer = rings
            .next()
            .ok_or_else(|| Invalid("Expected outline".into()))?;
        let cuts = rings.collect::<Vec<_>>();
        if !outer.is_valid()
            || cuts
                .iter()
                .any(|p| !p.is_valid() || p.difference(&outer).unsigned_area() > 1e-9)
        {
            return Err(Invalid("Expected one valid board outline".into()));
        }
        let board = outer.difference(&Shape::new(cuts.clone()));
        let holes = view.layers["DRILLS"]
            .iter()
            .chain(&view.layers["SLOTS"])
            .map(|i| (i.plated == Some(true), geometry(view, i, opt.arc_segments)))
            .collect();
        Ok(Self {
            opt,
            view,
            outer,
            board,
            holes,
            cuts,
        })
    }
    fn artwork(&self, k: &str, filter: impl Fn(&Item) -> bool) -> Result<Vec<Shape>> {
        let items = self
            .view
            .layers
            .get(k)
            .ok_or_else(|| Invalid(format!("Missing layer {k}")))?;
        Ok(items
            .iter()
            .filter(|i| filter(i))
            .map(|i| geometry(self.view, i, self.opt.arc_segments))
            .collect())
    }
    fn copper(&self, key: &str) -> Result<Vec<Shape>> {
        let o = self.opt;
        self.artwork(key, |i| {
            (i.kind != "pour" || o.copper_polygons)
                && if i.source.contains('/') {
                    o.component_copper
                } else {
                    o.board_copper
                }
        })
    }
    fn fixture(&self, s: &mut Scene) -> Result<()> {
        let o = self.opt;
        let key = match o.layer.to_ascii_uppercase().as_str() {
            "BOTTOM" | "B.CU" | "2" => "BOTTOM".into(),
            "TOP" | "F.CU" | "1" => "TOP".into(),
            layer if layer.starts_with("INNER_") => layer.to_owned(),
            other => format!("INNER_{other}"),
        };
        if !self.view.layers.contains_key(&key) {
            return Err(Invalid("Unknown copper layer".into()));
        }
        let mode = match o.drill_hole_mode.as_str() {
            "auto" if self.holes.len() > o.max_boolean_drill_cuts => "overlay",
            "auto" => "cut",
            m => m,
        };
        let (z, t) = (o.z_mm, o.thickness_mm);
        if o.include_board_outline {
            let w = o.outline_width_mm / 2.;
            s.add(
                "Outline",
                &o.outline_color,
                self.outer.exterior().buffer(w),
                z,
                t,
                1.,
            );
            if o.include_board_cutouts {
                s.add(
                    "Cutouts",
                    &o.board_cutout_color,
                    merge(self.cuts.iter().map(|p| p.exterior().buffer(w))),
                    z,
                    t,
                    1.,
                )
            }
        }
        if o.include_copper {
            let holes = self
                .holes
                .iter()
                .filter(|(_, g)| {
                    g.bounding_rect()
                        .is_some_and(|r| r.width().min(r.height()) >= o.drill_minimum_diameter_mm)
                })
                .cloned()
                .collect::<Vec<_>>();
            let surface = if mode == "cut" {
                self.board
                    .difference(&merge(holes.iter().map(|(_, g)| g.clone())))
            } else {
                self.board.clone()
            };
            let shapes = self.copper(&key)?;
            if o.fuse_copper {
                s.add(
                    &key,
                    &o.copper_color,
                    merge(shapes).intersection(&surface),
                    z,
                    t,
                    1.,
                )
            } else {
                for (idx, g) in shapes.iter().enumerate() {
                    s.add(
                        &format!("{key}_{idx}"),
                        &o.copper_color,
                        g.intersection(&surface),
                        z,
                        t,
                        1.,
                    )
                }
            }
            if mode == "overlay" {
                for (plated, c) in [
                    (true, &o.drill_plated_hole_color),
                    (false, &o.drill_non_plated_hole_color),
                ] {
                    let mut marks = merge(
                        holes
                            .iter()
                            .filter(|(p, _)| *p == plated)
                            .map(|(_, g)| g.clone()),
                    );
                    if o.drill_hole_shape == "ring" && !marks.0.is_empty() {
                        if plated && o.drill_plated_ring_shape == "pad" {
                            let sources = self.view.layers["DRILLS"]
                                .iter()
                                .chain(&self.view.layers["SLOTS"])
                                .zip(&self.holes)
                                .filter(|(_, (plated, g))| {
                                    *plated
                                        && g.bounding_rect().is_some_and(|r| {
                                            r.width().min(r.height()) >= o.drill_minimum_diameter_mm
                                        })
                                })
                                .map(|(item, _)| &item.source)
                                .collect::<std::collections::BTreeSet<_>>();
                            let pads = merge(self.artwork(&key, |i| {
                                matches!(i.kind, "pad_land" | "via_land")
                                    && sources.contains(&i.source)
                            })?);
                            marks = pads.difference(&marks)
                        } else {
                            marks = marks.buffer(o.drill_ring_width_mm).difference(&marks)
                        }
                    }
                    s.add(
                        if plated { "PTH" } else { "NPTH" },
                        if c.is_empty() { &o.drill_hole_color } else { c },
                        marks,
                        z + t,
                        o.drill_overlay_thickness_mm,
                        1.,
                    );
                }
            }
        }
        s.manifest["layer"] = json!(key);
        s.manifest["drill_mode"] = json!(mode);
        s.manifest["thickness_mm"] = json!(t);
        s.manifest["z_mm"] = json!(z);
        Ok(())
    }
    fn assemble(&self, s: &mut Scene, stack: &Stackup, mask: [f64; 2]) -> Result<f64> {
        let o = self.opt;
        let total = mask[0] + mask[1];
        let height = stack
            .copper_mm
            .iter()
            .chain(&stack.dielectric_mm)
            .sum::<f64>()
            + total;
        let cut = if o.drills == "cut" {
            merge(self.holes.iter().map(|(_, g)| g.clone()))
        } else {
            Shape::new(vec![])
        };
        let drilled = self.board.difference(&cut);
        let mut base = drilled.clone();
        if o.via_barrels {
            if o.drills != "cut" {
                return Err(Invalid("Via barrels require drilled holes".into()));
            }
            let barrels = merge(
                self.holes
                    .iter()
                    .filter(|(p, _)| *p)
                    .map(|(_, g)| g.clone()),
            );
            if !barrels.0.is_empty() {
                let plating = barrels.buffer(0.025).intersection(&base);
                base = base.difference(&plating);
                s.add("Plating", "#BE8146", plating, mask[1], height - total, 1.);
            }
        }
        let bottom = mask[1] + stack.copper_mm.last().unwrap();
        let mut z = height - mask[0];
        s.add(
            "Board",
            "#A98D59",
            base.clone(),
            bottom,
            z - stack.copper_mm[0] - bottom,
            1.,
        );
        for (i, (&id, &t)) in stack.layers().iter().zip(&stack.copper_mm).enumerate() {
            z -= t;
            let outer = matches!(id, 1 | 2);
            if outer && o.outer_copper || !outer && o.inner_copper {
                let k = match id {
                    1 => "TOP".into(),
                    2 => "BOTTOM".into(),
                    _ => format!("INNER_{id}"),
                };
                s.add(
                    &k,
                    &o.copper_color,
                    merge(self.copper(&k)?).intersection(&base),
                    z,
                    t,
                    1.,
                );
            }
            if let Some(d) = stack.dielectric_mm.get(i) {
                z -= d
            }
        }
        for (top, prefix, t) in [(true, "TOP", mask[0]), (false, "BOT", mask[1])] {
            let openings = merge(self.artwork(&format!("{prefix}_SOLDER_MASK"), |_| true)?);
            s.add(
                &format!("{prefix}_MASK"),
                &o.mask_color,
                drilled.difference(&openings),
                if top { height - t } else { 0. },
                t,
                o.mask_opacity,
            );
            if o.silkscreen {
                let k = format!("{prefix}_SILK");
                let ink = merge(self.artwork(&k, |i| {
                    if i.kind == "text" {
                        o.designators
                    } else if i.source.contains('/') {
                        o.footprint_graphics
                    } else {
                        o.board_graphics
                    }
                })?);
                s.add(
                    &k,
                    "#FDFBF1",
                    ink.intersection(&base),
                    if top { height } else { -0.01 },
                    0.01,
                    1.,
                );
            }
        }
        Ok(height)
    }
}

/// Write one fixture, whole-board STEP or GLB plus its manifest, without publishing.
pub fn export_model(
    project: &Project,
    board: Option<&str>,
    kind: &str,
    opt: &Options,
    models: Option<&Path>,
    variant: Option<&Plan>,
) -> Result<(Vec<u8>, Value)> {
    opt.validate()?;
    if !matches!(kind, "step" | "glb" | "pcb-layer-step") {
        return Err(Invalid("Unknown 3D format".into()));
    }
    let pcb = project.pcb(board)?;
    let view = FabView::from_project(project, board)?;
    let layout = Layout::new(&view, opt)?;
    let mut s = Scene {
        manifest: json!({"schema":"easyeda.solid.v1","kind":kind,"sha256":pcb.sha256,"board":pcb.board,"origin_mm":view.origin,"diagnostics":view.diagnostics,"holes":layout.holes.len(),"slots":view.layers["SLOTS"].len(),"components":[]}),
        ..Default::default()
    };
    if kind == "pcb-layer-step" {
        layout.fixture(&mut s)?
    } else {
        let stack = project.stackup(board, None)?;
        let mut mask = [-1.; 2];
        for layer in project.document(&pcb.pcb)?.of("LAYER_PHYS")? {
            let (_, id): (String, u32) = serde_json::from_str(layer.id()?)?;
            if matches!(id, 5 | 6) {
                mask[id as usize - 5] = crate::num(&layer.body["thickness"])? * MIL
            }
        }
        if mask.iter().any(|n| *n < 0. || !n.is_finite()) {
            return Err(Invalid("Invalid solder mask thickness".into()));
        }
        let h = layout.assemble(&mut s, &stack, mask)?;
        let mut parts = if pcb.footprints.is_empty() {
            Vec::new()
        } else {
            read_assembly(project, board, "pcb")?
        };
        if let Some(plan) = variant {
            parts = plan.apply(&parts)?
        }
        models::components(&mut s, &parts, h, models, opt)?;
        s.manifest["height_mm"] = json!(h);
        s.manifest["mask_mm"] = json!(mask);
        s.manifest["variant"] = json!(variant.map(|p| &p.name));
    }
    s.manifest["arc_segments"] = json!(opt.arc_segments);
    s.manifest["grid_mm"] = json!(1e-6);
    if s.layers.is_empty() {
        return Err(Invalid("Empty model".into()));
    }
    s.manifest["layers"]=json!(s.layers.iter().map(|l|json!({"name":l.name,"bodies":l.geom.0.len(),"z_mm":[l.z,l.top],"area_mm2":l.geom.unsigned_area()})).collect::<Vec<_>>());
    let bytes = if kind == "glb" {
        glb::write(&mut s, &layout)?
    } else {
        s.manifest["step_schema"] = json!(opt.step_schema);
        s.manifest["backend"] = json!("faceted-brep");
        step::write(&s, &opt.step_schema)?
    };
    Ok((bytes, s.manifest))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::paths::aperture;
    #[test]
    fn fixture_and_textured_board() {
        let mut v = FabView {
            origin: [10., 20.],
            ..Default::default()
        };
        for key in ["SLOTS", "DRILLS", "BOARD_OUTLINE", "BOTTOM"] {
            v.layers.insert(key.into(), vec![]);
        }
        for (k, kind, w, h) in [
            ("BOARD_OUTLINE", "RECT", 30., 20.),
            ("BOTTOM", "RECT", 10., 10.),
            ("SLOTS", "SLOT", 2., 4.),
        ] {
            v.layers.get_mut(k).unwrap().push(Item {
                paths: vec![aperture([10., 20.], w, h, 0., kind, 0.).unwrap()],
                fill: true,
                ..Default::default()
            });
        }
        let o = Options {
            texture_max_size: 120,
            ..Default::default()
        };
        let layout = Layout::new(&v, &o).unwrap();
        let mut s = Scene {
            manifest: json!({"height_mm":1.6}),
            ..Default::default()
        };
        layout.fixture(&mut s).unwrap();
        assert_eq!(s.layers.len(), 2);
        assert!((s.layers[1].geom.unsigned_area() - 92.879).abs() < 0.01);
        let bytes = step::write(&s, "ap214").unwrap();
        let text = String::from_utf8(bytes).unwrap();
        assert_eq!(text.matches("NEXT_ASSEMBLY_USAGE_OCCURRENCE").count(), 2);
        assert!(text.contains("FACE_BOUND(") && text.contains("SI_UNIT(.MILLI.,.METRE.)"));
        s.layers[1].name = "Board".into();
        let bytes = glb::write(&mut s, &layout).unwrap();
        assert_eq!(&bytes[..4], b"glTF");
        assert_eq!(s.manifest["texture_px"], json!([120, 80]));
        assert_eq!(bytes.windows(4).filter(|p| *p == b"\x89PNG").count(), 2);
    }
    #[test]
    fn ignore_cutout_graphic_width() {
        let v = FabView::default();
        let hole = Item {
            kind: "cutout",
            width: 0.0254,
            paths: vec![aperture([0., 0.], 3., 3., 0., "ROUND", 0.).unwrap()],
            fill: true,
            ..Default::default()
        };
        let bbox = geometry(&v, &hole, 32).bounding_rect().unwrap();
        assert!((bbox.width() - 3.).abs() < 1e-6 && (bbox.height() - 3.).abs() < 1e-6);
    }
    #[test]
    fn reject_invalid() {
        for o in [
            Options {
                z_mm: f64::NAN,
                ..Default::default()
            },
            Options {
                thickness_mm: 0.,
                ..Default::default()
            },
            Options {
                compression: "draco".into(),
                ..Default::default()
            },
        ] {
            assert!(o.validate().is_err())
        }
    }
}
