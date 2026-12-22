//! Toon presets, external assembly variants and projection publication.
use super::*;
use crate::artifacts::write_file;
use easyeda_powertoys_core::decode_json;
use easyeda_powertoys_fab::{
    assembly::Plan,
    solid::{
        self,
        projection::{Assembly, Band},
    },
    virtual_layers::KEYS,
};
use easyeda_powertoys_svg::{
    illustration::{Projection, ProjectionStyle, kind},
    write_svg_assembly,
};
use serde_json::Map;
use sha2::{Digest, Sha256};
use std::{io::Write, time::Instant};

#[derive(clap::Args)]
pub struct Toon {
    #[command(flatten)]
    args: Args,
    #[arg(long,value_parser=["top","bottom","both"])]
    side: Option<String>,
    /// Isolate a mounted reference designator.
    #[arg(long)]
    footprint: Option<String>,
    /// Write a new resolved config and exit.
    #[arg(long)]
    write_config: Option<PathBuf>,
}

#[derive(clap::Args)]
pub(super) struct Art {
    /// Fit vector designators above components.
    #[arg(long)]
    assembly: bool,
    #[arg(long,conflicts_with="soldermask_color",value_parser=["saved","white","black","blue","red","purple","yellow","green"])]
    theme: Option<String>,
    /// auto or #RRGGBB
    #[arg(long)]
    soldermask_color: Option<String>,
    /// External assembly plan JSON or configured name.
    #[arg(long, visible_alias = "plan", conflicts_with = "all_variants")]
    variant: Option<String>,
    /// Render every external plan in config.variants.
    #[arg(long)]
    all_variants: bool,
    /// Revision and SHA-256 bound OBJ map.
    #[arg(long)]
    models: Option<PathBuf>,
    #[arg(long)]
    require_models: bool,
    /// Disable all external OBJ model resolution.
    #[arg(long)]
    embedded_only: bool,
    #[arg(long,default_value_t=4,value_parser=clap::value_parser!(u8).range(1..=64))]
    workers: u8,
    #[arg(long, conflicts_with = "no_cache")]
    cache_dir: Option<PathBuf>,
    #[arg(long)]
    no_cache: bool,
    #[arg(long)]
    timings: Option<PathBuf>,
    #[arg(long,value_parser=["Newstroke","Newstroke Mono"])]
    font: Option<String>,
}

pub(super) fn requested(args: &Args, cfg: &Config) -> bool {
    let a = &args.art;
    let advanced = |k: &str| kind(k).is_some() || KEYS.contains(&k) || k == "VIRTUAL_CUTOUTS";
    a.theme.is_some()
        || a.soldermask_color.is_some()
        || a.variant.is_some()
        || a.all_variants
        || a.models.is_some()
        || a.require_models
        || a.embedded_only
        || a.assembly
        || a.font.is_some()
        || a.timings.is_some()
        || a.cache_dir.is_some()
        || args
            .layers
            .iter()
            .flat_map(|s| s.split(','))
            .any(|s| advanced(s.trim()))
        || cfg
            .views
            .iter()
            .flatten()
            .flat_map(|v| &v.layers)
            .any(|k| advanced(k))
}

pub(super) struct Styles {
    shade: (ProjectionStyle, Option<f64>),
    hlr: (ProjectionStyle, Option<f64>),
}
pub(super) fn styles(options: &mut Options, mut entries: Map<String, Value>) -> Result<Styles> {
    let mut projection = |key: &str| -> Result<(ProjectionStyle, Option<f64>)> {
        let mut style = entries.remove(key).unwrap_or(json!({}));
        let opacity = style
            .as_object_mut()
            .ok_or_else(|| Invalid("Invalid projection style".into()))?
            .remove("opacity")
            .map(serde_json::from_value)
            .transpose()?;
        let s: ProjectionStyle = serde_json::from_value(style)?;
        s.validate()?;
        if opacity.is_some_and(|x: f64| !(0.0..=1.).contains(&x)) {
            return Err(Invalid("Invalid projection opacity".into()));
        }
        Ok((s, opacity))
    };
    let styles = Styles {
        shade: projection("illustration")?,
        hlr: projection("assembly_hlr")?,
    };
    entries.remove("assembly_designators");
    options.styles = serde_json::from_value(Value::Object(entries))?;
    Ok(styles)
}

fn palette(a: &Art, saved: &str, native: Option<&str>) -> Result<(String, &'static str)> {
    let color = match a.theme.as_deref() {
        Some("white") => "#EEEEEE",
        Some("black") => "#000000",
        Some("blue") => "#1D4F91",
        Some("red") => "#A62A2A",
        Some("purple") => "#6F3C8A",
        Some("yellow") => "#D6A600",
        Some("green") => "#176B3A",
        Some("saved") => "auto",
        _ => a.soldermask_color.as_deref().unwrap_or(saved),
    };
    let color = if color == "auto" {
        match native {
            None => return Ok(("auto".into(), "contrast")),
            Some("green") => "#176B3A",
            Some("white") => "#EEEEEE",
            Some("black") => "#000000",
            Some("blue") => "#1D4F91",
            Some("red") => "#A62A2A",
            Some("purple") => "#6F3C8A",
            Some("yellow") => "#D6A600",
            Some(value) => value,
        }
    } else {
        color
    };
    if color.len() != 7
        || !color.starts_with('#')
        || !color[1..].bytes().all(|n| n.is_ascii_hexdigit())
    {
        return Err(Invalid("Expected auto or #RRGGBB for solder mask".into()));
    }
    let light = [0.2126, 0.7152, 0.0722]
        .into_iter()
        .enumerate()
        .map(|(i, w)| w * f64::from(u8::from_str_radix(&color[2 * i + 1..2 * i + 3], 16).unwrap()))
        .sum::<f64>();
    let black = if let Some(theme) = a.theme.as_ref().filter(|t| *t != "saved") {
        theme == "white"
    } else {
        light >= 160.
    };
    Ok((color.into(), if black { "#000000" } else { "#F5F5F5" }))
}

fn expand_styles(table: &mut Map<String, Value>, local: bool) -> Result<()> {
    for (key, layers) in [
        (
            "soldermask_film",
            ["SOLDERMASK_FILM_TOP", "SOLDERMASK_FILM_BOTTOM"],
        ),
        (
            "assembly_designators",
            ["ASSEMBLY_DESIGNATORS_TOP", "ASSEMBLY_DESIGNATORS_BOTTOM"],
        ),
    ] {
        let Some(mut raw) = table.remove(key) else {
            continue;
        };
        let style = raw
            .as_object_mut()
            .ok_or_else(|| Invalid(format!("Invalid {key} style")))?;
        if !local
            && key == "assembly_designators"
            && let Some(font) = style.remove("font_family")
        {
            if !font.is_string() {
                return Err(Invalid("Invalid font family".into()));
            }
            table.insert(key.into(), json!({"font_family":font}));
        }
        if style
            .keys()
            .any(|k| !matches!(k.as_str(), "color" | "opacity"))
        {
            return Err(Invalid(format!("Unsupported {key} style")));
        }
        if !style.is_empty() {
            for layer in layers {
                let target = table
                    .entry(layer)
                    .or_insert(json!({}))
                    .as_object_mut()
                    .ok_or_else(|| Invalid("Invalid layer style".into()))?;
                for (k, v) in style.iter() {
                    target.entry(k).or_insert_with(|| v.clone());
                }
            }
        }
    }
    Ok(())
}

fn theme(args: &Art, cfg: &mut Config, toon: bool, native: Option<&str>) -> Result<()> {
    let g = &mut cfg.global;
    if toon {
        g.entry("clip_to_outline").or_insert(json!(false));
    }
    let styles = g
        .entry("styles")
        .or_insert(json!({}))
        .as_object_mut()
        .ok_or_else(|| Invalid("Invalid styles".into()))?;
    expand_styles(styles, false)?;
    for view in cfg.views.iter_mut().flatten() {
        expand_styles(&mut view.styles, true)?;
    }
    if toon {
        for (k, c) in [
            ("BOARD_SUBSTRATE", "#B6A26B"),
            ("BOARD_OUTLINE", "#000000"),
            ("TOP", "#DFC951"),
            ("BOTTOM", "#DFC951"),
        ] {
            styles.entry(k).or_insert(json!({"color":c}));
        }
    }
    for (side, prefix) in [("TOP", "TOP"), ("BOTTOM", "BOT")] {
        let m = format!("SOLDERMASK_FILM_{side}");
        let s = format!("{prefix}_SILK");
        let force = args.theme.is_some() || args.soldermask_color.is_some();
        for (n, table) in std::iter::once(&mut *styles)
            .chain(cfg.views.iter_mut().flatten().map(|v| &mut v.styles))
            .enumerate()
        {
            if n != 0 && !table.contains_key(&m) && !force {
                continue;
            }
            let saved = table
                .get(&m)
                .and_then(|v| v["color"].as_str())
                .unwrap_or("auto");
            let (mask, silk) = palette(args, saved, native)?;
            for (k, c) in [(&m, mask.as_str()), (&s, silk)] {
                let entry = table
                    .entry(k)
                    .or_insert(json!({}))
                    .as_object_mut()
                    .ok_or_else(|| Invalid("Invalid style".into()))?;
                if force || k == &m || entry.get("color").is_none_or(|c| c == "contrast") {
                    entry.insert("color".into(), json!(c));
                }
            }
        }
        styles
            .entry(format!("ASSEMBLY_DESIGNATORS_{side}"))
            .or_insert(json!({"color":"#FF3333"}));
    }
    Ok(())
}
fn preset(cfg: &mut Config) -> Result<()> {
    cfg.schema = Some("easyeda.pcb-svg.v1".into());
    let mirror: bool = serde_json::from_value(
        cfg.global
            .get("mirror_bottom_view")
            .cloned()
            .unwrap_or(json!(true)),
    )?;
    cfg.views.get_or_insert_with(|| {
        [("TOP", "TOP"), ("BOTTOM", "BOT")]
            .into_iter()
            .map(|(side, prefix)| View {
                name: side.to_lowercase(),
                enabled: true,
                mirror: side == "BOTTOM" && mirror,
                styles: Map::new(),
                layers: vec![
                    "BOARD_SUBSTRATE".into(),
                    side.into(),
                    format!("SOLDERMASK_FILM_{side}"),
                    format!("{prefix}_SILK"),
                    "BOARD_CUTOUTS".into(),
                    "BOARD_OUTLINE".into(),
                    "DRILLS".into(),
                    "SLOTS".into(),
                    format!("ILLUSTRATION_{side}"),
                ],
            })
            .collect()
    });
    Ok(())
}

pub(super) struct Selection {
    side: Option<String>,
    footprint: Option<String>,
}
impl Toon {
    pub fn run(mut self) -> Result<Value> {
        if let Some(path) = self.write_config {
            let mut cfg = if let Some(p) = self.args.config {
                config(&p, Some(p.clone()))?
            } else {
                Config::default()
            };
            preset(&mut cfg)?;
            theme(&self.args.art, &mut cfg, true, None)?;
            let mut options = Options::default();
            styles(
                &mut options,
                cfg.global["styles"].as_object().unwrap().clone(),
            )?;
            for v in cfg.views.iter().flatten() {
                styles(&mut options, v.styles.clone())?;
            }
            if let Some(file) = self.args.path.or(self.args.file)
                && absolute(&path)?.starts_with(
                    absolute(&file)?
                        .parent()
                        .ok_or_else(|| Invalid("Invalid project".into()))?,
                )
            {
                return Err(Invalid("Write config outside the project".into()));
            }
            let data = serde_json::to_value(&cfg)?;
            write_file(&path, &data)?;
            return Ok(data);
        }
        let file = source(&self.args)?;
        let p = file.with_file_name("toon.config");
        let cfg = if self.args.config.is_some() || p.exists() {
            config(&file, Some(self.args.config.clone().unwrap_or(p)))?
        } else {
            Config::default()
        };
        if self.args.output.as_os_str().is_empty() {
            self.args.output = "output/toon".into();
        }
        render(
            self.args,
            file,
            cfg,
            Some(Selection {
                side: self.side,
                footprint: self.footprint,
            }),
        )
    }
}

fn plans(a: &Art, cfg: &Config) -> Result<Vec<Option<Plan>>> {
    if cfg.variants.iter().any(|(k, v)| v["name"] != k.as_str()) {
        return Err(Invalid("Invalid named variant".into()));
    }
    if a.all_variants {
        if cfg.variants.is_empty() {
            return Err(Invalid("No configured assembly variants".into()));
        }
        return cfg
            .variants
            .values()
            .map(|v| Ok(Some(serde_json::from_value(v.clone())?)))
            .collect();
    }
    let Some(name) = &a.variant else {
        return Ok(vec![None]);
    };
    let data = if let Some(plan) = cfg.variants.get(name) {
        plan.clone()
    } else {
        decode_json(&fs::read_to_string(name)?)?
    };
    Ok(vec![Some(serde_json::from_value(data)?)])
}

fn absolute(path: &Path) -> Result<PathBuf> {
    use std::path::Component;
    if path.file_name().is_none()
        || path.is_symlink()
        || path.components().any(|c| c == Component::ParentDir)
    {
        return Err(Invalid("Unsafe output or cache path".into()));
    }
    let mut base = std::env::current_dir()?.join(path);
    let mut suffix = Vec::new();
    while !base.try_exists()? {
        suffix.push(
            base.file_name()
                .ok_or_else(|| Invalid("Invalid path".into()))?
                .to_owned(),
        );
        base.pop();
    }
    let mut result = base.canonicalize()?;
    result.extend(suffix.into_iter().rev());
    Ok(result)
}
fn destinations(args: &Args, file: &Path) -> Result<Option<PathBuf>> {
    let root = file.canonicalize()?.parent().unwrap().to_owned();
    let dest = absolute(&args.output)?;
    let cache = if args.art.no_cache {
        None
    } else {
        Some(absolute(
            &args
                .art
                .cache_dir
                .clone()
                .unwrap_or_else(|| dest.with_file_name(".ecr-cache")),
        )?)
    };
    if cache.as_ref().is_some_and(|d| d.exists() && !d.is_dir()) {
        return Err(Invalid("Expected cache directory".into()));
    }
    let timings = args.art.timings.as_deref().map(absolute).transpose()?;
    let mut used = vec![root];
    for p in std::iter::once(&dest).chain(&cache).chain(&timings) {
        if used.iter().any(|q| p.starts_with(q) || q.starts_with(p)) {
            return Err(Invalid(
                "Separate project, output, timings and cache paths".into(),
            ));
        }
        used.push(p.clone());
    }
    if dest.try_exists()?
        || timings
            .as_ref()
            .is_some_and(|t| t.exists() || !t.parent().is_some_and(Path::is_dir))
    {
        return Err(Invalid(
            "Output exists or invalid timings destination".into(),
        ));
    }
    Ok(cache)
}

fn digest(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|v| format!("{v:02x}"))
        .collect()
}
fn map_digest(path: Option<&Path>) -> Result<String> {
    path.map(|p| fs::read(p).map(|bytes| digest(&bytes)))
        .transpose()
        .map(|hash| hash.unwrap_or_default())
        .map_err(Into::into)
}

fn projection(
    cache: Option<&Path>,
    identity: &Value,
    side: &str,
    assembly: &Assembly,
) -> Result<(Vec<Band>, Value)> {
    let mut id = identity.clone();
    id.as_array_mut().unwrap().push(json!(side));
    let key = digest(&serde_json::to_vec(&id)?);
    let mut report =
        json!({"key":key,"side":side,"status":if cache.is_some(){"miss"}else{"disabled"}});
    if let Some(dir) = cache {
        let entry = dir.join(format!("{key}.faces"));
        if entry.is_symlink() || entry.try_exists()? && !entry.is_file() {
            return Err(Invalid("Expected regular projection cache entry".into()));
        }
        if entry.try_exists()? {
            let raw = fs::read(entry)?;
            let mut parts = raw.splitn(2, |b| *b == b'\n');
            if let (Some(sig), Some(data)) = (parts.next(), parts.next())
                && sig == digest(&[key.as_bytes(), data].concat()).as_bytes()
                && let Ok(faces) = serde_json::from_slice::<Vec<Band>>(data)
                && assembly.accepts(&faces)
            {
                report["status"] = json!("hit");
                return Ok((faces, report));
            }
            report["status"] = json!("corrupt");
        }
    }
    let faces = assembly.project(side == "TOP");
    if !assembly.accepts(&faces) {
        return Err(Invalid("Invalid projection geometry".into()));
    }
    if let Some(dir) = cache
        && report["status"] == "miss"
    {
        fs::create_dir_all(dir)?;
        let data = serde_json::to_vec(&faces)?;
        let mut temp = tempfile::NamedTempFile::new_in(dir)?;
        writeln!(temp, "{}", digest(&[key.as_bytes(), &data].concat()))?;
        temp.write_all(&data)?;
        if let Err(e) = temp.persist_noclobber(dir.join(format!("{key}.faces")))
            && e.error.kind() != std::io::ErrorKind::AlreadyExists
        {
            return Err(e.error.into());
        }
    }
    Ok((faces, report))
}
impl Selection {
    fn select(&self, cfg: &Config, rows: &Value) -> Result<String> {
        let mut wanted = BTreeSet::from(["TOP", "BOTTOM"]);
        match self.side.as_deref() {
            Some("top") => {
                wanted.remove("BOTTOM");
            }
            Some("bottom") => {
                wanted.remove("TOP");
            }
            _ => (),
        }
        if self.footprint.is_some() {
            let side = if rows[0]["side"] == "bottom" {
                "BOTTOM"
            } else {
                "TOP"
            };
            if !wanted.contains(side) {
                return Err(Invalid("Footprint is outside requested --side".into()));
            }
            wanted = BTreeSet::from([side]);
        }
        let mut selected = BTreeMap::new();
        for v in cfg.views.iter().flatten().filter(|v| v.enabled) {
            let name = v.name.to_ascii_uppercase().replace('-', "_");
            let sides = ["TOP", "BOTTOM"]
                .into_iter()
                .filter(|side| {
                    name == *side
                        || name == format!("TOON_{side}")
                        || v.layers.iter().any(|k| k.ends_with(&format!("_{side}")))
                })
                .collect::<Vec<_>>();
            let [side] = sides.as_slice() else {
                return Err(Invalid("Expected one side per toon view".into()));
            };
            if wanted.contains(side) && selected.insert(*side, v.name.clone()).is_some() {
                return Err(Invalid("Duplicate side in toon views".into()));
            }
        }
        if selected.is_empty() || self.side.is_some() && selected.len() != wanted.len() {
            return Err(Invalid("No enabled view for requested side".into()));
        }
        Ok(selected.into_values().collect::<Vec<_>>().join(","))
    }
}

struct Inputs<'a> {
    project: &'a Project,
    cfg: &'a Config,
    selection: Option<&'a Selection>,
    cache: Option<&'a Path>,
    sha: &'a str,
    uuid: &'a str,
}
impl Inputs<'_> {
    fn generate(
        &self,
        args: &mut Args,
        plan: Option<&Plan>,
        images: &mut BTreeMap<String, String>,
    ) -> Result<Value> {
        let name = plan.map(|p| p.name.as_str());
        if name.is_some_and(|s| !valid_name(s)) {
            return Err(Invalid("Invalid variant name".into()));
        }
        let footprint = self.selection.and_then(|s| s.footprint.as_deref());
        let opt = solid::Options {
            embedded_only: args.art.embedded_only
                || std::env::var("ECR_EMBEDDED_MODELS_ONLY").is_ok_and(|s| s == "1"),
            require_models: args.art.require_models,
            ..Default::default()
        };
        let models = args.art.models.as_deref().filter(|_| !opt.embedded_only);
        if models
            .and_then(Path::extension)
            .and_then(|s| s.to_str())
            .is_some_and(|s| s.eq_ignore_ascii_case("stp") || s.eq_ignore_ascii_case("step"))
        {
            return Err(Invalid("Direct STEP projection is unavailable. Supply a SHA-256 bound OBJ map via --models.".into()));
        }
        let hash = map_digest(models)?;
        let mut assembly = Assembly::read(
            self.project,
            args.board.as_deref(),
            plan,
            models,
            &opt,
            footprint,
        )?;
        if map_digest(models)? != hash {
            return Err(Invalid("Model bindings changed during rendering".into()));
        }
        if let Some(s) = self.selection {
            args.views = Some(s.select(self.cfg, &assembly.rows)?);
        }
        let font = args
            .art
            .font
            .as_deref()
            .or_else(|| {
                self.cfg
                    .global
                    .get("styles")
                    .and_then(|styles| styles["assembly_designators"]["font_family"].as_str())
            })
            .unwrap_or("Newstroke");
        if !matches!(font, "Newstroke" | "Newstroke Mono" | "default") {
            return Err(Invalid(format!("Missing font {font}")));
        }
        assembly.fit_labels(font)?;
        let frame = footprint.map(|r| assembly.isolate(r)).transpose()?;
        assembly.view.layers.insert(
            "VIRTUAL_CUTOUTS".into(),
            assembly.view.layers["CUTOUTS"].clone(),
        );
        let mut jobs = jobs(args, &assembly.view, self.cfg.clone())?;
        let mut sides = BTreeSet::new();
        for (key, job) in &mut jobs {
            let layers = &mut job.layers;
            if self.selection.is_none()
                && self.cfg.views.is_none()
                && args.art.models.is_some()
                && key.starts_with("views/")
            {
                layers.push(
                    if layers.iter().any(|k| k == "TOP") {
                        "ASSEMBLY_HLR_TOP"
                    } else {
                        "ASSEMBLY_HLR_BOTTOM"
                    }
                    .into(),
                );
            }
            if let Some(frame) = frame {
                layers.retain(|s| !s.starts_with("BOARD_") && !s.starts_with("SOLDERMASK_FILM_"));
                job.options.frame_mm = Some(frame);
                job.options.margin_mm = 3.;
                job.options.clip_to_outline = false;
            }
            for side in ["TOP", "BOTTOM"] {
                let i = layers
                    .iter()
                    .position(|k| k == &format!("ILLUSTRATION_{side}"));
                let tag = format!("ASSEMBLY_DESIGNATORS_{side}");
                if args.art.assembly
                    && key.starts_with("views/")
                    && (i.is_some() || layers.iter().any(|k| k == side))
                    && !layers.contains(&tag)
                {
                    layers.insert(i.map_or(layers.len(), |n| n + 1), tag);
                }
            }
            sides.extend(layers.iter().filter_map(|s| kind(s).map(|k| k.0)));
        }
        let mut refs = assembly
            .rows
            .as_array()
            .unwrap()
            .iter()
            .map(|v| {
                [
                    v["designator"].as_str().unwrap(),
                    v["status"].as_str().unwrap(),
                    v["binding"]["sha256"].as_str().unwrap_or(""),
                ]
            })
            .collect::<Vec<_>>();
        refs.sort();
        let identity = json!([
            "easyeda.faces.v1",
            self.sha,
            self.uuid,
            font,
            digest(include_bytes!(
                "../../../../src/py/easyeda_powertoys/fab/newstroke.json"
            )),
            hash,
            name,
            footprint,
            refs
        ]);
        let project_side = |side| projection(self.cache, &identity, side, &assembly);
        let mut faces = BTreeMap::new();
        let mut cache = vec![];
        if args.art.workers > 1 && sides.len() == 2 {
            let (b, t) = std::thread::scope(|scope| {
                let top = scope.spawn(|| project_side("TOP"));
                let bottom = project_side("BOTTOM");
                (bottom, top.join())
            });
            let (bottom, br) = b?;
            let (top, tr) = t.map_err(|_| Invalid("Projection worker failed".into()))??;
            faces.insert("BOTTOM", bottom);
            faces.insert("TOP", top);
            cache.extend([br, tr]);
        } else {
            for side in sides {
                let (bands, entry) = project_side(side)?;
                faces.insert(side, bands);
                cache.push(entry);
            }
        }
        let mut files = vec![];
        for (key, mut job) in jobs {
            let mut overlays = BTreeMap::new();
            for layer in &job.layers {
                if let Some((side, mode)) = kind(layer) {
                    let (style, opacity) = if mode == "shaded" {
                        &job.projection.shade
                    } else {
                        &job.projection.hlr
                    };
                    if let Some(opacity) = *opacity {
                        job.options.styles.entry(layer.clone()).or_default().opacity =
                            Some(opacity);
                    }
                    overlays.insert(
                        layer.clone(),
                        Projection {
                            faces: &faces[side],
                            style: style.clone(),
                        },
                    );
                }
            }
            let file = if let Some(name) = name {
                format!("{name}/{key}")
            } else {
                key
            };
            let svg = write_svg_assembly(
                &assembly.view,
                &job.layers,
                &job.options,
                &overlays,
                footprint.is_some(),
            )?;
            images.insert(file.clone(), svg);
            files.push(file);
        }
        Ok(
            json!({"variant":name,"components":assembly.rows,"diagnostics":assembly.view.diagnostics,"cache":cache,"files":files}),
        )
    }
}

pub(super) fn render(
    mut args: Args,
    file: PathBuf,
    mut cfg: Config,
    selection: Option<Selection>,
) -> Result<Value> {
    let project = Project::read(&file)?;
    let start = Instant::now();
    let cache = destinations(&args, &file)?;
    let board = project.board(args.board.as_deref())?;
    let [pcb] = board.pcbs.as_slice() else {
        return Err(Invalid("Expected exactly one PCB".into()));
    };
    let colors = project.document(pcb)?.of("D3_ATTRIBUTE")?;
    if colors.len() > 1 {
        return Err(Invalid("Ambiguous saved board colors".into()));
    }
    let native = colors
        .first()
        .and_then(|a| a.body["boardColor"].as_str())
        .filter(|v| !v.is_empty());
    if selection.is_some() {
        preset(&mut cfg)?;
    }
    theme(
        &args.art,
        &mut cfg,
        selection.is_some(),
        Some(native.unwrap_or("green")),
    )?;
    let plans = plans(&args.art, &cfg)?;
    let sha = project.summary(None)?.sha256;
    let uuid = project.board(args.board.as_deref())?.uuid.clone();
    let inputs = Inputs {
        project: &project,
        cfg: &cfg,
        selection: selection.as_ref(),
        cache: cache.as_deref(),
        sha: &sha,
        uuid: &uuid,
    };
    let mut images = BTreeMap::new();
    let mut runs = vec![];
    for plan in &plans {
        runs.push(inputs.generate(&mut args, plan.as_ref(), &mut images)?);
    }
    let result = json!({"schema":"easyeda.illustration.v1","sha256":sha,"board":uuid,"saved_mask":native,"runs":runs,"files":images.keys().collect::<Vec<_>>()});
    if images.is_empty() && args.views.as_deref() == Some("none") {
        return Ok(result);
    }
    images.insert("manifest.json".into(), format!("{result}\n"));
    publish(&args.output, &file, &images)?;
    if let Some(path) = args.art.timings {
        write_file(
            &path,
            &json!({"render_publish_ms":start.elapsed().as_secs_f64()*1000.,"workers":args.art.workers,
            "cache":runs.iter().flat_map(|r|r["cache"].as_array().unwrap()).collect::<Vec<_>>()}),
        )?;
    }
    Ok(result)
}
