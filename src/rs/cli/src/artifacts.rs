use easyeda_powertoys_core::{Error::Invalid, Result};
use std::{collections::BTreeMap, fs, path::Path};
pub fn strip_comments(text: &str) -> Result<String> {
    let mut chars = text.chars().peekable();
    let mut string = false;
    let mut out = String::new();
    while let Some(c) = chars.next() {
        match c {
            '"' => string = !string,
            '\\' if string => {
                out.push(c);
                out.push(
                    chars
                        .next()
                        .ok_or_else(|| Invalid("Unterminated escape".into()))?,
                );
                continue;
            }
            '/' if !string && chars.peek() == Some(&'/') => {
                for x in chars.by_ref() {
                    if x == '\n' {
                        break;
                    }
                }
                out.push('\n');
                continue;
            }
            '/' if !string && chars.peek() == Some(&'*') => {
                chars.next();
                loop {
                    let x = chars
                        .next()
                        .ok_or_else(|| Invalid("Unterminated comment".into()))?;
                    if x == '*' && chars.peek() == Some(&'/') {
                        chars.next();
                        break;
                    }
                }
                out.push(' ');
                continue;
            }
            _ => (),
        }
        out.push(c);
    }
    Ok(out)
}

pub fn publish(dest: &Path, file: &Path, files: &BTreeMap<String, impl AsRef<[u8]>>) -> Result<()> {
    use std::path::Component;
    if dest.components().any(|c| c == Component::ParentDir) || dest.file_name().is_none() {
        return Err(Invalid("Unsafe output directory".into()));
    }
    let parent = dest
        .parent()
        .ok_or_else(|| Invalid("Invalid output".into()))?;
    let root = file.canonicalize()?.parent().unwrap().to_owned();
    let mut dir = std::env::current_dir()?.join(parent);
    let mut parts = vec![];
    while !dir.exists() {
        parts.push(
            dir.file_name()
                .ok_or_else(|| Invalid("Invalid destination".into()))?
                .to_owned(),
        );
        dir.pop();
    }
    let mut target = dir.canonicalize()?;
    if target.starts_with(&root) {
        return Err(Invalid("Choose output outside the project".into()));
    }
    for p in parts.into_iter().rev() {
        target.push(p)
    }
    fs::create_dir_all(&target)?;
    let stage = tempfile::tempdir_in(&target)?;
    for (name, data) in files {
        if name.is_empty()
            || !Path::new(name)
                .components()
                .all(|c| matches!(c, Component::Normal(_)))
        {
            return Err(Invalid("Unsafe artifact path".into()));
        }
        let out = stage.path().join(name);
        fs::create_dir_all(out.parent().unwrap())?;
        use std::io::Write;
        fs::File::create_new(out)?.write_all(data.as_ref())?;
    }
    #[cfg(any(target_vendor = "apple", target_os = "linux"))]
    {
        use rustix::fs::{CWD, RenameFlags, renameat_with};
        renameat_with(CWD, stage.path(), CWD, dest, RenameFlags::NOREPLACE)
            .map_err(std::io::Error::from)?;
    }
    #[cfg(not(any(target_vendor = "apple", target_os = "linux")))]
    {
        if dest.try_exists()? {
            return Err(Invalid("Output exists".into()));
        }
        fs::rename(stage.path(), dest)?;
    }
    Ok(())
}

pub fn write_file(path: &Path, data: &serde_json::Value) -> Result<()> {
    let dir = std::env::current_dir()?
        .join(path)
        .parent()
        .ok_or_else(|| Invalid("Invalid file".into()))?
        .to_owned();
    let mut file = tempfile::NamedTempFile::new_in(dir)?;
    serde_json::to_writer_pretty(&mut file, data)?;
    file.persist_noclobber(path).map_err(|e| e.error)?;
    Ok(())
}
