use easyeda_powertoys_core::Project;
use serde_json::{Value, json};
use std::fs;

fn board(fault: &str) -> Project {
    let root = tempfile::tempdir().unwrap();
    let manifest = root.path().join("demo.eprj3");
    fs::write(&manifest,json!({"profile":{"boards":{"B":{"uuid":"B","title":"Board"}},"pcbs":{"P":{"uuid":"P","board":"B"}}}}).to_string()).unwrap();
    let mut rows = String::new();
    let mut add = |kind: &str, id: &str, body: Value| {
        rows.push_str(&format!("{}||{body}|\n", json!({"type":kind,"id":id})));
    };
    add("DOCHEAD", "head", json!({"uuid":"P","docType":"PCB"}));
    for (index, (id, kind)) in [
        (1, "TOP"),
        (361, "SUBSTRATE"),
        (15, "PLANE"),
        (362, "SUBSTRATE"),
        (16, "SIGNAL"),
        (363, "SUBSTRATE"),
        (2, "BOTTOM"),
    ]
    .into_iter()
    .enumerate()
    {
        add(
            "LAYER",
            &json!(["LAYER", id]).to_string(),
            json!({"layerType":kind,"layerName":kind,"use":kind!="SUBSTRATE","locked":false}),
        );
        if fault == "missing" && id == 362 {
            continue;
        }
        add(
            "LAYER_PHYS",
            &json!(["LAYER_PHYS", id]).to_string(),
            json!({"zIndex":if fault=="reversed" && id==1{81}else if fault=="tie" && id==15{1}else{index},"thickness":if kind=="SUBSTRATE"{10}else{1}}),
        );
    }
    add(
        "POLY",
        "outline",
        json!({"layerId":11,"path":["R",0,0,500,500,0,10]}),
    );
    add(
        "LINE",
        "inner",
        json!({"netName":"N","layerId":16,"width":8,"startX":10,"endX":400,"startY":-200,"endY":-200}),
    );
    if fault == "drilled" {
        add(
            "PAD",
            "hole",
            json!({"layerId":12,"netName":"","plated":false,"centerX":200,"centerY":-200,"padAngle":0,"relativeAngle":0,"padOffsetX":0,"padOffsetY":0,"hole":{"holeType":"ROUND","width":32,"height":32}}),
        );
    }
    add(
        "VIA",
        "v",
        json!({"netName":"N","centerX":10,"centerY":-200,"holeDiameter":4,"viaDiameter":10,"viaType":"NORMAL","endLayer":if fault=="span"{16}else{2},"unusedInnerLayers":[15]}),
    );
    fs::write(root.path().join("b.epcb2"), rows).unwrap();
    Project::read(manifest).unwrap()
}
#[test]
fn ordered_copper_and_dielectrics() {
    let project = board("");
    let stack = project.stackup(Some("B"), None).unwrap();
    assert_eq!(stack.layers(), [1, 15, 16, 2]);
    assert_eq!(stack.span(15, 2).unwrap(), [15, 16, 2]);
    assert!(stack.span(2, 1).is_err());
    assert!((stack.separation(2, 1).unwrap() - 33. * 0.0254).abs() < 1e-12);
    assert!(project.stackup(Some("other"), None).is_err());
    for fault in ["missing", "reversed", "tie"] {
        assert!(board(fault).stackup(None, None).is_err());
    }
    assert!(board("span").pcb(None).is_err());
}

#[cfg(feature = "copper")]
#[test]
fn plated_span_npth_and_reference_split() {
    use easyeda_powertoys_core::copper::{CopperBoard, Feature, Kind};
    use geos::{Geom, Geometry};
    let project = board("");
    let b = project.copper(None, None).unwrap();
    assert!(b.audit().unwrap().disconnected.is_empty());
    assert!(b.metal(15, None).unwrap().is_empty().unwrap());
    assert_eq!(
        board("drilled")
            .copper(None, None)
            .unwrap()
            .audit()
            .unwrap()
            .disconnected["N"]
            .len(),
        2
    );
    let shape = |a, b| Geometry::create_rectangle(a, -1., b, 1.).unwrap();
    let plane = |a, b| Feature {
        name: "plane".into(),
        net: "GND".into(),
        kind: Kind::Pour,
        layer: 15,
        shape: shape(a, b),
    };
    let parts = vec![
        plane(-1., 4.),
        plane(6., 11.),
        Feature {
            name: "line".into(),
            net: "N".into(),
            layer: 1,
            kind: Kind::Trace,
            shape: Geometry::create_rectangle(0., -0.1, 10., 0.1).unwrap(),
        },
    ];
    let split = CopperBoard::drill(b.stack, shape(-1., 11.), vec![], parts).unwrap();
    assert!((split.reference_gap(1, 15, "GND").unwrap().area().unwrap() - 0.4).abs() < 1e-12);
    let audit = split.audit().unwrap();
    assert_eq!(audit.disconnected["GND"].len(), 2);
    assert_eq!(audit.isolated_fills.len(), 2);
}
