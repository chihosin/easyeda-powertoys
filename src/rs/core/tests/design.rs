//! Small synthetic Pro streams, independent of desktop fixtures.
use easyeda_powertoys_core::{
    Project,
    pcb::{MIL, Pose},
};
use serde_json::{Value, json};
use std::{fs, path::Path};
use tempfile::tempdir;

#[derive(Default)]
struct Rows(String);
impl Rows {
    fn add(&mut self, kind: &str, id: &str, data: Value) {
        self.0
            .push_str(&format!("{}||{data}|\r\n", json!({"type":kind,"id":id})));
    }
    fn doc(&mut self, kind: &str, id: &str) {
        self.add("DOCHEAD", "head", json!({"docType":kind,"uuid":id}));
    }
    fn attr(&mut self, owner: &str, key: &str, v: &str) {
        self.add(
            "ATTR",
            &format!("{owner}:{key}"),
            json!({"parentId":owner,"key":key,"value":v}),
        );
    }
    fn symbol(&mut self, id: &str, kind: i32) {
        self.doc("SYMBOL", id);
        self.add("META", "META", json!({"docType":kind}));
        self.add("PART", "1", json!({}));
        self.add("PIN", "p", json!({"partId":"1","x":0,"y":0}));
        self.attr("p", "Pin Name", "PORT");
        self.attr("p", "Pin Number", "1");
    }
    fn component(&mut self, id: &str, sym: &str, x: i32) {
        self.add(
            "COMPONENT",
            id,
            json!({"partId":"1","x":x,"y":0,"rotation":0,"isMirror":false}),
        );
        self.attr(id, "Symbol", sym);
    }
    fn wire(&mut self, id: &str, label: &str, x: i32) {
        self.add("WIRE", id, json!({}));
        self.add(
            "LINE",
            id,
            json!({"startX":x,"startY":0,"endX":x+5,"endY":0,"lineGroup":id}),
        );
        self.attr(id, "NET", label);
    }
    fn save(&self, dir: &Path, name: &str) {
        fs::write(dir.join(name), &self.0).unwrap()
    }
}

fn circuit(dir: &Path, fault: &str) -> Project {
    let manifest = dir.join("case.eprj3");
    fs::write(&manifest,json!({"profile":{
        "boards":{"B":{"uuid":"B","title":"Board"}},
        "schematics":{"S":{"uuid":"S","board":"B"}},
        "sheets":{"top":{"uuid":"top","schematic_uuid":"S"},"child":{"uuid":"child","schematic_uuid":"S"}},
        "pcbs":{"pcb":{"uuid":"pcb","board":"B"}}
    }}).to_string()).unwrap();
    let mut rows = Rows::default();
    rows.doc("SCH", "S");
    rows.doc("CONFIG", "settings");
    rows.add("UNIVERSAL", "prefs", json!({"wireMultipleNet":true}));
    rows.doc("SCH_PAGE", "top");
    rows.add(
        "BUS",
        "bus",
        json!({"busEntry":{"e":{"pointX":0,"pointY":1,"rotation":0,"order":1}}}),
    );
    rows.add(
        "LINE",
        "bus-line",
        json!({"startX":0,"startY":0,"endX":100,"endY":0,"lineGroup":"bus"}),
    );
    rows.attr("bus", "NET", "D[1:0]");
    for (i, name) in ["A", "B"].iter().enumerate() {
        let x = 100 * i as i32;
        rows.component(name, "block", x);
        rows.wire(name, name, x);
    }
    rows.doc("SCH_PAGE", "child");
    rows.component("port", "input", 0);
    rows.attr("port", "Name", "PORT");
    rows.component("r", "part", 5);
    rows.attr("r", "Designator", "R1");
    if fault != "open" {
        rows.wire("w", "DATA", 0);
    }
    if fault == "nc" {
        rows.attr("r-p", "NO_CONNECT", "yes")
    }
    if fault == "lost" {
        rows.add("WIRE", "unused", json!({}));
    }
    rows.component("ground", "flag", 50);
    rows.attr("ground", "Name", "GND");
    rows.component("c", "part", 50);
    rows.attr("c", "Designator", "C1");
    rows.symbol("input", 19);
    rows.symbol("part", 2);
    rows.symbol("block", 17);
    rows.symbol("flag", 18);
    rows.save(dir, "pages.esch2");
    let mut instances = Rows::default();
    let mut pcb = Rows::default();
    pcb.doc("PCB", "pcb");
    for id in ["A", "B"] {
        let block = if id == "B" && fault == "orphan" {
            "X"
        } else {
            id
        };
        instances.doc("INSTANCE", &format!("S_$top~{block}_$child"));
        for (key, reference) in [("r", "R1"), ("c", "C1")] {
            let owner = format!("{id}-{key}");
            let uid = if fault == "repeat" && key == "r" {
                "same"
            } else {
                &owner
            };
            instances.attr(key, "Unique ID", uid);
            pcb.add("COMPONENT", &owner, json!({"attrs":{"Unique ID":uid}}));
            pcb.attr(&owner, "Footprint", "fp");
            pcb.attr(&owner, "Designator", reference);
            for pad in ["a", "b"] {
                let net = if key == "c" || (fault == "short" && id == "B" && pad == "b") {
                    "GND"
                } else {
                    id
                };
                pcb.add(
                    "PAD_NET",
                    &json!(["PAD_NET", owner, "1", pad]).to_string(),
                    json!({"padNet":net}),
                );
            }
        }
    }
    pcb.doc("FOOTPRINT", "fp");
    for pad in ["a", "b"] {
        pcb.add("PAD", pad, json!({"num":"1"}));
    }
    pcb.save(dir, "board.epcb2");
    instances.save(dir, "instances.eins");
    Project::read(manifest).unwrap()
}

#[test]
fn two_occurrences_keep_local_labels_and_share_global_ground() {
    let dir = tempdir().unwrap();
    let graph = circuit(dir.path(), "").schematic(None).unwrap();
    assert_eq!(
        graph.instances,
        ["S_$top", "S_$top~A_$child", "S_$top~B_$child"]
    );
    assert_eq!(graph.buses[0]["members"], json!(["D1", "D0"]));
    let groups = graph.checked_groups().unwrap();
    assert_eq!(groups.len(), 3);
    let local: Vec<_> = groups
        .iter()
        .filter(|g| g.names.iter().any(|s| s == "DATA"))
        .collect();
    assert_eq!(local.len(), 2);
    assert_eq!(local[0].names, ["A", "DATA", "PORT"]);
    assert_eq!(local[1].names, ["B", "DATA", "PORT"]);
    assert_eq!(local[0].pins[0].pads.len(), 2);
    assert_ne!(local[0].pins[0].instance, local[1].pins[0].instance);
    assert_eq!(
        groups
            .iter()
            .find(|g| g.names == ["GND"])
            .unwrap()
            .pins
            .len(),
        2
    );
}

#[test]
fn broken_groups_are_located_and_cannot_be_certified() {
    for (fault, code) in [
        ("open", "MISSING_WIRE"),
        ("short", "WRONG_NET"),
        ("nc", "NC_CONNECTED"),
    ] {
        let dir = tempdir().unwrap();
        let graph = circuit(dir.path(), fault).schematic(None).unwrap();
        assert!(graph.checked_groups().is_err());
        assert!(
            graph
                .diagnostics
                .iter()
                .any(|d| d["code"] == code && d["source"]["line"].as_u64().is_some()),
            "{fault}"
        );
    }
    for fault in ["lost", "repeat", "orphan"] {
        let dir = tempdir().unwrap();
        assert!(
            circuit(dir.path(), fault).schematic(None).is_err(),
            "{fault}"
        );
    }
}

fn board(dir: &Path, order: Value, lock: bool) -> Project {
    let manifest = dir.join("case.eprj3");
    fs::write(&manifest,json!({"profile":{"boards":{"B":{"uuid":"B","title":"Board"}},"pcbs":{"P":{"uuid":"P","board":"B"}}}}).to_string()).unwrap();
    let mut rows = Rows::default();
    rows.doc("FOOTPRINT", "f");
    rows.add("PAD","pin",json!({"num":"1","centerX":-10,"centerY":30,"layerId":12,"padAngle":0,"plated":true,
        "hole":{"holeType":"SLOT","width":4,"height":10},"padOffsetX":0,"padOffsetY":0,"relativeAngle":0}));
    rows.doc("PCB", "P");
    rows.add("CANVAS", "canvas", json!({"originX":125,"originY":-300}));
    for layer in 1..=4 {
        rows.add(
            "LAYER",
            &json!(["LAYER", layer]).to_string(),
            json!({"layerName":"Layer","layerType":"TEST","use":true,"locked":false}),
        );
    }
    rows.add(
        "COMPONENT",
        "u",
        json!({"x":-50,"y":80,"layerId":2,"angle":90,"locked":lock}),
    );
    rows.attr("u", "Footprint", "f");
    rows.add("ATTR","name",json!({"parentId":"u","key":"Designator","value":"U1","layerId":4,"angle":90,"x":10,"y":20,"valueVisible":true,"mirror":true,"locked":false}));
    rows.add(
        "PAD_NET",
        &json!(["PAD_NET", "u", "1", "pin"]).to_string(),
        json!({"padNet":"P"}),
    );
    for (n, len, y) in [("P", 100, 0), ("N", 105, 10)] {
        rows.add(
            "NET",
            &json!(["NET", n]).to_string(),
            json!({"differentialName":"usb","isPositiveNet":n=="P","equalLengthGroupName":"bus"}),
        );
        rows.add(
            "LINE",
            n,
            json!({"startX":0,"startY":y,"endX":len,"endY":y,"width":6,"layerId":1,"netName":n}),
        );
    }
    rows.add("REGION", "zone", json!({"layerId":1}));
    for (kind, name, context) in [
        (
            "DIFFER_ENTAIL",
            "pair",
            json!({"unit":"mm","differPairLenTolerMax":2,"stroWidth":{"content":[{"layerId":1,"stroMin":4,"stroDef":6,"stroMax":20}]},"spacing":{"content":[{"layerId":1,"spacMin":6,"spacDef":7}]}}),
        ),
        (
            "NET_LENGTH_TOLERANCE",
            "match",
            json!({"unit":"mm","netLengthTolerance":10}),
        ),
        ("OTHER", "regular", json!({"unit":"mm"})),
        ("OTHER", "special", json!({"unit":"mm"})),
        ("UNRECOGNIZED", "not-accepted", json!({"unit":"mm"})),
    ] {
        rows.add(
            "RULE",
            &json!(["RULE", kind, name]).to_string(),
            json!({"ruleContext":context,"ruleState":if name=="special"{"NORMAL"}else{"DEFAULT"}}),
        );
    }
    rows.add(
        "NET_CLASS",
        &json!(["NET_CLASS", "usb"]).to_string(),
        json!({"nets":["P","N"]}),
    );
    for (key, rank, value) in [
        (json!(["REGION", "zone"]), order, json!({"OTHER":"special"})),
        (
            json!(["NET_TO_NET", "N", "P"]),
            json!(3),
            json!({"OTHER":"regular"}),
        ),
        (
            json!(json!(["NET_CLASS", "usb"]).to_string()),
            json!(1),
            json!({"NET_LENGTH_TOLERANCE":["match","P"]}),
        ),
    ] {
        rows.add(
            "RULE_SELECTOR",
            &json!(["RULE_SELECTOR", key]).to_string(),
            json!({"ruleOrder":rank,"ruleKeyValue":value}),
        );
    }
    rows.save(dir, "board.epcb2");
    Project::read(manifest).unwrap()
}

fn near(a: f64, b: f64) {
    assert!((a - b).abs() < 1e-10, "{a} vs {b}")
}

#[test]
fn negative_origin_bottom_slot_and_guarded_silk() {
    let dir = tempdir().unwrap();
    let pcb = board(dir.path(), json!(1), false).pcb(None).unwrap();
    let part = pcb.select("u1").unwrap();
    let p = pcb.pads(Some("U1"), Some("P"), Some(1)).unwrap()[0];
    near(p.x_mm, -0.508);
    near(p.y_mm, -1.778);
    let bounds = p.hole.as_ref().unwrap().bounds_mm;
    for (a, b) in bounds.into_iter().zip([-0.635, -1.8288, -0.381, -1.7272]) {
        near(a, b)
    }
    assert_eq!(
        part.pose.flipped().flipped().world(-10., 30.),
        part.pose.world(-10., 30.)
    );
    assert!(Pose::new(f64::NAN, 0., 0., 1).is_err());
    assert!(pcb.pads(None, Some("missing"), None).is_err());
    let row = pcb
        .preview_silk("U1", &pcb.sha256, [MIL, -MIL], None)
        .unwrap();
    assert_eq!(row.body["mirror"], true);
    near(row.body["x"].as_f64().unwrap(), 11.);
    assert_eq!(part.properties["Designator"].body["x"], 10);
    assert!(pcb.preview_silk("U1", "stale", [0., 0.], None).is_err());
    let locked = board(dir.path(), json!(1), true).pcb(None).unwrap();
    assert!(
        locked
            .preview_silk("U1", &locked.sha256, [0., 0.], None)
            .is_err()
    );
}
#[test]
fn selector_precedence_and_missing_evidence() {
    for (order, winner) in [
        (json!(2), Some("special")),
        (json!(4), Some("regular")),
        (json!(3), None),
        (Value::Null, None),
    ] {
        let dir = tempdir().unwrap();
        let p = board(dir.path(), order, false);
        let report = p.rules(None, Some("P"), Some("N"), &["zone"]).unwrap();
        assert_eq!(
            report.effective.get("OTHER").map(|r| r.rule.as_str()),
            winner
        );
        assert!(!report.effective.contains_key("UNRECOGNIZED"));
        assert!(!report.unresolved.is_empty());
        assert_eq!(
            report.effective["NET_LENGTH_TOLERANCE"].target.as_deref(),
            Some("P")
        );
        assert_eq!(report.pairs["usb"]["length"]["status"], "outside");
        assert_eq!(report.equal_length["bus"]["status"], "within");
        let gap = &report.pairs["usb"]["parallel_straights_mm"][0];
        near(gap["gap"].as_f64().unwrap(), 4. * MIL);
        assert_eq!(gap["status"], "below");
        assert!(p.rules(None, Some("N"), Some("N"), &[]).is_err());
        assert!(p.rules(None, Some("P"), None, &["elsewhere"]).is_err());
    }
}

#[test]
fn shared_native_block_uses_document_ownership_and_preserves_original_ids() {
    let dir = tempdir().unwrap();
    let file = dir.path().join("design.eprj3");
    fs::write(&file,json!({"profile":{
        "boards":{"A":{"uuid":"A","title":"Same"},"B":{"uuid":"B","title":"Same"}},
        "schematics":{"S":{"uuid":"S","board":"A"},"T":{"uuid":"T","board":"B"}},
        "sheets":{"top":{"uuid":"top","schematic_uuid":"S"},"inner":{"uuid":"inner","schematic_uuid":"T"}}
    }}).to_string()).unwrap();
    let mut rows = Rows::default();
    rows.doc("SCH", "S");
    rows.doc("SCH_PAGE", "top");
    for (id, reference, x) in [("z", "U1", 0), ("a", "U2", 50)] {
        rows.component(id, "block", x);
        rows.attr(id, "Designator", reference);
    }
    rows.save(dir.path(), "root.esch2");
    let mut template = Rows::default();
    template.doc("SCH", "T");
    template.symbol("block", 17);
    template.save(dir.path(), "template.ecfg");
    let mut child = Rows::default();
    child.doc("SCH_PAGE", "inner");
    child.component("led", "part", 0);
    child.attr("led", "Designator", "D1");
    child.attr("led", "Unique ID", "source");
    child.wire("wire", "VCC", 0);
    child.symbol("part", 2);
    child.save(dir.path(), "child.esch2");
    let project = Project::read(&file).unwrap();
    assert!(project.schematic_only(None).is_err());
    let graph = project.schematic_only(Some("A")).unwrap();
    assert_eq!(
        graph.instances,
        ["S_$top", "S_$top~z_$inner", "S_$top~a_$inner"]
    );
    let groups = graph.checked_groups().unwrap();
    assert_eq!(groups.len(), 2);
    let pin = &groups[0].pins[0];
    assert_eq!(pin.component, "S_$top~a_$inner/source");
    assert_eq!(pin.r#ref, "D1$U2");
    assert_eq!(pin.binding.as_ref().unwrap().source_uid, "source");
    assert_eq!(groups[1].pins[0].r#ref, "D1$U1");
    assert_eq!(
        project.schematic_only(Some("B")).unwrap().groups[0].pins[0].r#ref,
        "D1"
    );
    rows.wire("bad", "connected", 0);
    rows.save(dir.path(), "root.esch2");
    assert!(
        Project::read(&file)
            .unwrap()
            .schematic_only(Some("A"))
            .is_err()
    );
}

#[test]
fn manifest_settings_must_agree_with_the_configuration_document() {
    let tmp = tempdir().unwrap();
    let dir = tmp.path();
    circuit(dir, "");
    let f = dir.join("case.eprj3");
    let mut saved: Value = serde_json::from_slice(&fs::read(&f).unwrap()).unwrap();
    saved["config"] = json!({"settings":{"UNIVERSAL":{"dataType":"UNIVERSAL","data":{"netLabelCrossPageConnection":true}}}});
    fs::write(&f, saved.to_string()).unwrap();
    let graph = Project::read(&f).unwrap().schematic(None).unwrap();
    assert_eq!(graph.settings["netLabelCrossPageConnection"], true);
    assert_eq!(graph.settings["wireMultipleNet"], true);
    for invalid in [json!(false), json!(1)] {
        saved["config"]["settings"]["UNIVERSAL"]["data"]["wireMultipleNet"] = invalid;
        fs::write(&f, saved.to_string()).unwrap();
        assert!(Project::read(&f).unwrap().schematic(None).is_err());
    }
}
