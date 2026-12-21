use crate::{Error::Invalid, Result};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
};

type Inventory = BTreeMap<String, String>;

pub(crate) struct Folder {
    pub root: PathBuf,
    pub files: Inventory,
    pub manifest: String,
    pub dirs: Vec<PathBuf>,
    pub sha256: String,
}

pub(crate) fn hash(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut out = String::with_capacity(64);
    for byte in Sha256::digest(bytes) {
        write!(out, "{byte:02x}").unwrap();
    }
    out
}

fn inventory(root: &Path) -> Result<(Inventory, Vec<PathBuf>)> {
    let mut dirs = vec![];
    let mut files = Inventory::new();
    let mut pending = vec![root.to_owned()];
    while let Some(folder) = pending.pop() {
        for entry in fs::read_dir(folder)? {
            let entry = entry?;
            let path = entry.path();
            let kind = entry.file_type()?;
            let name = entry.file_name();
            if name.to_str().is_none_or(|n| n.contains('\\')) {
                return Err(Invalid(format!("Unsafe project path {}", path.display())));
            }
            if kind.is_dir() {
                dirs.push(path.strip_prefix(root).unwrap().to_owned());
                pending.push(path);
            } else if kind.is_file() {
                let name = path
                    .strip_prefix(root)
                    .unwrap()
                    .to_str()
                    .ok_or_else(|| Invalid("Non-UTF8 file name".into()))?
                    .replace(std::path::MAIN_SEPARATOR, "/");
                #[cfg(unix)]
                if std::os::unix::fs::MetadataExt::nlink(&entry.metadata()?) != 1 {
                    return Err(Invalid(format!("Hard-linked project member {name}")));
                }
                files.insert(name, hash(&fs::read(path)?));
            } else {
                return Err(Invalid(format!("Unsafe project member {}", path.display())));
            }
        }
    }
    dirs.sort();
    Ok((files, dirs))
}

impl Folder {
    pub fn open(manifest: &Path) -> Result<Self> {
        if fs::symlink_metadata(manifest)?.file_type().is_symlink()
            || !manifest.is_file()
            || manifest.extension().is_none_or(|s| s != "eprj3")
        {
            return Err(Invalid("Expected folder manifest".into()));
        }
        let name = manifest
            .file_name()
            .and_then(|s| s.to_str())
            .ok_or_else(|| Invalid("Invalid manifest name".into()))?;
        let parent = manifest.parent().unwrap();
        if parent.is_symlink() {
            return Err(Invalid("Project root is a link".into()));
        }
        let root = manifest.canonicalize()?.parent().unwrap().to_owned();
        let (files, dirs) = inventory(&root)?;
        if files
            .keys()
            .filter(|n| !n.contains('/') && n.ends_with(".eprj3"))
            .count()
            != 1
        {
            return Err(Invalid("Expected one folder manifest".into()));
        }
        let sha256 = hash(&serde_json::to_vec(&files.iter().collect::<Vec<_>>())?);
        Ok(Self {
            root,
            manifest: name.to_owned(),
            dirs,
            files,
            sha256,
        })
    }

    pub fn read(&self, name: &str) -> Result<Vec<u8>> {
        let expected = self
            .files
            .get(name)
            .ok_or_else(|| Invalid(format!("Unknown project member {name}")))?;
        let path = self.root.join(name);
        if path.is_symlink() || path.canonicalize()? != path {
            return Err(Invalid(format!("Unsafe path {name}")));
        }
        let bytes = fs::read(path)?;
        if hash(&bytes) != *expected {
            return Err(Invalid(format!("Changed during read: {name}")));
        }
        Ok(bytes)
    }

    pub fn verify(&self) -> Result<()> {
        let (files, dirs) = inventory(&self.root)?;
        if files != self.files || dirs != self.dirs || self.root.canonicalize()? != self.root {
            return Err(Invalid("Project changed while reading".into()));
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn check_inventory_while_reading() {
        let root = tempfile::tempdir().unwrap();
        let file = root.path().join("p.eprj3");
        fs::write(&file, b"{}").unwrap();
        let folder = Folder::open(&file).unwrap();
        assert!(folder.read("../p.eprj3").is_err());
        fs::write(&file, b"{ }").unwrap();
        assert!(folder.read("p.eprj3").is_err());
        assert!(folder.verify().is_err());
        fs::write(&file, b"{}").unwrap();
        fs::write(root.path().join("new"), b"").unwrap();
        assert!(folder.verify().is_err());
    }
}
