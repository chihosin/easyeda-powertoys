// Run with the native invoke CLI in an existing session focused on the target PCB.
const {project, board, pcb, operation = "capture"} = __CLI__.args;
if ([project, board, pcb].some(value => typeof value !== "string" || !value)) {
    throw Error("Expected project UUID, Board name, and PCB UUID.");
}

async function assertTarget() {
    const at = await eda.dmt_Pcb.getCurrentPcbInfo();
    const owner = await eda.dmt_Board.getCurrentBoardInfo();
    if (at?.uuid !== pcb || at.parentProjectUuid !== project ||
        owner?.name !== board || owner.parentProjectUuid !== project || owner.pcb?.uuid !== pcb) {
        throw Error("The selected native PCB is not the focused document.");
    }
}

function state(item, fields) {
    return Object.fromEntries(fields.map(field => [field, item[`getState_${field}`]() ?? null]));
}

await assertTarget();
if (operation === "gerber") {
    const file = await eda.pcb_ManufactureData.getGerberFile("A2 native drill oracle", false, "mm",
        {integerNumber: 4, decimalNumber: 5}, {
            metallicDrillingInformation: true, nonMetallicDrillingInformation: true,
            drillTable: false, flyingProbeTestingFile: false,
        });
    if (!file?.size) throw Error("EasyEDA did not return a Gerber archive.");
    const base64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(Error("The native archive could not be read."));
        reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
        reader.readAsDataURL(file);
    });
    await assertTarget();
    return {base64};
}
if (operation !== "capture") throw Error(`Unknown native read operation ${operation}.`);

const components = [];
const owners = new Map();
for (const item of await eda.pcb_PrimitiveComponent.getAll()) {
    const component = state(item, ["PrimitiveId", "Designator", "Footprint", "Layer", "X", "Y", "Rotation", "PrimitiveLock"]);
    components.push(component);
    for (const pad of await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(component.PrimitiveId)) {
        const id = pad.getState_PrimitiveId();
        if (owners.has(id)) throw Error(`Pad ${id} has multiple owners.`);
        owners.set(id, component.Designator);
    }
}
const pads = (await eda.pcb_PrimitivePad.getAll()).map(item => ({
    ...state(item, ["PrimitiveId", "PadNumber", "Net", "Layer", "X", "Y", "Rotation", "Pad", "Hole",
        "HoleOffsetX", "HoleOffsetY", "HoleRotation", "Metallization", "PrimitiveLock"]),
    owner: owners.get(item.getState_PrimitiveId()) ?? null,
}));
if (owners.size !== pads.filter(pad => pad.owner !== null).length) {
    throw Error("The component pins and board pad enumeration disagree.");
}
await assertTarget();

const stackup = await eda.pcb_Layer.getStackup();
if (!Array.isArray(stackup?.layers)) throw Error("The native layer stackup is unavailable.");
const copperLayers = new Set(stackup.layers.filter(layer => layer.kind === "copper").map(layer => layer.layerId));
const identity = ["PrimitiveId", "Layer", "Net", "LineWidth", "PrimitiveLock"];
const ends = ["StartX", "StartY", "EndX", "EndY"];
const lines = (await eda.pcb_PrimitiveLine.getAll()).map(item => ({kind: "line", ...state(item, [...identity, ...ends])}));
const arcs = (await eda.pcb_PrimitiveArc.getAll()).map(item => ({kind: "arc", ...state(item, [...identity, ...ends, "ArcAngle"])}));
const polylines = (await eda.pcb_PrimitivePolyline.getAll()).map(item => ({
    kind: "polyline", ...state(item, identity), Path: item.getState_Polygon().getSource(),
}));
const fills = (await eda.pcb_PrimitiveFill.getAll()).map(item => ({
    kind: "fill", ...state(item, identity), Path: item.getState_ComplexPolygon().getSource(),
}));
const vias = (await eda.pcb_PrimitiveVia.getAll()).map(item => ({
    kind: "via",
    ...state(item, ["PrimitiveId", "Net", "X", "Y", "ViaType", "Diameter", "HoleDiameter", "DesignRuleBlindViaName", "PrimitiveLock"]),
}));

const origin = await eda.pcb_Document.getCanvasOrigin();
const drc = await eda.pcb_Drc.checkDetailed({includeGroups: true});
if (!drc || !["passed", "failed"].includes(drc.state) || drc.failedItems !== 0 ||
    !Array.isArray(drc.violations) || drc.totalCount !== drc.violations.length || !Array.isArray(drc.groups)) {
    throw Error("Native DRC did not return a complete result.");
}
await assertTarget();
const payload = {
    target: {project, board, pcb}, origin, stackup, components, pads,
    outline: [...lines, ...arcs, ...polylines].filter(item => item.Layer === 11),
    copper: [...lines, ...arcs, ...polylines, ...fills].filter(item => copperLayers.has(item.Layer)),
    vias, multilayer_fills: fills.filter(item => item.Layer === 12), drc,
};
// Avoid splitting a UTF-8 character when the native CLI chunks a large reply.
return {payload: JSON.stringify(payload).replace(/[\u0080-\uffff]/g, char =>
    "\\u" + char.charCodeAt(0).toString(16).padStart(4, "0"))};
