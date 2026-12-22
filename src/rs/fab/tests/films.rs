use easyeda_powertoys_fab::{
    FabView, Item,
    films::{artwork_layers, write_excellon, write_gerber},
    paths::aperture,
};

fn board() -> FabView {
    let mut v = FabView::default();
    let circle = |d| aperture([1., 2.], d, d, 0., "ROUND", 0.).unwrap();
    let pad = Item {
        source: "U1/e1".into(),
        net: "V+5".into(),
        pin: "A".into(),
        paths: vec![circle(2.)],
        fill: true,
        kind: "pad_land",
        ..Item::default()
    };
    for k in ["TOP", "BOTTOM", "INNER_15", "INNER_16", "BOARD_OUTLINE"] {
        v.layers.insert(k.into(), vec![pad.clone()]);
    }
    v.layers.insert(
        "DRILLS".into(),
        vec![Item {
            plated: Some(false),
            paths: vec![circle(0.5)],
            ..Item::default()
        }],
    );
    v.layers.insert(
        "SLOTS".into(),
        vec![Item {
            plated: Some(true),
            paths: vec![aperture([1., 2.], 3., 1., 45., "SLOT", 0.).unwrap()],
            ..Item::default()
        }],
    );
    v.layers.get_mut("TOP").unwrap().push(Item {
        paths: vec![circle(8.), circle(4.)],
        fill: true,
        kind: "pour",
        ..Item::default()
    });
    v
}
#[test]
fn keys_arcs_polarity_and_attributes() {
    let v = board();
    assert!(artwork_layers(&v, &[1, 2]).is_err());
    let layers = artwork_layers(&v, &[1, 15, 16, 2]).unwrap();
    assert_eq!(layers[2].function, "Copper,L3,Inr");
    assert_eq!(layers[3].function, "Copper,L4,Bot");
    let x2 = write_gerber(&v, &layers[0], true, [1., 2.]).unwrap();
    for s in [
        "G02*",
        "%MOMM*%",
        "%TO.N,V+5*%",
        "%TO.P,U1,A*%",
        "%LPC*%",
        "X0Y4000000D02*",
    ] {
        assert!(x2.contains(s), "{s}")
    }
    assert!(x2.find("%LPC*%").unwrap() < x2.find("%TO.N,V+5*%").unwrap());
    let x1 = write_gerber(&v, &layers[0], false, [1., 2.]).unwrap();
    assert!(!x1.contains("%T"));
}
#[test]
fn angled_slot_keeps_plating_and_tool() {
    let mut v = board();
    let files = write_excellon(&v, [1., 2.]).unwrap();
    assert!(files["NPTH"].contains("C0.500000"));
    assert!(files["PTH"].contains("C1.000000"));
    assert!(files["PTH"].contains("G85"));
    v.layers.get_mut("SLOTS").unwrap()[0].plated = None;
    assert!(write_excellon(&v, [0., 0.]).is_err());
}
