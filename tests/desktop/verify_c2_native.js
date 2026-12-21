// Independent C2 witness using only documented vendor calls within a disposable session.
const args = __CLI__.args;
const projectApi = eda.dmt_Project;
const editor = eda.dmt_EditorControl;
const doc = eda.pcb_Document;
const deadline = Date.now() + 12000;
let project;
do {
    project = await projectApi.getCurrentProjectInfo();
    if (project?.uuid && await projectApi.waitForReady(project.uuid, 12000)) break;
    await new Promise(resolve => eda.sys_Timer.setTimeoutTimer("verify-c2-project-ready", 100, resolve));
} while (Date.now() < deadline);
if (!project?.uuid || !await projectApi.waitForReady(project.uuid, 1000)) throw Error("Local project was not ready.");
const matches = (await eda.dmt_Board.getAllBoardsInfo()).filter(item =>
    item.name === args.board && item.pcb?.uuid === args.pcb && item.parentProjectUuid === project?.uuid);
if (matches.length !== 1) throw Error("The locally reopened project does not own the specified PCB.");
const tab = await editor.openDocument(args.pcb);
if (!tab || !await editor.activateDocument(tab) || !await editor.waitForDocumentReady(tab))
    throw Error("The native PCB tab did not become ready.");
const target = {project: project.uuid, board: args.board, pcb: args.pcb};

async function assertTarget() {
    const current = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    const board = await eda.dmt_Board.getCurrentBoardInfo();
    if (current?.documentType !== 3 || current.uuid !== args.pcb || current.tabId !== tab ||
        current.parentProjectUuid !== project.uuid || board?.name !== args.board ||
        board.parentProjectUuid !== project.uuid || board.pcb?.uuid !== args.pcb) {
        throw Error("Native C2 target changed.");
    }
}

function read(item, fields) {
    return Object.fromEntries(fields.map(key => [key, item[`getState_${key}`]() ?? null]));
}

function payload(value) {
    return {payload:JSON.stringify(value).replace(/[\u0080-\uffff]/g,c =>
        "\\u" + c.charCodeAt(0).toString(16).padStart(4,"0"))};
}

function complexPaths(item) {
    const native = typeof item.getSourceStrictComplex === "function"
        ? item.getSourceStrictComplex() : item.getSource();
    if (!Array.isArray(native) || !native.length) throw Error("Native polygon source is empty.");
    return Array.isArray(native[0]) ? native : [native];
}

async function ratlines() {
    const lines = [], cursors = new Set(), pages = [];
    for (let cursor;;) {
        const result = await doc.getRatlines({limit:1, ...(cursor ? {cursor}: {})});
        if (!Array.isArray(result?.items) || typeof result.hasMore !== "boolean" ||
            (result.total !== undefined && (!Number.isInteger(result.total) || result.total < 0)) ||
            (pages.length && pages[0].total !== (result.total ?? null))) {
            throw Error("Did not receive a complete native ratline page.");
        }
        pages.push({received:result.items.length,total:result.total ?? null,hasMore:result.hasMore});
        lines.push(...result.items);
        if (!result.hasMore) break;
        cursor = result.nextCursor;
        if (!cursor || cursors.has(cursor) || !result.items.length) throw Error("Ratline cursor stalled.");
        cursors.add(cursor);
    }
    if ((pages[0].total !== null && lines.length !== pages[0].total) ||
        new Set(lines.map(item=>item.primitiveId)).size !== lines.length) {
        throw Error("Native ratline pages did not match their announced count.");
    }
    return {lines, pages};
}

await assertTarget();
if (args.operation === "edit_width") {
    const api = eda.pcb_PrimitiveLine;
    const line = await api.get(args.track);
    const old = line && read(line, ["PrimitiveId","Net","LineWidth","PrimitiveLock"]);
    if (
        !old || old.Net !== args.net || old.LineWidth !== args.expected_width ||
        typeof args.width !== "number" || !Number.isFinite(args.width) ||
        args.width <= 0 || args.width === old.LineWidth ||
        (old.PrimitiveLock !== false && args.allow_locked !== true)
    ) throw Error("Native track identity, old state or edit scope is unexpected.");
    if (!await api.modify(args.track, {lineWidth:args.width})) throw Error("Cannot modify the chosen track.");
    const current = await api.get(args.track);
    if (!current || current.getState_LineWidth() !== args.width) throw Error("Track width readback differs.");
    await assertTarget();
    if (!await doc.save()) throw Error("Native PCB save rejected.");
    return payload({target, old, observed:read(current, ["PrimitiveId","Net","Layer","LineWidth","PrimitiveLock"])});
}
if (args.operation !== "capture") throw Error("Unknown oracle operation.");

if (!await doc.startCalculatingRatline() || await doc.getCalculatingRatlineStatus() !== "active")
    throw Error("Native flyline calculation is unavailable.");
const startRatlines = await ratlines();
const components = [], owners = new Map();
for (const row of await eda.pcb_PrimitiveComponent.getAll()) {
    const component = read(row, ["PrimitiveId","Designator","Footprint","X","Y","Rotation","Layer","PrimitiveLock"]);
    components.push(component);
    for (const pin of await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(component.PrimitiveId)) {
        const id = pin.getState_PrimitiveId();
        if (!id || owners.has(id)) throw Error(`Invalid or duplicate component pin ${id}.`);
        owners.set(id,component.Designator);
    }
}
const allPads = await eda.pcb_PrimitivePad.getAll();
if (allPads.length !== owners.size || allPads.some(row=>!owners.has(row.getState_PrimitiveId())))
    throw Error("Board pad and owner enumeration disagree.");
const pads = allPads.map(pad=>({ref:owners.get(pad.getState_PrimitiveId()), ...read(pad, [
    "PrimitiveId","PadNumber","Net","X","Y","Rotation","Layer","Hole","Metallization",
])}));
const layerStack = await eda.pcb_Layer.getStackup();
if (!Array.isArray(layerStack?.layers)) throw Error("The native board stack is unavailable.");
const conductive = new Set(layerStack.layers.filter(row=>row.kind==="copper").map(row=>row.layerId));
const lineFields = ["PrimitiveId","Net","Layer","LineWidth","PrimitiveLock","StartX","StartY","EndX","EndY"];
const linePrimitives = await eda.pcb_PrimitiveLine.getAll();
const lines = [];
for (const row of linePrimitives) {
    if (!conductive.has(row.getState_Layer())) continue;
    lines.push({
        ...read(row,lineFields),
        adjacent:(await row.getAdjacentPrimitives()).map(item=>item.getState_PrimitiveId()).sort(),
    });
}
const copperExtra = {};
const polygons = await eda.pcb_PrimitivePolyline.getAll();
const fills = await eda.pcb_PrimitiveFill.getAll();
for (const [kind, rows] of Object.entries({arc:await eda.pcb_PrimitiveArc.getAll(),polygon:polygons,fill:fills})) {
    copperExtra[kind] = rows.filter(row=>conductive.has(row.getState_Layer())).map(row=>row.getState_PrimitiveId());
}
const vias = (await eda.pcb_PrimitiveVia.getAll()).map(row=>read(row,[
    "PrimitiveId","Net","X","Y","ViaType","Diameter","HoleDiameter","DesignRuleBlindViaName","PrimitiveLock",
]));
const nonPlated = fills.filter(row=>row.getState_Layer()===12).map(row=>({
    ...read(row,["PrimitiveId","Layer","Net","LineWidth","PrimitiveLock"]),
    geometry:complexPaths(row.getState_ComplexPolygon()),
}));
const outline = polygons.filter(row=>row.getState_Layer()===11).map(row=>({
    ...read(row,["PrimitiveId","Layer","LineWidth","PrimitiveLock"]),
    geometry:row.getState_Polygon().getSource(),
}));
const regions = (await eda.pcb_PrimitiveRegion.getAll()).map(row=>({
    ...read(row,["PrimitiveId","Layer","RegionName","RuleType","LineWidth","PrimitiveLock"]),
    geometry:complexPaths(row.getState_ComplexPolygon()),
}));
const pours = (await eda.pcb_PrimitivePour.getAll()).map(row=>({
    ...read(row,["PrimitiveId","Layer","Net","PourName","LineWidth","PrimitiveLock"]),
    geometry:complexPaths(row.getState_ComplexPolygon()),
}));
const filled = (await eda.pcb_PrimitivePoured.getAll()).map(row=>({
    parent:row.getState_PourPrimitiveId(),
    layer:row.getState_Layer(),
    shapes:row.getState_PourFills().map(shape=>({
        id:shape.id, width:shape.lineWidth, filled:shape.fill, geometry:complexPaths(shape.path),
    })),
}));
const details = await eda.pcb_Drc.checkDetailed({includeGroups:true});
if (!["passed","failed"].includes(details?.state) || details.failedItems !== 0 ||
    !Array.isArray(details.groups) || !Array.isArray(details.violations) ||
    details.totalCount !== details.violations.length) throw Error("Native DRC did not complete.");
const finalRatlines = await ratlines();
const ordered = rows => rows.map(row=>JSON.stringify(row)).sort().join("\n");
if (ordered(startRatlines.lines) !== ordered(finalRatlines.lines))
    throw Error("Native ratline results changed during the read.");
await assertTarget();
return payload({
    target, runtime:eda.sys_Environment.getEditorCurrentVersion(), layerStack,
    origin:await doc.getCanvasOrigin(), components, pads, lines, vias, copperExtra,
    outline, nonPlated, regions, pours, filled, ratlines:finalRatlines, drc:details,
});
