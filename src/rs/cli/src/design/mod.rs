//! Downstream saved design review. Renderers and compilation live in separate libraries.
mod archive;
mod index;

use crate::assembly::table;
use easyeda_powertoys_core::{Error::Invalid, Project, Result, decode_json, schematic::Graph};
use easyeda_powertoys_fab::{
    FabView,
    assembly::{BOM, PNP, Plan, bom_rows, placement_rows, read_assembly},
    paths::bounds,
};
use easyeda_powertoys_svg::{
    Options,
    drawing::{draw_footprint, draw_page, draw_symbol_in},
    write_svg_board,
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::PathBuf,
};

const MANIFEST: &str = "design_review_manifest.json";
type Files = BTreeMap<String, Vec<u8>>;

#[derive(clap::Args)]
pub struct Args {
    /// Saved .eprj3 manifest.
    #[arg(conflicts_with = "path")]
    file: Option<PathBuf>,
    #[arg(long)]
    path: Option<PathBuf>,
    /// Board UUID.
    #[arg(long,visible_aliases=["doc","pcbdoc"])]
    board: Option<String>,
    /// New directory or .zip file outside the project.
    #[arg(
        short,
        long,
        visible_alias = "out",
        default_value = "output/design_review"
    )]
    output: PathBuf,
    /// Include raw project directory, design JSON and independent net table.
    #[arg(long)]
    include_source_docs: bool,
    #[arg(long)]
    no_indexes: bool,
    /// External assembly decisions.
    #[arg(long)]
    plan: Option<PathBuf>,
    #[arg(long)]
    variant: Option<String>,
    /// Output is always JSON.
    #[arg(long)]
    no_color: bool,
}

fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#x27;")
}
fn string(value: &Value) -> &str {
    value.as_str().unwrap_or("")
}
fn detect() -> Result<PathBuf> {
    let mut files = vec![];
    let mut folders = vec![];
    for e in fs::read_dir(".")? {
        let entry = e?;
        let path = entry.path();
        if entry.file_type()?.is_dir() && !entry.file_name().to_string_lossy().starts_with('.') {
            folders.push(path)
        } else if path.extension().is_some_and(|x| x == "eprj3") {
            files.push(path)
        }
    }
    if files.is_empty() {
        for dir in folders {
            for e in fs::read_dir(dir)? {
                let path = e?.path();
                if path.extension().is_some_and(|x| x == "eprj3") {
                    files.push(path)
                }
            }
        }
    }
    if files.len() != 1 {
        return Err(Invalid("Select one .eprj3".into()));
    }
    Ok(files.remove(0))
}

type Marker = (String, usize, [f64; 2], String, bool);
fn mark(svg: &str, marks: Vec<Marker>, prefix: &str, radius: f64) -> Result<Vec<u8>> {
    let mut out = svg
        .strip_suffix("</svg>\n")
        .ok_or_else(|| Invalid("Incomplete SVG".into()))?
        .to_owned();
    out.push_str("<style>.spot{fill:transparent;stroke:none}.spot:target,.spot:hover{fill:#ed315355;stroke:#ed3153;stroke-width:0.2%}</style>\n");
    for (key, n, [x, y], text, nc) in marks {
        if nc {
            out.push_str(&format!(
                r#"<path d="M {x:.8} {y:.8} m -1.5 -1.5 l 3 3 m -3 0 l 3 -3" stroke-width="0.8"/>
"#
            ));
        }
        out.push_str(&format!(r#"<a href="{prefix}index.html#n{n}"><title>{}</title><circle class="spot" id="{key}" cx="{x:.8}" cy="{y:.8}" r="{radius}"/></a>
"#,esc(&text)));
    }
    out.push_str("</svg>\n");
    Ok(out.into_bytes())
}

fn assets(project: &Project, files: &mut Files) -> Result<(Vec<Value>, Vec<Value>)> {
    let (mut drawings, mut models) = (vec![], vec![]);
    for (id, asset) in project.library()? {
        if asset.kind == "DEVICE" {
            models.push(json!({"device":id,"status":asset.model_status}));
            continue;
        }
        let doc = project.document(&id)?;
        let parts = match asset.kind.as_str() {
            "SYMBOL" => doc.of("PART")?.into_iter().map(|r| r.source.id).collect(),
            "FOOTPRINT" => vec![None],
            _ => continue,
        };
        for part in parts {
            let path = format!("library/{}.svg", drawings.len() + 1);
            let svg = match &part {
                Some(name) => draw_symbol_in(Some(project), doc, name)?.svg,
                None => draw_footprint(project, &id)?,
            };
            drawings.push(
                json!({"uuid":id,"part":part,"title":asset.title,"kind":asset.kind,"svg":path}),
            );
            files.insert(path, svg.into_bytes());
        }
    }
    Ok((drawings, models))
}

#[derive(Default)]
struct Links {
    pins: BTreeMap<String, String>,
    pads: BTreeMap<String, Vec<Value>>,
    warnings: Vec<String>,
}

fn sheets(
    project: &Project,
    graph: &Graph,
    files: &mut Files,
    links: &mut Links,
) -> Result<Vec<Value>> {
    let mut sheets = vec![];
    let mut notes = vec![];
    for instance in &graph.instances {
        let stem = format!("schematics/{}", sheets.len() + 1);
        let svg = format!("{stem}.svg");
        let layout = format!("{stem}.layout.json");
        let mut references = BTreeMap::new();
        let mut pins = BTreeMap::new();
        for (n, g) in graph.groups.iter().enumerate() {
            for (i, pin) in g
                .pins
                .iter()
                .enumerate()
                .filter(|(_, p)| p.instance == *instance)
            {
                let owner = pin
                    .owner
                    .id
                    .clone()
                    .ok_or_else(|| Invalid("Missing pin owner".into()))?;
                references.insert(owner.clone(), pin.r#ref.clone());
                pins.insert(
                    (owner, pin.source.id.clone().unwrap_or_default()),
                    (n + 1, i + 1, pin),
                );
            }
        }
        let texts = project.sheet_texts(instance)?;
        links.warnings.extend(texts.warnings);
        let mut drawing = draw_page(project, instance, &references, &texts.by_line)?;
        let mut targets = vec![];
        for pin in drawing.layout["pins"]
            .as_array_mut()
            .ok_or_else(|| Invalid("Missing pin map".into()))?
        {
            let entry = (
                string(&pin["owner"]).to_owned(),
                string(&pin["source"]["id"]).to_owned(),
            );
            if let Some((n, i, p)) = pins.remove(&entry) {
                let [x, y] = p.point;
                let point: [f64; 2] = serde_json::from_value(pin["point"].clone())?;
                if (point[0] - x).hypot(point[1] + y) > 1e-6 || pin["source"] != json!(p.source) {
                    return Err(Invalid(format!("Misplaced pin {}.{}", p.r#ref, p.pin)));
                }
                let key = format!("p{n}-{i}");
                pin["id"] = json!(key);
                links.pins.insert(key.clone(), format!("{svg}#{key}"));
                targets.push((key, n, point, format!("{}.{}", p.r#ref, p.pin), p.nc));
            }
        }
        if !pins.is_empty() {
            return Err(Invalid("Unlocated graph pin".into()));
        }
        for v in drawing.layout["diagnostics"]
            .as_array()
            .into_iter()
            .flatten()
        {
            links.warnings.push(string(v).to_owned())
        }
        for t in drawing.layout["texts"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|t| t["source"]["type"] == "TEXT")
        {
            let mut note = t.clone();
            note["instance"] = json!(instance);
            notes.push(note);
        }
        let uid = string(&drawing.layout["document"]);
        sheets.push(json!({"instance":instance,"document":uid,"title":string(&project.profile()["sheets"][uid]["title"]),"svg":svg,"layout":layout}));
        files.insert(svg, mark(&drawing.svg, targets, "../", 3.)?);
        files.insert(layout, serde_json::to_vec(&drawing.layout)?);
    }
    files.insert("notes.json".into(), serde_json::to_vec(&notes)?);
    Ok(sheets)
}

fn pcb(
    project: &Project,
    graph: &Graph,
    files: &mut Files,
    links: &mut Links,
) -> Result<Vec<Value>> {
    let Some(uid) = &graph.pcb else {
        return Ok(vec![]);
    };
    let view = FabView::review(project, Some(&graph.board))?;
    links.warnings.extend(view.diagnostics.clone());
    let mut bindings = BTreeMap::new();
    for (n, g) in graph.groups.iter().enumerate() {
        for (i, p) in g.pins.iter().enumerate() {
            for pad in &p.pads {
                let key = (format!("{}/{}", pad.r#ref, pad.pad), &p.pin, &pad.net);
                if bindings.insert(key, (n + 1, i + 1)).is_some() {
                    return Err(Invalid("Ambiguous physical pad".into()));
                }
            }
        }
    }
    let frame = if view.layers["BOARD_OUTLINE"].is_empty() {
        Some(bounds(
            view.layers.values().flatten().flat_map(|item| &item.paths),
        )?)
    } else {
        None
    };
    let options = Options {
        scale: 24.,
        size_unit: "px".into(),
        margin_mm: 1.,
        frame_mm: frame,
        clip_to_outline: frame.is_none(),
        ..Options::default()
    };
    let mut layers = vec![];
    let mut artwork = vec![];
    for (layer, items) in &view.layers {
        if !matches!(layer.as_str(), "TOP" | "BOTTOM") && !layer.starts_with("INNER_") {
            continue;
        }
        let path = format!("pcb/layers/{layer}.svg");
        let svg = write_svg_board(
            &view,
            &[
                "BOARD_SUBSTRATE".into(),
                layer.clone(),
                "DRILLS".into(),
                "SLOTS".into(),
                "BOARD_OUTLINE".into(),
            ],
            &options,
        )?;
        let mut targets = vec![];
        for (idx, item) in items.iter().enumerate() {
            let [x, y, u, v] = easyeda_powertoys_fab::paths::path_bounds(&item.paths)?;
            let [a, b] = view.origin;
            let bbox = [x - a, y - b, u - x, v - y].map(|s| (s * 1e8).round_ties_even() / 1e8);
            let mut rec = json!({"layer":layer,"source":item.source,"kind":item.kind,"net":item.net,"pin":item.pin,"bbox":bbox,"width_mm":item.width});
            if item.kind == "pad_land"
                && let Some(&(n, i)) = bindings.get(&(item.source.clone(), &item.pin, &item.net))
            {
                let key = format!("a{}", idx + 1);
                rec["id"] = json!(key);
                links.pads.entry(format!("p{n}-{i}")).or_default().push(json!({"layer":layer,"source":item.source,"href":format!("{path}#{key}"),"bbox":bbox}));
                targets.push((
                    key,
                    n,
                    [(x + u) / 2. - a, (y + v) / 2. - b],
                    item.source.clone(),
                    false,
                ));
            }
            artwork.push(rec);
        }
        files.insert(path.clone(), mark(&svg, targets, "../../", 0.35)?);
        layers.push(json!({"key":layer,"svg":path,"items":items.len()}));
    }
    if layers.is_empty() {
        return Err(Invalid("Missing copper layers".into()));
    }
    let routes = project
        .document(uid)?
        .items()?
        .into_iter()
        .filter(|r| {
            matches!(
                r.source.r#type.as_str(),
                "LINE" | "ARC" | "VIA" | "POUR" | "REGION"
            )
        })
        .collect::<Vec<_>>();
    files.insert(
        "pcb/manifest.json".into(),
        serde_json::to_vec(&json!({"schema":"easyeda.pcb-layers.v1","layers":layers}))?,
    );
    files.insert("pcb/board_summary.json".into(),serde_json::to_vec(&json!({"pcb":uid,"origin_mm":view.origin,"layers":layers,"drills":view.layers["DRILLS"].len(),"slots":view.layers["SLOTS"].len()}))?);
    files.insert("pcb/routing_context.json".into(),serde_json::to_vec(&json!({"coordinates":"mm, canvas, Y down","artwork":artwork,"records":routes,"record_coordinates":"mil, document, Y up"}))?);
    Ok(layers)
}

fn networks(graph: &Graph, links: &mut Links) -> Result<Vec<Value>> {
    let mut result = vec![];
    for (n, g) in graph.groups.iter().enumerate() {
        let mut pins = vec![];
        for (i, pin) in g.pins.iter().enumerate() {
            let key = format!("p{}-{}", n + 1, i + 1);
            let pads = links.pads.remove(&key).unwrap_or_default();
            let seen = pads
                .iter()
                .map(|p| string(&p["source"]).to_owned())
                .collect::<BTreeSet<_>>();
            let expected = pin
                .pads
                .iter()
                .map(|p| format!("{}/{}", p.r#ref, p.pad))
                .collect::<BTreeSet<_>>();
            if seen != expected {
                return Err(Invalid("Unlocated physical pad".into()));
            }
            let sheet = links
                .pins
                .get(&key)
                .ok_or_else(|| Invalid("Unlocated schematic pin".into()))?;
            pins.push(json!({"ref":pin.r#ref,"pin":pin.pin,"nc":pin.nc,"sheet":sheet,"pads":pads}));
        }
        let names = g
            .names
            .iter()
            .chain(g.pcb_names.iter().flatten())
            .map(String::as_str)
            .collect::<BTreeSet<_>>();
        let name = if names.is_empty() {
            format!(
                "{} {}",
                if g.pins.iter().any(|p| p.nc) {
                    "NC"
                } else {
                    "Group"
                },
                n + 1
            )
        } else {
            names.into_iter().collect::<Vec<_>>().join(" / ")
        };
        result.push(json!({"id":format!("n{}",n+1),"name":name,"pins":pins}));
    }
    Ok(result)
}

fn row_numbers(rows: &[Value]) -> BTreeMap<String, usize> {
    rows.iter()
        .enumerate()
        .map(|(i, r)| (string(&r["Designator"]).to_string(), i + 2))
        .collect()
}
impl Args {
    fn parts(
        &self,
        project: &Project,
        graph: &Graph,
        files: &mut Files,
    ) -> Result<(String, Vec<Value>)> {
        let mut logical = read_assembly(project, Some(&graph.board), "schematic")?;
        let mut physical = if graph.pcb.is_some() {
            read_assembly(project, Some(&graph.board), "pcb")?
        } else {
            vec![]
        };
        let mut variant = "basis".to_owned();
        if let Some(path) = &self.plan {
            let plan: Plan = serde_json::from_value(decode_json(&fs::read_to_string(path)?)?)?;
            if plan.name == "basis" || plan.name.contains(['/', '\\', ':']) {
                return Err(Invalid("Invalid plan name".into()));
            }
            logical = plan.apply(&logical)?;
            if !physical.is_empty() {
                physical = plan.apply(&physical)?
            }
            variant = plan.name;
        }
        if self.variant.as_ref().is_some_and(|v| v != &variant) {
            return Err(Invalid("Unknown variant".into()));
        }
        let bom = bom_rows(&logical, BOM, &[], true);
        let pnp = placement_rows(&physical, "mm", false, false)?;
        let (b, p) = (row_numbers(&bom), row_numbers(&pnp));
        files.insert("bom.csv".into(), table(bom, BOM, false)?.into_bytes());
        if graph.pcb.is_some() {
            files.insert("pcb/pnp.csv".into(), table(pnp, PNP, false)?.into_bytes());
        }
        let all = physical
            .iter()
            .chain(&logical)
            .map(|p| (&p.reference, p))
            .collect::<BTreeMap<_, _>>();
        let parts=all.into_iter().enumerate().map(|(i,(r,part))|json!({"id":format!("c{}",i+1),"ref":r,"comment":part.fields.get("Comment"),"footprint":part.fields.get("Footprint").map_or("",String::as_str),"fit":part.fit,"bom_row":b.get(r),"pnp_row":p.get(r)})).collect();
        Ok((variant, parts))
    }

    pub fn run(self) -> Result<Value> {
        let file = self
            .file
            .as_ref()
            .or(self.path.as_ref())
            .cloned()
            .map_or_else(detect, Ok)?;
        let project = Project::read(&file)?;
        let snapshot = project.summary(None)?;
        let mut graph = project.schematic(self.board.as_deref())?;
        graph.instances.sort();
        let mut files = Files::new();
        files.insert("compilation.json".into(), serde_json::to_vec(&graph)?);
        let mut links = Links::default();
        let sheets = sheets(&project, &graph, &mut files, &mut links)?;
        let layers = pcb(&project, &graph, &mut files, &mut links)?;
        let (drawings, models) = assets(&project, &mut files)?;
        let (variant, components) = self.parts(&project, &graph, &mut files)?;
        let networks = networks(&graph, &mut links)?;
        let summary = json!({"schema":"easyeda.review-summary.v1","sha256":snapshot.sha256,"board":graph.board,"variant":variant,"sheets":sheets,"networks":networks,"components":components,"layers":layers,"drawings":drawings});
        files.insert("index.html".into(), index::html(&summary)?.into_bytes());
        files.insert("review_summary.json".into(), serde_json::to_vec(&summary)?);
        let report = json!({"source":"saved files","compiler":"independent","native_netlist":false,"diagnostics":graph.diagnostics,"models":models,"warnings":links.warnings});
        files.insert(
            "design_review_report.json".into(),
            serde_json::to_vec(&report)?,
        );
        files.insert("README.md".into(),b"# Design review\n\nOpen [index.html](index.html) after extraction. Select a network, then a pin or a copper pad. Highlighted points link back to the network. BOM and placement row numbers include the header.\n\nThe graph uses saved schematic records. Inspect [diagnostics](design_review_report.json) before relying on connectivity. Saved artwork can be stale. This review does not run ERC, DRC or repour.\n".to_vec());
        if self.include_source_docs {
            let mut design = json!({"profile":project.profile(),"files":snapshot.files});
            if !self.no_indexes {
                design["indexes"] = json!(snapshot);
            }
            files.insert(
                "source_documents/design.json".into(),
                serde_json::to_vec(&design)?,
            );
            files.insert(
                "source_documents/netlist.json".into(),
                serde_json::to_vec(&networks)?,
            );
            let mut rows = vec![];
            for g in &networks {
                for p in g["pins"].as_array().into_iter().flatten() {
                    rows.push(json!({"Network":g["name"],"Ref":p["ref"],"Pin":p["pin"],"NC":u8::from(p["nc"]==true)}))
                }
            }
            files.insert(
                "source_documents/design.net".into(),
                table(rows, &["Network", "Ref", "Pin", "NC"], false)?.into_bytes(),
            );
            for name in snapshot.files.keys() {
                files.insert(
                    format!("source_documents/project/{name}"),
                    project.read_member(name)?,
                );
            }
        }
        let sources = files
            .keys()
            .filter(|k| k.starts_with("source_documents/"))
            .collect::<Vec<_>>();
        let manifest = json!({"schema":"easyeda.design_review_manifest.d0","project_sha256":snapshot.sha256,"board":graph.board,"variant":variant,"sheets":sheets,"layers":layers,"source_documents":sources,"files":archive::digests(&files)});
        files.insert(MANIFEST.into(), serde_json::to_vec(&manifest)?);
        archive::publish(&project, &file, &self.output, &files)?;
        Ok(
            json!({"sha256":snapshot.sha256,"board":graph.board,"variant":variant,"files":files.len(),"manifest":MANIFEST}),
        )
    }
}
