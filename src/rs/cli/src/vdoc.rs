use crate::artifacts::{publish, strip_comments};
use easyeda_powertoys_core::{Error::Invalid, Project, Result, decode_json};
use easyeda_powertoys_fab::{
    assembly::Plan,
    virtual_layers::{KEYS, Selection, selected_view},
};
use easyeda_powertoys_svg::{Options, write_svg_board};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::{Path, PathBuf},
};
#[derive(clap::Args)]
pub struct Args {
    #[arg(conflicts_with = "path")]
    file: Option<PathBuf>,
    #[arg(long)]
    path: Option<PathBuf>,
    #[arg(long)]
    board: Option<String>,
    /// PCB filename or stem.
    #[arg(long, conflicts_with = "board")]
    doc: Option<String>,
    #[arg(short, long, visible_alias = "out")]
    output: Option<PathBuf>,
    #[arg(long, value_delimiter = ',')]
    layers: Vec<String>,
    #[arg(long, visible_alias = "fab-only", conflicts_with = "layers")]
    outlines_only: bool,
    #[arg(long)]
    plan: Vec<PathBuf>,
    #[arg(long)]
    variant: Option<String>,
    #[arg(long)]
    polarity: Option<PathBuf>,
    #[arg(long)]
    config: Option<PathBuf>,
    #[arg(long)]
    init_config: bool,
    #[arg(long)]
    dry_run: bool,
    /// Include source IDs for each layer.
    #[arg(long)]
    json: bool,
    /// Match embedded footprint titles with * and ?.
    #[arg(long)]
    filter: Option<String>,
    /// Classification override for one filtered instance.
    #[arg(long = "ref")]
    reference: Option<String>,
    #[arg(long)]
    pin1_pad: Option<String>,
    #[arg(long)]
    cathode_pad: Option<String>,
    #[arg(long)]
    anode_pad: Option<String>,
    #[arg(long)]
    positive_pad: Option<String>,
    #[arg(long)]
    negative_pad: Option<String>,
}

#[derive(serde::Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields, default)]
struct Config {
    schema: String,
    layers: Vec<String>,
    polarity: BTreeMap<String, String>,
}
impl Default for Config {
    fn default() -> Self {
        Self {
            schema: "easyeda.vdoc.v1".into(),
            layers: KEYS.map(String::from).to_vec(),
            polarity: BTreeMap::new(),
        }
    }
}

fn keys(layers: Vec<String>) -> Result<Vec<String>> {
    if layers == ["all"] {
        return Ok(Config::default().layers);
    }
    let mut seen = BTreeSet::new();
    if layers.is_empty()
        || layers
            .iter()
            .any(|l| !KEYS.contains(&l.as_str()) || !seen.insert(l))
    {
        return Err(Invalid("Select distinct virtual layers".into()));
    }
    Ok(layers)
}

fn matches_title(pattern: &str, title: &str) -> bool {
    let mut row = vec![false; title.chars().count() + 1];
    row[0] = true;
    for token in pattern.chars() {
        let mut prior = row[0];
        row[0] &= token == '*';
        for (i, ch) in title.chars().enumerate() {
            let matched = if token == '*' {
                row[i] || row[i + 1]
            } else {
                prior && (token == '?' || token == ch)
            };
            prior = std::mem::replace(&mut row[i + 1], matched);
        }
    }
    *row.last().unwrap()
}

fn selection(
    project: &Project,
    args: &Args,
    polarity: &mut BTreeMap<String, String>,
) -> Result<Selection> {
    let mut result = Selection {
        classification: args.reference.clone(),
        pin1_pad: args.pin1_pad.clone(),
        ..Selection::default()
    };
    if let Some(reference) = &args.reference {
        let prefix = reference.trim_end_matches(|c: char| c.is_ascii_digit());
        if prefix.is_empty()
            || prefix == reference
            || !prefix.chars().all(|c| c.is_ascii_alphabetic())
        {
            return Err(Invalid("Invalid classification reference".into()));
        }
    }
    let mut matched = vec![];
    if let Some(pattern) = &args.filter {
        if pattern.is_empty() || pattern.contains('[') {
            return Err(Invalid("Use * and ? in footprint filters".into()));
        }
        for fp in project.pcb(args.board.as_deref())?.footprints {
            let meta = project.document(&fp.footprint)?.one("META")?;
            let title = meta.body["title"]
                .as_str()
                .ok_or_else(|| Invalid("Missing footprint title".into()))?;
            if matches_title(pattern, title) {
                matched.push(fp);
            }
        }
        result.references = Some(matched.iter().map(|fp| fp.reference.clone()).collect());
    }
    for (family, first, other) in [
        ("D", &args.cathode_pad, &args.anode_pad),
        ("C", &args.positive_pad, &args.negative_pad),
    ] {
        if first.is_none() && other.is_none() {
            continue;
        }
        let [fp] = matched.as_slice() else {
            return Err(Invalid("Select one footprint for pad overrides".into()));
        };
        let class = args.reference.as_ref().unwrap_or(&fp.reference);
        if class.trim_end_matches(|c: char| c.is_ascii_digit()) != family
            || polarity.contains_key(&fp.reference)
        {
            return Err(Invalid("Conflicting polarity override".into()));
        }
        let pins = fp
            .pads
            .iter()
            .map(|p| &p.pin)
            .filter(|p| !p.is_empty())
            .collect::<Vec<_>>();
        if pins.len() != 2
            || pins[0] == pins[1]
            || other.as_ref().is_some_and(|pin| !pins.contains(&pin))
            || first == other
        {
            return Err(Invalid("Expected distinct terminals".into()));
        }
        let marked = first.as_ref().unwrap_or_else(|| {
            if Some(pins[0]) == other.as_ref() {
                pins[1]
            } else {
                pins[0]
            }
        });
        polarity.insert(fp.reference.clone(), marked.clone());
    }
    Ok(result)
}

pub fn render(mut args: Args) -> Result<Value> {
    let file = match args.file.take().or(args.path.take()) {
        Some(file) => file,
        None => {
            let files = fs::read_dir(".")?
                .flatten()
                .map(|f| f.path())
                .filter(|p| p.extension().is_some_and(|s| s == "eprj3"))
                .collect::<Vec<_>>();
            let [file] = files.as_slice() else {
                return Err(Invalid("Select one .eprj3".into()));
            };
            file.clone()
        }
    };
    let project = Project::read(&file)?;
    let summary = project.summary(None)?;
    if args.init_config {
        if args.output.is_some() || args.dry_run {
            return Err(Invalid("Initialize config separately".into()));
        }
        let path = args.config.unwrap_or_else(|| "vdoc.jsonc".into());
        let dest = std::env::current_dir()?.join(&path);
        let parent = dest
            .parent()
            .ok_or_else(|| Invalid("Missing config folder".into()))?
            .canonicalize()?;
        if parent.starts_with(file.canonicalize()?.parent().unwrap()) {
            return Err(Invalid("Choose a config outside the project".into()));
        }
        let mut temp = tempfile::NamedTempFile::new_in(parent)?;
        use std::io::Write;
        writeln!(temp, "// Select virtual layers and verified polarity pads.")?;
        serde_json::to_writer_pretty(&mut temp, &Config::default())?;
        temp.persist_noclobber(&path).map_err(|e| e.error)?;
        return Ok(json!({"config":path}));
    }
    if let Some(doc) = &args.doc {
        let ids = summary
            .documents
            .iter()
            .filter(|d| {
                let p = Path::new(&d.path);
                [p.file_name(), p.file_stem()]
                    .into_iter()
                    .flatten()
                    .any(|s| s == doc.as_str())
            })
            .map(|d| &d.uuid)
            .collect::<BTreeSet<_>>();
        let boards = summary
            .boards
            .iter()
            .filter(|b| b.pcbs.iter().any(|id| ids.contains(id)))
            .collect::<Vec<_>>();
        let [board] = boards.as_slice() else {
            return Err(Invalid("Select one PCB".into()));
        };
        args.board = Some(board.uuid.clone());
    }
    let mut cfg = Config::default();
    if let Some(path) = args.config.take().or_else(|| {
        [
            file.with_extension("vdoc.jsonc"),
            file.with_file_name("vdoc.jsonc"),
        ]
        .into_iter()
        .find(|p| p.exists())
    }) {
        let raw = fs::read_to_string(path)?;
        cfg = serde_json::from_value(decode_json(&strip_comments(
            raw.trim_start_matches('\u{feff}'),
        )?)?)?;
        if cfg.schema != "easyeda.vdoc.v1" {
            return Err(Invalid("Invalid vdoc configuration".into()));
        }
        cfg.layers = keys(cfg.layers)?;
    }
    let layers = if args.outlines_only {
        vec![
            "ASSEMBLY_OUTLINES_TOP".into(),
            "ASSEMBLY_OUTLINES_BOTTOM".into(),
        ]
    } else if args.layers.is_empty() {
        cfg.layers
    } else {
        keys(args.layers.iter().map(|l| l.trim().to_string()).collect())?
    };
    let read = |p: &PathBuf| decode_json(&fs::read_to_string(p)?);
    let mut plans = BTreeMap::new();
    for p in &args.plan {
        let plan: Plan = serde_json::from_value(read(p)?)?;
        if plan.name == "basis" || plans.insert(plan.name.clone(), plan).is_some() {
            return Err(Invalid("Duplicate variant".into()));
        }
    }
    let plan = match args.variant.as_deref() {
        Some("basis") => None,
        Some(name) => Some(
            plans
                .remove(name)
                .ok_or_else(|| Invalid("Unknown variant".into()))?,
        ),
        None if plans.len() > 1 => return Err(Invalid("Select --variant".into())),
        None => plans.into_values().next(),
    };
    let mut polarity = if let Some(path) = &args.polarity {
        serde_json::from_value(read(path)?)?
    } else {
        cfg.polarity
    };
    let options = selection(&project, &args, &mut polarity)?;
    let view = selected_view(
        &project,
        args.board.as_deref(),
        plan.as_ref(),
        polarity,
        &options,
    )?;
    let counts = layers
        .iter()
        .map(|k| (k, view.layers[k].len()))
        .collect::<BTreeMap<_, _>>();
    let mut info = json!({"schema":"easyeda-vdoc/1","source":summary.sha256,"layers":counts,"diagnostics":view.diagnostics,"variant":plan.map(|p|p.name)});
    if args.json {
        info["sources"] = json!(
            layers
                .iter()
                .map(|k| (
                    k,
                    view.layers[k].iter().map(|i| &i.source).collect::<Vec<_>>()
                ))
                .collect::<BTreeMap<_, _>>()
        );
    }
    if args.dry_run {
        info["dry_run"] = json!(true);
        return Ok(info);
    }
    let output = args
        .output
        .ok_or_else(|| Invalid("Choose a new output directory".into()))?;
    let mut files = BTreeMap::new();
    for key in &layers {
        let svg = write_svg_board(
            &view,
            std::slice::from_ref(key),
            &Options {
                clip_to_outline: false,
                clip_holes_from_copper: false,
                ..Options::default()
            },
        )?;
        files.insert(format!("layers/{key}.svg"), svg);
    }
    files.insert("vdoc.json".into(), info.to_string() + "\n");
    publish(&output, &file, &files)?;
    Ok(info)
}
