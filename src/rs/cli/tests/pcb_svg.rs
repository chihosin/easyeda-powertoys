use serde_json::{Value, json};
use std::{fs, process::Command};
use tempfile::tempdir;
#[test]
fn clipped_single_layer_and_mirrored_view() {
    let temp = tempdir().unwrap();
    let dir = temp.path().join("source");
    fs::create_dir(&dir).unwrap();
    let manifest = dir.join("panel.eprj3");
    fs::write(&manifest,json!({"profile":{"boards":{"B":{"uuid":"B","title":"Board"}},"pcbs":{"P":{"uuid":"P","board":"B"}}}}).to_string()).unwrap();
    let mut data = String::new();
    let mut add = |kind: &str, key: &str, v: Value| {
        data.push_str(&format!("{}||{v}|\n", json!({"type":kind,"id":key})))
    };
    add("DOCHEAD", "h", json!({"docType":"PCB","uuid":"P"}));
    for n in [1, 2, 3, 5, 11] {
        add(
            "LAYER",
            &format!("[\"LAYER\",{n}]"),
            json!({"use":true,"locked":false,"layerName":"L","layerType":match n{1=>"TOP",2=>"BOTTOM",_=>"TEST"}}),
        );
    }
    add(
        "POLY",
        "outline",
        json!({"layerId":11,"width":1,"path":["R",0,0,1000,500,0,0]}),
    );
    add(
        "POLY",
        "circle",
        json!({"layerId":11,"width":1,"path":["CIRCLE",30,-30,5]}),
    );
    add(
        "ARC",
        "arc",
        json!({"layerId":1,"startX":10,"startY":-10,"endX":20,"endY":-10,"angle":-180,"width":1,"netName":"A&<"}),
    );
    add(
        "STRING",
        "label",
        json!({"layerId":3,"x":100,"y":-200,"angle":90,"origin":"LEFT_TOP","text":"FoBE","fontFamily":"Unavailable","fontSize":12}),
    );
    fs::write(dir.join("pcb.epcb2"), data).unwrap();
    let cfg = temp.path().join("render.jsonc");
    fs::write(&cfg,r#"{ /* view */ "global":{"canvas":{"margin_mm":0}}, "views":[{"name":"test","mirror":true,"layers":["TOP","SOLDERMASK_FILM_TOP","BOARD_CUTOUTS"]}]}"#).unwrap();
    let dest = temp.path().join("output");
    let call = |keys: &str| {
        Command::new(env!("CARGO_BIN_EXE_easyeda-cruncher-cli"))
            .arg("pcb-svg")
            .arg(&manifest)
            .arg("--config")
            .arg(&cfg)
            .args([
                "--views",
                "test,layers",
                "--pcb-layers",
                keys,
                "--scale",
                "1",
                "--size-unit",
                "mm",
                "--out",
            ])
            .arg(&dest)
            .env("PATH", "")
            .output()
            .unwrap()
    };
    assert!(!call("INNER_15").status.success());
    assert!(!dest.exists());
    let result = call("TOP");
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stdout)
    );
    let report: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(
        report["diagnostics"],
        json!(["label: Missing font Unavailable"])
    );
    let file = dest.join("views/test.svg");
    let svg = fs::read_to_string(&file).unwrap();
    assert!(
        svg.contains("matrix(-1 0 0 1 25.4 0)")
            && svg.contains("A 0.127 0.127 0 0 1")
            && svg.contains("data-polarity=\"negative\"")
    );
    assert!(svg.contains("A&amp;&lt;") && svg.contains("clip-path=\"url(#profile)\""));
    assert!(!call("TOP").status.success());
    assert_eq!(svg, fs::read_to_string(file).unwrap());
}
