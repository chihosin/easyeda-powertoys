use easyeda_powertoys_core::Project;
use serde_json::{Value, json};
use std::{
    fs,
    path::{Path, PathBuf},
    process::Command,
    sync::Barrier,
};
use tempfile::{TempDir, tempdir};

const NET: &str = r#"{"type":"NET","id":"[\"NET\",\"N\"]","ticket":123}||{ "other":[{"retLine":true},"⚡||☀",1.00e2], "\u0072etLine"  : true , "future":true }|"#;

fn sample() -> (TempDir, PathBuf, String) {
    let dir = tempdir().unwrap();
    let root = dir.path().join("input");
    fs::create_dir_all(root.join("empty")).unwrap();
    let manifest = root.join("demo.eprj3");
    fs::write(
        &manifest,
        json!({"profile":{
            "boards":{"b":{"uuid":"b","title":"Same"}},
            "pcbs":{"p":{"uuid":"p","board":"b"}}
        }})
        .to_string(),
    )
    .unwrap();
    fs::write(root.join("extra"), [0, 255]).unwrap();
    let raw = [
        "\u{feff}{\"type\":\"DOCHEAD\"}||{\"uuid\":\"f\",\"docType\":\"FOOTPRINT\"}|",
        r#"{"type":"NET","id":"[\"NET\",\"library\"]"}||{"retLine":true}|"#,
        r#"{"type":"DOCHEAD"}||{"uuid":"p","docType":"PCB"}|"#,
        r#"{"type":"COMPONENT","id":"a"}||{}|"#,
        r#"{"type":"COMPONENT","id":"b"}||{}|"#,
        r#"{"type":"ATTR","id":"a"}||{"key":"Footprint","parentId":"a","value":"f"}|"#,
        r#"{"type":"ATTR","id":"b"}||{"key":"Footprint","parentId":"b","value":"f"}|"#,
        r#"{"type":"NET","id":"[\"NET\",\"N\"]"}||{"retLine":true}|"#,
        r#"{"type":"NET","id":"[\"NET\",\"N\"]"}||"#,
        "",
        NET,
    ]
    .join("\r\n");
    fs::write(root.join("⚡.epcb2"), &raw).unwrap();
    (dir, manifest, raw)
}

fn digest(project: &Project) -> String {
    project.summary(None).unwrap().sha256
}

fn cli(manifest: &Path, digest: &str, state: &str, dest: Option<&Path>, code: i32) -> Value {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_easyeda-cruncher-cli"));
    cmd.env_clear()
        .env("PATH", "")
        .args(["native-display", "--path"])
        .arg(manifest)
        .args(["--net", "N", "--digest", digest, "--expected", state]);
    if let Some(target) = dest {
        cmd.arg("--apply").arg(target);
    }
    let out = cmd.output().unwrap();
    assert_eq!(out.status.code(), Some(code), "{out:?}");
    if code == 2 {
        assert!(out.stdout.is_empty());
        return Value::Null;
    }
    assert!(out.stderr.is_empty());
    serde_json::from_slice(&out.stdout).unwrap()
}

#[test]
fn toggle_and_restore_only_the_active_boolean() {
    let (dir, manifest, raw) = sample();
    let original = Project::read(&manifest).unwrap();
    let before = digest(&original);
    let out = dir.path().join("copy");
    let preview = cli(&manifest, &before, "on", None, 0);
    assert_eq!(
        preview,
        json!({"baseline":before,"actions":[{
        "path":"⚡.epcb2","document":"p","line":11,"type":"NET","id":"[\"NET\",\"N\"]",
        "field":"retLine","expected":true,"value":false}]})
    );
    assert_eq!(dir.path().read_dir().unwrap().count(), 1);
    let published = cli(&manifest, &before, "on", Some(&out), 0);
    let next = out.join("demo.eprj3");
    assert_eq!(
        published["manifest"],
        next.canonicalize().unwrap().to_str().unwrap()
    );
    assert_eq!(published["actions"], preview["actions"]);
    let patched = raw.replace(" : true ,", " : false ,");
    assert_ne!(raw, patched);
    assert_eq!(fs::read_to_string(out.join("⚡.epcb2")).unwrap(), patched);
    assert_eq!(fs::read(out.join("extra")).unwrap(), [0, 255]);
    assert!(out.join("empty").is_dir());
    let after = digest(&Project::read(&next).unwrap());
    assert_ne!(before, after);
    let restored = dir.path().join("restored");
    cli(&next, &after, "off", Some(&restored), 0);
    assert_eq!(
        digest(&Project::read(restored.join("demo.eprj3")).unwrap()),
        before
    );
    assert_eq!(digest(&Project::read(manifest).unwrap()), before);
}

#[test]
fn no_op_is_a_byte_exact_copy() {
    let (dir, manifest, _) = sample();
    let project = Project::read(manifest).unwrap();
    let old = digest(&project);
    let edit = project.edit_display("N", &old, true, true).unwrap();
    assert!(edit.updates().is_empty());
    assert_eq!(edit.preview(), json!({"baseline":old,"actions":[]}));
    let copy = edit.write_copy(dir.path().join("new")).unwrap();
    assert_eq!(digest(&Project::read(copy).unwrap()), old);
}

#[test]
fn reject_stale_values_shared_definitions_and_interrupted_input() {
    let (dir, manifest, _) = sample();
    let project = Project::read(&manifest).unwrap();
    let old = digest(&project);
    let dest = dir.path().join("out");
    for (digest, state) in [("old", "on"), (&old, "off")] {
        assert_eq!(
            cli(&manifest, digest, state, Some(&dest), 1)["error"]["code"],
            "INVALID_PROJECT"
        );
    }
    cli(&manifest, &old, "true", Some(&dest), 2);
    assert_eq!(project.summary(None).unwrap().users["f"].len(), 2);
    assert!(project.edit_display("library", &old, true, false).is_err());
    let edit = project.edit_display("N", &old, true, false).unwrap();
    fs::write(manifest.with_file_name("extra"), b"changed").unwrap();
    assert!(edit.write_copy(&dest).is_err());
    assert!(!dest.exists());
}

#[test]
fn reject_non_boolean_and_ambiguous_sources() {
    let (_dir, manifest, raw) = sample();
    for bad in [
        raw.replace(" : true ,", " : 1 ,"),
        raw.replace(" : true ,", " : null ,"),
        raw.replace(" : true ,", " : \"true\" ,"),
        format!("{raw}\n{NET}"),
        format!("{raw}\n{}", NET.replace(",\\\"N", ", \\\"N")),
    ] {
        fs::write(manifest.with_file_name("⚡.epcb2"), bad).unwrap();
        let project = Project::read(&manifest).unwrap();
        assert!(
            project
                .edit_display("N", &digest(&project), true, false)
                .is_err()
        );
    }
}

#[test]
fn competing_publishers_never_replace_an_existing_directory() {
    let (dir, manifest, _) = sample();
    let project = Project::read(&manifest).unwrap();
    let edit = project
        .edit_display("N", &digest(&project), true, false)
        .unwrap();
    let dest = dir.path().join("out");
    let gate = Barrier::new(2);
    let run = || {
        gate.wait();
        edit.write_copy(&dest).is_ok()
    };
    std::thread::scope(|scope| {
        let other = scope.spawn(run);
        assert_ne!(run(), other.join().unwrap());
    });
    assert_eq!(fs::read(dest.join("extra")).unwrap(), [0, 255]);
    assert!(edit.write_copy(&dest).is_err());
    let empty = dir.path().join("empty");
    fs::create_dir(&empty).unwrap();
    for path in [
        empty.clone(),
        manifest.with_file_name("nested"),
        dir.path().join("empty/../escape"),
    ] {
        assert!(edit.write_copy(path).is_err());
    }
    assert_eq!(empty.read_dir().unwrap().count(), 0);
    assert_eq!(dir.path().read_dir().unwrap().count(), 3);
}

#[cfg(unix)]
#[test]
fn reject_aliases_and_unsafe_member_names() {
    let (dir, manifest, _) = sample();
    let project = Project::read(&manifest).unwrap();
    let edit = project
        .edit_display("N", &digest(&project), true, false)
        .unwrap();
    let alias = dir.path().join("alias");
    std::os::unix::fs::symlink(dir.path(), &alias).unwrap();
    assert!(edit.write_copy(alias.join("dest")).is_err());
    assert!(!dir.path().join("dest").exists());
    let bad = manifest.with_file_name("bad\\name");
    fs::write(&bad, []).unwrap();
    assert!(Project::read(&manifest).is_err());
    fs::remove_file(&bad).unwrap();
    fs::hard_link(
        manifest.with_file_name("extra"),
        dir.path().join("external"),
    )
    .unwrap();
    assert!(Project::read(&manifest).is_err());
}
