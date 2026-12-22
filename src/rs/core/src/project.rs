use crate::{Error::Invalid, Result, Stream, field, folder::Folder, strict};
use easyeda_powertoys_contracts::{Board, Document, Network, Pin, Summary};
use indexmap::IndexMap;
use serde_json::{Map, Value};
use std::{
    collections::{BTreeMap, HashSet},
    path::Path,
};

type Documents = IndexMap<String, Vec<Document>>;
type Users = BTreeMap<String, Vec<(String, String, Option<String>)>>;

pub struct Project {
    pub(crate) profile: Value,
    pub(crate) config: Value,
    streams: BTreeMap<String, Stream>,
    pub(crate) index: Summary,
    pub(crate) folder: Folder,
}

struct View<'a> {
    stream: &'a Stream,
    rows: &'a [usize],
}

impl<'a> View<'a> {
    fn new(stream: &'a Stream, id: &str) -> Self {
        Self {
            stream,
            rows: &stream.active[id],
        }
    }
    fn of(&self, kind: &'a str) -> impl Iterator<Item = usize> + '_ {
        self.rows
            .iter()
            .copied()
            .filter(move |&i| self.stream.records()[i].source.r#type == kind)
    }
    fn same_definition(&self, other: &View<'_>) -> Result<bool> {
        if self.rows.len() != other.rows.len() {
            return Ok(false);
        }
        for (&i, &j) in self.rows.iter().zip(other.rows) {
            let a = &self.stream.records()[i];
            let b = &other.stream.records()[j];
            let mut left = self.stream.body(i)?;
            let mut right = other.stream.body(j)?;
            if a.source.r#type == "DOCHEAD" {
                let canonical = |header: &Value, body: &mut Value| {
                    let mut h = header.clone();
                    if let Some(fields) = body.as_object_mut() {
                        fields.remove("user");
                    }
                    if matches!(
                        body["docType"].as_str(),
                        Some("SYMBOL" | "DEVICE" | "FOOTPRINT" | "BLOB")
                    ) && body["version"].as_str().is_some_and(|v| !v.is_empty())
                    {
                        if h["ticket"].is_u64() {
                            h["ticket"] = Value::from(0);
                        }
                        if body["updateTime"].is_u64() {
                            body["updateTime"] = Value::from(0);
                        }
                    }
                    h
                };
                if canonical(&a.header, &mut left) != canonical(&b.header, &mut right) {
                    return Ok(false);
                }
            } else if a.header != b.header {
                return Ok(false);
            }
            if left != right {
                return Ok(false);
            }
        }
        Ok(true)
    }
}

fn entries<'a>(profile: &'a Value, section: &str) -> Result<Option<&'a Map<String, Value>>> {
    let Some(value) = profile.get(section) else {
        return Ok(None);
    };
    let map = value
        .as_object()
        .ok_or_else(|| Invalid(format!("Expected {section} object")))?;
    for (id, entry) in map {
        if id.is_empty() || id != field(entry, "uuid")? {
            return Err(Invalid(format!("Profile ID mismatch {id}")));
        }
    }
    Ok(Some(map))
}

fn optional_text(value: &Value, key: &str) -> Result<Option<String>> {
    if value[key].is_null() {
        Ok(None)
    } else {
        Ok(Some(field(value, key)?.into()))
    }
}

impl Project {
    pub fn read(manifest: impl AsRef<Path>) -> Result<Self> {
        let manifest = manifest.as_ref();
        let folder = Folder::open(manifest)?;
        let bytes = folder.read(&folder.manifest)?;
        let raw = std::str::from_utf8(&bytes).map_err(|e| Invalid(e.to_string()))?;
        let data = strict::decode(raw.trim_start_matches('\u{feff}'))?;
        let profile = &data["profile"];
        if !profile.is_object() {
            return Err(Invalid("Missing profile".into()));
        }
        let mut streams = BTreeMap::new();
        let mut files = folder.files.keys().map(Path::new).collect::<Vec<_>>();
        files.sort();
        for path in files {
            if matches!(
                path.extension().and_then(|e| e.to_str()),
                Some("epcb2" | "ecfg" | "esch2" | "eins")
            ) {
                let name = path.to_str().unwrap();
                streams.insert(name.to_string(), Stream::parse(name, folder.read(name)?)?);
            }
        }
        let mut project = Self {
            profile: profile.clone(),
            config: data["config"].clone(),
            streams,
            index: Summary {
                source: "saved files".into(),
                files: folder.files.clone(),
                sha256: folder.sha256.clone(),
                documents: vec![],
                duplicates: vec![],
                boards: vec![],
                users: BTreeMap::new(),
                selected: None,
            },
            folder,
        };
        let docs = project.catalog()?;
        project.resolve(profile, &docs)?;
        project.index.documents = docs.into_values().flatten().collect();
        project.folder.verify()?;
        Ok(project)
    }

    pub fn stream(&self, path: &str) -> Option<&Stream> {
        self.streams.get(path)
    }

    fn catalog(&mut self) -> Result<Documents> {
        let mut docs = Documents::new();
        let mut paths = self.streams.keys().collect::<Vec<_>>();
        paths.sort_by(|a, b| Path::new(a).cmp(Path::new(b)));
        for path in paths {
            let stream = &self.streams[path];
            for (id, rows) in &stream.active {
                let head = stream.body(rows[0])?;
                let copies = docs.entry(id.clone()).or_default();
                if let Some(prev) = copies.first()
                    && !View::new(stream, id)
                        .same_definition(&View::new(&self.streams[&prev.path], id))?
                {
                    return Err(Invalid(format!("Conflicting definition {id} in {path}")));
                }
                let mut seen = HashSet::new();
                let mut records = BTreeMap::new();
                for &i in rows {
                    let s = &stream.records()[i].source;
                    *records.entry(s.r#type.clone()).or_default() += 1;
                    if let Some(key) = &s.id
                        && !seen.insert((&s.r#type, key))
                    {
                        self.index.duplicates.push(s.clone());
                    }
                }
                copies.push(Document {
                    uuid: id.clone(),
                    kind: optional_text(&head, "docType")?,
                    version: optional_text(&head, "editVersion")?,
                    path: path.clone(),
                    records,
                });
            }
        }
        Ok(docs)
    }

    fn resolve(&mut self, profile: &Value, docs: &Documents) -> Result<()> {
        let mut boards = IndexMap::new();
        for (id, entry) in entries(profile, "boards")?.into_iter().flatten() {
            boards.insert(
                id.clone(),
                Board {
                    uuid: id.clone(),
                    title: field(entry, "title")?.into(),
                    pcbs: vec![],
                    sheets: vec![],
                },
            );
        }
        for (section, kind) in [
            ("schematics", "SCH"),
            ("sheets", "SCH_PAGE"),
            ("pcbs", "PCB"),
        ] {
            for (id, info) in entries(profile, section)?.into_iter().flatten() {
                let doc = docs
                    .get(id)
                    .filter(|copies| copies.len() == 1 && copies[0].kind.as_deref() == Some(kind))
                    .ok_or_else(|| Invalid(format!("Broken {section} reference {id}")))?;
                let view = View::new(&self.streams[&doc[0].path], id);
                let (key, owner, board) = if kind == "SCH_PAGE" {
                    let sch = field(info, "schematic_uuid")?;
                    (
                        "schematic",
                        sch,
                        field(&profile["schematics"][sch], "board")?,
                    )
                } else {
                    let b = field(info, "board")?;
                    ("board", b, b)
                };
                for i in view.of("META") {
                    if view.stream.body(i)?.get(key).is_some_and(|v| v != owner) {
                        return Err(Invalid(format!("Wrong {key} for {id}")));
                    }
                }
                let target = boards
                    .get_mut(board)
                    .ok_or_else(|| Invalid(format!("Broken board reference {board}")))?;
                match kind {
                    "PCB" => target.pcbs.push(id.clone()),
                    "SCH_PAGE" => target.sheets.push(id.clone()),
                    _ => (),
                }
                references(&view, &doc[0], docs, &self.streams, &mut self.index.users)?;
            }
            for (id, copies) in docs {
                if copies[0].kind.as_deref() == Some(kind) && profile[section].get(id).is_none() {
                    return Err(Invalid(format!("Unlinked {id}")));
                }
            }
        }
        self.index.boards = boards.into_values().collect();
        Ok(())
    }

    pub fn board(&self, id: Option<&str>) -> Result<&Board> {
        match id {
            Some(key) => self
                .index
                .boards
                .iter()
                .find(|b| b.uuid == key)
                .ok_or_else(|| Invalid(format!("Unknown board {key}"))),
            None if self.index.boards.len() == 1 => Ok(&self.index.boards[0]),
            None => Err(Invalid("Select board by UUID".into())),
        }
    }

    pub fn summary(&self, id: Option<&str>) -> Result<Summary> {
        let mut summary = self.index.clone();
        if let Some(key) = id {
            summary.selected = Some(self.board(Some(key))?.uuid.clone());
        }
        Ok(summary)
    }

    pub fn connections(&self, board: Option<&str>, name: &str) -> Result<Network> {
        let [id] = self.board(board)?.pcbs.as_slice() else {
            return Err(Invalid("Expected exactly one PCB".into()));
        };
        let document = self.index.documents.iter().find(|d| d.uuid == *id).unwrap();
        let stream = &self.streams[&document.path];
        let view = View::new(stream, id);
        let mut refs = BTreeMap::new();
        for i in view.of("ATTR") {
            let a = stream.body(i)?;
            if a["key"] == "Designator" {
                refs.insert(field(&a, "parentId")?.to_owned(), a["value"].clone());
            }
        }
        let mut pins = vec![];
        let mut copper = vec![];
        let mut net = None;
        for &i in view.rows {
            let s = &stream.records()[i].source;
            let body = stream.body(i)?;
            if body["netName"] == name {
                copper.push(s.clone());
            }
            match s.r#type.as_str() {
                "NET" => {
                    let key: Vec<String> = serde_json::from_str(s.id.as_deref().unwrap_or(""))?;
                    if key == ["NET", name] && net.replace((s.clone(), body)).is_some() {
                        return Err(Invalid(format!("Ambiguous net {name}")));
                    }
                }
                "PAD_NET" if body["padNet"] == name => {
                    let [_, owner, pin, pad] = pad_key(s)?;
                    let designator = refs
                        .get(&owner)
                        .and_then(Value::as_str)
                        .ok_or_else(|| Invalid(format!("Missing designator {owner}")))?;
                    pins.push(Pin {
                        r#ref: designator.into(),
                        pin,
                        pad,
                        source: s.clone(),
                    });
                }
                _ => (),
            }
        }
        let (source, body) =
            net.ok_or_else(|| Invalid(format!("Unknown or ambiguous net {name}")))?;
        Ok(Network {
            name: name.into(),
            settings: serde_json::from_value(body)?,
            source,
            pins,
            copper,
        })
    }
}

pub(crate) fn pad_key(s: &easyeda_powertoys_contracts::Source) -> Result<[String; 4]> {
    let key: [String; 4] = serde_json::from_str(s.id.as_deref().unwrap_or(""))?;
    if key[0] != "PAD_NET" {
        return Err(Invalid(format!("Invalid pad ID at {}:{}", s.path, s.line)));
    }
    Ok(key)
}

fn references(
    view: &View<'_>,
    doc: &Document,
    docs: &Documents,
    streams: &BTreeMap<String, Stream>,
    users: &mut Users,
) -> Result<()> {
    let stream = view.stream;
    let owners: HashSet<_> = view
        .of("COMPONENT")
        .filter_map(|i| stream.records()[i].source.id.as_deref())
        .collect();
    let mut attrs = IndexMap::new();
    for i in view.of("ATTR") {
        let attr = stream.body(i)?;
        let owner = field(&attr, "parentId")?;
        let key = field(&attr, "key")?;
        if !owners.contains(owner)
            || !matches!(key, "Footprint" | "Symbol" | "Device" | "Designator")
        {
            continue;
        }
        if attrs
            .insert(
                (owner.to_owned(), key.to_owned()),
                optional_text(&attr, "value")?,
            )
            .is_some()
        {
            return Err(Invalid(format!("Duplicate {key} for {owner}")));
        }
    }
    let attr = |owner: &str, key: &str| {
        attrs
            .get(&(owner.to_owned(), key.to_owned()))
            .and_then(|s| s.as_deref())
    };
    for ((owner, key), target) in &attrs {
        let Some(target) = target
            .as_ref()
            .filter(|t| !t.is_empty() && key != "Designator")
        else {
            continue;
        };
        if !docs
            .get(target)
            .is_some_and(|d| d[0].kind.as_ref() == Some(&key.to_uppercase()))
        {
            return Err(Invalid(format!(
                "Broken {key} {target} at {}/{owner}",
                doc.uuid
            )));
        }
        users.entry(target.clone()).or_default().push((
            doc.uuid.clone(),
            owner.clone(),
            attr(owner, "Designator").map(String::from),
        ));
    }
    if doc.kind.as_deref() == Some("PCB") {
        for i in view.of("PAD_NET") {
            let s = &stream.records()[i].source;
            let [_, owner, pin, pad] = pad_key(s)?;
            let fp = attr(&owner, "Footprint")
                .and_then(|id| docs.get(id))
                .map(|d| &d[0])
                .ok_or_else(|| Invalid(format!("Missing footprint for {owner}")))?;
            let def = View::new(&streams[&fp.path], &fp.uuid);
            let mut found = false;
            for j in def.of("PAD") {
                if def.stream.records()[j].source.id.as_ref() == Some(&pad)
                    && def.stream.body(j)?["num"] == pin
                {
                    found = true;
                    break;
                }
            }
            if !found {
                return Err(Invalid(format!(
                    "Broken pad reference {}:{}",
                    s.path, s.line
                )));
            }
        }
    }
    Ok(())
}

impl Project {
    /// Saved profile, scoped to the same verified snapshot as the record streams.
    pub fn profile(&self) -> &Value {
        &self.profile
    }

    /// Read a member by its indexed relative name, checking the snapshot hash.
    pub fn read_member(&self, relative: &str) -> Result<Vec<u8>> {
        self.folder.read(relative)
    }

    pub fn verify_snapshot(&self) -> Result<()> {
        self.folder.verify()
    }
}
