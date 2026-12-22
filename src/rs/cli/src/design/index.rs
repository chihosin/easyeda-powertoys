use super::{esc, string};
use easyeda_powertoys_core::{Error::Invalid, Result};
use serde_json::Value;
use std::collections::BTreeMap;
fn a(path: &str, title: &str) -> String {
    format!(r#"<a href="{}">{}</a>"#, esc(path), esc(title))
}
pub(super) fn html(summary: &Value) -> Result<String> {
    let rows = |k: &str| {
        summary[k]
            .as_array()
            .ok_or_else(|| Invalid(format!("Missing {k}")))
    };
    let parts = rows("components")?;
    let by_ref = parts
        .iter()
        .map(|p| (string(&p["ref"]), string(&p["id"])))
        .collect::<BTreeMap<_, _>>();
    let mut pins = BTreeMap::<&str, Vec<String>>::new();
    let mut body=vec![
        r#"<html lang="en"><head><meta charset="utf-8"/><title>Design review</title><style>body{font:16px/1.6 system-ui;color:#233446;max-width:1100px;margin:auto;padding:1em}a{color:#006858;padding:4px}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:6px;border-bottom:1px solid #dde4e3}tr:target,section:target{background:#fff1c7}h2{margin-top:2em}h3{margin-bottom:0}small{color:#4e6275}</style></head><body>"#.to_string(),
        format!("<h1>Design review · {}</h1>",esc(string(&summary["variant"]))),
        format!("<p>Saved project · independent compilation · {}{}{}</p>",a("design_review_report.json","Diagnostics"),a("bom.csv","BOM"),a("compilation.json","Graph")),
    ];
    for (i, s) in rows("sheets")?.iter().enumerate() {
        body.push(a(
            string(&s["svg"]),
            &format!("{} · {}", i + 1, string(&s["title"])),
        ));
    }
    for layer in rows("layers")? {
        body.push(a(string(&layer["svg"]), string(&layer["key"])))
    }
    body.push(r#"<h2 id="nets">Networks</h2>"#.into());
    for g in rows("networks")? {
        body.push(a(&format!("#{}", string(&g["id"])), string(&g["name"])))
    }
    for g in rows("networks")? {
        let id = string(&g["id"]);
        body.push(format!(
            r#"<section id="{id}"><h3>{}</h3>"#,
            esc(string(&g["name"]))
        ));
        for pin in g["pins"]
            .as_array()
            .ok_or_else(|| Invalid("Missing pins".into()))?
        {
            let reference = string(&pin["ref"]);
            let part = by_ref
                .get(reference)
                .ok_or_else(|| Invalid("Missing part".into()))?;
            let number = string(&pin["pin"]);
            pins.entry(reference)
                .or_default()
                .push(a(&format!("#{id}"), number));
            let pads = pin["pads"]
                .as_array()
                .ok_or_else(|| Invalid("Missing pads".into()))?
                .iter()
                .map(|r| {
                    a(
                        string(&r["href"]),
                        &format!("{} · {}", string(&r["source"]), string(&r["layer"])),
                    )
                })
                .collect::<Vec<_>>()
                .join(" ");
            body.push(format!(
                "<div>{}{}{pads}</div>",
                a(&format!("#{part}"), reference),
                a(string(&pin["sheet"]), &format!("Pin {number}"))
            ));
        }
        body.push("</section>".into());
    }
    body.push("<h2>Assembly</h2><table><tr><th>Ref</th><th>Part</th><th>Fit</th><th>BOM row</th><th>Placement row</th><th>Pins</th></tr>".into());
    for p in parts {
        let reference = string(&p["ref"]);
        let row = |k: &str| {
            p[k].as_u64()
                .map_or_else(|| "—".to_string(), |s| s.to_string())
        };
        let cells = [
            esc(reference),
            esc(string(&p["comment"])),
            string(&p["fit"]).into(),
            row("bom_row"),
            row("pnp_row"),
            pins.remove(reference).unwrap_or_default().join(" "),
        ];
        body.push(format!(
            r#"<tr id="{}"><td>{}</td></tr>"#,
            string(&p["id"]),
            cells.join("</td><td>")
        ));
    }
    body.push("</table><h2>Library</h2>".into());
    for d in rows("drawings")? {
        let title = string(&d["title"]);
        let title = if title.is_empty() {
            string(&d["uuid"])
        } else {
            title
        };
        let text = format!("{} · {title} {}", string(&d["kind"]), string(&d["part"]));
        body.push(format!("<div>{}</div>", a(string(&d["svg"]), &text)));
    }
    body.push("</body></html>".into());
    Ok(body.join("\n"))
}
