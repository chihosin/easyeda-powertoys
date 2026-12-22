//! Compile schematic terminal partitions before consulting the physical pad map.
mod instances;
mod physical;
mod texts;
pub use texts::ResolvedTexts;
mod wiring;
use crate::{Error::Invalid, Project, Result};
use easyeda_powertoys_contracts::Source;
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Serialize)]
pub struct Occurrence {
    pub instance: String,
    pub uid: String,
    pub reference: String,
    pub owner: crate::Item,
    pub attributes: BTreeMap<String, crate::Item>,
}

#[derive(Debug, Serialize)]
pub struct Graph {
    /// Saved source occurrences include pinless parts. These are outside the graph contract.
    #[serde(skip)]
    pub occurrences: Vec<Occurrence>,
    pub source: &'static str,
    pub baseline: String,
    pub board: String,
    pub instances: Vec<String>,
    pub coordinates: &'static str,
    pub pcb: Option<String>,
    pub groups: Vec<Group>,
    pub buses: Vec<Value>,
    pub settings: Value,
    pub diagnostics: Vec<Value>,
}
#[derive(Debug, Default, Serialize)]
pub struct Group {
    pub names: Vec<String>,
    pub pins: Vec<Terminal>,
    pub labels: Vec<Label>,
    pub wires: Vec<Wire>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pcb_names: Option<Vec<String>>,
}
#[derive(Debug, Serialize)]
pub struct Wire {
    pub instance: String,
    pub source: Source,
    pub lines: Vec<Source>,
}
#[derive(Debug, Serialize)]
pub struct Label {
    pub instance: String,
    pub source: Source,
    pub name: String,
    pub scope: String,
}
#[derive(Clone, Debug, Serialize)]
pub struct Binding {
    pub symbol: String,
    pub device: Option<String>,
    pub source_uid: String,
}

#[derive(Debug, Serialize)]
pub struct Terminal {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub binding: Option<Binding>,
    pub instance: String,
    pub component: String,
    pub r#ref: String,
    pub pin: String,
    pub name: Value,
    pub electrical: Value,
    pub point: [f64; 2],
    pub nc: bool,
    pub nc_source: Option<Source>,
    pub source: Source,
    pub owner: Source,
    pub number_source: Source,
    pub pads: Vec<PhysicalPad>,
}
impl Terminal {
    fn key(&self) -> (&str, &str) {
        (&self.component, &self.pin)
    }
}
#[derive(Debug, Serialize)]
pub struct PhysicalPad {
    pub pad: String,
    pub net: String,
    pub source: Source,
    pub definition: Source,
    pub r#ref: String,
}

impl Project {
    pub fn schematic(&self, board: Option<&str>) -> Result<Graph> {
        let mut graph = self.schematic_only(board)?;
        if !self.board(board)?.pcbs.is_empty() {
            physical::compare(self, &mut graph)?;
        }
        Ok(graph)
    }

    /// Compile the logical graph for an unsynchronized schematic. Physical pads
    /// are deliberately absent and no PCB comparison is implied.
    pub fn schematic_only(&self, board: Option<&str>) -> Result<Graph> {
        let target = self.board(board)?;
        let paths = instances::paths(self, target)?;
        let mut settings = None;
        for d in &self.index.documents {
            if d.kind.as_deref() == Some("CONFIG") {
                for item in self.document(&d.uuid)?.of("UNIVERSAL")? {
                    if settings.replace(item.body).is_some() {
                        return Err(Invalid("Ambiguous schematic settings".into()));
                    }
                }
            }
        }
        let mut settings = settings.unwrap_or_else(|| json!({}));
        if !self.config.is_null()
            && (!self.config.is_object()
                || self.config.get("settings").is_some_and(|v| !v.is_object()))
        {
            return Err(Invalid("Invalid manifest settings".into()));
        }
        if let Some(entry) = self.config["settings"].get("UNIVERSAL") {
            if entry.get("dataType").is_some_and(|v| v != "UNIVERSAL") {
                return Err(Invalid("Invalid UNIVERSAL settings".into()));
            }
            let defaults = entry["data"]
                .as_object()
                .ok_or_else(|| Invalid("Invalid UNIVERSAL settings".into()))?;
            for (key, value) in defaults {
                if matches!(
                    key.as_str(),
                    "wireMultipleNet"
                        | "netLabelCrossPageConnection"
                        | "netFlagCrossLayerConnection"
                ) && settings.get(key).is_some_and(|old| old != value)
                {
                    return Err(Invalid(format!(
                        "Contradictory schematic settings for {key}"
                    )));
                }
                if settings.get(key).is_none() {
                    settings[key] = value.clone();
                }
            }
        }
        for key in [
            "wireMultipleNet",
            "netLabelCrossPageConnection",
            "netFlagCrossLayerConnection",
        ] {
            if settings.get(key).is_some_and(|v| !v.is_boolean()) {
                return Err(Invalid(format!("Invalid {key}")));
            }
        }
        let mut graph = Graph {
            occurrences: vec![],
            source: "saved files",
            baseline: self.index.sha256.clone(),
            board: target.uuid.clone(),
            instances: paths.keys().cloned().collect(),
            coordinates: "0.01 inch, document, Y up",
            pcb: None,
            groups: vec![],
            buses: vec![],
            settings,
            diagnostics: vec![],
        };
        let mut circuit = Circuit::default();
        for (path, sheet) in paths {
            let page = instances::Page::load(self, &path, &sheet)?;
            circuit.wiring(&page, &mut graph)?;
            circuit.components(self, &page, &mut graph)?;
        }
        let connected = circuit
            .wires
            .iter()
            .map(|(n, _)| *n)
            .chain(circuit.pins.iter().map(|(n, _)| *n))
            .chain(circuit.labels.iter().map(|(n, _)| *n))
            .map(|n| circuit.nodes.root(n))
            .collect::<BTreeSet<_>>();
        for (port, &node) in &circuit.ports {
            if !circuit.used.contains(port) && connected.contains(&circuit.nodes.root(node)) {
                return Err(Invalid(format!("Unbound child port {port:?}")));
            }
        }
        for path in &graph.instances {
            if let Some((scope, _)) = path.rsplit_once("_$")
                && scope.contains('~')
                && !circuit.blocks.contains_key(scope)
            {
                return Err(Invalid(format!("Missing block occurrence {path}")));
            }
        }
        circuit.finish(&mut graph);
        Ok(graph)
    }
}

type Port = (String, String);
#[derive(Default)]
struct Circuit {
    nodes: wiring::Nodes,
    pins: Vec<(usize, Terminal)>,
    labels: Vec<(usize, Label)>,
    wires: Vec<(usize, Wire)>,
    parts: BTreeMap<String, (String, String, BTreeSet<String>)>,
    blocks: BTreeMap<String, String>,
    ports: BTreeMap<Port, usize>,
    used: BTreeSet<Port>,
}
impl Circuit {
    fn finish(mut self, graph: &mut Graph) {
        let mut groups = indexmap::IndexMap::<usize, Group>::new();
        for (node, pin) in self.pins {
            groups
                .entry(self.nodes.root(node))
                .or_default()
                .pins
                .push(pin)
        }
        for (node, label) in self.labels {
            groups
                .entry(self.nodes.root(node))
                .or_default()
                .labels
                .push(label)
        }
        for (node, wire) in self.wires {
            groups
                .entry(self.nodes.root(node))
                .or_default()
                .wires
                .push(wire)
        }
        let mut seen = BTreeSet::new();
        for mut g in groups.into_values() {
            g.names = g
                .labels
                .iter()
                .map(|l| l.name.clone())
                .collect::<BTreeSet<_>>()
                .into_iter()
                .collect();
            g.pins.sort_by(|a, b| a.key().cmp(&b.key()));
            if g.pins.is_empty() {
                let source = g
                    .wires
                    .first()
                    .map(|w| &w.source)
                    .unwrap_or_else(|| &g.labels[0].source);
                graph
                    .diagnostics
                    .push(json!({"code":"NO_TERMINALS","source":source}));
            }
            if g.names.len() > 1 && graph.settings["wireMultipleNet"] != true {
                graph
                    .diagnostics
                    .push(json!({"code":"CONFLICTING_LABELS","labels":g.labels}));
            }
            for pin in &g.pins {
                if !seen.insert((pin.component.clone(), pin.pin.clone())) {
                    graph
                        .diagnostics
                        .push(json!({"code":"DUPLICATE_PIN","source":pin.source,"pin":pin.key()}));
                }
                let attached = g.pins.len() > 1 || !g.wires.is_empty() || !g.labels.is_empty();
                if pin.nc && attached {
                    graph
                        .diagnostics
                        .push(json!({"code":"NC_CONNECTED","source":pin.nc_source}));
                } else if !pin.nc && !attached {
                    graph
                        .diagnostics
                        .push(json!({"code":"MISSING_WIRE","source":pin.owner,"pin":pin.pin}));
                }
            }
            graph.groups.push(g)
        }
        graph.groups.sort_by(|a, b| {
            a.pins
                .iter()
                .map(Terminal::key)
                .cmp(b.pins.iter().map(Terminal::key))
        });
    }
}

impl Graph {
    /// Diagnostics are retained for inspection. Require a complete graph before
    /// comparing or exporting a connectivity result.
    pub fn checked_groups(&self) -> Result<&[Group]> {
        if let Some(first) = self.diagnostics.first() {
            return Err(Invalid(format!("Unresolved schematic: {first}")));
        }
        if self.groups.is_empty() {
            return Err(Invalid("No terminals to compare".into()));
        }
        Ok(&self.groups)
    }
}
