use crate::artifacts::{publish, strip_comments};
use base64::{Engine, engine::general_purpose::STANDARD};
use easyeda_powertoys_core::{Error::Invalid, Project, Result, decode_json};
use easyeda_powertoys_fab::solid::{Options, export_model};
use serde::Serialize;
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    fs,
    io::Write,
    path::{Path, PathBuf},
};

#[derive(clap::Args, Serialize)]
struct Common {
    /// Saved .eprj3 project, defaults to the only manifest in the current directory.
    #[arg(conflicts_with = "path")]
    file: Option<PathBuf>,
    #[arg(long)]
    path: Option<PathBuf>,
    /// Select the board by UUID.
    #[arg(long,visible_aliases=["doc","pcbdoc"])]
    board: Option<String>,
    /// New output directory outside the project.
    #[arg(short, long, visible_alias = "out")]
    output: Option<PathBuf>,
    /// Explicit flat JSONC settings.
    #[arg(long)]
    config: Option<PathBuf>,
    #[arg(long)]
    no_color: bool,
    /// Segments per full circle, 8 through 512.
    #[arg(long)]
    arc_segments: Option<usize>,
}
#[derive(clap::Args, Serialize)]
pub struct Fixture {
    #[command(flatten)]
    #[serde(flatten)]
    common: Common,
    #[arg(long)]
    init_config: bool,
    #[arg(long, requires = "init_config")]
    force_config: bool,
    /// TOP, BOTTOM, F.Cu, B.Cu or native layer ID.
    #[arg(long)]
    layer: Option<String>,
    #[arg(long)]
    thickness_mm: Option<f64>,
    #[arg(long, allow_negative_numbers = true)]
    z_mm: Option<f64>,
    #[arg(long)]
    outline_only: bool,
    #[arg(long)]
    no_board_outline: bool,
    #[arg(long)]
    no_board_cutouts: bool,
    #[arg(long, conflicts_with = "drill_hole_mode")]
    no_hole_cuts: bool,
    #[arg(long)]
    exclude_poured_polygons: bool,
    #[arg(long)]
    no_fuse: bool,
    #[arg(long)]
    outline_width_mm: Option<f64>,
    #[arg(long)]
    outline_color: Option<String>,
    #[arg(long)]
    board_cutout_color: Option<String>,
    #[arg(long)]
    copper_color: Option<String>,
    #[arg(long,value_parser=["auto","cut","overlay","none"])]
    drill_hole_mode: Option<String>,
    #[arg(long)]
    max_boolean_drill_cuts: Option<usize>,
    #[arg(long)]
    drill_hole_color: Option<String>,
    #[arg(long)]
    drill_plated_hole_color: Option<String>,
    #[arg(long)]
    drill_non_plated_hole_color: Option<String>,
    #[arg(long)]
    drill_overlay_thickness_mm: Option<f64>,
    #[arg(long)]
    drill_minimum_diameter_mm: Option<f64>,
    #[arg(long,value_parser=["solid","ring"])]
    drill_hole_shape: Option<String>,
    #[arg(long,value_parser=["annulus","pad"])]
    drill_plated_ring_shape: Option<String>,
    #[arg(long)]
    drill_ring_width_mm: Option<f64>,
}
#[derive(clap::Args, Serialize)]
struct Assembly {
    #[command(flatten)]
    #[serde(flatten)]
    common: Common,
    #[arg(long)]
    write_config: Option<PathBuf>,
    /// External JSON assembly plan.
    #[arg(long)]
    variant: Option<PathBuf>,
    /// Local revision and SHA-256 bound OBJ map.
    #[arg(long)]
    models: Option<PathBuf>,
    #[arg(long)]
    require_models: bool,
    #[arg(long)]
    mask_color: Option<String>,
    #[arg(long)]
    mask_opacity: Option<f64>,
    #[arg(long,value_parser=["cut","none"])]
    drills: Option<String>,
    #[arg(long, conflicts_with = "no_via_barrels")]
    via_barrels: bool,
    #[arg(long)]
    no_via_barrels: bool,
    #[arg(long)]
    no_outer_copper: bool,
    #[arg(long, conflicts_with = "no_inner_copper")]
    inner_copper: bool,
    #[arg(long)]
    no_inner_copper: bool,
    #[arg(long)]
    no_component_copper: bool,
    #[arg(long)]
    no_board_copper: bool,
    #[arg(long)]
    no_copper_polygons: bool,
    #[arg(long)]
    no_silkscreen: bool,
    #[arg(long, conflicts_with = "no_designators")]
    designators: bool,
    #[arg(long)]
    no_designators: bool,
    #[arg(long)]
    no_footprint_graphics: bool,
    #[arg(long)]
    no_board_graphics: bool,
    #[arg(long)]
    no_component_models: bool,
    #[arg(long = "exclude-component-model")]
    exclude_component_models: Vec<String>,
    #[arg(long)]
    embedded_only: bool,
}
#[derive(clap::Args, Serialize)]
pub struct Step {
    #[command(flatten)]
    #[serde(flatten)]
    assembly: Assembly,
    #[arg(long,value_parser=["ap214","ap242"])]
    step_schema: Option<String>,
}
#[derive(clap::Args, Serialize)]
pub struct Glb {
    #[command(flatten)]
    #[serde(flatten)]
    assembly: Assembly,
    /// Draco requests return a diagnostic.
    #[arg(long,value_parser=["draco","plain"])]
    compression: Option<String>,
    #[arg(long,value_parser=["texture","geometry"])]
    surface_mode: Option<String>,
    #[arg(long, conflicts_with = "texture_ppi")]
    texture_ppm: Option<f64>,
    #[arg(long)]
    texture_ppi: Option<f64>,
    #[arg(long)]
    texture_max_size: Option<usize>,
    #[arg(long,value_parser=["minimal","component"])]
    metadata: Option<String>,
    #[arg(long, conflicts_with = "no_html")]
    html: bool,
    #[arg(long)]
    no_html: bool,
}
const SCHEMA: &str = "easyeda.solid.v1";
fn template(dest: &Path, fixture: bool, force: bool) -> Result<Value> {
    let defaults = if fixture {
        json!({"schema":SCHEMA,"layer":"BOTTOM","thickness_mm":0.035,"z_mm":0.0,"drill_hole_mode":"cut"})
    } else {
        json!({"schema":SCHEMA,"drills":"cut","surface_mode":"texture","texture_ppm":40,"mask_opacity":0.85,"component_models":true})
    };
    let bytes = serde_json::to_vec_pretty(&defaults)?;
    if force && dest.exists() {
        if dest.is_symlink()
            || dest.extension().is_none_or(|v| v != "jsonc")
            || decode_json(&fs::read_to_string(dest)?)?["schema"] != SCHEMA
        {
            return Err(Invalid("Expected an exported template".into()));
        }
        let mut file = tempfile::NamedTempFile::new_in(dest.parent().unwrap_or(Path::new(".")))?;
        file.write_all(&bytes)?;
        file.persist(dest).map_err(|e| e.error)?;
    } else {
        fs::File::create_new(dest)?.write_all(&bytes)?
    }
    Ok(defaults)
}
impl Fixture {
    pub fn run(self) -> Result<Value> {
        if [
            self.thickness_mm,
            self.z_mm,
            self.outline_width_mm,
            self.drill_overlay_thickness_mm,
            self.drill_minimum_diameter_mm,
            self.drill_ring_width_mm,
        ]
        .iter()
        .flatten()
        .any(|x| !x.is_finite())
        {
            return Err(Invalid("Non-finite fixture dimension".into()));
        }
        if self.init_config {
            return template(
                self.common
                    .config
                    .as_deref()
                    .unwrap_or(Path::new("pcb-layer-step.jsonc")),
                true,
                self.force_config,
            );
        }
        render(
            "pcb-layer-step",
            &self.common,
            None,
            serde_json::to_value(&self)?,
        )
    }
}
impl Step {
    pub fn run(self) -> Result<Value> {
        render(
            "step",
            &self.assembly.common,
            Some(&self.assembly),
            serde_json::to_value(&self)?,
        )
    }
}
impl Glb {
    pub fn run(self) -> Result<Value> {
        if self.texture_ppm.is_some_and(|x| !(1.0..=500.).contains(&x))
            || self
                .texture_ppi
                .is_some_and(|x| !(25.0..=12700.).contains(&x))
        {
            return Err(Invalid("Invalid texture density".into()));
        }
        render(
            "glb",
            &self.assembly.common,
            Some(&self.assembly),
            serde_json::to_value(&self)?,
        )
    }
}
fn configure(path: &Path, kind: &str, common: &Common, cli: Value) -> Result<Options> {
    let fallback = path.with_file_name(if kind == "pcb-layer-step" {
        "pcb-layer-step.jsonc"
    } else {
        "board-3d.jsonc"
    });
    let config = common.config.as_deref().unwrap_or(&fallback);
    let mut cfg = if common.config.is_some() || config.exists() {
        decode_json(&strip_comments(&fs::read_to_string(config)?)?)?
    } else {
        json!({})
    };
    let settings = cfg
        .as_object_mut()
        .ok_or_else(|| Invalid("Expected 3D configuration object".into()))?;
    if settings.remove("schema").is_some_and(|v| v != SCHEMA) {
        return Err(Invalid("Invalid model schema".into()));
    }
    settings
        .entry("designators")
        .or_insert(json!(kind == "glb"));
    let defaults = serde_json::to_value(Options::default())?;
    for (name, v) in cli.as_object().unwrap() {
        if v.is_null() || v == false || v.as_array().is_some_and(Vec::is_empty) {
            continue;
        }
        let (k, value) = match name.as_str() {
            "texture_ppi" => ("texture_ppm", json!(v.as_f64().unwrap() / 25.4)),
            "html" => ("html_viewer", json!(true)),
            "no_html" => ("html_viewer", json!(false)),
            "no_hole_cuts" => ("drill_hole_mode", json!("none")),
            "no_board_cutouts" => ("include_board_cutouts", json!(false)),
            "no_board_outline" => ("include_board_outline", json!(false)),
            "outline_only" => ("include_copper", json!(false)),
            "exclude_poured_polygons" => ("copper_polygons", json!(false)),
            "no_fuse" => ("fuse_copper", json!(false)),
            "no_color" => continue,
            arg if arg.starts_with("no_") => (&arg[3..], json!(false)),
            arg if defaults.get(arg).is_some() => (arg, v.clone()),
            _ => continue,
        };
        settings.insert(k.into(), value);
    }
    Ok(serde_json::from_value(cfg)?)
}
fn render(kind: &str, common: &Common, assembly: Option<&Assembly>, cli: Value) -> Result<Value> {
    if assembly
        .and_then(|a| a.mask_opacity)
        .is_some_and(|v| !v.is_finite())
    {
        return Err(Invalid("Non-finite mask opacity".into()));
    }
    if let Some(file) = assembly.and_then(|a| a.write_config.as_deref()) {
        return template(file, false, false);
    }
    let path = if let Some(v) = common.file.as_ref().or(common.path.as_ref()) {
        v.clone()
    } else {
        let files = fs::read_dir(".")?
            .map(|f| f.map(|f| f.path()))
            .collect::<std::io::Result<Vec<_>>>()?;
        let mut items = files
            .into_iter()
            .filter(|p| p.extension().is_some_and(|v| v == "eprj3"));
        items
            .next()
            .filter(|_| items.next().is_none())
            .ok_or_else(|| Invalid("Select one .eprj3".into()))?
    };
    let project = Project::read(&path)?;
    let options = configure(&path, kind, common, cli)?;
    let variant = assembly
        .and_then(|a| a.variant.as_deref())
        .map(|f| -> Result<_> {
            Ok(serde_json::from_value(decode_json(&fs::read_to_string(
                f,
            )?)?)?)
        })
        .transpose()?;
    let models = assembly.and_then(|a| a.models.as_deref());
    let (data, mut manifest) = export_model(
        &project,
        common.board.as_deref(),
        kind,
        &options,
        models,
        variant.as_ref(),
    )?;
    let mut base = path
        .file_stem()
        .and_then(|s| s.to_str())
        .ok_or_else(|| Invalid("Invalid board name".into()))?
        .to_owned();
    if kind == "pcb-layer-step" {
        base.push('-');
        base += manifest["layer"].as_str().unwrap();
    }
    let mut files = BTreeMap::new();
    if kind == "glb" && options.html_viewer {
        let viewer = include_str!("../../../../src/py/easyeda_powertoys/fab/solid/viewer.html")
            .replace("__GLB__", &STANDARD.encode(&data));
        files.insert(format!("{base}.html"), viewer.into_bytes());
    }
    let ext = if kind == "glb" { "glb" } else { "step" };
    files.insert(format!("{base}.{ext}"), data);
    let report = format!("{base}.json");
    files.insert(report.clone(), vec![]);
    manifest["files"] = json!(files.keys().collect::<Vec<_>>());
    files.insert(report, serde_json::to_vec_pretty(&manifest)?);
    let default = Path::new("output").join(kind);
    publish(common.output.as_deref().unwrap_or(&default), &path, &files)?;
    Ok(manifest)
}
