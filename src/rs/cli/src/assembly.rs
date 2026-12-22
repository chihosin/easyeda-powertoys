use crate::artifacts::{publish, strip_comments};
use easyeda_powertoys_core::{Error::Invalid, Project, Result, decode_json};
use easyeda_powertoys_fab::assembly::{
    BOM, CPL, Fit, JLC, PNP, Part, Plan, bom_rows, placement_rows, read_assembly,
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::PathBuf,
};

#[derive(clap::Args)]
struct Options {
    /// Saved .eprj3 manifest. Defaults to the only project in this directory.
    #[arg(conflicts_with = "path")]
    file: Option<PathBuf>,
    #[arg(long)]
    path: Option<PathBuf>,
    #[arg(long)]
    board: Option<String>,
    /// New output directory outside the project.
    #[arg(short, long, visible_alias = "out")]
    output: Option<PathBuf>,
    /// External plan JSON. May be repeated.
    #[arg(long)]
    plan: Vec<PathBuf>,
    #[arg(long, conflicts_with = "all_variants")]
    variant: Option<String>,
    #[arg(long)]
    all_variants: bool,
    /// Validate a JSONC configuration. Python applies workbook and filename settings.
    #[arg(long)]
    config: Option<PathBuf>,
    /// Save a fresh shared configuration. Without a project, exit after writing.
    #[arg(long, num_args=0..=1, default_missing_value="bom.config")]
    write_config: Option<PathBuf>,
    #[arg(long)]
    no_color: bool,
}

#[derive(clap::Args)]
pub struct Bom {
    #[command(flatten)]
    options: Options,
    #[arg(long,default_value="csv",value_parser=["csv","json","grouped-json","raw-json","generic-json","legacy-json","grouped-csv","jlc-csv"])]
    format: String,
    #[arg(long,default_value="pcb",value_parser=["pcb","schematic"])]
    source: String,
    #[arg(long, value_delimiter = ',')]
    fields: Vec<String>,
    #[arg(long, value_delimiter = ',')]
    group_by: Vec<String>,
    #[arg(long)]
    include_dnp: bool,
}
#[derive(clap::Args)]
pub struct Pnp {
    #[command(flatten)]
    options: Options,
    #[arg(long,default_value="csv",value_parser=["csv","json","jlc-cpl"])]
    format: String,
    #[command(flatten)]
    placement: Placement,
}
#[derive(clap::Args)]
pub struct Jlc {
    /// Include independent Gerber X2 and Excellon for this board.
    #[arg(long)]
    gerbers: bool,
    #[command(flatten)]
    options: Options,
    #[arg(long,default_value="csv",value_parser=["csv"])]
    format: String,
    #[command(flatten)]
    placement: Placement,
}
#[derive(clap::Args)]
struct Placement {
    #[arg(long,default_value="mm",value_parser=["mm","mils"])]
    units: String,
    #[arg(long,value_parser=["component-center"])]
    position_mode: Option<String>,
    #[arg(long)]
    exclude_no_bom: bool,
}

fn quote(s: &str) -> String {
    if s.contains(['"', '\r', '\n', ',']) {
        format!("\"{}\"", s.replace('"', "\"\""))
    } else {
        s.into()
    }
}
pub(crate) fn table(rows: Vec<Value>, fields: &[&str], json: bool) -> Result<String> {
    if json {
        return Ok(serde_json::to_string_pretty(&rows)? + "\n");
    }
    let mut text = fields
        .iter()
        .map(|f| quote(f))
        .collect::<Vec<_>>()
        .join(",")
        + "\r\n";
    for row in rows {
        let line = fields
            .iter()
            .map(|&k| match &row[k] {
                Value::String(s) => quote(s),
                v => v.to_string(),
            })
            .collect::<Vec<_>>()
            .join(",");
        text.push_str(&line);
        text.push_str("\r\n");
    }
    Ok(text)
}

type Files = BTreeMap<String, String>;
fn write_config(path: &std::path::Path) -> Result<()> {
    let config = json!({
        "schema":"easyeda.assembly.v1",
        "bom":{"source_mode":"pcb","outputs":["raw-json","grouped-xlsx"],"include_dnp":false},
        "pnp":{"outputs":["json","csv"],"units":"mm","exclude_no_bom":false},
        "output":{"name_template":"{SourceStem}_{VariantName}_{OutputKind}"}
    });
    crate::artifacts::write_file(path, &config)
}

impl Options {
    fn run(
        &self,
        cmd: &str,
        source: &str,
        gerbers: bool,
        output: impl Fn(&[Part], &str, &str) -> Result<Files>,
    ) -> Result<Value> {
        let input = self.path.as_ref().or(self.file.as_ref());
        if let (Some(path), None) = (&self.write_config, input) {
            write_config(path)?;
            return Ok(json!({"config":path}));
        }
        if let Some(path) = &self.config {
            let s = strip_comments(&fs::read_to_string(path)?)?;
            if !decode_json(&s)?.is_object() {
                return Err(Invalid("Expected config object".into()));
            }
        }
        let file = match input {
            Some(file) => file.clone(),
            None => {
                let files = fs::read_dir(".")?
                    .map(|entry| entry.map(|e| e.path()))
                    .collect::<std::io::Result<Vec<_>>>()?
                    .into_iter()
                    .filter(|f| f.extension().is_some_and(|s| s == "eprj3"))
                    .collect::<Vec<_>>();
                let [file] = files.as_slice() else {
                    return Err(Invalid("Select one .eprj3".into()));
                };
                file.clone()
            }
        };
        let project = Project::read(&file)?;
        if let Some(path) = &self.write_config {
            let target = std::env::current_dir()?.join(path);
            let parent = target
                .parent()
                .ok_or_else(|| Invalid("Missing config folder".into()))?;
            if parent
                .canonicalize()?
                .starts_with(file.canonicalize()?.parent().unwrap())
            {
                return Err(Invalid("Choose a config outside the project".into()));
            }
            write_config(path)?;
        }
        let summary = project.summary(None)?;
        let board = project.board(self.board.as_deref())?;
        let parts = read_assembly(&project, Some(&board.uuid), source)?;
        let mut plans = vec![("basis".to_owned(), parts)];
        for path in &self.plan {
            let raw = decode_json(&fs::read_to_string(path)?)?;
            let plan: Plan = serde_json::from_value(raw)?;
            if plan
                .name
                .chars()
                .any(|c| c.is_control() || matches!(c, '/' | '\\' | ':'))
                || matches!(plan.name.as_str(), "." | "..")
                || plans.iter().any(|(name, _)| *name == plan.name)
            {
                return Err(Invalid("Invalid or duplicate variant".into()));
            }
            let selected = plan.apply(&plans[0].1)?;
            plans.push((plan.name, selected));
        }
        if let Some(name) = &self.variant {
            plans.retain(|(n, _)| n == name);
            if plans.is_empty() {
                return Err(Invalid(format!("Unknown variant {name}")));
            }
        } else if !self.all_variants {
            if plans.len() > 2 {
                return Err(Invalid("Select --variant or --all-variants".into()));
            }
            if plans.len() == 2 {
                plans.remove(0);
            }
        }
        let dest = self
            .output
            .clone()
            .unwrap_or_else(|| PathBuf::from("output").join(cmd));
        let stem = file
            .file_stem()
            .and_then(|s| s.to_str())
            .ok_or_else(|| Invalid("Expected manifest name".into()))?;
        let mut files = Files::new();
        let mut reports = json!({});
        for (name, parts) in plans {
            let base = if name == "basis" {
                stem.to_owned()
            } else {
                format!("{stem}_{name}")
            };
            for (key, value) in output(&parts, &base, &name)? {
                if files.insert(key, value).is_some() {
                    return Err(Invalid("Conflicting output paths".into()));
                }
            }
            reports[name] = json!({"fit":parts.iter().map(|p|(&p.reference,p.fit)).collect::<BTreeMap<_,_>>(),
 "missing_lcsc":parts.iter().filter(|p|p.in_bom&&p.fit!=Fit::Dnp&&p.lcsc.is_empty()).map(|p|&p.reference).collect::<Vec<_>>(),
 "no_bom":parts.iter().filter(|p|!p.in_bom).map(|p|&p.reference).collect::<Vec<_>>()});
        }
        if gerbers {
            files.extend(crate::fab::jlc_films(&project, &board.uuid, stem)?);
        }
        publish(&dest, &file, &files)?;
        Ok(
            json!({"source":source,"sha256":summary.sha256,"board":board.uuid,"plans":reports,"files":files.keys().map(|k|dest.join(k)).collect::<Vec<_>>() }),
        )
    }
}
impl Bom {
    pub fn run(&self) -> Result<Value> {
        let json = self.format.ends_with("json");
        let jlc = self.format == "jlc-csv";
        let ext = if json { "json" } else { "csv" };
        self.options.run("bom", &self.source, false, |parts, base,name| {
            let select = |list: &Vec<String>| -> Result<()> {
                let mut seen = BTreeSet::new();
                for name in list {
                    let key = name.as_str();
                    if !seen.insert(key)
                        || key.is_empty()
                        || !BOM.contains(&key)
                            && !JLC.contains(&key)
                            && !parts.iter().any(|p| p.fields.contains_key(key))
                    {
                        return Err(Invalid(format!("Invalid field {key}")));
                    }
                }
                Ok(())
            };
            select(&self.fields)?;
            select(&self.group_by)?;
            let keys = self.group_by.iter().map(String::as_str).collect::<Vec<_>>();
            let columns = self.fields.iter().map(String::as_str).collect::<Vec<_>>();
            let fields = if jlc {
                JLC
            } else if columns.is_empty() {
                BOM
            } else {
                &columns
            };
            if !fields.contains(&"Designator") {
                return Err(Invalid("Include Designator in --fields".into()));
            }
            let groups = if jlc || keys.is_empty() && self.format.starts_with("grouped") {
                fields
            } else {
                &keys
            };
            let rows = bom_rows(parts, fields, groups, self.include_dnp && !jlc);
            let fitted=parts.iter().filter(|p|p.in_bom&&(self.include_dnp||p.fit!=Fit::Dnp)).collect::<Vec<_>>();
            let content=match self.format.as_str(){
                "raw-json"=>table(fitted.iter().map(|p|json!({"Designator":p.reference,"Fit":p.fit,"parameters":p.fields,"source":p.source})).collect(),fields,true)?,
                "generic-json"|"legacy-json"|"grouped-json"=>{
                    let mut payload=json!({"source":self.source,"variant":name,"component_count":fitted.len(),"dnp_count":fitted.iter().filter(|p|p.fit==Fit::Dnp).count(),"columns":fields});
                    if self.format=="grouped-json"{
                        payload["schema"]=json!("easyeda.bom.grouped.v1");payload["line_count"]=json!(rows.len());payload["lines"]=Value::Array(rows);
                    }else{
                        payload["schema"]=json!("easyeda.bom.v1");payload["components"]=Value::Array(rows);
                    }
                    serde_json::to_string_pretty(&payload)?+"\n"
                }
                _=>table(rows,fields,json)?,
            };
            Ok(Files::from([(
                format!("{base}_bom.{ext}"),
                content,
            )]))
        })
    }
}
impl Pnp {
    pub fn run(&self) -> Result<Value> {
        let json = self.format == "json";
        let jlc = self.format == "jlc-cpl";
        let ext = if json { "json" } else { "csv" };
        self.options.run("pnp", "pcb", false, |parts, base, _| {
            let rows = placement_rows(
                parts,
                &self.placement.units,
                self.placement.exclude_no_bom,
                jlc,
            )?;
            Ok(Files::from([(
                format!("{base}_pnp.{ext}"),
                table(rows, if jlc { CPL } else { PNP }, json)?,
            )]))
        })
    }
}
impl Jlc {
    pub fn run(&self) -> Result<Value> {
        self.options
            .run("jlc", "pcb", self.gerbers, |parts, base, _| {
                let bom = bom_rows(parts, JLC, JLC, false);
                let cpl = placement_rows(
                    parts,
                    &self.placement.units,
                    self.placement.exclude_no_bom,
                    true,
                )?;
                Ok(Files::from([
                    (format!("{base}_bom.csv"), table(bom, JLC, false)?),
                    (format!("{base}_cpl.csv"), table(cpl, CPL, false)?),
                ]))
            })
    }
}
