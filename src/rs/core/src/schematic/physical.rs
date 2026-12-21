use super::{Graph, PhysicalPad};
use crate::{Error::Invalid, Project, Result, project::pad_key};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};

/// Reconcile partitions by terminal identity. Renaming an entire network does
/// not change its partition. Report a split or merge independently of spelling.
pub(super) fn compare(p: &Project, graph: &mut Graph) -> Result<()> {
    let pcb = p.pcb_document(Some(&graph.board))?;
    graph.pcb = Some(pcb.document.uuid.clone());
    let attrs = pcb.attributes()?;
    let mut instances = BTreeMap::new();
    let mut ids = BTreeSet::new();
    let mut expected = BTreeMap::new();
    for component in pcb.of("COMPONENT")? {
        let owner = component.id()?;
        let uid = component.body["attrs"]["Unique ID"]
            .as_str()
            .filter(|s| !s.is_empty())
            .or_else(|| attrs.text(owner, "Unique ID").ok())
            .filter(|s| !s.is_empty())
            .ok_or_else(|| component.error("missing component identity"))?;
        if !ids.insert(uid.to_owned()) {
            return Err(component.error("duplicate component identity"));
        }
        instances.insert(owner.to_owned(), uid.to_owned());
        let lib = p.typed(attrs.text(owner, "Footprint")?, "FOOTPRINT")?;
        for pad in lib.of("PAD")? {
            let pin = pad.text("num")?;
            if !pin.is_empty() {
                expected.insert(
                    (owner.to_owned(), pin.to_owned(), pad.id()?.to_owned()),
                    pad.source,
                );
            }
        }
    }
    let mut physical = BTreeMap::<_, Vec<PhysicalPad>>::new();
    for row in pcb.of("PAD_NET")? {
        let [_, owner, pin, pad] = pad_key(&row.source)?;
        let net = row.text("padNet")?;
        if pin.is_empty() {
            if !net.is_empty() {
                return Err(row.error("unnumbered pad has net"));
            }
            continue;
        }
        let id = instances
            .get(&owner)
            .ok_or_else(|| row.error("unknown pad owner"))?;
        let definition = expected
            .remove(&(owner.clone(), pin.clone(), pad.clone()))
            .ok_or_else(|| row.error("missing or ambiguous pad"))?;
        physical
            .entry((id.clone(), pin))
            .or_default()
            .push(PhysicalPad {
                pad,
                net: net.into(),
                source: row.source,
                definition,
                r#ref: attrs.text(&owner, "Designator")?.into(),
            });
    }
    for ((owner, _, _), source) in expected {
        graph
            .diagnostics
            .push(json!({"code":"MISSING_PAD_NET","source":source,"instance":owner}));
    }
    let mut assigned = BTreeMap::new();
    for group in &mut graph.groups {
        let mut nets = BTreeSet::new();
        for pin in &mut group.pins {
            let key = (pin.component.clone(), pin.pin.clone());
            pin.pads = physical.remove(&key).unwrap_or_default();
            if pin.pads.is_empty() {
                graph
                    .diagnostics
                    .push(json!({"code":"MISSING_PAD","pin":key,"source":pin.owner}));
            }
            for pad in &pin.pads {
                if pad.r#ref != pin.r#ref || pad.net.is_empty() != pin.nc {
                    graph
                        .diagnostics
                        .push(json!({"code":"PAD_MISMATCH","pin":key,"source":pad.source}));
                }
                if !pad.net.is_empty() {
                    nets.insert(pad.net.clone());
                }
            }
        }
        for net in &nets {
            let source = &group.pins[0].owner;
            let other = assigned.insert(net.clone(), source.clone());
            if nets.len() > 1 || other.is_some() {
                graph.diagnostics.push(json!({"code":"WRONG_NET","net":net,"names":group.names,"source":source,"other":other}));
            }
        }
        group.pcb_names = Some(nets.into_iter().collect());
    }
    for (key, pads) in physical {
        graph
            .diagnostics
            .push(json!({"code":"MISSING_PIN","pin":key,"source":pads[0].source}));
    }
    if graph.groups.is_empty() && !ids.is_empty() {
        return Err(Invalid("Empty schematic has a populated PCB".into()));
    }
    Ok(())
}
