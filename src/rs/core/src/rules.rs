//! Offline selectors and planar length evidence. A rule selection is not DRC.
mod limits;
mod tracks;
use crate::{DocumentView, Error::Invalid, Item, Project, Result};
use easyeda_powertoys_contracts::Source;
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
pub use tracks::{Segment, Track};

type Names = BTreeMap<String, Vec<String>>;
type Choices = BTreeMap<String, BTreeMap<String, Item>>;
#[derive(Debug, Serialize)]
pub struct Rules {
    pub definitions: Vec<Item>,
    pub net_classes: Names,
    pub effective: BTreeMap<String, Effective>,
    pub unresolved: Vec<Value>,
    pub tracks: BTreeMap<String, Track>,
    pub pairs: BTreeMap<String, Value>,
    pub equal_length: BTreeMap<String, Value>,
    pub comparison: Option<Value>,
}

#[derive(Debug, Serialize)]
pub struct Effective {
    pub rule: String,
    pub source: Source,
    pub order: Option<f64>,
    pub target: Option<String>,
    pub selectors: Vec<Source>,
    pub display_unit: Value,
    pub limits_mm: Value,
}

#[derive(Default)]
struct Catalog {
    settings: BTreeMap<String, Item>,
    choices: Choices,
    selectors: Vec<Item>,
    groups: Names,
    pairs: Names,
    classes: Names,
}
impl Catalog {
    fn load(doc: DocumentView<'_>, errors: &mut Vec<Value>) -> Result<Self> {
        let mut result = Self::default();
        for item in doc.of("NET")? {
            let [_, name] = item.key()?;
            for (field, table) in [
                ("differentialName", &mut result.pairs),
                ("equalLengthGroupName", &mut result.groups),
            ] {
                if !item.body[field].is_null() && !item.text(field)?.is_empty() {
                    table
                        .entry(item.text(field)?.to_owned())
                        .or_default()
                        .push(name.clone());
                }
            }
            if result.settings.insert(name.clone(), item).is_some() {
                return Err(Invalid(format!("Duplicate net {name}")));
            }
        }
        for kind in ["NET_CLASS", "EQL_NET_GRP", "EQLEN_GRP"] {
            for item in doc.of(kind)? {
                let [_, name] = item.key()?;
                let members: Vec<String> = serde_json::from_value(item.body["nets"].clone())?;
                let unique = members.iter().collect::<BTreeSet<_>>();
                if unique.len() != members.len()
                    || members
                        .iter()
                        .any(|m| m.is_empty() || !result.settings.contains_key(m))
                {
                    return Err(item.error("unknown or duplicate member"));
                }
                if kind == "NET_CLASS" {
                    if result.classes.insert(name, members).is_some() {
                        return Err(item.error("duplicate class"));
                    }
                } else if let Some(saved) = result.groups.get(&name) {
                    if unique != saved.iter().collect() {
                        return Err(item.error("conflicting equal-length group"));
                    }
                } else {
                    result.groups.insert(name, members);
                }
            }
        }
        for item in doc.of("RULE")? {
            let [_, kind, name] = item.key()?;
            if result
                .choices
                .entry(kind.clone())
                .or_default()
                .insert(name.clone(), item)
                .is_some()
            {
                return Err(Invalid(format!("Duplicate rule {kind}/{name}")));
            }
        }
        if result.choices.is_empty() {
            errors.push(json!({"reason":"no saved rules"}))
        }
        result.selectors = doc.of("RULE_SELECTOR")?;
        Ok(result)
    }
    fn matches(
        &self,
        scope: &[String],
        net: Option<&str>,
        peer: Option<&str>,
        regions: &[&str],
    ) -> Option<bool> {
        match scope {
            [k, a, b] if matches!(k.as_str(), "NET_TO_NET" | "NET_BY_NET") => {
                let (n, p) = (net?, peer?);
                Some((a == n && b == p) || (b == n && a == p))
            }
            [kind, name] => match kind.as_str() {
                "REGION" => Some(regions.contains(&name.as_str())),
                "NET" => Some(net? == name),
                "NET_CLASS" => {
                    let n = net?;
                    Some(self.classes.get(name)?.iter().any(|m| m == n))
                }
                "DIFF_PAIR" => Some(self.settings.get(net?)?.body["differentialName"] == *name),
                "EQL_NET_GRP" | "EQLEN_GRP" => {
                    let n = net?;
                    Some(self.groups.get(name)?.iter().any(|m| m == n))
                }
                _ => None,
            },
            _ => None,
        }
    }
    fn resolve(
        &self,
        net: Option<&str>,
        peer: Option<&str>,
        regions: &[&str],
        errors: &mut Vec<Value>,
    ) -> Result<BTreeMap<String, Effective>> {
        let mut selected = BTreeMap::<String, Vec<Candidate>>::new();
        let mut blocked = BTreeSet::new();
        for item in &self.selectors {
            let (prefix, scope): (String, Value) = serde_json::from_str(item.id()?)?;
            if prefix != "RULE_SELECTOR" {
                return Err(item.error("invalid selector"));
            }
            let keys = match scope {
                Value::String(s) => serde_json::from_str::<Vec<String>>(&s),
                _ => serde_json::from_value(scope),
            };
            let matched = keys
                .ok()
                .and_then(|keys| self.matches(&keys, net, peer, regions));
            if matched == Some(false) {
                continue;
            }
            let rank = item.body["ruleOrder"].as_f64();
            let mut assignments = BTreeMap::new();
            for key in ["ruleKeyValue", "copperValue", "innerPlaneValue"] {
                if item.body[key].is_null() {
                    continue;
                }
                for (kind, value) in item.body[key]
                    .as_object()
                    .ok_or_else(|| item.error("invalid selector assignments"))?
                {
                    if value.is_null() || value == "" || value == "default" {
                        continue;
                    }
                    if let Some(other) = assignments.insert(kind, value)
                        && other != value
                    {
                        blocked.insert(kind.clone());
                        errors.push(json!({"type":kind,"source":item.source,"reason":"conflicting assignments"}));
                    }
                }
            }
            if assignments.is_empty()
                && item.body["ruleKeyValue"]
                    .as_object()
                    .is_none_or(|m| m.is_empty())
            {
                errors.push(json!({"source":item.source,"reason":"empty selector"}));
            }
            for (kind, value) in assignments {
                let (v, target) = if kind == "NET_LENGTH_TOLERANCE"
                    && value.as_array().is_some_and(|a| a.len() == 2)
                {
                    (&value[0], &value[1])
                } else {
                    (value, &Value::Null)
                };
                if v.is_null() || v == "" || v == "default" {
                    continue;
                }
                let rule = v.as_str().filter(|name| {
                    self.choices
                        .get(kind)
                        .is_some_and(|m| m.contains_key(*name))
                });
                let valid = target.is_null()
                    || target
                        .as_str()
                        .is_some_and(|n| self.settings.contains_key(n) && !n.is_empty());
                if let (Some(true), Some(name), Some(order), true) = (matched, rule, rank, valid) {
                    selected.entry(kind.clone()).or_default().push(Candidate {
                        name,
                        order: Some(order),
                        target: target.as_str(),
                        selector: Some(&item.source),
                    });
                } else {
                    blocked.insert(kind.clone());
                    errors.push(json!({"type":kind,"source":item.source,"reason":"unknown scope, priority or target"}));
                }
            }
        }
        let mut effective = BTreeMap::new();
        for (kind, entries) in &self.choices {
            if blocked.contains(kind) {
                continue;
            }
            let mut candidates = selected.remove(kind).unwrap_or_default();
            if candidates.is_empty() {
                for (name, item) in entries {
                    if item.body["ruleState"] == "DEFAULT" {
                        candidates.push(Candidate {
                            name,
                            order: None,
                            target: None,
                            selector: None,
                        });
                    }
                }
            } else {
                let min = candidates.iter().filter_map(|c| c.order).reduce(f64::min);
                candidates.retain(|c| c.order == min);
            }
            if candidates.is_empty()
                || candidates
                    .iter()
                    .any(|c| c.name != candidates[0].name || c.target != candidates[0].target)
            {
                let sources = candidates
                    .iter()
                    .map(|c| c.selector.unwrap_or(&entries[c.name].source))
                    .collect::<Vec<_>>();
                errors.push(json!({"type":kind,"reason":"missing default or conflicting priority","sources":sources}));
                continue;
            }
            let best = &candidates[0];
            let rule = &entries[best.name];
            let context = &rule.body["ruleContext"];
            let Some(limits_mm) = limits::extract(kind, context) else {
                errors.push(json!({"type":kind,"source":rule.source,"reason":"unsupported or invalid rule context"}));
                continue;
            };
            effective.insert(
                kind.clone(),
                Effective {
                    rule: best.name.into(),
                    order: best.order,
                    target: best.target.map(String::from),
                    source: rule.source.clone(),
                    selectors: candidates
                        .iter()
                        .filter_map(|c| c.selector.cloned())
                        .collect(),
                    display_unit: context["unit"].clone(),
                    limits_mm,
                },
            );
        }
        Ok(effective)
    }
}

struct Candidate<'a> {
    name: &'a str,
    order: Option<f64>,
    target: Option<&'a str>,
    selector: Option<&'a Source>,
}

impl Project {
    /// Regions are explicit IDs or names of regions already intersected by the caller.
    pub fn rules(
        &self,
        board: Option<&str>,
        net: Option<&str>,
        peer: Option<&str>,
        regions: &[&str],
    ) -> Result<Rules> {
        let doc = self.pcb_document(board)?;
        let mut unresolved = vec![];
        let c = Catalog::load(doc, &mut unresolved)?;
        if peer.is_some() && (net.is_none() || net == peer) {
            return Err(Invalid("Expected two distinct nets".into()));
        }
        for n in [net, peer].into_iter().flatten() {
            if n.is_empty() || !c.settings.contains_key(n) {
                return Err(Invalid(format!("Unknown net {n}")));
            }
        }
        let areas = doc.of("REGION")?;
        for name in regions {
            if areas
                .iter()
                .filter(|r| r.source.id.as_deref() == Some(*name) || r.body["name"] == *name)
                .count()
                != 1
            {
                return Err(Invalid(format!("Unknown or ambiguous region {name}")));
            }
        }
        let effective = c.resolve(net, peer, regions, &mut unresolved)?;
        let mut definitions = vec![];
        for kind in [
            "RULE",
            "RULE_SELECTOR",
            "NET_CLASS",
            "EQL_NET_GRP",
            "EQLEN_GRP",
            "DIFF_PAIR",
        ] {
            definitions.extend(doc.of(kind)?);
        }
        definitions.sort_by_key(|r| r.source.line);
        let tracks = tracks::measure(doc, c.settings.keys())?;
        let mut report = Rules {
            definitions,
            effective,
            unresolved,
            tracks,
            pairs: BTreeMap::new(),
            equal_length: BTreeMap::new(),
            comparison: None,
            net_classes: c.classes.clone(),
        };
        tracks::compare(&c, &mut report, net, peer, regions)?;
        Ok(report)
    }
}
