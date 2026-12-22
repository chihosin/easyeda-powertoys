use crate::{Error::Invalid, Result, field, strict};
use easyeda_powertoys_contracts::Source;
use indexmap::IndexMap;
use serde_json::{Value, value::RawValue};
use std::ops::Range;

#[derive(Debug)]
pub struct Record {
    pub source: Source,
    pub header: Value,
    pub span: Range<usize>,
    pub body_span: Option<Range<usize>>,
}

#[derive(Debug)]
pub struct Stream {
    raw: Vec<u8>,
    records: Vec<Record>,
    pub(crate) active: IndexMap<String, Vec<usize>>,
}

impl Stream {
    pub fn parse(path: &str, raw: Vec<u8>) -> Result<Self> {
        let mut records: Vec<Record> = vec![];
        let mut active = IndexMap::<String, Vec<usize>>::new();
        let mut offset = 0;
        for (index, bytes) in raw.split_inclusive(|c| *c == b'\n').enumerate() {
            let current = offset;
            offset += bytes.len();
            let line = u32::try_from(index + 1).map_err(|_| Invalid("Too many lines".into()))?;
            let location = || format!("{path}:{line}");
            let text =
                std::str::from_utf8(bytes).map_err(|e| Invalid(format!("{}: {e}", location())))?;
            let text = if index == 0 {
                text.trim_start_matches('\u{feff}')
            } else {
                text
            };
            let text = text.trim();
            if text.is_empty() {
                continue;
            }
            let (header, body) =
                split(text).map_err(|e| Invalid(format!("{}: {e}", location())))?;
            let kind = field(&header, "type")?;
            let id = header
                .get("id")
                .map(|_| field(&header, "id").map(String::from))
                .transpose()?;
            if kind == "DOCHEAD" {
                let head: Value = serde_json::from_str(body)?;
                let uuid = field(&head, "uuid")?;
                if uuid.is_empty() || active.contains_key(uuid) {
                    return Err(Invalid(format!(
                        "{}: Duplicate or missing document ID",
                        location()
                    )));
                }
                active.insert(uuid.into(), vec![]);
            }
            let (document, rows) = active
                .last_mut()
                .ok_or_else(|| Invalid(format!("{}: Missing DOCHEAD", location())))?;
            let source = Source {
                path: path.into(),
                document: document.clone(),
                line,
                r#type: kind.into(),
                id,
            };
            let body_span = if body.is_empty() {
                if source.id.is_none() {
                    return Err(Invalid(format!("{}: Deletion without ID", location())));
                }
                rows.retain(|&i| {
                    let old = &records[i].source;
                    (old.r#type != kind) || (old.id != source.id)
                });
                None
            } else {
                rows.push(records.len());
                let start = body.as_ptr() as usize - raw.as_ptr() as usize;
                Some(start..start + body.len())
            };
            records.push(Record {
                source,
                header,
                span: current..offset,
                body_span,
            });
        }
        if active.is_empty() {
            return Err(Invalid(format!("{path}: Empty source")));
        }
        Ok(Self {
            raw,
            records,
            active,
        })
    }

    pub fn bytes(&self) -> &[u8] {
        &self.raw
    }
    pub fn records(&self) -> &[Record] {
        &self.records
    }
    pub fn body(&self, index: usize) -> Result<Value> {
        let span = self
            .records
            .get(index)
            .and_then(|r| r.body_span.clone())
            .ok_or_else(|| Invalid("Record has no body".into()))?;
        Ok(serde_json::from_slice(&self.raw[span])?)
    }
}

fn split(text: &str) -> Result<(Value, &str)> {
    let first = serde_json::Deserializer::from_str(text)
        .into_iter::<&RawValue>()
        .next()
        .ok_or_else(|| Invalid("Empty header".into()))??;
    let header = strict::decode(first.get())?;
    let rest = text[first.get().len()..]
        .strip_prefix("||")
        .ok_or_else(|| Invalid("Missing delimiter".into()))?;
    let body = rest.strip_suffix('|').unwrap_or(rest);
    if !body.is_empty() {
        if !body.trim_start().starts_with('{') {
            return Err(Invalid("Expected object".into()));
        }
        strict::validate(body)?;
    }
    Ok((header, body))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn opaque_source_round_trip() {
        let bytes="\u{feff}{\"type\":\"DOCHEAD\"}||{\"uuid\":\"u\"}|\r\n{\"type\":\"X\",\"id\":\"||\"}||{\"future\":\"a||b\"}|\r\n{\"type\":\"X\",\"id\":\"||\"}||".as_bytes();
        let stream = Stream::parse("p", bytes.to_vec()).unwrap();
        assert_eq!(stream.bytes(), bytes);
        assert_eq!(stream.body(1).unwrap()["future"], "a||b");
        assert_eq!(stream.active["u"], [0]);
        assert_eq!(stream.records().len(), 3);
    }
}
