use crate::{
    artifacts::{publish, strip_comments, write_file},
    assembly::table,
};
use easyeda_powertoys_core::{Error::Invalid, Project, Result, decode_json};
use easyeda_powertoys_fab::{
    FabView,
    assembly::{BOM, PNP, Plan, bom_rows, placement_rows, read_assembly},
    films::{Layer, artwork_layers, write_excellon, write_gerber_at},
    ipc2581::write_ipc2581,
    solid::{Options as SolidOptions, export_model},
    virtual_layers::{KEYS, virtual_view},
};
use easyeda_powertoys_svg::{Options, write_svg_board};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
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
    #[arg(long,visible_aliases=["doc","pcbdoc"])]
    board: Option<String>,
    #[arg(short, long, visible_alias = "out", default_value = "output/fab")]
    output: PathBuf,
    #[arg(long)]
    stem: Option<String>,
    #[arg(long)]
    layers: Option<String>,
    #[arg(long)]
    config: Option<PathBuf>,
    /// Create a new fab.jsonc or --config file and exit.
    #[arg(long)]
    init_config: bool,
    /// Limit stdout diagnostic examples per message.
    #[arg(long)]
    examples: Option<usize>,
    /// Export a single copper layer STEP fixture.
    #[arg(long)]
    micro_step: bool,
    /// Comma-separated virtual keys or all, for Gerber and IPC.
    #[arg(long, conflicts_with = "no_virtual_layers")]
    virtual_layers: Option<String>,
    /// Suppress configured virtual layers.
    #[arg(long)]
    no_virtual_layers: bool,
    #[arg(long)]
    plan: Vec<PathBuf>,
    #[arg(long)]
    variant: Option<String>,
    /// Pro report containing PCB identity and stackup.
    #[arg(long)]
    readback: Option<PathBuf>,
    #[arg(long, conflicts_with = "no_gerbers")]
    gerbers: bool,
    #[arg(long)]
    no_gerbers: bool,
    #[arg(long, conflicts_with = "no_drill")]
    drill: bool,
    #[arg(long)]
    no_drill: bool,
    #[arg(long)]
    all: bool,
    #[arg(long)]
    x1: bool,
    #[arg(long)]
    ipc2581: bool,
    #[arg(long)]
    bom: bool,
    #[arg(long)]
    pnp: bool,
    #[arg(long)]
    svg: bool,
    #[arg(long)]
    layer_svgs: bool,
    #[arg(long)]
    no_silk: bool,
    #[arg(long)]
    aux_origin: bool,
    #[arg(long)]
    dry_run: bool,
    /// Rebuild and compare the full contents of an existing output.
    #[arg(long, conflicts_with = "dry_run")]
    verify: bool,
    #[arg(long)]
    no_color: bool,
    /// Permit incomplete artwork for diagnosis only.
    #[arg(long)]
    diagnostic: bool,
}

fn defaults() -> Value {
    json!({
        "gerbers":{"enabled":true,"x2_attributes":true,"datum":"user","profile":true,"virtual_layers":[]},
        "nc_drill":{"enabled":true,"datum":"user"},
        "ipc2581":{"enabled":false,"virtual_layers":[]},
        "micro_step":{"enabled":false,"layers":["TOP"],"include_board_outline":true,"include_cutouts":true,"include_drills":true},
        "pnp":{"enabled":false,"units":"mm"},"bom":{"enabled":false}
    })
}

fn init_config(args: &Args) -> Result<Value> {
    if args.dry_run || args.verify {
        return Err(Invalid("Choose --init-config separately".into()));
    }
    let path = args.config.as_deref().unwrap_or(Path::new("fab.jsonc"));
    let dest = std::env::current_dir()?.join(path);
    let dir = dest
        .parent()
        .ok_or_else(|| Invalid("Invalid config path".into()))?
        .canonicalize()?;
    for root in dir.ancestors() {
        if fs::read_dir(root)?.any(|entry| {
            entry.is_ok_and(|e| e.path().extension().is_some_and(|ext| ext == "eprj3"))
        }) {
            return Err(Invalid("Choose a config outside the project".into()));
        }
    }
    if let Some(file) = args.path.as_ref().or(args.file.as_ref())
        && dir.starts_with(
            file.canonicalize()?
                .parent()
                .ok_or_else(|| Invalid("Invalid project".into()))?,
        )
    {
        return Err(Invalid("Choose a config outside the project".into()));
    }
    let mut cfg = defaults();
    cfg["schema"] = json!("easyeda.fab.v1");
    write_file(path, &cfg)?;
    Ok(cfg)
}

fn virtual_keys<'a>(keys: impl Iterator<Item = &'a str>) -> Result<BTreeSet<&'a str>> {
    let mut set = BTreeSet::new();
    for k in keys {
        if !KEYS.contains(&k) || !set.insert(k) {
            return Err(Invalid("Expected distinct virtual layer keys".into()));
        }
    }
    Ok(set)
}

fn config(file: &Path, explicit: Option<&PathBuf>) -> Result<Value> {
    let mut cfg = defaults();
    let fallback = file.with_file_name("fab.jsonc");
    let p = explicit.unwrap_or(&fallback);
    if explicit.is_none() && !p.exists() {
        return Ok(cfg);
    }
    let text = fs::read_to_string(p)?;
    let raw = decode_json(&strip_comments(text.trim_start_matches('\u{feff}'))?)?;
    let error = || Invalid("Invalid fab configuration".into());
    for (section, values) in raw.as_object().ok_or_else(error)? {
        if section == "schema" && values == "easyeda.fab.v1" {
            continue;
        }
        if !cfg[section].is_object() {
            return Err(error());
        }
        for (k, v) in values.as_object().ok_or_else(error)? {
            let slot = &cfg[section][k];
            if !((slot.is_boolean() && v.is_boolean())
                || (slot.is_string() && v.is_string())
                || (slot.is_array() && v.is_array()))
            {
                return Err(error());
            }
            cfg[section][k] = v.clone();
        }
    }
    if ["gerbers", "nc_drill"]
        .iter()
        .any(|s| !matches!(cfg[s]["datum"].as_str(), Some("user" | "absolute")))
        || !matches!(cfg["pnp"]["units"].as_str(), Some("mm" | "mils"))
    {
        return Err(error());
    }
    for section in ["gerbers", "ipc2581"] {
        virtual_keys(
            cfg[section]["virtual_layers"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_str().unwrap_or("")),
        )?;
    }
    if !matches!(cfg["micro_step"]["layers"].as_array().unwrap().as_slice(),[Value::String(k)] if !k.trim().is_empty())
    {
        return Err(error());
    }
    Ok(cfg)
}
fn safe(s: &str) -> bool {
    !s.trim().is_empty()
        && !matches!(s, "." | "..")
        && !s
            .chars()
            .any(|c| c.is_control() || matches!(c, '/' | '\\' | ':'))
}
fn input(args: &Args) -> Result<PathBuf> {
    if let Some(file) = args.path.as_ref().or(args.file.as_ref()) {
        return Ok(file.clone());
    }
    let paths = fs::read_dir(".")?
        .map(|e| e.map(|x| x.path()))
        .collect::<std::io::Result<Vec<_>>>()?;
    let mut files = paths
        .into_iter()
        .filter(|p| p.extension().is_some_and(|s| s == "eprj3"));
    match (files.next(), files.next()) {
        (Some(p), None) => Ok(p),
        _ => Err(Invalid("Select one .eprj3".into())),
    }
}

pub fn run(args: Args, command: &str) -> Result<Value> {
    if args.init_config {
        return init_config(&args);
    }
    let file = input(&args)?;
    let opts = config(&file, args.config.as_ref())?;
    let project = Project::read(&file)?;
    let board = project.board(args.board.as_deref())?;
    let [pcb] = board.pcbs.as_slice() else {
        return Err(Invalid("Select one PCB".into()));
    };
    let id = Some(board.uuid.as_str());
    let mut view = FabView::build(&project, id, args.diagnostic)?;
    let micro = &opts["micro_step"];
    let want_micro = args.micro_step || micro["enabled"] == true || (args.all && !args.diagnostic);
    if (!args.diagnostic || want_micro)
        && let Some(problem) = view.diagnostics.first()
    {
        return Err(Invalid(format!("Unresolved artwork: {problem}")));
    }
    let mut native = None;
    if let Some(p) = &args.readback {
        let data = decode_json(&fs::read_to_string(p)?)?;
        if data["board"] != board.title || data["pcb"] != *pcb {
            return Err(Invalid("Stackup readback target mismatch".into()));
        }
        native = Some(data["stackup"].clone())
    }
    let stack = project.stackup(id, native.as_ref())?;
    let layers = artwork_layers(&view, stack.layers())?;
    let basis = read_assembly(&project, id, "pcb")?;
    let mut plans = BTreeMap::new();
    let mut decisions = BTreeMap::new();
    for path in &args.plan {
        let plan: Plan = serde_json::from_value(decode_json(&fs::read_to_string(path)?)?)?;
        if !safe(&plan.name)
            || plan.name == "basis"
            || plans
                .insert(plan.name.clone(), plan.apply(&basis)?)
                .is_some()
        {
            return Err(Invalid("Duplicate or invalid variant".into()));
        }
        decisions.insert(plan.name.clone(), plan);
    }
    let variant = match (args.variant, plans.len()) {
        (Some(name), _) => name,
        (None, 0) => "basis".into(),
        (None, 1) => plans.keys().next().unwrap().clone(),
        _ => return Err(Invalid("Select a variant".into())),
    };
    plans.insert("basis".into(), basis);
    let parts = plans
        .get(&variant)
        .ok_or_else(|| Invalid("Unknown variant".into()))?;
    let stem = args
        .stem
        .as_deref()
        .or_else(|| file.file_stem()?.to_str())
        .filter(|s| safe(s))
        .ok_or_else(|| Invalid("Invalid stem".into()))?;
    let mut files = BTreeMap::new();
    let origin = |section: &str| {
        if args.aux_origin || opts[section]["datum"] == "user" {
            view.origin
        } else {
            [0., 0.]
        }
    };
    let active = |key: &str| {
        args.all || command == "gerbz" || command != "ipc2581" && opts[key]["enabled"] == true
    };
    let art = origin("gerbers");
    let updated = project
        .document(pcb)?
        .of("DOCHEAD")?
        .first()
        .and_then(|a| a.body["updateTime"].as_u64());
    let want_gerber = !args.no_gerbers && (args.gerbers || active("gerbers"));
    let want_ipc =
        args.ipc2581 || args.all || command == "ipc2581" || opts["ipc2581"]["enabled"] == true;
    if args.virtual_layers.is_some() && !want_gerber && !want_ipc {
        return Err(Invalid(
            "Virtual layers require Gerber or IPC output".into(),
        ));
    }
    let drawings = |section: &str, enabled: bool| {
        if args.no_virtual_layers || !enabled {
            return Ok(BTreeSet::new());
        }
        match args.virtual_layers.as_deref() {
            Some("all") => Ok(KEYS.into_iter().collect()),
            Some(s) => virtual_keys(s.split(',').map(str::trim)),
            None => virtual_keys(
                opts[section]["virtual_layers"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_str().unwrap()),
            ),
        }
    };
    let gerber_keys = drawings("gerbers", want_gerber)?;
    let ipc_keys = drawings("ipc2581", want_ipc)?;
    let mut counts = BTreeMap::new();
    let x2 = !args.x1 && opts["gerbers"]["x2_attributes"] == true;
    if !gerber_keys.is_empty() || !ipc_keys.is_empty() {
        let mut drawing = virtual_view(&project, id, decisions.get(&variant), BTreeMap::new())?;
        for d in drawing.diagnostics.drain(..) {
            if !view.diagnostics.contains(&d) {
                view.diagnostics.push(d)
            }
        }
        for &key in gerber_keys.union(&ipc_keys) {
            let count = drawing.layers[key].len();
            counts.insert(key, count);
            if count == 0 {
                continue;
            }
            if gerber_keys.contains(key) {
                let layer = Layer {
                    key: key.into(),
                    extension: "gbr".into(),
                    function: format!("Other,{key}"),
                    role: "DOCUMENT",
                    side: "ALL",
                };
                files.insert(
                    format!("gerbers/{stem}__{key}.gbr"),
                    write_gerber_at(&drawing, &layer, x2, art, updated)?,
                );
            }
            if ipc_keys.contains(key) {
                view.layers
                    .insert(key.into(), drawing.layers.remove(key).unwrap());
            }
        }
    }
    if want_gerber {
        let mut selected = BTreeSet::new();
        if let Some(raw) = &args.layers {
            for k in raw.split(',').map(str::trim) {
                if k.is_empty() || !selected.insert(k) {
                    return Err(Invalid("Expected distinct layer keys".into()));
                }
            }
        }

        for l in &layers {
            if args.no_silk && l.role == "SILKSCREEN"
                || l.key == "BOARD_OUTLINE" && opts["gerbers"]["profile"] == false
                || args.layers.is_some() && !selected.remove(l.key.as_str())
            {
                continue;
            }
            files.insert(
                format!("gerbers/{stem}.{}", l.extension),
                write_gerber_at(&view, l, x2, art, updated)?,
            );
        }
        if !selected.is_empty() {
            return Err(Invalid("Unknown or disabled layer".into()));
        }
    } else if args.layers.is_some() {
        return Err(Invalid("Layer selection needs Gerber output".into()));
    }
    if !args.no_drill && (args.drill || active("nc_drill")) {
        for (kind, data) in write_excellon(&view, origin("nc_drill"))? {
            files.insert(format!("gerbers/{stem}-{kind}.drl"), data);
        }
    }
    let mut model = None;
    if want_micro {
        let options = SolidOptions {
            layer: micro["layers"][0].as_str().unwrap().into(),
            include_board_outline: micro["include_board_outline"] == true,
            include_board_cutouts: micro["include_cutouts"] == true,
            drill_hole_mode: if micro["include_drills"] == true {
                "overlay"
            } else {
                "none"
            }
            .into(),
            ..Default::default()
        };
        let (bytes, info) = export_model(&project, id, "pcb-layer-step", &options, None, None)?;
        files.insert(
            format!("step/{stem}__micro.step"),
            String::from_utf8(bytes).map_err(|_| Invalid("Invalid STEP encoding".into()))?,
        );
        model = Some(
            json!({"layer":info["layer"],"holes":info["holes"],"slots":info["slots"],"step_schema":info["step_schema"]}),
        );
    }
    if want_ipc {
        let updated = updated.ok_or_else(|| Invalid("Missing source revision timestamp".into()))?;
        files.insert(
            format!("ipc2581/{stem}.cvg"),
            write_ipc2581(&view, &stack, parts, updated, art)?,
        );
    }
    if args.pnp || args.all || opts["pnp"]["enabled"] == true {
        let rows = placement_rows(parts, opts["pnp"]["units"].as_str().unwrap(), false, false)?;
        files.insert(format!("assembly/{stem}_pnp.csv"), table(rows, PNP, false)?);
    }
    if args.bom || args.all || opts["bom"]["enabled"] == true {
        files.insert(
            format!("assembly/{stem}_bom.csv"),
            table(bom_rows(parts, BOM, BOM, false), BOM, false)?,
        );
    }
    let keys = layers
        .iter()
        .filter(|l| !args.no_silk || l.role != "SILKSCREEN")
        .map(|l| l.key.clone())
        .collect::<Vec<_>>();
    if args.svg || args.all {
        files.insert(
            format!("svg/{stem}.svg"),
            write_svg_board(&view, &keys, &Options::default())?,
        );
    }
    if args.layer_svgs || args.all {
        for key in &keys {
            files.insert(
                format!("svg/{stem}_{key}.svg"),
                write_svg_board(&view, std::slice::from_ref(key), &Options::default())?,
            );
        }
    }
    if files.is_empty() {
        return Err(Invalid("No fabrication output selected".into()));
    }
    let hashes = files
        .iter()
        .map(|(k, v)| {
            (
                k,
                Sha256::digest(v.as_bytes())
                    .iter()
                    .map(|b| format!("{b:02x}"))
                    .collect::<String>(),
            )
        })
        .collect::<BTreeMap<_, _>>();
    let mut report = json!({"schema":"easyeda.fab.v1","status":if args.diagnostic{"diagnostic"}else{"generated"},"sha256":project.summary(None)?.sha256,"board":board.uuid,"variant":variant,"fit":parts.iter().map(|p|(&p.reference,p.fit)).collect::<BTreeMap<_,_>>(),"stack":stack.layers(),"diagnostics":view.diagnostics,"items":view.layers.iter().map(|(k,v)|(k,v.len())).collect::<BTreeMap<_,_>>(),"files":hashes});
    if !counts.is_empty() {
        report["virtual_layers"] = json!(counts)
    }
    if let Some(info) = model {
        report["micro_step"] = info
    }
    if !args.dry_run {
        files.insert(
            format!("{stem}.fab-report.json"),
            serde_json::to_string_pretty(&report)? + "\n",
        );
        if args.verify {
            verify(&args.output, &files)?
        } else {
            publish(&args.output, &file, &files)?
        }
    }
    if let Some(limit) = args.examples {
        let mut counts = BTreeMap::new();
        let mut examples = Vec::new();
        for d in &view.diagnostics {
            let message = d.split_once(": ").map_or(d.as_str(), |(_, s)| s);
            let count = counts.entry(message).or_insert(0_usize);
            *count += 1;
            if *count <= limit {
                examples.push(d)
            }
        }
        report["diagnostics"] = json!(examples);
        report["diagnostic_counts"] = json!(counts);
    }
    Ok(report)
}

fn verify(dir: &Path, files: &BTreeMap<String, String>) -> Result<()> {
    let invalid = || Invalid("Fabrication output differs".into());
    if dir.is_symlink() {
        return Err(invalid());
    }
    let mut seen = BTreeSet::new();
    let mut pending = vec![dir.to_owned()];
    while let Some(root) = pending.pop() {
        for entry in fs::read_dir(root)? {
            let path = entry?.path();
            if path.is_symlink() {
                return Err(invalid());
            }
            if path.is_dir() {
                pending.push(path);
                continue;
            }
            let key = path
                .strip_prefix(dir)
                .map_err(|_| invalid())?
                .to_str()
                .ok_or_else(invalid)?
                .replace('\\', "/");
            if !path.is_file()
                || !seen.insert(key.clone())
                || files.get(&key) != Some(&fs::read_to_string(&path)?)
            {
                return Err(invalid());
            }
        }
    }
    if seen.len() != files.len() {
        return Err(invalid());
    }
    Ok(())
}

pub(crate) fn jlc_films(
    project: &Project,
    board: &str,
    stem: &str,
) -> Result<BTreeMap<String, String>> {
    let view = FabView::from_project(project, Some(board))?;
    if let Some(problem) = view.diagnostics.first() {
        return Err(Invalid(problem.clone()));
    }
    let stack = project.stackup(Some(board), None)?;
    let pcb = &project.board(Some(board))?.pcbs[0];
    let updated = project
        .document(pcb)?
        .of("DOCHEAD")?
        .first()
        .and_then(|a| a.body["updateTime"].as_u64());
    let mut files = BTreeMap::new();
    for layer in artwork_layers(&view, stack.layers())? {
        files.insert(
            format!("gerbers/{stem}.{}", layer.extension),
            write_gerber_at(&view, &layer, true, view.origin, updated)?,
        );
    }
    for (kind, data) in write_excellon(&view, view.origin)? {
        files.insert(format!("gerbers/{stem}-{kind}.drl"), data);
    }
    Ok(files)
}
