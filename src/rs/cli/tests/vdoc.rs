use serde_json::{Value, json};
use std::{fs, process::Command};

#[test]
fn preview_one_embedded_footprint() {
    let tmp = tempfile::tempdir().unwrap();
    let root = tmp.path().join("input");
    fs::create_dir(&root).unwrap();
    fs::write(root.join("seed.eprj3"),json!({"profile":{"boards":{"B":{"uuid":"B","title":"Test"}},"pcbs":{"P":{"uuid":"P","board":"B"}}}}).to_string()).unwrap();
    let mut rows = String::new();
    let mut add = |kind: &str, id: &str, body: Value| {
        rows.push_str(&format!("{}||{body}|\n", json!({"type":kind,"id":id})));
    };
    add("DOCHEAD", "H", json!({"docType":"PCB","uuid":"P"}));
    add("CANVAS", "CANVAS", json!({"originX":0,"originY":0}));
    for n in [1, 2, 9, 10, 11] {
        add(
            "LAYER",
            &json!(["LAYER", n]).to_string(),
            json!({"use":true,"locked":false,"layerType":"test","layerName":"L"}),
        );
    }
    add(
        "POLY",
        "edge",
        json!({"layerId":11,"width":1,"path":["R",0,0,300,100,0,0]}),
    );
    add(
        "COMPONENT",
        "c",
        json!({"x":100,"y":-60,"angle":37,"layerId":2,"locked":false}),
    );
    add(
        "ATTR",
        "a",
        json!({"parentId":"c","key":"Footprint","value":"F"}),
    );
    add(
        "ATTR",
        "b",
        json!({"parentId":"c","key":"Designator","value":"R8"}),
    );
    for (id, pin) in [("p", "1"), ("q", "2")] {
        add(
            "PAD_NET",
            &json!(["PAD_NET", "c", pin, id]).to_string(),
            json!({"padNet":""}),
        );
    }
    add("DOCHEAD", "F", json!({"docType":"FOOTPRINT","uuid":"F"}));
    add("META", "M", json!({"title":"R0603"}));
    for (id, pin, x) in [("p", "1", 10), ("q", "2", -10)] {
        add(
            "PAD",
            id,
            json!({"layerId":1,"num":pin,"padAngle":0,"centerX":x,"centerY":0,"plated":false,"hole":null,"specialPad":[],"defaultPad":{"padType":"RECT","width":9,"height":11}}),
        );
    }
    fs::write(root.join("a.epcb2"), &rows).unwrap();
    fs::write(
        root.join("vdoc.jsonc"),
        r#"{"layers":["DIODES_BOTTOM","PIN1_BOTTOM"]}"#,
    )
    .unwrap();
    let call = |pin: &str| {
        Command::new(env!("CARGO_BIN_EXE_easyeda-cruncher-cli"))
            .current_dir(&root)
            .env("PATH", "")
            .args([
                "virtual-doc",
                "--doc",
                "a",
                "--filter",
                "R*0?",
                "--json",
                "--dry-run",
                "--ref",
                "D1",
                "--anode-pad",
                "1",
                "--pin1-pad",
                pin,
                "-o",
                "preview",
            ])
            .output()
            .unwrap()
    };
    let out = call("2");
    assert!(out.status.success(), "{out:?}");
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(
        report["sources"],
        json!({"DIODES_BOTTOM":["R8"],"PIN1_BOTTOM":["R8/q"]})
    );
    assert_eq!(report["dry_run"], true);
    assert_eq!(call("3").status.code(), Some(1));
    assert!(!root.join("preview").exists());
    assert_eq!(fs::read_to_string(root.join("a.epcb2")).unwrap(), rows);
}
