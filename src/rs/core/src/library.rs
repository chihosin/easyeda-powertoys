use crate::{Error::Invalid, Project, Result};
use serde::Serialize;
use serde_json::Value;
use std::collections::BTreeMap;

#[derive(Serialize, Debug)]
pub struct Asset {
    pub uuid: String,
    pub kind: String,
    pub title: String,
    pub identity: String,
    pub revision: String,
    pub paths: Vec<String>,
    pub sha256: String,
    pub symbol: Option<String>,
    pub footprint: Option<String>,
    pub model: Option<String>,
    pub transform: Option<String>,
    pub model_status: String,
}

fn classify(model: Option<&str>, files: &BTreeMap<String, String>) -> &'static str {
    let Some(key) = model.filter(|s| !s.is_empty()) else {
        return "unspecified";
    };
    let ids = key.split('|').collect::<Vec<_>>();
    if ids.len() <= 2
        && ids
            .iter()
            .all(|s| (16..=64).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_hexdigit()))
    {
        return "library_reference";
    }
    if key.starts_with('/') || key.contains([':', '\\']) || key.split('/').any(|p| p == "..") {
        return "external";
    }
    let name = ids[0];
    let supported = name
        .rsplit('/')
        .next()
        .and_then(|s| s.rsplit_once('.'))
        .is_some_and(|(stem, ext)| {
            !stem.is_empty()
                && matches!(
                    ext.to_ascii_lowercase().as_str(),
                    "step" | "stp" | "wrl" | "obj" | "stl" | "glb" | "gltf"
                )
        });
    if !supported || key.contains('\0') {
        return "unverified";
    }
    match ids.as_slice() {
        [file, dir] if !file.contains('/') && dir.starts_with('/') => "external",
        [_] if key.split('/').any(|p| p.is_empty() || p == ".") => "unverified",
        [_] if files.contains_key(key) => "project_file",
        [_] => "missing",
        _ => "unverified",
    }
}

impl Project {
    pub fn library_object(&self, uuid: &str) -> Result<Vec<u8>> {
        let d = self.document(uuid)?.document;
        if !matches!(
            d.kind.as_deref(),
            Some("DEVICE" | "FOOTPRINT" | "SYMBOL" | "BLOB")
        ) {
            return Err(Invalid(format!("Not a library asset {uuid}")));
        }
        let stream = self
            .stream(&d.path)
            .ok_or_else(|| Invalid("Missing stream".into()))?;
        let mut raw = Vec::new();
        for record in stream
            .records()
            .iter()
            .filter(|r| r.source.document == uuid)
        {
            raw.extend_from_slice(&stream.bytes()[record.span.clone()]);
        }
        Ok(raw)
    }
    pub fn library(&self) -> Result<BTreeMap<String, Asset>> {
        let mut assets = BTreeMap::<String, Asset>::new();
        for d in &self.index.documents {
            let Some(kind @ ("DEVICE" | "FOOTPRINT" | "SYMBOL" | "BLOB")) = d.kind.as_deref()
            else {
                continue;
            };
            if let Some(old) = assets.get_mut(&d.uuid) {
                old.paths.push(d.path.clone());
                continue;
            }
            let mut metadata = self.document(&d.uuid)?.of("META")?;
            let meta = if kind == "BLOB" {
                Value::Null
            } else {
                if metadata.len() != 1 {
                    return Err(Invalid(format!("Expected one META for {}", d.uuid)));
                }
                metadata.remove(0).body
            };
            let fields = &meta["attributes"];
            let get = |k: &str| {
                fields[k]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .map(str::to_owned)
            };
            let model = get("3D Model");
            let status = classify(model.as_deref(), &self.index.files);
            let hash = crate::folder::hash(&self.library_object(&d.uuid)?);
            assets.insert(
                d.uuid.clone(),
                Asset {
                    uuid: d.uuid.clone(),
                    kind: kind.into(),
                    revision: self.document(&d.uuid)?.one("DOCHEAD")?.body["version"]
                        .as_str()
                        .unwrap_or_default()
                        .to_owned(),
                    identity: meta["source"]
                        .as_str()
                        .filter(|v| !v.is_empty())
                        .unwrap_or(&d.uuid)
                        .into(),
                    title: meta["title"].as_str().unwrap_or_default().into(),
                    paths: vec![d.path.clone()],
                    sha256: hash,
                    symbol: get("Symbol"),
                    footprint: get("Footprint"),
                    model,
                    transform: get("3D Model Transform"),
                    model_status: status.into(),
                },
            );
        }
        for a in assets.values().filter(|a| a.kind == "DEVICE") {
            for (kind, uid) in [("SYMBOL", &a.symbol), ("FOOTPRINT", &a.footprint)] {
                if let Some(id) = uid
                    && assets.get(id).is_none_or(|t| t.kind != kind)
                {
                    return Err(Invalid(format!("Wrong {kind} binding {id} for {}", a.uuid)));
                }
            }
        }
        Ok(assets)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn resolve_only_saved_models() {
        let f = BTreeMap::from([("models/a.STEP".into(), "sha".into())]);
        for (key, status) in [
            ("models/a.STEP", "project_file"),
            ("models/b.step", "missing"),
            ("part.STEP|/local/3D models", "external"),
            (r"part.stp|C:\library", "external"),
            ("part.step|relative", "unverified"),
            ("part.step|/local|other", "unverified"),
            ("opaque", "unverified"),
            ("/outside/f.step", "external"),
            ("../escape.step", "external"),
            ("C:\\outside.step", "external"),
            ("1234567890abcdef|1234567890abcdef", "library_reference"),
            ("", "unspecified"),
        ] {
            assert_eq!(classify(Some(key), &f), status);
        }
    }
}

#[cfg(test)]
mod revision_tests {
    use crate::Project;
    use std::fs;
    #[test]
    fn catalog_uses_revision_and_checks_dependencies() {
        let root = tempfile::tempdir().unwrap();
        let manifest = root.path().join("demo.eprj3");
        fs::write(&manifest, r#"{"profile":{"boards":{"b":{"uuid":"b","title":"B"}},"pcbs":{"p":{"uuid":"p","board":"b"}}}}"#).unwrap();
        let raw = [
            r#"{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"p"}|"#,
            r#"{"type":"DOCHEAD"}||{"docType":"SYMBOL","uuid":"s","version":"rev-a","editVersion":"4.1.128"}|"#,
            r#"{"type":"META","id":"META"}||{"title":"same"}|"#,
            r#"{"type":"DOCHEAD"}||{"docType":"DEVICE","uuid":"d","version":"rev-b"}|"#,
            r#"{"type":"META","id":"META"}||{"title":"same","attributes":{"Symbol":"s"}}|"#,
        ].join("\r\n");
        let member = root.path().join("board.epcb2");
        fs::write(&member, &raw).unwrap();
        let p = Project::read(&manifest).unwrap();
        let library = p.library().unwrap();
        assert_eq!(library.len(), 2);
        assert_eq!(library["s"].revision, "rev-a");
        assert_eq!(library["d"].revision, "rev-b");
        assert!(p.library_object("p").is_err());
        fs::write(&member, raw.replace("\"Symbol\":\"s\"", "\"Symbol\":\"d\"")).unwrap();
        assert!(Project::read(&manifest).unwrap().library().is_err());
    }
}
