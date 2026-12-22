//! Binary glTF 2.0 with PNG face textures or individual layer solids.
use super::*;
use geo::{Rect, RemoveRepeatedPoints};
use serde_json::Value;
use spade::{ConstrainedDelaunayTriangulation, Point2, Triangulation};

fn texture(scene: &Scene, prefix: &str, bounds: Rect, w: usize, h: usize) -> Result<Vec<u8>> {
    let mut pixels = color("#A98D59").repeat(w * h);
    let keys = [
        if prefix == "TOP" { "TOP" } else { "BOTTOM" }.to_owned(),
        format!("{prefix}_MASK"),
        format!("{prefix}_SILK"),
    ];
    for l in &scene.layers {
        if !keys.contains(&l.name) {
            continue;
        }
        let fill = color(&l.color);
        // Intersect each non-horizontal edge with scanlines through pixel centres.
        let mut rows = vec![Vec::new(); h];
        for p in &l.geom {
            for ring in std::iter::once(p.exterior()).chain(p.interiors()) {
                for segment in ring.0.windows(2) {
                    let [a, b] = [segment[0], segment[1]];
                    let cy = |y| (bounds.max().y - y) * h as f64 / bounds.height();
                    let (u, v) = (cy(a.y), cy(b.y));
                    let start = (u.min(v) - 0.5).ceil() as usize;
                    let end = (u.max(v) - 0.5).ceil() as usize;
                    for (i, row) in rows.iter_mut().enumerate().take(end).skip(start) {
                        let x = a.x + (b.x - a.x) * (i as f64 + 0.5 - u) / (v - u);
                        let j = ((x - bounds.min().x) * w as f64 / bounds.width() - 0.5).ceil()
                            as usize;
                        row.push(j.min(w));
                    }
                }
            }
        }
        for (i, mut row) in rows.into_iter().enumerate() {
            row.sort_unstable();
            for pair in row.as_chunks::<2>().0 {
                for j in pair[0]..pair[1] {
                    for (k, c) in fill.iter().enumerate() {
                        let p = &mut pixels[(i * w + j) * 3 + k];
                        *p = (*c as f64 * l.opacity + *p as f64 * (1. - l.opacity)).round() as u8;
                    }
                }
            }
        }
    }
    let mut out = vec![];
    {
        let mut encoder = png::Encoder::new(&mut out, w as u32, h as u32);
        encoder.set_color(png::ColorType::Rgb);
        encoder.set_depth(png::BitDepth::Eight);
        encoder
            .write_header()
            .and_then(|mut writer| writer.write_image_data(&pixels))
            .map_err(|e| Invalid(e.to_string()))?;
    }
    Ok(out)
}
struct Glb {
    tree: Value,
    blob: Vec<u8>,
    bounds: Rect,
}
impl Glb {
    fn add(&mut self, key: &str, v: Value) -> usize {
        let list = self.tree[key].as_array_mut().unwrap();
        list.push(v);
        list.len() - 1
    }
    fn buffer(&mut self, data: &[u8]) -> usize {
        self.blob.resize(self.blob.len().next_multiple_of(4), 0);
        let id = self.add(
            "bufferViews",
            json!({"buffer":0,"byteOffset":self.blob.len(),"byteLength":data.len()}),
        );
        self.blob.extend_from_slice(data);
        id
    }
    fn primitive(
        &mut self,
        points: &[Point],
        color: &str,
        opacity: f64,
        texture: Option<usize>,
    ) -> Value {
        let mut min = [f32::INFINITY; 3];
        let mut max = [f32::NEG_INFINITY; 3];
        let mut data = vec![];
        let mut tex = vec![];
        for &[x, y, z] in points {
            for (i, v) in [x, z, -y].into_iter().enumerate() {
                let m = (v * 0.001) as f32;
                min[i] = min[i].min(m);
                max[i] = max[i].max(m);
                data.extend(m.to_le_bytes());
            }
            if texture.is_some() {
                let b = self.bounds;
                for uv in [(x - b.min().x) / b.width(), (b.max().y - y) / b.height()] {
                    tex.extend((uv as f32).to_le_bytes());
                }
            }
        }
        let base = self.buffer(&data);
        self.tree["bufferViews"][base]["target"] = json!(34962);
        let position=self.add("accessors",json!({"bufferView":base,"componentType":5126,"count":points.len(),"type":"VEC3","min":min,"max":max}));
        let mut attrs = json!({"POSITION":position});
        let mut pbr = json!({"metallicFactor":0.05,"roughnessFactor":0.74});
        if let Some(i) = texture {
            let uv = self.buffer(&tex);
            self.tree["bufferViews"][uv]["target"] = json!(34962);
            attrs["TEXCOORD_0"] = json!(self.add(
                "accessors",
                json!({"bufferView":uv,"componentType":5126,"count":points.len(),"type":"VEC2"})
            ));
            pbr["baseColorTexture"] = json!({"index":i});
        } else {
            let [r, g, b] = super::color(color).map(|v| v as f64 / 255.);
            pbr["baseColorFactor"] = json!([r, g, b, opacity]);
        }
        let mat = self.add(
            "materials",
            json!({"pbrMetallicRoughness":pbr,"alphaMode":if opacity<1.{"BLEND"}else{"OPAQUE"}}),
        );
        json!({"attributes":attrs,"material":mat})
    }
    fn node(&mut self, name: &str, primitives: Vec<Value>, mut meta: Value) {
        meta["occurrence"] = json!(name);
        let mesh = self.add("meshes", json!({"name":name,"primitives":primitives}));
        let node = self.add("nodes", json!({"name":name,"mesh":mesh,"extras":meta}));
        self.tree["scenes"][0]["nodes"]
            .as_array_mut()
            .unwrap()
            .push(json!(node));
    }
    fn finish(mut self) -> Result<Vec<u8>> {
        self.tree["buffers"] = json!([{"byteLength":self.blob.len()}]);
        let mut data = serde_json::to_vec(&self.tree)?;
        data.resize(data.len().next_multiple_of(4), b' ');
        self.blob.resize(self.blob.len().next_multiple_of(4), 0);
        let length = u32::try_from(28 + data.len() + self.blob.len())
            .map_err(|_| Invalid("GLB exceeds 4 GiB".into()))?;
        let mut out = b"glTF".to_vec();
        for n in [2u32, length, data.len() as u32] {
            out.extend(n.to_le_bytes())
        }
        out.extend(b"JSON");
        out.extend(data);
        out.extend((self.blob.len() as u32).to_le_bytes());
        out.extend(b"BIN\0");
        out.extend(self.blob);
        Ok(out)
    }
}

// The same contour supplies both walls and constrained face edges. Crossing
// a contour switches between material and void, including on the convex hull.
fn cap(p: &Polygon) -> Result<Vec<[Coord; 3]>> {
    let mut vertices = Vec::new();
    let mut edges = Vec::new();
    for ring in std::iter::once(p.exterior()).chain(p.interiors()) {
        let start = vertices.len();
        vertices.extend(ring.0.iter().skip(1).map(|pt| Point2::new(pt.x, pt.y)));
        let end = vertices.len();
        edges.extend((start..end).map(|i| [i, if i + 1 == end { start } else { i + 1 }]));
    }
    let count = vertices.len();
    let mut conflict = false;
    let mesh =
        ConstrainedDelaunayTriangulation::<Point2<f64>>::try_bulk_load_cdt(vertices, edges, |_| {
            conflict = true
        })
        .map_err(|e| Invalid(format!("Invalid GLB vertex: {e:?}")))?;
    if conflict || mesh.num_constraints() != count || mesh.num_vertices() != count {
        return Err(Invalid("Intersecting GLB face contours".into()));
    }
    let mut pending = mesh
        .convex_hull()
        .map(|edge| (edge.rev().face(), edge.is_constraint_edge()))
        .collect::<Vec<_>>();
    let mut visited = vec![false; mesh.num_all_faces()];
    let mut triangles = Vec::new();
    while let Some((face, inside)) = pending.pop() {
        let Some(face) = face.as_inner() else {
            continue;
        };
        if std::mem::replace(&mut visited[face.index()], true) {
            continue;
        }
        if inside {
            triangles.push(face.vertices().map(|v| {
                let pt = v.position();
                Coord { x: pt.x, y: pt.y }
            }));
        }
        for edge in face.adjacent_edges() {
            pending.push((edge.rev().face(), inside ^ edge.is_constraint_edge()));
        }
    }
    if triangles.len() + 2 != count + 2 * p.interiors().len() {
        return Err(Invalid("Incomplete GLB face or hole".into()));
    }
    Ok(triangles)
}
fn glb_contour(p: &Polygon) -> Result<Polygon> {
    let mm = |v: f64| f64::from((v * 0.001) as f32) * 1000.;
    let rounded = p
        .map_coords(|c| Coord {
            x: mm(c.x),
            y: mm(c.y),
        })
        .remove_repeated_points();
    if !rounded.is_valid() || rounded.interiors().len() != p.interiors().len() {
        return Err(Invalid("Layer collapses at GLB precision".into()));
    }
    Ok(rounded)
}
fn triangles(layer: &Layer, texture_height: Option<f64>) -> Result<[Vec<Point>; 3]> {
    let mut buckets: [Vec<Point>; 3] = Default::default();
    let (z, t) = texture_height
        .map(|h| (0., h))
        .unwrap_or((layer.z, layer.top));
    for p in &layer.geom {
        let p = glb_contour(p)?;
        for pts in cap(&p)? {
            for (i, h) in [t, z].into_iter().enumerate() {
                let mut vs = pts.map(|p| [p.x, p.y, h]);
                if i == 1 {
                    vs.reverse()
                }
                buckets[if texture_height.is_some() { i } else { 2 }].extend(vs);
            }
        }
        for ring in std::iter::once(p.exterior()).chain(p.interiors()) {
            for e in ring.0.windows(2) {
                let (a, b) = (e[0], e[1]);
                buckets[2].extend([
                    [a.x, a.y, z],
                    [b.x, b.y, z],
                    [b.x, b.y, t],
                    [a.x, a.y, z],
                    [b.x, b.y, t],
                    [a.x, a.y, t],
                ]);
            }
        }
    }
    Ok(buckets)
}
pub(super) fn write(scene: &mut Scene, layout: &Layout) -> Result<Vec<u8>> {
    let opt = layout.opt;
    let textured = opt.surface_mode == "texture";
    let rich = opt.metadata == "component";
    let bounds = layout
        .board
        .bounding_rect()
        .ok_or_else(|| Invalid("Missing bounds".into()))?;
    let mut glb = Glb {
        tree: json!({"asset":{"version":"2.0","generator":"EasyEDA PowerToys"},"scene":0,"scenes":[{"nodes":[]}],"nodes":[],"meshes":[],"materials":[],"bufferViews":[],"accessors":[]}),
        blob: vec![],
        bounds,
    };
    if textured {
        glb.tree["images"] = json!([]);
        glb.tree["textures"] = json!([]);
        let ppm = opt
            .texture_ppm
            .min(opt.texture_max_size as f64 / bounds.width().max(bounds.height()));
        let [w, h] = [bounds.width(), bounds.height()]
            .map(|v| ((v * ppm).ceil() as usize).clamp(1, opt.texture_max_size));
        scene.manifest["texture_px"] = json!([w, h]);
        for prefix in ["TOP", "BOT"] {
            let view = glb.buffer(&texture(scene, prefix, bounds, w, h)?);
            let src = glb.add("images", json!({"bufferView":view,"mimeType":"image/png"}));
            glb.add("textures", json!({"source":src}));
        }
    }
    for layer in &scene.layers {
        if textured
            && matches!(
                layer.name.as_str(),
                "TOP" | "BOTTOM" | "TOP_MASK" | "BOT_MASK" | "TOP_SILK" | "BOT_SILK"
            )
        {
            continue;
        }
        let height = if textured && layer.name == "Board" {
            scene.manifest["height_mm"].as_f64()
        } else {
            None
        };
        let mut primitives = vec![];
        for (i, vertices) in triangles(layer, height)?.iter().enumerate() {
            if !vertices.is_empty() {
                primitives.push(glb.primitive(
                    vertices,
                    &layer.color,
                    layer.opacity,
                    (i != 2).then_some(i),
                ))
            }
        }
        glb.node(
            &layer.name,
            primitives,
            if rich {
                json!({"kind":"board"})
            } else {
                json!({})
            },
        );
    }
    for model in &scene.components {
        let mut meta = json!({});
        if rich {
            meta = scene.manifest["components"]
                .as_array()
                .unwrap()
                .iter()
                .find(|r| r["designator"] == model.name)
                .unwrap()
                .clone();
            meta.as_object_mut().unwrap().remove("binding");
            meta["kind"] = json!("component");
        }
        let points = model
            .shells
            .iter()
            .flatten()
            .flatten()
            .flatten()
            .copied()
            .collect::<Vec<_>>();
        let prim = glb.primitive(&points, &model.color, 1., None);
        glb.node(&model.name, vec![prim], meta);
    }
    scene.manifest["surface_mode"] = json!(opt.surface_mode);
    scene.manifest["metadata"] = json!(opt.metadata);
    scene.manifest["backend"] = json!("glTF-2.0");
    glb.finish()
}

#[cfg(test)]
mod tests {
    #[test]
    fn binary32_rounding_preserves_holes_and_rejects_collapsed_polygons() {
        let p = geo::wkt!(POLYGON(
            (0. 0., 80. 0., 80.0000001 0., 80. 10., 0. 10., 0. 0.),
            (70. 2., 70. 5., 72. 5., 72. 2., 70. 2.)
        ));
        let rounded = glb_contour(&p).unwrap();
        let triangles = cap(&rounded).unwrap();
        assert_eq!(triangles.len(), 8);
        let area: f64 = triangles
            .iter()
            .map(|&[a, b, c]| geo::Triangle::new(a, b, c).unsigned_area())
            .sum();
        assert!((area - 794.).abs() < 1e-4);
        let small = geo::wkt!(POLYGON((80. 0., 80.0000001 0., 80. 10., 80. 0.)));
        assert!(glb_contour(&small).is_err());
    }
    use super::*;
    #[test]
    fn aligned_hole_next_to_outline_corner_is_closed() {
        // Horizontal rays from a drill can hit a re-entrant corner of the outline.
        let p = geo::wkt!(POLYGON(
          (0. 2., 2. 2., 4. 0., 12. 0., 12. 10., 0. 10., 0. 2.),
          (6. 2., 7. 3., 8. 2., 7. 1., 6. 2.)
        ));
        let layer = Layer {
            name: "Board".into(),
            color: "#000000".into(),
            opacity: 1.,
            geom: Shape::new(vec![p]),
            z: 0.,
            top: 1.6,
        };
        let ts = triangles(&layer, Some(1.6)).unwrap();
        let mut edges = BTreeMap::new();
        for group in ts {
            for tri in group.as_chunks::<3>().0 {
                for i in 0..3 {
                    let ids = [tri[i], tri[(i + 1) % 3]].map(|p| p.map(f64::to_bits));
                    *edges.entry(ids).or_insert(0) += 1;
                }
            }
        }
        for ([a, b], n) in &edges {
            assert_eq!(*n, 1);
            assert_eq!(edges.get(&[*b, *a]), Some(&1));
        }
    }
}
