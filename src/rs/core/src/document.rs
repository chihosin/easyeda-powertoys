//! Read-only views resolve active rows without detaching them from their sources.
use crate::{Error, Error::Invalid, Project, Result, Stream};
use easyeda_powertoys_contracts::{Document, Source};
use serde::Serialize;
use serde_json::Value;
use std::collections::{BTreeMap, HashSet};

#[derive(Debug, Clone, Serialize)]
pub struct Item {
    pub source: Source,
    pub body: Value,
}
impl Item {
    pub(crate) fn error(&self, msg: impl std::fmt::Display) -> Error {
        Invalid(format!(
            "{}:{} {} {:?}: {msg}",
            self.source.path, self.source.line, self.source.r#type, self.source.id
        ))
    }
    pub fn id(&self) -> Result<&str> {
        self.source
            .id
            .as_deref()
            .filter(|id| !id.is_empty())
            .ok_or_else(|| self.error("missing ID"))
    }
    pub(crate) fn key<const N: usize>(&self) -> Result<[String; N]> {
        let parts: [String; N] = serde_json::from_str::<Vec<String>>(self.id()?)?
            .try_into()
            .map_err(|_| self.error("invalid composite key"))?;
        if parts.first() != Some(&self.source.r#type) {
            return Err(self.error("wrong key prefix"));
        }
        Ok(parts)
    }
    pub(crate) fn text(&self, k: &str) -> Result<&str> {
        self.body[k]
            .as_str()
            .ok_or_else(|| self.error(format!("missing or invalid {k}")))
    }
    pub(crate) fn number(&self, k: &str) -> Result<f64> {
        self.body[k]
            .as_f64()
            .filter(|n| n.is_finite())
            .ok_or_else(|| self.error(format!("missing or invalid {k}")))
    }
    pub(crate) fn boolean(&self, k: &str) -> Result<bool> {
        self.body[k]
            .as_bool()
            .ok_or_else(|| self.error(format!("missing or invalid {k}")))
    }
}

#[derive(Clone, Copy)]
pub struct DocumentView<'a> {
    pub document: &'a Document,
    stream: &'a Stream,
}
impl Project {
    /// Identical library copies use the first source, in the same order as the index.
    pub fn document(&self, uuid: &str) -> Result<DocumentView<'_>> {
        let d = self
            .index
            .documents
            .iter()
            .find(|d| d.uuid == uuid)
            .ok_or_else(|| Invalid(format!("Unknown document {uuid}")))?;
        Ok(DocumentView {
            document: d,
            stream: self.stream(&d.path).unwrap(),
        })
    }
    pub(crate) fn typed(&self, id: &str, kind: &str) -> Result<DocumentView<'_>> {
        let doc = self.document(id)?;
        if doc.document.kind.as_deref() != Some(kind) {
            return Err(Invalid(format!("Expected {kind} document {id}")));
        }
        Ok(doc)
    }
}
impl DocumentView<'_> {
    /// Active rows in source order. Ambiguous identities remain inspectable via Stream.
    pub fn of(&self, kind: &str) -> Result<Vec<Item>> {
        let mut values = vec![];
        let mut seen = HashSet::new();
        for &i in &self.stream.active[&self.document.uuid] {
            let source = &self.stream.records()[i].source;
            if source.r#type != kind {
                continue;
            }
            if let Some(id) = &source.id
                && !seen.insert(id)
            {
                return Err(Invalid(format!(
                    "{}:{} duplicate {kind} {id}",
                    source.path, source.line
                )));
            }
            values.push(Item {
                source: source.clone(),
                body: self.stream.body(i)?,
            });
        }
        Ok(values)
    }
    pub fn one(&self, kind: &str) -> Result<Item> {
        let mut rows = self.of(kind)?;
        if rows.len() != 1 {
            return Err(Invalid(format!(
                "Expected exactly one {kind} in {}",
                self.document.uuid
            )));
        }
        Ok(rows.pop().unwrap())
    }
    pub(crate) fn attributes(&self) -> Result<Attributes> {
        let mut attrs = Attributes::default();
        for a in self.of("ATTR")? {
            let owner = a.text("parentId")?.to_owned();
            let key = a.text("key")?.to_owned();
            if matches!(self.document.kind.as_deref(), Some("SCH_PAGE" | "INSTANCE"))
                && matches!(key.as_str(), "NET" | "_NETLABEL_")
            {
                continue;
            }
            let props = attrs.0.entry(owner).or_default();
            if props.contains_key(&key) {
                return Err(a.error(format!("duplicate attribute {key}")));
            }
            props.insert(key, a);
        }
        Ok(attrs)
    }
}

#[derive(Default)]
pub(crate) struct Attributes(pub BTreeMap<String, BTreeMap<String, Item>>);
impl Attributes {
    pub fn get(&self, parent: &str, key: &str) -> Option<&Item> {
        self.0.get(parent)?.get(key)
    }
    pub fn text(&self, parent: &str, key: &str) -> Result<&str> {
        self.get(parent, key)
            .ok_or_else(|| Invalid(format!("Missing {key} for {parent}")))?
            .text("value")
    }
}
impl Project {
    pub fn local_document(&self, id: &str, path: &str, kind: &str) -> Result<DocumentView<'_>> {
        if let Some(doc) = self
            .index
            .documents
            .iter()
            .find(|d| d.uuid == id && d.path == path && d.kind.as_deref() == Some(kind))
        {
            Ok(DocumentView {
                document: doc,
                stream: self.stream(path).unwrap(),
            })
        } else {
            self.typed(id, kind)
        }
    }
}

impl DocumentView<'_> {
    /// All active source rows, retaining their original order.
    pub fn items(&self) -> Result<Vec<Item>> {
        self.stream.active[&self.document.uuid]
            .iter()
            .map(|&i| {
                Ok(Item {
                    source: self.stream.records()[i].source.clone(),
                    body: self.stream.body(i)?,
                })
            })
            .collect()
    }
}
