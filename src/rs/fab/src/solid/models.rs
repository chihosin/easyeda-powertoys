use super::*;
use crate::assembly::{Fit, Part, Placement};
use sha2::{Digest, Sha256};
use std::fs;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Binding {
    file: String,
    sha256: String,
    #[serde(default)]
    transform: String,
    #[serde(default)]
    offset_mm: Point,
    #[serde(default)]
    rotation_deg: Point,
    scale: Option<Point>,
    color: Option<String>,
}
fn rotate(x: f64, y: f64, deg: f64) -> (f64, f64) {
    let (s, c) = deg.to_radians().sin_cos();
    (c * x - s * y, s * x + c * y)
}
fn place(point: &mut Point, p: &Placement, h: f64, b: &Binding) -> Result<()> {
    let scale = b.scale.unwrap_or([1.; 3]);
    if scale.iter().any(|&v| v <= 0.)
        || scale
            .iter()
            .chain(&b.offset_mm)
            .chain(&b.rotation_deg)
            .any(|n| !n.is_finite() || n.abs() > 1e6)
    {
        return Err(Invalid("Invalid model vector".into()));
    }
    let [x, y, z]: Point = std::array::from_fn(|i| point[i] * scale[i]);
    let [a, beta, c] = b.rotation_deg;
    let (y, z) = rotate(y, z, a);
    let (z, x) = rotate(z, x, beta);
    let (x, y) = rotate(x, y, c);
    let sign = if p.bottom { -1. } else { 1. };
    let [u, v, w] = b.offset_mm;
    let (x, y) = rotate(x + u, sign * (y + v), p.angle);
    *point = [
        p.anchor[0] + x,
        p.anchor[1] + y,
        (if p.bottom { 0. } else { h }) + sign * (z + w),
    ];
    if point.iter().any(|n| !n.is_finite() || n.abs() > 1e6) {
        return Err(Invalid("Invalid transformed vertex".into()));
    }
    Ok(())
}
fn shell(vertices: &[Point], triangles: &[[usize; 3]]) -> Result<Shell> {
    let mut edges = std::collections::HashSet::new();
    let mut volume = 0.;
    let mut faces = vec![];
    for &[i, j, k] in triangles {
        for edge in [(i, j), (j, k), (k, i)] {
            if !edges.insert(edge) {
                return Err(Invalid("Duplicate oriented edge".into()));
            }
        }
        let (a, b, c) = (vertices[i], vertices[j], vertices[k]);
        let normal: Point = std::array::from_fn(|n| {
            let (u, v) = ((n + 1) % 3, (n + 2) % 3);
            (b[u] - a[u]) * (c[v] - a[v]) - (b[v] - a[v]) * (c[u] - a[u])
        });
        if normal[0].hypot(normal[1]).hypot(normal[2]) < 1e-14 {
            return Err(Invalid("Collapsed triangle".into()));
        }
        volume += (0..3).map(|i| a[i] * normal[i]).sum::<f64>();
        faces.push(vec![vec![a, b, c]]);
    }
    if volume <= 0. || edges.iter().any(|(u, v)| !edges.contains(&(*v, *u))) {
        return Err(Invalid(
            "Expected a closed oriented OBJ solid per object".into(),
        ));
    }
    Ok(faces)
}
fn obj(data: &str) -> Result<Vec<Shell>> {
    let mut vertices = vec![];
    let mut faces = vec![];
    let mut bodies = vec![];
    for line in data.lines() {
        let mut tokens = line.split('#').next().unwrap().split_whitespace();
        let Some(op) = tokens.next() else { continue };
        let invalid = || Invalid("Expected indexed OBJ triangles".into());
        match op {
            "v" => {
                let mut v = [0.; 3];
                for x in &mut v {
                    *x = tokens
                        .next()
                        .and_then(|s| s.parse::<f64>().ok())
                        .filter(|n| n.is_finite() && n.abs() <= 1e6)
                        .ok_or_else(invalid)?;
                }
                if tokens.next().is_some() {
                    return Err(invalid());
                }
                vertices.push(v);
            }
            "f" => {
                let mut face = [0; 3];
                for n in &mut face {
                    *n = tokens
                        .next()
                        .and_then(|s| s.split('/').next()?.parse::<usize>().ok())
                        .filter(|i| *i > 0 && *i <= vertices.len())
                        .ok_or_else(invalid)?
                        - 1;
                }
                if tokens.next().is_some() {
                    return Err(invalid());
                }
                faces.push(face);
            }
            "o" if !faces.is_empty() => {
                bodies.push(shell(&vertices, &faces)?);
                faces.clear();
            }
            "o" | "g" | "vn" | "vt" | "s" | "usemtl" | "mtllib" => (),
            _ => return Err(Invalid("Unsupported OBJ record".into())),
        }
    }
    bodies.push(shell(&vertices, &faces)?);
    Ok(bodies)
}

fn matches(pat: &str, text: &str) -> bool {
    let chars = text.to_lowercase().chars().collect::<Vec<_>>();
    let mut dp = vec![false; chars.len() + 1];
    dp[0] = true;
    for token in pat.to_lowercase().chars() {
        if token == '*' {
            for i in 1..dp.len() {
                dp[i] |= dp[i - 1]
            }
        } else {
            for i in (1..dp.len()).rev() {
                dp[i] = dp[i - 1] && (token == '?' || chars[i - 1] == token)
            }
            dp[0] = false;
        }
    }
    dp[chars.len()]
}

pub(super) fn components(
    scene: &mut Scene,
    parts: &[Part],
    h: f64,
    path: Option<&Path>,
    opt: &Options,
) -> Result<()> {
    let assets = if let Some(p) = path {
        decode_json(&fs::read_to_string(p)?)?
    } else {
        json!({})
    };
    let assets = assets
        .as_object()
        .ok_or_else(|| Invalid("Expected a model map".into()))?;
    let mut cache = BTreeMap::new();
    let mut rows = vec![];
    for part in parts {
        let p = part
            .placement
            .as_ref()
            .ok_or_else(|| Invalid("Missing placement".into()))?;
        let field = |k: &str| part.fields.get(k).map(String::as_str).unwrap_or("");
        let key = field("3D Model");
        let name = &part.reference;
        let mut row = json!({"designator":name,"side":if p.bottom{"bottom"}else{"top"},"angle":p.angle,"anchor_mm":p.anchor,"model":key,"footprint":field("Footprint"),"value":field("Comment"),"model_name":field("3D Model Title")});
        let status = if part.fit == Fit::Dnp {
            "dnp"
        } else if !opt.component_models {
            "disabled"
        } else if opt
            .exclude_component_models
            .iter()
            .any(|pattern| matches(pattern, name))
        {
            "excluded"
        } else if key.is_empty() {
            "unspecified"
        } else if opt.embedded_only {
            "not_embedded"
        } else if let Some(value) = assets.get(key) {
            let spec: Binding = serde_json::from_value(value.clone())?;
            let color = spec.color.clone().unwrap_or("#475263".into());
            if !valid_color(&color)
                || spec.transform != field("3D Model Transform")
                || !spec.file.to_lowercase().ends_with(".obj")
                || !spec
                    .file
                    .chars()
                    .all(|c| c.is_alphanumeric() || "._-".contains(c))
            {
                return Err(Invalid(format!("Stale or invalid binding for {name}")));
            }
            if !cache.contains_key(key) {
                let file = path.unwrap().with_file_name(&spec.file);
                if !file.symlink_metadata().is_ok_and(|m| m.is_file()) {
                    return Err(Invalid(format!("Expected regular OBJ for {name}")));
                }
                let data = fs::read_to_string(&file)?;
                if Sha256::digest(data.as_bytes())
                    .iter()
                    .map(|n| format!("{n:02x}"))
                    .collect::<String>()
                    != spec.sha256
                {
                    return Err(Invalid(format!("Stale OBJ digest for {name}")));
                }
                cache.insert(key, obj(&data)?);
            }
            let mut shells = cache[key].clone();
            for v in shells.iter_mut().flatten().flatten().flatten() {
                place(v, p, h, &spec)?;
            }
            scene.components.push(Model {
                name: name.clone(),
                color,
                shells,
            });
            row["binding"] = value.clone();
            "placed"
        } else {
            "unresolved"
        };
        if opt.require_models && matches!(status, "unspecified" | "unresolved" | "not_embedded") {
            return Err(Invalid(format!("Unresolved model for {name}")));
        }
        row["status"] = json!(status);
        rows.push(row);
    }
    scene.manifest["components"] = json!(rows);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn oriented_bottom_model() {
        let b:Binding=serde_json::from_value(json!({"file":"q.obj","sha256":"digest","scale":[2,1,1],"offset_mm":[1,3,0.5],"rotation_deg":[0,0,90]})).unwrap();
        let p = Placement {
            anchor: [3., 5.],
            center: [1., 2.],
            angle: 90.,
            bottom: true,
            smd: false,
        };
        let mut q = [1., 0., 1.];
        place(&mut q, &p, 1.6, &b).unwrap();
        for (v, w) in q.into_iter().zip([8., 6., -1.5]) {
            assert!((v - w).abs() < 1e-8)
        }
        assert!(matches("j?*", "J42"));
        assert!(!matches("J?", "J42"));
    }
    #[test]
    fn closed_obj_only() {
        let obj_text = "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n";
        assert_eq!(obj(obj_text).unwrap()[0].len(), 4);
        assert!(obj(obj_text.trim_end_matches("f 2 3 4\n")).is_err());
        assert!(obj("v 1 2 3\nf 1 2 3").is_err());
    }
}
