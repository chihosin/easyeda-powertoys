"""Run the production bridge with native reads supplied at its boundary."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1]
BRIDGE = PACKAGE / "src" / "py" / "easyeda_powertoys" / "bridge" / "circuit.js"
FIXTURE = PACKAGE / "examples" / "led.json"
NODE = shutil.which("node")

# Native payloads below use the schema returned by the 4.1.126 desktop. They
# test preflight and the write budget without requiring a second live editor.
RUNNER = r"""
const fs = require("node:fs");
const [bridge, fixture, scenario] = process.argv.slice(1);
const spec = JSON.parse(fs.readFileSync(fixture));
const program = fs.readFileSync(bridge, "utf8");
const call = new (Object.getPrototypeOf(async function () {}).constructor)("eda", "__CLI__", program);
const target = {project: "project", board: "Board1", schematic: "schematic", page: "page", pcb: "pcb"};
const schematic = {uuid: target.schematic, name: "Schematic1", parentProjectUuid: target.project,
  parentBoardName: target.board, page: [{uuid: target.page, name: "P1", parentSchematicUuid: target.schematic}]};
const pcb = {uuid: target.pcb, parentProjectUuid: target.project, parentBoardName: target.board};
const board = {name: target.board, parentProjectUuid: target.project, schematic, pcb};
const pins = {
  J1: [["1", "1", -15, 10, "left"], ["2", "2", -15, 0, "left"], ["3", "3", -15, -10, "left"]],
  R1: [["1", "1", -20, 0, "left"], ["2", "2", 20, 0, "right"]],
  D1: [["1", "A", 20, 0, "right"], ["2", "K", -20, 0, "left"]],
};
const partFrom = (key, value) => spec.components.find(part => part[key] === value);
const shape = (part, key) => ({
  uuid: part[key],
  pins: pins[part.ref].map(([pinNumber, pinName, x, y, side]) => (
    {pinId: "p" + pinNumber, pinNumber, pinName, x, y, side})),
});
if (scenario === "pin_name") spec.components[2].pins["1"].name = "K";
if (scenario === "pin_crossing") {
  // J1.2 is at (545, 440). R1.2 is at (530, 440), with its labeled
  // stub extending to (565, 440). The line would pass through J1.2.
  spec.components[1].anchor = [510, 440];
}
let active;
let attempted = 0;
const pcbWithExtraPart = scenario === "extra_part";
const populated = ["stale_footprint", "model_lost", "wrong_value", "override"].includes(scenario);
const properties = {Manufacturer: "Example", Value: "10nF", "3D Model": "native-model",
  "3D Model Title": "0402", "3D Model Transform": "39,19,0,0,0,0,0,0,0"};
if (["override", "blank_override"].includes(scenario)) spec.components[0].property_overrides = {Value: "22nF"};
const unexpectedWrite = () => {
  attempted++;
  throw new Error("unexpected native write");
};
const types = {
  J1: {local: "j1-local", footprint: "j1-package", symbol: "j1-symbol"},
  R1: {local: "r1-local", footprint: "r1-package", symbol: "r1-symbol"},
  D1: {local: "d1-local", footprint: "d1-package", symbol: "d1-symbol"},
};
function props(part) {
  return {
    ...properties, Value: ["wrong_value", "override"].includes(scenario) && part.ref === "J1" ? "22nF" : "10nF",
    Designator: part.ref, "Supplier Part": part.lcsc, DeviceName: part.ref,
    "Convert to PCB": "yes", Device: types[part.ref].local, Symbol: types[part.ref].symbol,
    Footprint: types[part.ref].footprint, FootprintName: part.ref + " foo",
    "Unique ID": part.ref,
  };
}
const wires = spec.components.flatMap(part => shape(part, "symbol").pins.map(pin => {
  const [x, y] = [part.anchor[0] + pin.x, part.anchor[1] + pin.y];
  const id = part.ref + "-" + pin.pinNumber;
  return {id, net: part.pins[pin.pinNumber].net, line: [x, y, x + (pin.side === "left" ? -35 : 35), y]};
}));
const record = (type, id, data = {}) => JSON.stringify({type, id}) + "||" + JSON.stringify(data) + "|";
const eda = {
  sys_Environment: {isHalfOfflineMode: () => true},
  dmt_Project: {waitForReady: () => true, getCurrentProjectInfo: () => ({uuid: target.project})},
  dmt_Board: {getAllBoardsInfo: () => [board]},
  dmt_Schematic: {getAllSchematicsInfo: () => [schematic]},
  dmt_Pcb: {getAllPcbsInfo: () => [pcb]},
  dmt_EditorControl: {
    openDocument: uuid => uuid, waitForDocumentReady: () => true,
    activateDocument: uuid => Boolean(active = uuid),
  },
  dmt_SelectControl: {getCurrentDocumentInfo: () => ({uuid: active, parentProjectUuid: target.project})},
  lib_Device: {getByLcscIds: lcsc => {
    const part = partFrom("lcsc", lcsc);
    if (scenario === "missing" && part.ref === "D1") return [];
    return [{uuid: part.device, name: part.ref, libraryUuid: "native",
      symbol: {uuid: part.symbol, libraryUuid: "native"},
      footprint: {uuid: part.footprint, libraryUuid: "native"}, otherProperty: {...properties, "Supplier Part": lcsc}}];
  }},
  lib_Symbol: {getGeometry: (uuid, library) => {
    const part = library === "project"
      ? spec.components.find(part => types[part.ref].symbol === uuid)
      : partFrom("symbol", uuid);
    return shape(part, "symbol");
  }},
  lib_Footprint: {getGeometry: uuid => {
    const part = partFrom("footprint", uuid)
      ?? spec.components.find(part => types[part.ref].footprint === uuid);
    const pads = pins[part.ref].map(([number]) => ({padId: "pad" + number, padNumber: number}));
    if (scenario === "duplicate_pad" && part.ref === "D1") {
      pads.push({padId: "separate_thermal_pad", padNumber: "1"});
    }
    return {uuid, pads};
  }},
  sch_Document: {waitForAllDocsConsistent: () => ({ok: true}), save: unexpectedWrite},
  sch_PrimitiveComponent: {getAll: () => populated ? spec.components.map(part => ({
    getState_ComponentType: () => "part", getState_PrimitiveId: () => part.ref,
    getState_Designator: () => part.ref,
  })) : []},
  sch_PrimitiveWire: {getAll: () => populated ? wires.map(wire => ({
    getState_PrimitiveId: () => wire.id, getState_Net: () => wire.net, getState_Line: () => wire.line,
  })) : []},
  sch_Netlist: {getNetlist: () => JSON.stringify({
    projectId: target.project,
    components: populated ? Object.fromEntries(spec.components.map(part => [part.ref, {
      props: props(part),
      pinInfoMap: Object.fromEntries(Object.entries(part.pins).map(([number, pin]) => [number, {number, ...pin}])),
    }])) : {},
  })},
  sch_SourcePrimitiveComponent: {
    add: unexpectedWrite, get: ({primitiveId}) => {
      const part = partFrom("ref", primitiveId);
      return {ok: true, value: {x: part.anchor[0], y: part.anchor[1], rotation: 0, properties: props(part)}};
    },
  },
  sch_SourcePrimitiveWire: {add: unexpectedWrite},
  sch_SourcePin: {getGeometry: ({primitiveId}) => {
    const part = partFrom("ref", primitiveId);
    return {ok: true, value: shape(part, "symbol").pins.map(pin => ({
      ...pin, x: part.anchor[0] + pin.x, y: part.anchor[1] + pin.y,
    }))};
  }},
  sch_Drc: {check: () => []},
  sys_FileManager: {getDocumentSource: () => {
    const doc = '{"type":"DOCHEAD"}||' + JSON.stringify({uuid: active}) + '|';
    if (active === pcb.uuid && pcbWithExtraPart) {
      return doc + '\n{"type":"COMPONENT","id":"outside"}||{}|';
    }
    if (!populated) return doc;
    const components = spec.components.map(part => record("COMPONENT", part.ref));
    const lines = wires.flatMap(wire => [record("WIRE", wire.id), record("LINE", wire.id + "-line", {lineGroup: wire.id})]);
    const links = spec.components.flatMap(part => Object.entries(part.pins).map(([number, pin]) =>
      record("PAD_NET", JSON.stringify(["PAD_NET", part.ref, number, number]), {padNet: pin.net})));
    return [doc, ...components, ...(active === pcb.uuid ? links : lines)].join("\n");
  }},
  pcb_PrimitiveComponent: {
    getAllPinsByPrimitiveId: ref => Object.entries(partFrom("ref", ref).pins).map(([number, pin]) => ({
      getState_PrimitiveId: () => ref + number, getState_PadNumber: () => number,
      getState_ParentComponentPrimitiveId: () => ref, getState_Net: () => pin.net,
    })),
    getAll: () => pcbWithExtraPart ? [{getState_Designator: () => "X1"}] : populated
      ? spec.components.map(part => ({
        getState_Designator: () => part.ref, getState_PrimitiveId: () => part.ref,
        getState_UniqueId: () => part.ref, getState_SupplierId: () => part.lcsc,
        getState_Component: () => ({uuid: types[part.ref].local, libraryUuid: target.project}),
        getState_Footprint: () => ({
          uuid: scenario === "stale_footprint" && part.ref === "J1" ? "stale-j1" : types[part.ref].footprint,
          name: part.ref + " foo", libraryUuid: target.project,
        }),
      })) : [],
  },
  pcb_Net: {getAllNetsName: () => populated ? ["VCC", "LED_A", "GND"] : [], getNetlist: () => {
    const data = JSON.parse(eda.sch_Netlist.getNetlist());
    if (scenario === "model_lost") delete data.components.J1.props["3D Model"];
    return JSON.stringify(data);
  }},
  pcb_Document: {importChanges: unexpectedWrite},
};
const args = scenario === "inspect" ? {operation: "library", lcsc: spec.components[0].lcsc}
  : {operation: "build", target, spec};
call(eda, {args}).then(output => {
  console.log(JSON.stringify({output, attempted}));
});
"""


@pytest.mark.skipif(NODE is None, reason="Bridge unit tests require Node.js")
@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ("duplicate_pad", "PIN_PAD_AMBIGUOUS"),
        ("missing", "PART_NOT_FOUND"),
        ("pin_name", "PIN_NAME_MISMATCH"),
        ("pin_crossing", "WIRE_GEOMETRY_CONFLICT"),
        ("extra_part", "PCB_SCOPE_CONFLICT"),
        ("stale_footprint", "PCB_FOOTPRINT_CONFLICT"),
        ("wrong_value", "PROPERTY_CONFLICT"),
        ("blank_override", "PROPERTY_CONFLICT"),
        ("model_lost", "PROPERTY_CONFLICT"),
    ],
)
def test_preflight_stops_before_any_native_write(scenario, error):
    result = subprocess.run(
        [NODE, "-e", RUNNER, str(BRIDGE), str(FIXTURE), scenario],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    returned = json.loads(result.stdout)
    assert returned["attempted"] == 0
    assert returned["output"]["status"] == "failed"
    assert returned["output"]["error"]["code"] == error
    assert returned["output"]["writes"] == {
        "components": [],
        "wires": [],
        "imports": 0,
    }


@pytest.mark.skipif(NODE is None, reason="Bridge unit tests require Node.js")
@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ("loading", None),
        ("stalled", "OUT_OF_SCOPE_DOCUMENTS"),
        ("legacy_partial", "OUT_OF_SCOPE_DOCUMENTS"),
        ("duplicate", "OUT_OF_SCOPE_DOCUMENTS"),
        ("switched", "TARGET_MISMATCH"),
        ("online", "LOCAL_MODE_REQUIRED"),
    ],
)
def test_initialise_does_not_duplicate_a_loading_default_board(scenario, error):
    script = r"""
const [bridge,scenario]=process.argv.slice(1);
const code=require("node:fs").readFileSync(bridge,"utf8");
const call=new (Object.getPrototypeOf(async function () {}).constructor)("eda","__CLI__",code);
let writes=0, poll=0;
Date.now=()=>poll*5000;
const page={uuid:"page",parentSchematicUuid:"sch"};
const schematic={uuid:"sch",name:"main",page:[page],parentBoardName:"Board1",parentProjectUuid:"new"};
const pcb={uuid:"pcb",parentBoardName:"Board1",parentProjectUuid:"new"};
const board={name:"Board1",parentProjectUuid:"new",schematic,pcb};
const eda={
 sys_Environment:{isHalfOfflineMode:()=>!(poll && scenario==="online")},
 sys_Timer:{setTimeoutTimer:(_name,_delay,done)=>{poll++;setImmediate(done)}},
 dmt_Project:{getCurrentProjectInfo:()=>({uuid:poll && scenario==="switched"?"other":"new"}),waitForReady:()=>true},
 dmt_Board:{getAllBoardsInfo:()=>!poll||scenario==="stalled"?[]:scenario==="duplicate"?[board,board]:[board],
     createBoard:()=>{writes++;throw Error("unexpected write")}},
 dmt_Schematic:{getAllSchematicsInfo:()=>poll&&scenario!=="stalled"?[schematic]:[]},
 dmt_Pcb:{getAllPcbsInfo:()=>poll>=2&&scenario!=="stalled"&&scenario!=="legacy_partial"?[pcb]:[]},
 sch_SourceDocument:{waitForPersistReady:()=>({ok:true,value:{pendingDocs:[]}})}
};
call(eda,{args:{project:"new",operation:"initialise",autoBoard:scenario!=="legacy_partial"}}).then(value=>console.log(JSON.stringify({writes,poll,value})));
"""
    result = json.loads(
        subprocess.check_output([NODE, "-e", script, str(BRIDGE), scenario], timeout=8)
    )
    assert result["writes"] == 0
    if error is not None:
        assert result["value"]["status"] == "failed"
        assert result["value"]["error"]["code"] == error
    else:
        assert result["poll"] >= 2
        assert result["value"]["status"] == "created"
        assert result["value"]["target"]["pcb"] == "pcb"


@pytest.mark.skipif(NODE is None, reason="Bridge unit tests require Node.js")
def test_exact_device_includes_official_properties_and_model():
    result = subprocess.run(
        [NODE, "-e", RUNNER, str(BRIDGE), str(FIXTURE), "inspect"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    (item,) = json.loads(result.stdout)["output"]["matches"]
    assert item["properties"]["Manufacturer"] == "Example"
    assert item["properties"]["Value"] == "10nF"
    assert item["model_3d"] == {
        "uuid": "native-model",
        "title": "0402",
        "transform": "39,19,0,0,0,0,0,0,0",
    }


@pytest.mark.skipif(NODE is None, reason="Bridge unit tests require Node.js")
def test_circuit_preserves_an_explicit_override_and_identifies_missing_source_data():
    result = subprocess.run(
        [NODE, "-e", RUNNER, str(BRIDGE), str(FIXTURE), "override"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    response = json.loads(result.stdout)
    assert response["attempted"] == 0
    assert response["output"]["status"] == "already_matched", response
    observed = response["output"]["observed"]
    assert "Supplier" in observed["schematic"]["components"][0]["missing_source"]
    for side in ("schematic", "pcb"):
        assert observed[side]["components"][0]["properties"]["Value"] == "22nF"
