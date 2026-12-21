use serde_json::{Value, json};
use std::{fs, process::Command};

#[test]
fn bottom_center_and_conflicts() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path().join("src");
    fs::create_dir(&root).unwrap();
    let manifest = root.join("seed.eprj3");
    fs::write(&manifest,json!({"profile":{"boards":{"B":{"uuid":"B","title":"Test"}},"pcbs":{"P":{"uuid":"P","board":"B"}}}}).to_string()).unwrap();
    let mut data = String::new();
    let mut row = |kind: &str, id: &str, body: Value| {
        let mut header = json!({"type":kind});
        if !id.is_empty() {
            header["id"] = json!(id);
        }
        data.push_str(&format!("{header}||{body}|\n"));
    };
    row("DOCHEAD", "", json!({"uuid":"P","docType":"PCB"}));
    row("CANVAS", "", json!({"originX":10,"originY":0}));
    row(
        "COMPONENT",
        "c",
        json!({"layerId":2,"x":20,"y":5,"angle":-90,"locked":false}),
    );
    for key in ["Designator", "Footprint", "Supplier Part"] {
        let value = match key {
            "Designator" => "U1",
            "Footprint" => "F",
            _ => "C123",
        };
        row("ATTR", key, json!({"parentId":"c","key":key,"value":value}));
    }
    row(
        "PAD_NET",
        r#"["PAD_NET","c","1","p"]"#,
        json!({"padNet":""}),
    );
    row("DOCHEAD", "", json!({"uuid":"F","docType":"FOOTPRINT"}));
    row("META", "", json!({"title":"Offset"}));
    row(
        "PAD",
        "p",
        json!({"layerId":1,"centerX":2,"centerY":1,"padAngle":0,"plated":true,"num":"1"}),
    );
    fs::write(root.join("test.epcb2"), data).unwrap();
    let run = |cmd: &str, args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_easyeda-cruncher-cli"))
            .current_dir(temp.path())
            .arg(cmd)
            .arg("--path")
            .arg(&manifest)
            .args(args)
            .output()
            .unwrap()
    };
    let first = run("jlc", &["-o", "out"]);
    assert!(first.status.success(), "{first:?}");
    let cpl = temp.path().join("out/seed_cpl.csv");
    let text = fs::read_to_string(&cpl).unwrap();
    assert!(text.contains("U1,Bottom,0.2286,0.0762,270"));
    assert!(
        fs::read_to_string(temp.path().join("out/seed_bom.csv"))
            .unwrap()
            .contains("C123")
    );
    assert!(!run("jlc", &["-o", "out"]).status.success());
    assert_eq!(fs::read_to_string(cpl).unwrap(), text);
    let result = run("pnp", &["-o", "p", "--format", "json", "--units", "mils"]);
    assert!(result.status.success(), "{result:?}");
    let rows: Value =
        serde_json::from_slice(&fs::read(temp.path().join("p/seed_pnp.json")).unwrap()).unwrap();
    assert_eq!(rows[0]["Ref X"], 10.);
    assert_eq!(rows[0]["Mid X"], 9.);
    fs::write(
        temp.path().join("bad.json"),
        r#"{"name":"A","parts":{"U1":{"fit":"smt","fit":"dnp"}}}"#,
    )
    .unwrap();
    for args in [
        vec!["--plan", "bad.json"],
        vec!["--units", "mils"],
        vec!["--variant", "absent"],
    ] {
        let output = run("jlc", &[&["-o", "bad"][..], &args].concat());
        assert_eq!(output.status.code(), Some(1));
        assert!(!temp.path().join("bad").exists());
    }
}

#[test]
fn schematic_bom_includes_pinless_components() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path().join("src");
    fs::create_dir(&root).unwrap();
    let manifest = root.join("seed.eprj3");
    fs::write(&manifest,json!({"profile":{"boards":{"B":{"uuid":"B","title":"Test"}},"schematics":{"S":{"uuid":"S","board":"B"}},"sheets":{"P":{"uuid":"P","schematic_uuid":"S"}}}}).to_string()).unwrap();
    fs::write(
        root.join("test.esch2"),
        r#"{"type":"DOCHEAD"}||{"docType":"SCH","uuid":"S"}|
{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"P"}|
{"type":"COMPONENT","id":"d"}||{"attrs":{"Unique ID":"X"},"partId":"1"}|
{"type":"ATTR","id":"s"}||{"parentId":"d","key":"Symbol","value":"sym"}|
{"type":"ATTR","id":"r"}||{"parentId":"d","key":"Designator","value":"D1"}|
{"type":"ATTR","id":"f"}||{"parentId":"d","key":"Footprint","value":"fp"}|
{"type":"DOCHEAD"}||{"docType":"SYMBOL","uuid":"sym"}|
{"type":"META"}||{"docType":2}|
{"type":"PART","id":"1"}||{}|
{"type":"DOCHEAD"}||{"docType":"FOOTPRINT","uuid":"fp"}|
{"type":"META"}||{"title":"Test"}|
{"type":"PAD","id":"a"}||{"num":"1","layerId":1}|"#,
    )
    .unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_easyeda-cruncher-cli"))
        .current_dir(temp.path())
        .arg("bom")
        .arg(&manifest)
        .args(["--source", "schematic", "--format", "json", "-o", "out"])
        .output()
        .unwrap();
    assert!(output.status.success(), "{output:?}");
    let rows: Value =
        serde_json::from_slice(&fs::read(temp.path().join("out/seed_bom.json")).unwrap()).unwrap();
    assert_eq!(rows[0]["Designator"], "D1");
    assert_eq!(rows[0]["Fit"], "smt");
}
