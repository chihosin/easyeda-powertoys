use super::{
    Circuit, Graph, Terminal,
    wiring::{Point, xy},
};
use crate::{DocumentView, Error::Invalid, Item, Project, Result, document::Attributes, field};
use easyeda_powertoys_contracts::Board;
use indexmap::IndexMap;
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

/// Pro TInstanceDocUuid: root_$page~block_$child. Prefixes need no overlay.
pub(super) fn paths(p: &Project, b: &Board) -> Result<IndexMap<String, String>> {
    if b.sheets.is_empty() {
        return Err(Invalid(format!("No sheets on board {}", b.uuid)));
    }
    let parent = |id: &str| field(&p.profile["sheets"][id], "schematic_uuid");
    let mut explicit = BTreeMap::<String, BTreeSet<String>>::new();
    let mut nested = BTreeSet::new();
    let mut seen = BTreeSet::new();
    for d in p
        .index
        .documents
        .iter()
        .filter(|d| d.kind.as_deref() == Some("INSTANCE"))
    {
        let mut iter = d.uuid.split("_$").peekable();
        let root = iter.next().unwrap();
        if field(&p.profile["schematics"][root], "board")? != b.uuid {
            continue;
        }
        if !seen.insert(&d.uuid)
            || iter.peek().is_none()
            || d.records
                .keys()
                .any(|s| !matches!(s.as_str(), "DOCHEAD" | "META" | "ATTR"))
        {
            return Err(Invalid(format!("Unsupported instance overlay {}", d.uuid)));
        }
        let mut prefix = root.to_owned();
        while let Some(step) = iter.next() {
            let (page, block) = step
                .split_once('~')
                .map_or((step, None), |(a, b)| (a, Some(b)));
            if p.profile["sheets"].get(page).is_none()
                || block.is_some() != iter.peek().is_some()
                || block.is_some_and(|s| s.is_empty() || s.contains('~'))
                || prefix == root && parent(page)? != root
            {
                return Err(Invalid(format!("Invalid instance path {}", d.uuid)));
            }
            if prefix != root {
                nested.insert(page);
                explicit
                    .entry(prefix.clone())
                    .or_default()
                    .insert(page.to_owned());
            }
            prefix.push_str("_$");
            prefix.push_str(page);

            if let Some(id) = block {
                prefix.push('~');
                prefix.push_str(id)
            }
        }
    }
    let templates = templates(p)?;
    let mut paths = IndexMap::new();
    let mut pending = vec![];
    let mut roots = b.sheets.clone();
    roots.sort();
    for id in roots.into_iter().rev() {
        if !nested.contains(id.as_str()) {
            pending.push((format!("{}_${id}", parent(&id)?), id));
        }
    }
    while let Some((path, sheet)) = pending.pop() {
        if path
            .split("_$")
            .skip(1)
            .filter(|s| s.split('~').next() == Some(sheet.as_str()))
            .count()
            != 1
        {
            return Err(Invalid(format!("Recursive block {path}")));
        }
        let page = Page::load(p, &path, &sheet)?;
        for part in page.doc.of("COMPONENT")?.into_iter().rev() {
            let owner = part.id()?;
            let symbol = page.attrs.text(owner, "Symbol")?;
            let prefix = format!("{path}~{owner}");
            let mut targets = explicit.remove(&prefix).unwrap_or_default();
            if let Some(template) = templates.get(symbol) {
                let owned = p.profile["sheets"]
                    .as_object()
                    .unwrap()
                    .iter()
                    .filter(|(_, v)| v["schematic_uuid"] == *template)
                    .map(|(k, _)| k.clone())
                    .collect::<BTreeSet<_>>();
                if !targets.is_subset(&owned) {
                    return Err(part.error("conflicting child schematic"));
                }
                targets = owned;
            } else if targets.iter().any(|s| !b.sheets.contains(s)) {
                return Err(part.error("unbound cross-board instance"));
            }
            for id in targets.into_iter().rev() {
                pending.push((format!("{prefix}_${id}"), id));
            }
        }
        paths.insert(path, sheet);
    }
    if paths.is_empty() || seen.iter().any(|path| !paths.contains_key(*path)) {
        return Err(Invalid("Missing block occurrence".into()));
    }
    Ok(paths)
}

/// In native CBB exports the block symbol and the owning schematic occur
/// together in one .ecfg stream. Names can collide, so never join by title.
fn templates(p: &Project) -> Result<BTreeMap<String, String>> {
    let mut entries = BTreeMap::new();
    for symbol in p
        .index
        .documents
        .iter()
        .filter(|d| d.path.ends_with(".ecfg") && d.kind.as_deref() == Some("SYMBOL"))
    {
        let lib = p.local_document(&symbol.uuid, &symbol.path, "SYMBOL")?;
        if lib.one("META")?.body["docType"] != 17 {
            continue;
        }
        let mut owners = p
            .index
            .documents
            .iter()
            .filter(|d| d.path == symbol.path && d.kind.as_deref() == Some("SCH"));
        let owner = owners
            .next()
            .ok_or_else(|| Invalid(format!("Missing block owner {}", symbol.uuid)))?;
        if owners.next().is_some()
            || entries
                .insert(symbol.uuid.clone(), owner.uuid.clone())
                .is_some()
        {
            return Err(Invalid(format!("Ambiguous block owner {}", symbol.uuid)));
        }
    }
    Ok(entries)
}

pub(super) struct Page<'a> {
    pub path: &'a str,
    pub scope: &'a str,
    pub doc: DocumentView<'a>,
    pub attrs: Attributes,
}
impl<'a> Page<'a> {
    pub fn load(p: &'a Project, path: &'a str, sheet: &str) -> Result<Self> {
        let doc = p.typed(sheet, "SCH_PAGE")?;
        let mut attrs = doc.attributes()?;
        if p.index.documents.iter().any(|d| d.uuid == path) {
            for (owner, values) in p.typed(path, "INSTANCE")?.attributes()?.0 {
                attrs.0.entry(owner).or_default().extend(values);
            }
        }
        Ok(Self {
            path,
            scope: path.rsplit_once("_$").unwrap().0,
            doc,
            attrs,
        })
    }
}

fn terminal(component: &Item, pin: &Item) -> Result<Point> {
    let [cx, cy] = xy(component, "x", "y")?;
    let [mut x, y] = xy(pin, "x", "y")?;
    if component.body.get("isMirror").is_some() && component.boolean("isMirror")? {
        x = -x
    }
    let (s, c) = component.number("rotation")?.to_radians().sin_cos();
    Point::new([cx + x * c - y * s, cy + x * s + y * c])
}

impl Circuit {
    pub(super) fn components(
        &mut self,
        p: &Project,
        page: &Page<'_>,
        graph: &mut Graph,
    ) -> Result<()> {
        let mut nc: BTreeMap<_, _> = page
            .attrs
            .0
            .iter()
            .filter_map(|(owner, v)| Some((owner.as_str(), v.get("NO_CONNECT")?)))
            .collect();
        for part in page.doc.of("COMPONENT")? {
            let owner = part.id()?;
            let symbol = page.attrs.text(owner, "Symbol")?;
            let lib = p.local_document(symbol, &part.source.path, "SYMBOL")?;
            let kind = lib.one("META")?.body["docType"]
                .as_u64()
                .ok_or_else(|| part.error("invalid symbol kind"))?;
            let parts = lib.of("PART")?;
            let name = match part.body["partId"].as_str().filter(|s| !s.is_empty()) {
                Some(id) if parts.iter().any(|r| r.source.id.as_deref() == Some(id)) => id,
                None if parts.len() == 1 => parts[0].id()?,
                _ => return Err(part.error("invalid symbol part")),
            };
            if matches!(kind, 20 | 21) {
                continue;
            }
            if !matches!(kind, 2 | 17 | 18 | 19 | 22) {
                return Err(part.error("unsupported symbol kind"));
            }
            let block = format!("{}~{owner}", page.path);
            if kind == 17 {
                let prefix = format!("{block}_$");
                if !graph.instances.iter().any(|path| path.starts_with(&prefix)) {
                    return Err(part.error("block lacks instance evidence"));
                }
                let parent = self
                    .blocks
                    .get(page.scope)
                    .map(String::as_str)
                    .unwrap_or_default();
                let reference = page
                    .attrs
                    .get(owner, "Designator")
                    .and_then(|r| r.body["value"].as_str())
                    .unwrap_or_default();
                let suffix = if reference.is_empty() {
                    String::new()
                } else {
                    format!("${reference}{parent}")
                };
                self.blocks.insert(block.clone(), suffix);
            }
            let identity = if kind == 2 {
                let uid = page
                    .attrs
                    .get(owner, "Unique ID")
                    .and_then(|r| r.body["value"].as_str())
                    .filter(|v| !v.is_empty())
                    .or_else(|| part.body["attrs"]["Unique ID"].as_str())
                    .filter(|v| !v.is_empty())
                    .ok_or_else(|| part.error("missing unique ID"))?;
                let reference = page.attrs.text(owner, "Designator")?;
                if reference.is_empty() {
                    return Err(part.error("empty component reference"));
                }
                let (uid, reference, binding) = if page.scope.contains('~')
                    && !p.index.documents.iter().any(|d| d.uuid == page.path)
                {
                    let suffix = self
                        .blocks
                        .get(page.scope)
                        .filter(|s| !s.is_empty())
                        .ok_or_else(|| part.error("missing block designator"))?;
                    (
                        format!("{}/{uid}", page.path),
                        format!("{reference}{suffix}"),
                        Some(super::Binding {
                            symbol: symbol.into(),
                            device: page
                                .attrs
                                .get(owner, "Device")
                                .and_then(|r| r.body["value"].as_str())
                                .map(String::from),
                            source_uid: uid.into(),
                        }),
                    )
                } else {
                    (uid.to_owned(), reference.to_owned(), None)
                };
                let (existing, sym, used) = self
                    .parts
                    .entry(uid.clone())
                    .or_insert_with(|| (reference.clone(), symbol.into(), BTreeSet::new()));
                if *existing != reference || sym != symbol || !used.insert(name.into()) {
                    return Err(part.error(format!("repeated component {uid}")));
                }
                graph.occurrences.push(super::Occurrence {
                    instance: page.path.to_owned(),
                    uid: uid.clone(),
                    reference: reference.clone(),
                    owner: part.clone(),
                    attributes: page.attrs.0[owner].clone(),
                });
                Some((uid, reference, binding))
            } else {
                None
            };
            let fields = lib.attributes()?;
            let mut points = vec![];
            for pin in lib.of("PIN")? {
                if pin.body.get("partId").is_some_and(|s| s != name) {
                    continue;
                }
                let key = pin.id()?;
                let point = terminal(&part, &pin)?;
                let node = self.nodes.point(page.path, point);
                points.push(node);
                let value = |k: &str| {
                    fields
                        .get(key, k)
                        .map_or(Value::Null, |r| r.body["value"].clone())
                };
                match kind {
                    22 => self.nodes.join(points[0], node),
                    17 => {
                        let port = fields.text(key, "Pin Name")?;
                        if port.is_empty()
                            || self
                                .ports
                                .insert((block.clone(), port.into()), node)
                                .is_some()
                        {
                            return Err(pin.error("ambiguous port"));
                        }
                    }
                    18 | 19 => {
                        let label = page
                            .attrs
                            .get(owner, "Name")
                            .ok_or_else(|| part.error("missing flag name"))?;
                        let mut scope = graph.board.as_str();
                        if kind == 19 && page.scope.contains('~') {
                            let address = (page.scope.to_owned(), label.text("value")?.to_owned());
                            let peer = self.ports.get(&address).ok_or_else(|| {
                                part.error(format!("missing parent port {address:?}"))
                            })?;
                            self.nodes.join(node, *peer);
                            self.used.insert(address);
                            scope = page.scope;
                        } else if kind == 18
                            && graph.settings["netFlagCrossLayerConnection"] == false
                        {
                            scope = page.scope
                        }
                        if let Some(global) = page
                            .attrs
                            .get(owner, "Global Net Name")
                            .filter(|r| r.body["value"].as_str().is_some_and(|s| !s.is_empty()))
                        {
                            self.label(page.path, node, global, &graph.board)?;
                        } else {
                            self.label(page.path, node, label, scope)?
                        }
                    }
                    _ => {
                        let (component, reference, binding) = identity.as_ref().unwrap();
                        let nc = nc
                            .remove(format!("{owner}-{key}").as_str())
                            .or_else(|| fields.get(key, "NO_CONNECT"));
                        let marked = match nc.map(|r| r.text("value")).transpose()? {
                            Some("yes") => true,
                            None | Some("no") => false,
                            _ => return Err(pin.error("invalid NO_CONNECT")),
                        };
                        let number = fields
                            .get(key, "Pin Number")
                            .ok_or_else(|| pin.error("missing pin number"))?;
                        if number.text("value")?.is_empty() {
                            return Err(pin.error("empty pin number"));
                        }
                        self.pins.push((
                            node,
                            Terminal {
                                binding: binding.clone(),
                                instance: page.path.into(),
                                component: component.clone(),
                                r#ref: reference.clone(),
                                pin: number.text("value")?.into(),
                                name: value("Pin Name"),
                                electrical: value("Pin Type"),
                                point: point.xy(),
                                nc: marked,
                                nc_source: nc.map(|r| r.source.clone()),
                                source: pin.source,
                                owner: part.source.clone(),
                                number_source: number.source.clone(),
                                pads: vec![],
                            },
                        ));
                    }
                }
            }
            if (matches!(kind, 18 | 19) && points.len() != 1)
                || (matches!(kind, 17 | 22) && points.is_empty())
            {
                return Err(part.error("invalid pin count"));
            }
        }
        if let Some(row) = nc.values().next() {
            return Err(row.error("unknown NO_CONNECT pin"));
        }
        Ok(())
    }
}
