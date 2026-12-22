//! A single authorized NET.retLine edit. All offsets refer to the immutable snapshot.
use crate::{Error::Invalid, Project, Result, folder::hash};
use easyeda_powertoys_contracts::Source;
use serde::Deserialize;
use serde_json::{Value, json, value::RawValue};
use std::{
    collections::BTreeMap,
    fs::{self, File},
    io::Write,
    ops::Range,
    path::{Component, Path, PathBuf},
};

#[derive(Deserialize)]
struct NetBody<'a> {
    #[serde(borrow, rename = "retLine")]
    display: &'a RawValue,
}

pub struct DisplayEdit<'a> {
    project: &'a Project,
    source: Source,
    token: Range<usize>,
    expected: bool,
    value: bool,
}

impl Project {
    /// Select the unique active PCB network. Embedded library records cannot be targets.
    pub fn edit_display(
        &self,
        name: &str,
        digest: &str,
        expected: bool,
        value: bool,
    ) -> Result<DisplayEdit<'_>> {
        if self.index.sha256 != digest {
            return Err(Invalid("Stale project".into()));
        }
        if !self.index.duplicates.is_empty() {
            return Err(Invalid("Duplicate source record".into()));
        }
        let source = self.connections(None, name)?.source;
        let stream = self.stream(&source.path).unwrap();
        let span = stream
            .records()
            .iter()
            .find(|r| r.source == source)
            .and_then(|r| r.body_span.clone())
            .ok_or_else(|| Invalid("Missing NET body".into()))?;
        let bytes = stream.bytes();
        let body: NetBody = serde_json::from_slice(&bytes[span])?;
        let raw = body.display.get();
        if serde_json::from_str::<bool>(raw)? != expected {
            return Err(Invalid("Stale NET.retLine".into()));
        }
        let start = raw.as_ptr() as usize - bytes.as_ptr() as usize;
        Ok(DisplayEdit {
            project: self,
            source,
            token: start..start + raw.len(),
            expected,
            value,
        })
    }
}

impl DisplayEdit<'_> {
    pub fn preview(&self) -> Value {
        let mut actions = vec![];
        if self.expected != self.value {
            let mut action = json!(self.source);
            action["field"] = json!("retLine");
            action["expected"] = json!(self.expected);
            action["value"] = json!(self.value);
            actions.push(action);
        }
        json!({"baseline": self.project.index.sha256, "actions": actions})
    }

    /// Return just the changed member. A no-op produces an empty map.
    pub fn updates(&self) -> BTreeMap<&str, Vec<u8>> {
        let mut changes = BTreeMap::new();
        if self.expected != self.value {
            let mut bytes = self
                .project
                .stream(&self.source.path)
                .unwrap()
                .bytes()
                .to_vec();
            bytes.splice(self.token.clone(), self.value.to_string().bytes());
            changes.insert(self.source.path.as_str(), bytes);
        }
        changes
    }

    /// Build a new offline copy. Official format validation and reopening are separate.
    pub fn write_copy(&self, destination: impl AsRef<Path>) -> Result<PathBuf> {
        let folder = &self.project.folder;
        let dest = destination.as_ref();
        let name = dest
            .file_name()
            .ok_or_else(|| Invalid("Expected new directory name".into()))?;
        if dest.components().any(|part| part == Component::ParentDir) {
            return Err(Invalid("Unsafe destination".into()));
        }
        let parent = dest
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or(Path::new("."));
        let root = parent.canonicalize()?;
        let target = root.join(name);
        if target.to_str().is_none()
            || parent.is_symlink()
            || root.starts_with(&folder.root)
            || target.is_symlink()
            || target.try_exists()?
        {
            return Err(Invalid("Choose a new directory outside the source".into()));
        }
        folder.verify()?;
        let temp = tempfile::tempdir_in(&root)?;
        let stage = temp.path().join("candidate");
        fs::create_dir(&stage)?;
        for dir in &folder.dirs {
            fs::create_dir(stage.join(dir))?;
        }
        let mut updates = self.updates();
        let mut expected = folder.files.clone();
        for (path, digest) in &mut expected {
            let bytes = if let Some(raw) = updates.remove(path.as_str()) {
                *digest = hash(&raw);
                raw
            } else {
                folder.read(path)?
            };
            File::create_new(stage.join(path))?.write_all(&bytes)?;
        }
        let candidate = Project::read(stage.join(&folder.manifest))?;
        if !updates.is_empty()
            || candidate.index.files != expected
            || candidate.folder.dirs != folder.dirs
        {
            return Err(Invalid("Unexpected changes in copy".into()));
        }
        let stream = candidate.stream(&self.source.path).unwrap();
        let index = stream
            .records()
            .iter()
            .position(|r| r.source == self.source)
            .ok_or_else(|| Invalid("Changed NET identity".into()))?;
        if stream.body(index)?["retLine"] != self.value {
            return Err(Invalid("Unexpected NET.retLine after write".into()));
        }
        candidate.folder.verify()?;
        folder.verify()?;
        if parent.canonicalize()? != root {
            return Err(Invalid("Destination parent changed".into()));
        }
        publish(&stage, &target)?;
        Ok(target.join(&folder.manifest))
    }
}

#[cfg(any(target_vendor = "apple", target_os = "linux"))]
fn publish(stage: &Path, target: &Path) -> Result<()> {
    use rustix::fs::{CWD, RenameFlags, renameat_with};
    renameat_with(CWD, stage, CWD, target, RenameFlags::NOREPLACE).map_err(std::io::Error::from)?;
    Ok(())
}

#[cfg(not(any(target_vendor = "apple", target_os = "linux")))]
fn publish(_: &Path, _: &Path) -> Result<()> {
    Err(Invalid(
        "Exclusive publication unavailable on this platform".into(),
    ))
}
