use crate::artifacts::{publish, strip_comments};
use clap::builder::TypedValueParser;
use easyeda_powertoys_core::{Error::Invalid, Project, Result};
use easyeda_powertoys_fab::FabView;
use easyeda_powertoys_svg::{Options, write_svg_board};
use serde::{Deserialize, Serialize};
#[path = "toon.rs"]
mod toon;
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::{Path, PathBuf},
};
pub use toon::Toon;

#[derive(clap::Args)]
pub struct Args {
    /// Saved .eprj3 project. Defaults to the unique file in the current folder.
    #[arg(conflicts_with = "path")]
    file: Option<PathBuf>,
    #[arg(long)]
    path: Option<PathBuf>,
    /// Board UUID.
    #[arg(long,visible_aliases=["doc","pcbdoc"])]
    board: Option<String>,
    /// New directory outside the project.
    #[arg(short, long, visible_alias = "out", default_value = "", value_parser=clap::builder::OsStringValueParser::new().map(PathBuf::from))]
    output: PathBuf,
    /// Comma-separated view names, layers, all or none.
    #[arg(long, visible_alias = "pcb-views")]
    views: Option<String>,
    /// Comma-separated layer keys.
    #[arg(long, visible_alias = "pcb-layers")]
    layers: Option<String>,
    #[arg(long, visible_alias = "pcb-svg-scale")]
    scale: Option<f64>,
    #[arg(long,visible_alias="pcb-svg-size-unit",value_parser=["","mm","px","mil","in"])]
    size_unit: Option<String>,
    /// JSON or JSONC view config.
    #[arg(long)]
    config: Option<PathBuf>,
    #[command(flatten)]
    art: toon::Art,
    /// Require a fresh destination, as by default.
    #[arg(long)]
    clean_output: bool,
    /// Always produce plain JSON.
    #[arg(long)]
    no_color: bool,
}

#[derive(Deserialize, Serialize, Clone)]
#[serde(deny_unknown_fields)]
struct View {
    name: String,
    layers: Vec<String>,
    #[serde(default)]
    mirror: bool,
    #[serde(default = "on")]
    enabled: bool,
    #[serde(default)]
    styles: serde_json::Map<String, Value>,
}

#[derive(Deserialize, Serialize, Default, Clone)]
#[serde(deny_unknown_fields)]
struct Config {
    schema: Option<String>,
    views: Option<Vec<View>>,
    #[serde(default)]
    global: serde_json::Map<String, Value>,
    #[serde(default)]
    variants: BTreeMap<String, Value>,
}

fn on() -> bool {
    true
}

fn config(file: &Path, path: Option<PathBuf>) -> Result<Config> {
    let fallback = [
        file.with_extension("pcb.svg.config"),
        file.with_file_name("pcb.svg.config"),
    ];
    let Some(p) = path.or_else(|| fallback.into_iter().find(|f| f.exists())) else {
        return Ok(Config::default());
    };
    let cfg: Config = serde_json::from_value(easyeda_powertoys_core::decode_json(
        &strip_comments(&fs::read_to_string(p)?)?,
    )?)?;
    if cfg
        .schema
        .as_deref()
        .is_some_and(|s| s != "easyeda.pcb-svg.v1")
    {
        return Err(Invalid("Invalid pcb-svg schema".into()));
    }
    Ok(cfg)
}
fn names(raw: &str) -> Result<Vec<String>> {
    let names: Vec<_> = raw.split(',').map(|s| s.trim().to_owned()).collect();
    if names.iter().any(String::is_empty)
        || names.iter().collect::<BTreeSet<_>>().len() != names.len()
    {
        return Err(Invalid("Expected distinct names".into()));
    }
    Ok(names)
}
fn default_views(mirror: bool) -> Vec<View> {
    [("top", "TOP"), ("bottom", "BOT")]
        .into_iter()
        .map(|(s, prefix)| View {
            name: format!("{s}_assy_view"),
            layers: vec![
                "BOARD_SUBSTRATE".into(),
                s.to_uppercase(),
                format!("SOLDERMASK_FILM_{}", s.to_uppercase()),
                format!("{prefix}_SILK"),
                format!("{prefix}_ASSEMBLY"),
                "DRILLS".into(),
                "SLOTS".into(),
                "BOARD_OUTLINE".into(),
            ],
            mirror: s == "bottom" && mirror,
            enabled: true,
            styles: Default::default(),
        })
        .collect()
}
fn valid_name(s: &str) -> bool {
    !s.is_empty()
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

struct Job {
    layers: Vec<String>,
    options: Options,
    projection: toon::Styles,
}
fn jobs(args: &Args, view: &FabView, mut cfg: Config) -> Result<BTreeMap<String, Job>> {
    let opts = &mut cfg.global;
    let mirror: bool =
        serde_json::from_value(opts.remove("mirror_bottom_view").unwrap_or(json!(true)))?;
    let canvas = opts.remove("canvas").unwrap_or(json!({}));
    if !canvas
        .as_object()
        .is_some_and(|m| m.keys().all(|s| s == "margin_mm"))
    {
        return Err(Invalid("Invalid canvas".into()));
    }
    for (key, alias, default) in [
        ("scale", "svg_scale", json!(10)),
        ("size_unit", "svg_size_unit", json!("")),
    ] {
        let val = opts.remove(alias).unwrap_or(default);
        opts.entry(key).or_insert(val);
    }
    opts.entry("margin_mm")
        .or_insert_with(|| canvas.get("margin_mm").cloned().unwrap_or(json!(1)));
    let styles = opts
        .remove("styles")
        .unwrap_or(json!({}))
        .as_object()
        .ok_or_else(|| Invalid("Invalid styles".into()))?
        .clone();
    let mut options: Options = serde_json::from_value(Value::Object(cfg.global))?;
    if let Some(scale) = args.scale {
        options.scale = scale
    }
    if let Some(unit) = &args.size_unit {
        options.size_unit = unit.clone()
    }
    let views = cfg.views.unwrap_or_else(|| default_views(mirror));
    let selection = if let Some(raw) = &args.views {
        names(raw)?
    } else if args.layers.is_some() {
        vec!["layers".into()]
    } else {
        views.iter().map(|v| v.name.clone()).collect()
    };
    let all = selection.iter().any(|s| s == "all");
    let mut images = BTreeMap::new();
    let mut used = BTreeSet::new();
    for v in views {
        if !valid_name(&v.name)
            || matches!(v.name.as_str(), "all" | "none" | "layers")
            || !used.insert(v.name.clone())
        {
            return Err(Invalid(format!("Invalid view {}", v.name)));
        }
        if v.enabled && (all || selection.contains(&v.name)) {
            let mut settings = styles.clone();
            settings.extend(v.styles);
            let mut local = Options {
                mirror: v.mirror,
                ..options.clone()
            };
            let projection = toon::styles(&mut local, settings)?;
            images.insert(
                format!("views/{}.svg", v.name),
                Job {
                    layers: v.layers,
                    options: local,
                    projection,
                },
            );
        }
    }
    if selection.iter().any(|s| {
        !used.contains(s) && !matches!(s.as_str(), "all" | "none" | "layers")
            || s == "none" && selection.len() != 1
    }) {
        return Err(Invalid("Unknown or conflicting view selection".into()));
    }
    if all || selection.iter().any(|s| s == "layers") {
        let keys = if let Some(raw) = &args.layers {
            names(raw)?
        } else {
            view.layers
                .iter()
                .filter(|(_, items)| !items.is_empty())
                .map(|(k, _)| k.clone())
                .collect()
        };
        for key in keys {
            if !valid_name(&key) {
                return Err(Invalid("Invalid layer name".into()));
            }
            images.insert(
                format!("layers/{key}.svg"),
                Job {
                    layers: vec![key],
                    projection: toon::styles(&mut options, styles.clone())?,
                    options: options.clone(),
                },
            );
        }
    }
    if images.is_empty() && args.views.as_deref() != Some("none") {
        return Err(Invalid("No images selected".into()));
    }
    Ok(images)
}

fn source(args: &Args) -> Result<PathBuf> {
    let file = match args.file.as_ref().or(args.path.as_ref()) {
        Some(f) => f.clone(),
        None => {
            let files = fs::read_dir(".")?
                .map(|e| e.map(|x| x.path()))
                .collect::<std::io::Result<Vec<_>>>()?
                .into_iter()
                .filter(|p| p.extension().is_some_and(|s| s == "eprj3"))
                .collect::<Vec<_>>();
            let [file] = files.as_slice() else {
                return Err(Invalid("Select one .eprj3".into()));
            };
            file.clone()
        }
    };
    Ok(file)
}

pub fn render(mut args: Args) -> Result<Value> {
    if args.output.as_os_str().is_empty() {
        args.output = "output/pcb-svg".into();
    }
    let file = source(&args)?;
    let cfg = config(&file, args.config.clone())?;
    if toon::requested(&args, &cfg) {
        return toon::render(args, file, cfg, None);
    }
    let project = Project::read(&file)?;
    let view = FabView::from_project(&project, args.board.as_deref())?;
    let mut images = BTreeMap::new();
    for (name, job) in jobs(&args, &view, cfg)? {
        images.insert(name, write_svg_board(&view, &job.layers, &job.options)?);
    }
    let layers = view
        .layers
        .iter()
        .map(|(k, v)| (k, v.len()))
        .collect::<BTreeMap<_, _>>();
    let output = json!({"sha256":project.summary(None)?.sha256,"layers":layers,"diagnostics":view.diagnostics,"files":images.keys().collect::<Vec<_>>()});
    if !images.is_empty() {
        publish(&args.output, &file, &images)?
    }
    Ok(output)
}
