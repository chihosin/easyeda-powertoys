use super::{Files, MANIFEST};
use easyeda_powertoys_core::{Error::Invalid, Project, Result};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeSet,
    fs,
    io::{Read, Write},
    path::{Component, Path},
};
use zip::{CompressionMethod, ZipArchive, ZipWriter, write::SimpleFileOptions};

pub(super) fn digests(files: &Files) -> Value {
    let mut result = json!({});
    for (path, data) in files {
        if path == MANIFEST {
            continue;
        }
        use std::fmt::Write;
        let mut digest = String::with_capacity(64);
        for b in Sha256::digest(data) {
            write!(digest, "{b:02x}").unwrap();
        }
        result[path] = json!(digest)
    }
    result
}

fn validate(files: &Files) -> Result<()> {
    let mut names = BTreeSet::new();
    let mut ids = BTreeSet::new();
    let mut links = vec![];
    for (key, bytes) in files {
        if key.split('/').any(|x| matches!(x, "" | "." | ".."))
            || key.contains([':', '\\'])
            || key.chars().any(char::is_control)
            || !names.insert(key.to_lowercase())
        {
            return Err(Invalid(format!("Unsafe archive path {key}")));
        }
        if key.starts_with("source_documents/")
            || !(key.ends_with(".html") || key.ends_with(".svg"))
        {
            continue;
        }
        let raw = std::str::from_utf8(bytes).map_err(|e| Invalid(e.to_string()))?;
        let doc = roxmltree::Document::parse(raw).map_err(|e| Invalid(format!("{key}: {e}")))?;
        for node in doc.descendants() {
            if let Some(id) = node.attribute("id")
                && !ids.insert(format!("{key}#{id}"))
            {
                return Err(Invalid(format!("Duplicate target {id}")));
            }
            if let Some(href) = node.attribute("href") {
                let link = if href.starts_with('#') {
                    format!("{key}{href}")
                } else {
                    let mut parts = key.split('/').collect::<Vec<_>>();
                    parts.pop();
                    for part in href.split('/') {
                        if part == ".." {
                            parts
                                .pop()
                                .ok_or_else(|| Invalid("Link escapes bundle".into()))?;
                        } else {
                            parts.push(part)
                        }
                    }
                    parts.join("/")
                };
                links.push(link);
            }
        }
    }
    if let Some(link) = links
        .iter()
        .find(|s| !files.contains_key(*s) && !ids.contains(*s))
    {
        return Err(Invalid(format!("Broken link {link}")));
    }
    let manifest: Value = serde_json::from_slice(&files[MANIFEST])?;
    if manifest["files"] != digests(files) {
        return Err(Invalid("Stale review index".into()));
    }
    Ok(())
}

fn archive_error(e: zip::result::ZipError) -> easyeda_powertoys_core::Error {
    match e {
        zip::result::ZipError::Io(e) => e.into(),
        error => Invalid(error.to_string()),
    }
}

fn write_zip(path: &Path, files: &Files) -> Result<()> {
    let mut writer = ZipWriter::new(fs::File::create_new(path)?);
    for (name, data) in files {
        writer
            .start_file(
                name,
                SimpleFileOptions::default().compression_method(CompressionMethod::Stored),
            )
            .map_err(archive_error)?;
        writer.write_all(data)?;
    }
    writer.finish().map_err(archive_error)?.sync_all()?;
    let mut reader = ZipArchive::new(fs::File::open(path)?).map_err(archive_error)?;
    if reader.len() != files.len() {
        return Err(Invalid("Wrong ZIP member count".into()));
    }
    let mut buf = vec![];
    for (name, data) in files {
        buf.clear();
        reader
            .by_name(name)
            .map_err(archive_error)?
            .read_to_end(&mut buf)?;
        if buf != *data {
            return Err(Invalid("Archive readback mismatch".into()));
        }
    }
    Ok(())
}

pub(super) fn publish(project: &Project, file: &Path, dest: &Path, files: &Files) -> Result<()> {
    validate(files)?;
    if dest.components().any(|c| c == Component::ParentDir) || dest.file_name().is_none() {
        return Err(Invalid("Unsafe destination".into()));
    }
    let root = file
        .canonicalize()?
        .parent()
        .ok_or_else(|| Invalid("Missing project root".into()))?
        .to_owned();
    let dest = std::env::current_dir()?.join(dest);
    let parent = dest
        .parent()
        .ok_or_else(|| Invalid("Missing output directory".into()))?;
    let ancestor = parent
        .ancestors()
        .find(|p| p.exists())
        .ok_or_else(|| Invalid("Missing parent".into()))?;
    if ancestor.canonicalize()?.starts_with(&root) {
        return Err(Invalid("Choose output outside project".into()));
    }
    if dest.try_exists()? || dest.is_symlink() {
        return Err(std::io::Error::from(std::io::ErrorKind::AlreadyExists).into());
    }
    fs::create_dir_all(parent)?;
    let workspace = tempfile::tempdir_in(parent)?;
    let stage = workspace.path().join("bundle");
    if dest
        .extension()
        .is_some_and(|x| x.eq_ignore_ascii_case("zip"))
    {
        write_zip(&stage, files)?;
        project.verify_snapshot()?;
        fs::hard_link(stage, dest)?;
    } else {
        for (name, bytes) in files {
            let path = stage.join(name);
            fs::create_dir_all(path.parent().unwrap())?;
            fs::File::create_new(path)?.write_all(bytes)?;
        }
        project.verify_snapshot()?;
        #[cfg(any(target_vendor = "apple", target_os = "linux"))]
        {
            use rustix::fs::{CWD, RenameFlags, renameat_with};
            renameat_with(CWD, &stage, CWD, &dest, RenameFlags::NOREPLACE)
                .map_err(std::io::Error::from)?;
        }
        #[cfg(not(any(target_vendor = "apple", target_os = "linux")))]
        fs::rename(stage, dest)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn links_are_relative_and_resolve() {
        let mut files = Files::from([
            (
                "index.html".into(),
                br#"<a href="plot.svg#pin">Pin</a>"#.to_vec(),
            ),
            (
                "plot.svg".into(),
                br#"<svg><circle id="pin"/></svg>"#.to_vec(),
            ),
        ]);
        files.insert(
            MANIFEST.into(),
            serde_json::to_vec(&json!({"files":digests(&files)})).unwrap(),
        );
        validate(&files).unwrap();
        files.insert("plot.svg".into(), b"<svg/>".to_vec());
        assert!(validate(&files).is_err());
        files.insert("../secret".into(), vec![]);
        assert!(validate(&files).is_err());
    }
}
