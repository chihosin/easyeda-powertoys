//! Saved title-block and project variables in sheet text. No client state is read.
use super::instances::Page;
use crate::{Error::Invalid, Project, Result};
use std::collections::BTreeMap;

#[derive(Default)]
pub struct ResolvedTexts {
    pub by_line: BTreeMap<u32, String>,
    pub warnings: Vec<String>,
}

fn resolve(
    source: &str,
    values: &BTreeMap<String, String>,
    stack: &mut Vec<String>,
    unresolved: &mut bool,
) -> Result<String> {
    let mut result = String::new();
    let mut rest = source;
    while let Some((prefix, tail)) = rest.split_once("${") {
        let Some((key, next)) = tail.split_once('}') else {
            break;
        };
        result.push_str(prefix);
        let lookup = if values.contains_key(key) {
            key.to_owned()
        } else {
            format!("@{key}")
        };
        if let Some(value) = values.get(&lookup)
            && !stack.contains(&lookup)
        {
            if stack.len() >= 64 {
                return Err(Invalid("Excessive text nesting".into()));
            }
            stack.push(lookup);
            result.push_str(&resolve(value, values, stack, unresolved)?);
            stack.pop();
        } else {
            *unresolved = true;
            result.push_str(&format!("${{{key}}}"));
        }
        if result.len() > 1_048_576 {
            return Err(Invalid("Excessive text expansion".into()));
        }
        rest = next;
    }
    result.push_str(rest);
    Ok(result)
}

impl Project {
    pub fn sheet_texts(&self, instance: &str) -> Result<ResolvedTexts> {
        let uid = instance
            .rsplit_once("_$")
            .ok_or_else(|| Invalid("Missing sheet in instance".into()))?
            .1;
        let page = Page::load(self, instance, uid)?;
        let sheet = &self.profile["sheets"][uid];
        let sch = &self.profile["schematics"][crate::field(sheet, "schematic_uuid")?];
        let mut values = BTreeMap::new();
        for (key, value) in [
            ("@Page Name", &sheet["title"]),
            ("@Page No", &sheet["zIndex"]),
            ("@Schematic Name", &sch["name"]),
            (
                "@Board Name",
                &self.profile["boards"][crate::field(sch, "board")?]["title"],
            ),
        ] {
            if !value.is_null() {
                values.insert(
                    key.into(),
                    value
                        .as_str()
                        .map_or_else(|| value.to_string(), str::to_owned),
                );
            }
        }
        values.insert(
            "@Project Name".into(),
            self.folder.manifest.trim_end_matches(".eprj3").to_owned(),
        );
        for (owner, rows) in &page.attrs.0 {
            let frame = if let Some(symbol) = rows.get("Symbol") {
                self.document(symbol.text("value")?)?.one("META")?.body["docType"] == 20
            } else {
                false
            };
            if !frame && !matches!(owner.as_str(), "" | "$$root") {
                continue;
            }
            for (key, row) in rows {
                if key.starts_with('@')
                    || matches!(
                        key.as_str(),
                        "Title"
                            | "Rev"
                            | "Revision"
                            | "CompanyName"
                            | "Comp"
                            | "Date"
                            | "SheetNumber"
                            | "SheetTotal"
                            | "DocumentNumber"
                            | "DrawnBy"
                            | "CheckedBy"
                            | "ApprovedBy"
                            | "File"
                            | "Sheet"
                            | "Size"
                            | "Id"
                            | "Type"
                            | "Comment1"
                            | "Comment2"
                            | "Comment3"
                            | "Comment4"
                    )
                {
                    if let Some(s) = row.body["value"].as_str() {
                        values.insert(key.clone(), s.into());
                    } else {
                        values.remove(key);
                    }
                }
            }
        }
        let mut output = ResolvedTexts::default();
        for row in page.doc.of("TEXT")? {
            let raw = row.text("value")?;
            let template = if raw.starts_with('@') {
                format!("${{{raw}}}")
            } else {
                raw.to_owned()
            };
            let mut missing = false;
            let text = resolve(&template, &values, &mut vec![], &mut missing)?;
            if missing {
                output
                    .warnings
                    .push(format!("{instance}: unresolved {raw}"));
            }
            output.by_line.insert(row.source.line, text);
        }
        Ok(output)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn nested_missing_and_cyclic_variables() {
        let vars = BTreeMap::from([
            ("@A".into(), "${B}".into()),
            ("@B".into(), "x".into()),
            ("@C".into(), "${C}".into()),
        ]);
        let mut missing = false;
        let text = resolve("${A} ${C} ${D}", &vars, &mut vec![], &mut missing).unwrap();
        assert!(missing);
        assert_eq!(text, "x ${C} ${D}");
    }
}
