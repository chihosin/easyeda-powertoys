//! STEP faceted BRep with shared vertex identities and an XCAF-readable assembly.
use super::*;
use std::fmt::Write;

#[derive(Default)]
struct Step {
    text: String,
    n: usize,
}

fn join(values: impl IntoIterator<Item = String>) -> String {
    values.into_iter().collect::<Vec<_>>().join(",")
}
fn name(s: &str) -> String {
    s.chars()
        .map(|c| match c {
            ' '..='~' if c != '\'' && c != '\\' => c.to_string(),
            c if c as u32 <= 65535 => format!("\\X2\\{:04X}\\X0\\", c as u32),
            c => format!("\\X4\\{:08X}\\X0\\", c as u32),
        })
        .collect()
}
impl Step {
    fn push(&mut self, entity: impl AsRef<str>) -> String {
        self.n += 1;
        writeln!(&mut self.text, "#{}={};", self.n, entity.as_ref()).unwrap();
        format!("#{}", self.n)
    }
    fn part(&mut self, title: &str, rep: &str) -> String {
        let p = self.push(format!("PRODUCT('{title}','{title}','',(#2))"));
        let f = self.push(format!("PRODUCT_DEFINITION_FORMATION('','',{p})"));
        let d = self.push(format!("PRODUCT_DEFINITION('design','',{f},#3)"));
        let shape = self.push(format!("PRODUCT_DEFINITION_SHAPE('','',{d})"));
        self.push(format!("SHAPE_DEFINITION_REPRESENTATION({shape},{rep})"));
        self.push(format!("PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,({p}))"));
        d
    }
    fn style(&mut self, rgb: &str, alpha: f64) -> String {
        let value = join(color(rgb).map(|v| format!("{:.7}", v as f64 / 255.)));
        let c = self.push(format!("COLOUR_RGB('',{value})"));
        let fill = self.push(format!("FILL_AREA_STYLE_COLOUR('',{c})"));
        let pattern = self.push(format!("FILL_AREA_STYLE('',({fill}))"));
        let mut surface = self.push(format!("SURFACE_STYLE_FILL_AREA({pattern})"));
        if alpha < 1. {
            let tr = self.push(format!("SURFACE_STYLE_TRANSPARENT({:.7})", 1. - alpha));
            let render = self.push(format!(
                "SURFACE_STYLE_RENDERING_WITH_PROPERTIES(.NORMAL_SHADING.,{c},({tr}))"
            ));
            surface += &format!(",{render}");
        }
        let side = self.push(format!("SURFACE_SIDE_STYLE('',({surface}))"));
        let usage = self.push(format!("SURFACE_STYLE_USAGE(.BOTH.,{side})"));
        self.push(format!("PRESENTATION_STYLE_ASSIGNMENT(({usage}))"))
    }
    fn direction(&mut self, v: Point) -> Result<String> {
        let len = v[0].hypot(v[1]).hypot(v[2]);
        if len <= 0. || !len.is_finite() {
            return Err(Invalid("Collapsed STEP face".into()));
        }
        let coords = join(v.map(|n| format!("{:.12}", n / len)));
        Ok(self.push(format!("DIRECTION('',({coords}))")))
    }
    fn solid(&mut self, faces: &Shell) -> Result<String> {
        let mut points = BTreeMap::new();
        let mut ids = vec![];
        for rings in faces {
            let mut bounds = vec![];
            for (i, ring) in rings.iter().enumerate() {
                let refs = join(ring.iter().map(|p| {
                    points
                        .entry(p.map(f64::to_bits))
                        .or_insert_with(|| {
                            let nums = join(p.map(|v| format!("{v:.9}")));
                            self.push(format!("CARTESIAN_POINT('',({nums}))"))
                        })
                        .clone()
                }));
                let poly = self.push(format!("POLY_LOOP('',({refs}))"));
                let ty = if i == 0 {
                    "FACE_OUTER_BOUND"
                } else {
                    "FACE_BOUND"
                };
                bounds.push(self.push(format!("{ty}('',{poly},.T.)")));
            }
            let ring = &rings[0];
            let start = &points[&ring[0].map(f64::to_bits)];
            let axis = self.direction(std::array::from_fn(|i| ring[1][i] - ring[0][i]))?;
            let normal = self.direction(std::array::from_fn(|k| {
                let (i, j) = ((k + 1) % 3, (k + 2) % 3);
                ring.windows(2)
                    .map(|p| {
                        (p[0][i] - ring[0][i]) * (p[1][j] - ring[0][j])
                            - (p[0][j] - ring[0][j]) * (p[1][i] - ring[0][i])
                    })
                    .sum()
            }))?;
            let coord = self.push(format!("AXIS2_PLACEMENT_3D('',{start},{normal},{axis})"));
            let plane = self.push(format!("PLANE('',{coord})"));
            ids.push(self.push(format!("FACE_SURFACE('',({}),{plane},.T.)", join(bounds))));
        }
        let shell = self.push(format!("CLOSED_SHELL('',({}))", join(ids)));
        Ok(self.push(format!("FACETED_BREP('',{shell})")))
    }
}
fn extrude(layer: &Layer, poly: &Polygon) -> Shell {
    let mut low = vec![];
    let mut high = vec![];
    let mut faces = vec![];
    for r in std::iter::once(poly.exterior()).chain(poly.interiors()) {
        let ring = |z| {
            r.0.iter()
                .take(r.0.len() - 1)
                .map(|p| [p.x, p.y, z])
                .collect::<Vec<_>>()
        };
        let mut a = ring(layer.z);
        let b = ring(layer.top);
        for i in 0..a.len() {
            let j = (i + 1) % a.len();
            faces.push(vec![vec![a[i], a[j], b[j], b[i]]]);
        }
        a.reverse();
        low.push(a);
        high.push(b);
    }
    faces.push(low);
    faces.push(high);
    faces
}
pub(super) fn write(scene: &Scene, schema: &str) -> Result<Vec<u8>> {
    let ap = if schema == "ap214" {
        "AUTOMOTIVE_DESIGN"
    } else {
        "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF"
    };
    let mut s = Step {
        text: format!(
            "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('PCB assembly'),'2;1');\nFILE_NAME('board.step','2000-01-01T00:00:00',(''),(''),'EasyEDA PowerToys','EasyEDA PowerToys','');\nFILE_SCHEMA(('{ap}'));\nENDSEC;\nDATA;\n"
        ),
        n: 0,
    };
    for v in [
        "APPLICATION_CONTEXT('mechanical design')",
        "PRODUCT_CONTEXT('',#1,'mechanical')",
        "PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design')",
        "(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))",
        "(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.))",
        "(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT())",
        "UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-7),#4,'accuracy','')",
        "(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#7)) GLOBAL_UNIT_ASSIGNED_CONTEXT((#4,#5,#6)) REPRESENTATION_CONTEXT('','3D'))",
        "CARTESIAN_POINT('',(0.,0.,0.))",
        "DIRECTION('',(0.,0.,1.))",
        "DIRECTION('',(1.,0.,0.))",
    ] {
        s.push(v);
    }
    let axis = "AXIS2_PLACEMENT_3D('',#9,#10,#11)";
    let origin = s.push(axis);
    let destinations = (0..scene.layers.len() + scene.components.len())
        .map(|_| s.push(axis))
        .collect::<Vec<_>>();
    let rep = s.push(format!(
        "SHAPE_REPRESENTATION('',({origin},{}),#8)",
        destinations.join(",")
    ));
    let root = s.part("PCB Assembly", &rep);
    let mut styles = vec![];
    for (i, dest) in destinations.iter().enumerate() {
        let local = s.push(axis);
        let mut bodies = vec![];
        let (title, rgb, opacity) = if let Some(layer) = scene.layers.get(i) {
            for p in &layer.geom {
                bodies.push(s.solid(&extrude(layer, p))?)
            }
            (&layer.name, &layer.color, layer.opacity)
        } else {
            let model = &scene.components[i - scene.layers.len()];
            for shell in &model.shells {
                bodies.push(s.solid(shell)?)
            }
            (&model.name, &model.color, 1.)
        };
        let n = name(title);
        let child = s.push(format!(
            "FACETED_BREP_SHAPE_REPRESENTATION('',({local},{}),#8)",
            bodies.join(",")
        ));
        let product = s.part(&n, &child);
        let link = s.push(format!(
            "NEXT_ASSEMBLY_USAGE_OCCURRENCE('{n}','{n}','',{root},{product},$)"
        ));
        let shape = s.push(format!("PRODUCT_DEFINITION_SHAPE('','',{link})"));
        let tx = s.push(format!("ITEM_DEFINED_TRANSFORMATION('','',{local},{dest})"));
        let rel=s.push(format!("(REPRESENTATION_RELATIONSHIP('','',{child},{rep}) REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION({tx}) SHAPE_REPRESENTATION_RELATIONSHIP())"));
        s.push(format!(
            "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION({rel},{shape})"
        ));
        let style = s.style(rgb, opacity);
        for body in bodies {
            styles.push(s.push(format!("STYLED_ITEM('',({style}),{body})")))
        }
    }
    s.push(format!(
        "MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',({}),#8)",
        join(styles)
    ));
    s.text += "ENDSEC;\nEND-ISO-10303-21;\n";
    Ok(s.text.into_bytes())
}
