use serde_json::{Value, json};
use std::{fs, path::Path, process::Command};
use tempfile::tempdir;

fn seed(source: &Path) {
    fs::create_dir(source).unwrap();
    fs::write(source.join("board.eprj3"),json!({"profile":{"boards":{"B":{"uuid":"B","title":"board"}},"pcbs":{"P":{"uuid":"P","board":"B"}}}}).to_string()).unwrap();
    let mut rows = String::new();
    let mut add = |key: &str, id: &str, data: Value| {
        rows.push_str(&format!("{}||{data}|\n", json!({"type":key,"id":id})));
    };
    add("DOCHEAD", "H", json!({"docType":"PCB","uuid":"P"}));
    add("CANVAS", "CANVAS", json!({"originX":0,"originY":0}));
    add("D3_ATTRIBUTE", "D3_ATTRIBUTE", json!({"boardColor":"blue"}));
    for (n, t) in [
        (1, "TOP"),
        (2, "BOTTOM"),
        (3, "SILK"),
        (4, "SILK"),
        (5, "MASK"),
        (6, "MASK"),
        (11, "OUTLINE"),
    ] {
        add(
            "LAYER",
            &json!(["LAYER", n]).to_string(),
            json!({"use":true,"locked":false,"layerType":t,"layerName":t}),
        );
    }
    add(
        "POLY",
        "edge",
        json!({"layerId":11,"width":1,"path":["R",0,0,500,300,0,0]}),
    );
    add(
        "COMPONENT",
        "C",
        json!({"x":100,"y":-60,"angle":37,"layerId":2,"locked":false}),
    );
    add(
        "ATTR",
        "a",
        json!({"parentId":"C","key":"Footprint","value":"F"}),
    );
    add(
        "ATTR",
        "b",
        json!({"parentId":"C","key":"Designator","value":"R8"}),
    );
    add(
        "NET",
        &json!(["NET", "n"]).to_string(),
        json!({"retLine":true}),
    );
    for (id, pin) in [("p", "1"), ("q", "2")] {
        add(
            "PAD_NET",
            &json!(["PAD_NET", "C", pin, id]).to_string(),
            json!({"padNet":"n"}),
        );
    }
    add("DOCHEAD", "F", json!({"docType":"FOOTPRINT","uuid":"F"}));
    add("META", "m", json!({"title":"R"}));
    for (id, pin, x) in [("p", "1", 10), ("q", "2", -10)] {
        add(
            "PAD",
            id,
            json!({"layerId":1,"centerX":x,"centerY":0,"num":pin,"padAngle":0,"plated":false,"hole":null,"specialPad":[],"defaultPad":{"padType":"RECT","width":9,"height":11}}),
        );
    }
    fs::write(source.join("board.epcb2"), rows).unwrap();
}

#[test]
fn sides_variants_and_cache() {
    let temp = tempdir().unwrap();
    let root = temp.path();
    seed(&root.join("source"));
    let call = |dest: &str, args: &[&str], status: i32| {
        let result = Command::new(env!("CARGO_BIN_EXE_easyeda-cruncher-cli"))
            .current_dir(root)
            .args(["toon", "source/board.eprj3", "-o", dest, "--assembly"])
            .args(args)
            .env("PATH", "")
            .output()
            .unwrap();
        assert_eq!(
            result.status.code(),
            Some(status),
            "{} {}",
            String::from_utf8_lossy(&result.stdout),
            String::from_utf8_lossy(&result.stderr)
        );
        if status == 0 {
            let report: Value = serde_json::from_slice(&result.stdout).unwrap();
            assert_eq!(
                report,
                serde_json::from_slice::<Value>(
                    &fs::read(root.join(dest).join("manifest.json")).unwrap()
                )
                .unwrap()
            );
            report["runs"][0]["cache"].clone()
        } else {
            Value::Null
        }
    };
    let cold = call("cold", &[], 0);
    assert_ne!(cold[0]["key"], cold[1]["key"]);
    assert_eq!(cold[0]["status"], "miss");
    let bottom = fs::read_to_string(root.join("cold/views/bottom.svg")).unwrap();
    assert!(
        bottom.contains("data-label=\"R8\"")
            && bottom.contains("#1D4F91")
            && bottom.contains("matrix(-1")
    );
    let hot = call("hot", &["--side", "bottom"], 0);
    assert_eq!(hot[0]["status"], "hit");
    assert_eq!(hot[0]["key"], cold[0]["key"]);
    assert_eq!(
        bottom,
        fs::read_to_string(root.join("hot/views/bottom.svg")).unwrap()
    );
    assert_ne!(
        cold[0]["key"],
        call("font", &["--font", "Newstroke Mono"], 0)[0]["key"]
    );
    fs::write(
        root.join("pilot.json"),
        r#"{"name":"pilot","parts":{"R8":{"fit":"dnp"}}}"#,
    )
    .unwrap();
    assert_ne!(
        cold[0]["key"],
        call("alt", &["--variant", "pilot.json"], 0)[0]["key"]
    );
    assert!(
        !fs::read_to_string(root.join("alt/pilot/views/bottom.svg"))
            .unwrap()
            .contains("data-label=\"R8\"")
    );
    call(
        "bad",
        &["--theme", "white", "--soldermask-color", "auto"],
        2,
    );
    call("bad", &["--workers", "65"], 2);
    call("bad", &["--footprint", "R8", "--side", "top"], 1);
    call("bad", &["--cache-dir", "source/cache"], 1);
    call("bad", &["--require-models"], 1);
    assert!(!root.join("bad").exists());
    assert!(!root.join("source/cache").exists());
    call("cold", &[], 1);
    assert_eq!(
        bottom,
        fs::read_to_string(root.join("cold/views/bottom.svg")).unwrap()
    );
}
