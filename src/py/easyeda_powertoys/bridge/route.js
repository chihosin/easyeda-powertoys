// Operations run only on the local project copy created for this routing job.
const args = __CLI__.args;
const {project, board, pcb} = args;
const editor = eda.dmt_EditorControl;
const document = eda.pcb_Document;
if (!project || !board || !pcb || !await eda.dmt_Project.waitForReady(project)) {
    throw Error("PROJECT_NOT_READY: Expected a ready local routing project.");
}
const owner = await eda.dmt_Board.getBoardInfo(board);
if (owner?.parentProjectUuid !== project || owner.pcb?.uuid !== pcb) {
    throw Error("TARGET_MISMATCH: Board does not own the requested PCB.");
}
const tab = await editor.openDocument(pcb);
if (!tab || !await editor.activateDocument(tab) || !await editor.waitForDocumentReady(tab)) {
    throw Error("DOCUMENT_NOT_READY: Cannot open the selected PCB.");
}
async function assertFocus() {
    const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    if (doc?.uuid !== pcb || doc.parentProjectUuid !== project || doc.tabId !== tab) {
        throw Error("TARGET_MISMATCH: The selected routing PCB changed.");
    }
}
await assertFocus();

if (args.operation === "export") {
    const file = await eda.pcb_ManufactureData.getDsnFile("board");
    if (!file?.size) throw Error("EMPTY_DSN: Native DSN export is empty.");
    const url = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(Error("DSN file read failed."));
        reader.readAsDataURL(file);
    });
    await assertFocus();
    return {dsn_base64: url.slice(url.indexOf(",") + 1)};
}
if (args.operation === "import") {
    const bytes = Uint8Array.from(atob(args.ses_base64), c => c.charCodeAt(0));
    if (!bytes.length) throw Error("Empty SES file.");
    const ses = new File([bytes], "candidate.ses", {type: "text/plain"});
    if (!await document.importAutoRouteSesFile(ses)) throw Error("Native SES import failed.");
    await assertFocus();
    const repouredLayers = [];
    const pours = await eda.pcb_PrimitivePour.getAll();
    const layers = new Set(pours.map(pour => pour.getState_Layer()));
    for (const layer of layers) {
        const filled = await eda.pcb_PrimitivePour.rebuildCopperRegionsByLayer(layer);
        if (!Array.isArray(filled) || !filled.length) throw Error(`Native copper repour failed on layer ${layer}.`);
        repouredLayers.push(layer);
        await assertFocus();
    }
    if (!await document.save()) throw Error("Native PCB save failed.");
    return {imported: true, saved: true, repoured_layers: repouredLayers};
}
if (args.operation !== "observe") throw Error("Unknown routing operation.");

function states(object, fields) {
    return Object.fromEntries(fields.map(field => [field, object["getState_" + field]()]));
}
function paths(shape) {
    const raw = shape.getSourceStrictComplex?.() ?? shape.getSource();
    if (!Array.isArray(raw)) throw Error("Expected native polygon coordinates.");
    return Array.isArray(raw[0]) ? raw : [raw];
}
async function ratlines() {
    if (!await document.startCalculatingRatline()) throw Error("Ratline calculation unavailable.");
    const seen = new Set(), items = [];
    let cursor, total;
    do {
        await assertFocus();
        const page = await document.getRatlines({cursor, limit: 200});
        if (!Array.isArray(page?.items) || typeof page.hasMore !== "boolean") throw Error("Incomplete ratline page.");
        if (page.total !== undefined && (!Number.isInteger(page.total) || page.total < 0)) throw Error("Invalid ratline total.");
        if (page.total !== undefined && total !== undefined && total !== page.total) throw Error("Ratline total changed.");
        if (page.items.some(row => !row || ["primitiveId", "net", "startId", "endId"].some(
            key => typeof row[key] !== "string" || !row[key]))) throw Error("Incomplete ratline row.");
        total = page.total ?? total;
        items.push(...page.items);
        if (!page.hasMore) break;
        cursor = page.nextCursor;
        if (typeof cursor !== "string" || !cursor || seen.has(cursor) || !page.items.length) throw Error("Invalid ratline cursor.");
        seen.add(cursor);
    } while (true);
    if ((total !== undefined && total !== items.length) ||
        new Set(items.map(r => r.primitiveId)).size !== items.length) throw Error("Incomplete ratline results.");
    return items;
}

const stackup = await eda.pcb_Layer.getStackup();
const lines = (await eda.pcb_PrimitiveLine.getAll()).map(p => states(p,
    ["PrimitiveId","Net","Layer","StartX","StartY","EndX","EndY","LineWidth","PrimitiveLock"]));
const vias = (await eda.pcb_PrimitiveVia.getAll()).map(p => states(p,
    ["PrimitiveId","Net","X","Y","ViaType","Diameter","HoleDiameter","DesignRuleBlindViaName","PrimitiveLock"]));
const pads = (await eda.pcb_PrimitivePad.getAll()).map(p => states(p,
    ["PrimitiveId","PadNumber","Net","X","Y","Layer","Rotation","Pad","Hole","Metallization","PrimitiveLock"]));
const components = (await eda.pcb_PrimitiveComponent.getAll()).map(p => states(p,
    ["PrimitiveId","Designator","Footprint","Layer","Rotation","X","Y","PrimitiveLock"]));
const polylines = await eda.pcb_PrimitivePolyline.getAll();
const outline = polylines.filter(p => p.getState_Layer() === 11).map(p => ({
    ...states(p, ["Layer","LineWidth","PrimitiveLock"]), path:p.getState_Polygon().getSource()
}));
const copperLayers = new Set(stackup.layers.filter(l => l.kind === "copper").map(l => l.layerId));
const unsupported = {};
const fills = await eda.pcb_PrimitiveFill.getAll();
for (const [kind, primitives] of [
    ["arc", await eda.pcb_PrimitiveArc.getAll()],
    ["fill", fills],
    ["polyline", polylines],
]) {
    unsupported[kind] = primitives.filter(p => copperLayers.has(p.getState_Layer()) || (kind !== "fill" && p.getState_Layer() === 12)).length;
}
const holes = fills.filter(p => p.getState_Layer() === 12).map(p => ({
    ...states(p, ["PrimitiveId","Layer","LineWidth","PrimitiveLock"]),
    path: paths(p.getState_ComplexPolygon()),
}));
const regions = (await eda.pcb_PrimitiveRegion.getAll()).map(p => ({
    ...states(p, ["PrimitiveId","Layer","RuleType","RegionName","LineWidth","PrimitiveLock"]),
    path: paths(p.getState_ComplexPolygon()),
}));
const pours = (await eda.pcb_PrimitivePour.getAll()).map(p => ({
    ...states(p, ["PrimitiveId","Net","Layer","PourFillMethod","PreserveSilos","PourName","PourPriority","LineWidth","PrimitiveLock"]),
    path: paths(p.getState_ComplexPolygon()),
}));
const poured = (await eda.pcb_PrimitivePoured.getAll()).map(p => ({
    ...states(p, ["PourPrimitiveId","Layer"]),
    fills: p.getState_PourFills().map(fill => ({
        fill:fill.fill, width:fill.lineWidth, path:paths(fill.path),
    })),
}));
const origin = await document.getCanvasOrigin();
const rules = {
    configuration: await eda.pcb_Drc.getCurrentRuleConfiguration(),
    net: await eda.pcb_Drc.getNetRules(), region: await eda.pcb_Drc.getRegionRules(),
    net_by_net: await eda.pcb_Drc.getNetByNetRules()
};
const airwires = await ratlines();
const drc = await eda.pcb_Drc.checkDetailed({includeGroups:true});
await assertFocus();
const value = {lines, vias, pads, components, ratlines:airwires, drc, stackup, outline, rules, unsupported,
    holes, regions, pours, poured, origin};
return {payload:JSON.stringify(value).replace(/[^\x00-\x7f]/g, c => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"))};
