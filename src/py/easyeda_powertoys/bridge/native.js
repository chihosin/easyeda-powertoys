// One locally owned session, one board. Never use the current tab as a target.
const {project, board, pcb, pages, repour, layers} = __CLI__.args;
const editor = eda.dmt_EditorControl;
function check(value, message) {
    if (!value) throw Error('NATIVE_CHECK: ' + message);
}
check(eda.sys_Environment.isHalfOfflineMode(), 'HALF_OFFLINE required');
check(await eda.dmt_Project.waitForReady(project, 15000), 'Project not ready');
async function checkProject() {
    check((await eda.dmt_Project.getCurrentProjectInfo())?.uuid === project, 'Project changed');
}
await checkProject();
const boards = await eda.dmt_Board.getAllBoardsInfo();
function matchesBoard(item) {
    return item?.parentProjectUuid === project && item.name === board && item.pcb?.uuid === pcb;
}
check(boards.length === 1 && matchesBoard(boards[0]), 'Unexpected board');
const boardId = boards[0].uuid;
async function focus(id, tab) {
    await checkProject();
    if (id === pcb) {
        const current = await eda.dmt_Board.getCurrentBoardInfo();
        check(matchesBoard(current) && current.uuid === boardId, 'Active board changed');
    }
    const active = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    check(eda.sys_Environment.isHalfOfflineMode(), 'HALF_OFFLINE required');
    check(active?.uuid === id && active.tabId === tab && active.parentProjectUuid === project &&
        (id !== pcb || active.documentType === 3), 'Active document changed');
}
async function select(id) {
    const tab = await editor.openDocument(id);
    check(tab && await editor.waitForDocumentReady(tab, 15000) && await editor.activateDocument(tab), 'Cannot load ' + id);
    await focus(id, tab);
    return tab;
}
const sheets = {};
if (pages.length) {
    const linked = boards[0].schematic?.page?.map(p => p.uuid).sort();
    check(new Set(pages).size === pages.length && JSON.stringify(linked) === JSON.stringify(pages),
        'Board schematic pages missing');
    const actual = (await eda.dmt_Schematic.getAllSchematicsInfo()).flatMap(s => s.page.map(p => p.uuid)).sort();
    check(JSON.stringify(actual) === JSON.stringify(pages), 'Page coverage mismatch');
    for (const id of pages) {
        const tab = await select(id);
        const barrier = await eda.sch_Document.waitForAllDocsConsistent({timeoutMs: 30000});
        check(barrier?.ok === true, 'Schematic not consistent');
        await focus(id, tab);
        const netlist = JSON.parse(await eda.sch_Netlist.getNetlist('JLCEDA'));
        const erc = await eda.sch_Drc.check(true, false, true);
        check(netlist.projectId === project && netlist.components && Array.isArray(erc), 'Incomplete schematic');
        await focus(id, tab);
        sheets[id] = {netlist, erc};
    }
}
const tab = await select(pcb);
const rebuilt = {};
if (repour) {
    const stack = await eda.pcb_Layer.getStackup();
    const targets = stack.layers.filter(item => item.kind === 'copper' &&
        layers.includes(item.layerId)).map(item => item.layerId);
    check(targets.length === layers.length && new Set(targets).size === layers.length,
        'Disabled or ambiguous pour layer');
    for (const layer of targets) {
        await focus(pcb, tab);
        const fills = await eda.pcb_PrimitivePour.rebuildCopperRegionsByLayer(layer);
        check(Array.isArray(fills) && fills.length, 'No pours on layer ' + layer);
        rebuilt[layer] = fills.length;
    }
    await focus(pcb, tab);
    check(await eda.pcb_Document.save(), 'Save failed');
    await focus(pcb, tab);
}
const drc = await eda.pcb_Drc.checkDetailed({includeGroups:true});
check(Array.isArray(drc?.violations) && drc.totalCount === drc.violations.length, 'Incomplete native DRC');
const components = [];
const fields = (o, keys) => Object.fromEntries(keys.split(' ').map(k => [k, o['getState_'+k]()]));
for (const item of await eda.pcb_PrimitiveComponent.getAll()) {
    const part = fields(item, 'PrimitiveId Designator X Y Rotation Layer Footprint UniqueId');
    const pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(part.PrimitiveId);
    components.push({...part, pads:pads.map(p => fields(p,'PrimitiveId PadNumber Net X Y Layer'))});
}
const source = await eda.sys_FileManager.getDocumentSource();
const stackup = await eda.pcb_Layer.getStackup();
const ruleSet = await readRules();
const rules = ruleSet.configuration;
const pcbNetlist = JSON.parse(await eda.pcb_Net.getNetlist("JLCEDA"));
check(pcbNetlist.projectId === project && pcbNetlist.components && rules?.config, "Incomplete PCB evidence");
const copper = (await eda.pcb_PrimitivePoured.getAll()).map(p => ({
    ...fields(p, 'PourPrimitiveId Layer'),
    fills:p.getState_PourFills().map(f => ({fill:f.fill, width:f.lineWidth,
        path:f.path.getSourceStrictComplex?.() ?? f.path.getSource()}))
}));
await focus(pcb, tab);
const result = {project, board, pcb, pcbTitle:boards[0].pcb.name, pcbDescription:boards[0].pcb.description, sheets, rules, ruleSet, pcbNetlist, components, source, copper, stackup, drc, rebuilt,
    version:eda.sys_Environment.getEditorCurrentVersion()};
if (__CLI__.args.footprint) {
    const uid = __CLI__.args.footprint;
    check(components.some(c => c.Footprint?.uuid === uid), "Unexpected footprint");
    result.footprintSource = await eda.lib_Footprint.getDocumentSource(uid, "project");
    await focus(pcb, tab);
}
// The CLI may split a UTF-8 sequence at a result-channel chunk boundary.
return {json: JSON.stringify(result).replace(/[^\x00-\x7f]/g,
    ch => '\\u' + ch.charCodeAt(0).toString(16).padStart(4, '0'))};
