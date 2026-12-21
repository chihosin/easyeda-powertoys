use serde_json::{Value, json};
use std::{
    fs,
    path::Path,
    process::{Command, Output},
};
use tempfile::{TempDir, tempdir};

fn call(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_easyeda-cruncher-cli"))
        .env_clear()
        .env("PATH", "")
        .args(args)
        .output()
        .unwrap()
}

fn query(root: &Path, args: &[&str], status: i32) -> Value {
    let file = root.join("demo.eprj3");
    let mut argv = vec!["native-index", "--path", file.to_str().unwrap()];
    argv.extend(args);
    let out = call(&argv);
    assert_eq!(out.status.code(), Some(status), "{out:?}");
    assert!(out.stderr.is_empty(), "{out:?}");
    let value: Value = serde_json::from_slice(&out.stdout).unwrap();
    if status == 1 {
        assert!(!value["error"]["message"].as_str().unwrap().is_empty());
    }
    value
}

fn folder() -> TempDir {
    let dir = tempdir().unwrap();
    let profile = json!({"boards":{"z":{"uuid":"z","title":"Same"},"a":{"uuid":"a","title":"Same"}},
        "pcbs":{"x":{"uuid":"x","board":"z"},"y":{"uuid":"y","board":"a"}}});
    fs::write(
        dir.path().join("demo.eprj3"),
        json!({"profile":profile}).to_string(),
    )
    .unwrap();
    for uid in ["x", "y"] {
        let text = [
            "\u{feff}{\"type\":\"DOCHEAD\"}||{\"docType\":\"PCB\",\"uuid\":\"UID\"}|",
            r#"{"type":"FUTURE","id":"c||d"}||{"unknown":"⚡||☀"}|"#,
            r#"{"type":"FUTURE","id":"c||d"}||"#,
            r#"{"type":"LINE","id":"1"}||{"netName":"N"}|"#,
            r#"{"type":"LINE","id":"1"}||{"netName":"N"}|"#,
            r#"{"type":"NET","id":"[\"NET\",\"N\"]"}||{"retLine":true,"future":[1,null]}|"#,
        ]
        .join("\r\n")
        .replace("UID", uid);
        fs::write(dir.path().join(format!("{uid}.epcb2")), text).unwrap();
    }
    dir
}

#[test]
fn stored_query_and_errors() {
    let d = folder();
    let root = d.path();
    let s = query(root, &[], 0);
    assert_eq!(s["boards"][0]["uuid"], "z");
    assert_eq!(s["duplicates"][0]["line"], 5);
    assert_eq!(
        s["documents"][0]["records"],
        json!({"DOCHEAD":1,"LINE":2,"NET":1})
    );
    assert_eq!(query(root, &["--board", "z"], 0)["selected"], "z");
    let net = query(root, &["--board", "a", "--net", "N"], 0);
    assert_eq!(net["source"]["document"], "y");
    assert_eq!(net["source"]["line"], 6);
    assert_eq!(net["settings"]["future"], json!([1, null]));
    assert_eq!(net["copper"].as_array().unwrap().len(), 2);
    for args in [
        &["--net", "N"][..],
        &["--board", "Same"],
        &["--board", "a", "--net", "missing"],
    ] {
        assert_eq!(query(root, args, 1)["error"]["code"], "INVALID_PROJECT");
    }
    fs::remove_file(root.join("x.epcb2")).unwrap();
    assert_eq!(query(root, &[], 1)["error"]["code"], "INVALID_PROJECT");
    fs::remove_file(root.join("demo.eprj3")).unwrap();
    assert_eq!(query(root, &[], 1)["error"]["code"], "FILESYSTEM_ERROR");
}

#[test]
fn command_contract() {
    for arg in ["version", "--version", "-V"] {
        let out = call(&[arg]);
        assert!(out.status.success());
        assert!(
            String::from_utf8(out.stdout)
                .unwrap()
                .contains(env!("CARGO_PKG_VERSION"))
        );
    }
    let info: Value = serde_json::from_slice(&call(&["--build-info"]).stdout).unwrap();
    assert_eq!(info["index_contract"], 1);
    assert_eq!(call(&["native-index"]).status.code(), Some(2));
}

#[test]
fn invalid_records_and_references() {
    let d = folder();
    let root = d.path();
    let file = root.join("x.epcb2");
    let original = fs::read_to_string(&file).unwrap();
    for bad in [
        r#"{"type":"X"}||{"nested":[{"x":1,"x":2}]}|"#,
        r#"{"type":"X"}||{"v":1e999}|"#,
        r#"{"type":"PAD_NET","id":"[\"PAD_NET\",\"lost\",\"1\",\"a\"]"}||{"padNet":"N"}|"#,
        r#"{"type":"DOCHEAD"}||{"uuid":"x"}|"#,
        r#"{"type":"X"}||"#,
        r#"{"type":"META"}||{"board":"a"}|"#,
    ] {
        fs::write(&file, format!("{original}\n{bad}")).unwrap();
        assert_eq!(query(root, &[], 1)["error"]["code"], "INVALID_PROJECT");
    }
}

#[cfg(unix)]
#[test]
fn reject_links() {
    let d = folder();
    let root = d.path();
    std::os::unix::fs::symlink(root.join("x.epcb2"), root.join("link")).unwrap();
    assert_eq!(query(root, &[], 1)["error"]["code"], "INVALID_PROJECT");
}

#[test]
fn versioned_library_copies_preserve_each_save_stamp() {
    let tmp = folder();
    let path = tmp.path();
    let a = [r#"{"type":"DOCHEAD","ticket":1}||{"docType":"FOOTPRINT","uuid":"lib","version":"23","updateTime":8}|"#,
             r#"{"type":"META","ticket":7,"id":"META"}||{"title":"lib"}|"#].join("\n");
    let b = a
        .replace("ticket\":1", "ticket\":4")
        .replace("updateTime\":8", "updateTime\":9");
    fs::write(path.join("first.esch2"), &a).unwrap();
    let second = path.join("second.esch2");
    fs::write(&second, &b).unwrap();
    query(path, &[], 0);
    assert_eq!(fs::read_to_string(&second).unwrap(), b);
    for bad in [
        b.replace("23", "24"),
        b.replace("title\":\"lib", "title\":\"wrong"),
        b.replace("ticket\":7", "ticket\":8"),
        b.replace("\"uuid\"", "\"unknown\":0,\"uuid\""),
    ] {
        fs::write(&second, bad).unwrap();
        assert!(
            query(path, &[], 1)["error"]["message"]
                .as_str()
                .unwrap()
                .contains("Conflicting definition")
        );
    }
}
