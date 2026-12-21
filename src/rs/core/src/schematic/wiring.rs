use super::{Circuit, Graph, Label, Wire, instances::Page};
use crate::{Error::Invalid, Item, Result};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

/// Quantize only on the connectivity boundary, after rotating in source units.
const GRID: f64 = 100_000_000.;
#[derive(Clone, Copy, Eq, PartialEq, Ord, PartialOrd)]
pub(super) struct Point(i64, i64);
impl Point {
    pub fn new([x, y]: [f64; 2]) -> Result<Self> {
        if [x, y]
            .iter()
            .any(|v| !v.is_finite() || v.abs() * GRID >= (1_u64 << 53) as f64)
        {
            return Err(Invalid(
                "Schematic coordinate outside supported grid".into(),
            ));
        }
        Ok(Self(
            (x * GRID).round_ties_even() as i64,
            (y * GRID).round_ties_even() as i64,
        ))
    }
    pub fn xy(self) -> [f64; 2] {
        [self.0 as f64 / GRID, self.1 as f64 / GRID]
    }
}
pub(super) fn xy(row: &Item, x: &str, y: &str) -> Result<[f64; 2]> {
    let sign = match row.body.get("yAxisDirection").map(Value::as_str) {
        None | Some(Some("down")) => -1.,
        Some(Some("up")) => 1.,
        _ => return Err(row.error("invalid yAxisDirection")),
    };
    Ok([row.number(x)?, row.number(y)? * sign])
}

#[derive(Default)]
pub(super) struct Nodes {
    points: BTreeMap<(String, Point), usize>,
    names: BTreeMap<(String, String), usize>,
    parent: Vec<usize>,
}
impl Nodes {
    pub fn point(&mut self, path: &str, p: Point) -> usize {
        *self.points.entry((path.to_owned(), p)).or_insert_with(|| {
            let n = self.parent.len();
            self.parent.push(n);
            n
        })
    }
    pub fn root(&mut self, mut n: usize) -> usize {
        while self.parent[n] != n {
            self.parent[n] = self.parent[self.parent[n]];
            n = self.parent[n];
        }
        n
    }
    pub fn join(&mut self, a: usize, b: usize) {
        let x = self.root(a);
        let y = self.root(b);
        self.parent[y] = x;
    }
}

/// A WIRE or BUS consists of one connected set of segments. Crossings with
/// another group are not junctions unless the groups share an endpoint.
fn endpoints(row: &Item, lines: &[Item]) -> Result<BTreeSet<Point>> {
    let mut nodes = Nodes::default();
    for line in lines {
        let a = Point::new(xy(line, "startX", "startY")?)?;
        let b = Point::new(xy(line, "endX", "endY")?)?;
        if a == b {
            return Err(line.error("zero length wire"));
        }
        let x = nodes.point("", a);
        let y = nodes.point("", b);
        nodes.join(x, y);
    }
    if nodes.parent.is_empty() {
        return Err(row.error("missing LINE"));
    }
    let first = nodes.root(0);
    if (1..nodes.parent.len()).any(|i| nodes.root(i) != first) {
        return Err(row.error("disconnected segments"));
    }
    Ok(nodes.points.into_keys().map(|k| k.1).collect())
}

fn bus_members(item: &Item) -> Result<Vec<String>> {
    let bad = || item.error("unsupported bus range");
    let (prefix, body) = item
        .text("value")?
        .strip_suffix(']')
        .and_then(|s| s.rsplit_once('['))
        .ok_or_else(bad)?;
    let (a, b) = body.split_once(':').ok_or_else(bad)?;
    let start = a.parse::<u32>().map_err(|_| bad())?;
    let end = b.parse::<u32>().map_err(|_| bad())?;
    if prefix.is_empty() || start.abs_diff(end) > 65535 {
        return Err(bad());
    }
    let mut names: Vec<_> = (start.min(end)..=start.max(end))
        .map(|i| format!("{prefix}{i}"))
        .collect();
    if start > end {
        names.reverse()
    }
    Ok(names)
}

fn bus(page: &Page<'_>, row: &Item, labels: &[Item], lines: &[Item]) -> Result<Value> {
    let mut members = vec![];
    for label in labels {
        members.extend(bus_members(label)?)
    }
    let mut entries = vec![];
    for (key, body) in row.body["busEntry"]
        .as_object()
        .ok_or_else(|| row.error("invalid busEntry"))?
    {
        let entry = Item {
            source: row.source.clone(),
            body: body.clone(),
        };
        entries.push(json!({"id":key,"order":entry.number("order")?,"rotation":entry.number("rotation")?,"point":xy(&entry,"pointX","pointY")?}));
    }
    let sources = |rows: &[Item]| rows.iter().map(|a| a.source.clone()).collect::<Vec<_>>();
    Ok(
        json!({"source":row.source,"instance":page.path,"members":members,"entries":entries,"labels":sources(labels),"lines":sources(lines)}),
    )
}

impl Circuit {
    pub(super) fn label(&mut self, path: &str, node: usize, row: &Item, scope: &str) -> Result<()> {
        let name = row.text("value")?;
        if name.is_empty() {
            return Err(row.error("empty label"));
        }
        let other = *self
            .nodes
            .names
            .entry((scope.into(), name.into()))
            .or_insert(node);
        self.nodes.join(node, other);
        self.labels.push((
            node,
            Label {
                instance: path.into(),
                source: row.source.clone(),
                scope: scope.into(),
                name: name.into(),
            },
        ));
        Ok(())
    }

    pub(super) fn wiring(&mut self, page: &Page<'_>, graph: &mut Graph) -> Result<()> {
        let scope = if graph.settings["netLabelCrossPageConnection"] == true {
            page.scope
        } else {
            page.path
        };
        let mut lines = BTreeMap::<String, Vec<Item>>::new();
        let mut labels = BTreeMap::<String, Vec<Item>>::new();
        for row in page.doc.of("LINE")? {
            lines
                .entry(row.text("lineGroup")?.into())
                .or_default()
                .push(row)
        }
        for row in page.doc.of("ATTR")? {
            match row.text("key")? {
                "_NETLABEL_" => {
                    let node = self
                        .nodes
                        .point(page.path, Point::new(xy(&row, "x", "y")?)?);
                    self.label(page.path, node, &row, scope)?;
                }
                "NET" => labels
                    .entry(row.text("parentId")?.into())
                    .or_default()
                    .push(row),
                _ => (),
            }
        }
        for kind in ["BUS", "WIRE"] {
            for w in page.doc.of(kind)? {
                let segments = lines.remove(w.id()?).unwrap_or_default();
                let names = labels.remove(w.id()?).unwrap_or_default();
                let points = endpoints(&w, &segments)?;
                if kind == "BUS" {
                    graph.buses.push(bus(page, &w, &names, &segments)?);
                    continue;
                }
                let mut iter = points.into_iter();
                let root = self.nodes.point(page.path, iter.next().unwrap());
                for p in iter {
                    let node = self.nodes.point(page.path, p);
                    self.nodes.join(root, node);
                }
                for item in names {
                    self.label(page.path, root, &item, scope)?;
                }
                self.wires.push((
                    root,
                    Wire {
                        instance: page.path.into(),
                        source: w.source,
                        lines: segments.into_iter().map(|s| s.source).collect(),
                    },
                ));
            }
        }
        if let Some(items) = lines.values().chain(labels.values()).next() {
            return Err(items[0].error("missing WIRE or BUS"));
        }
        Ok(())
    }
}
