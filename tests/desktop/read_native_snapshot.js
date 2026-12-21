const {project, board, pcb} = __CLI__.args;

if (!await eda.dmt_Project.waitForReady(project, 10000)) {
    throw new Error(`Project ${project} is not ready in this session`);
}
const tree = await eda.dmt_Project.getCurrentProjectInfo();
const selected = tree?.data.find((node) => node.itemType === "Board" && node.name === board);
if (tree?.uuid !== project || selected?.pcb?.uuid !== pcb) {
    throw new Error(`Project ${project}, Board ${board} and PCB ${pcb} do not match`);
}

const tab = await eda.dmt_EditorControl.openDocument(pcb);
if (!tab || !await eda.dmt_EditorControl.activateDocument(tab) ||
    !await eda.dmt_EditorControl.waitForDocumentReady(tab, 10000)) {
    throw new Error(`PCB ${pcb} could not be activated`);
}

async function verifyActiveTarget() {
    const current = await eda.dmt_Pcb.getCurrentPcbInfo();
    const currentBoard = await eda.dmt_Board.getCurrentBoardInfo();
    if (current?.uuid !== pcb || current.parentProjectUuid !== project || currentBoard?.name !== board) {
        throw new Error(`The active PCB changed while reading ${pcb}`);
    }
    return currentBoard;
}

async function readExport(file, name) {
    if (!file) throw new Error(`No ${name} export returned for ${pcb}`);
    return JSON.parse(await file.text());
}

await verifyActiveTarget();
// These in-memory exports use the editor's manufacturing paths and write no files.
const netlist = await readExport(
    await eda.pcb_ManufactureData.getNetlistFile("A1 oracle", "JLCEDA"), "JLCEDA netlist",
);
const layout = await readExport(
    await eda.pcb_ManufactureData.getAutoLayoutJsonFile("A1 oracle"), "auto-layout",
);
const route = await readExport(
    await eda.pcb_ManufactureData.getAutoRouteJsonFile("A1 oracle"), "auto-route",
);

const componentIds = await eda.pcb_PrimitiveComponent.getAllPrimitiveId();
const physicalPads = (await eda.pcb_PrimitivePad.getAll()).map((pad) => ({
    id: pad.getState_PrimitiveId(),
    number: pad.getState_PadNumber(),
    layer: pad.getState_Layer(),
    net: pad.getState_Net(),
    x: pad.getState_X(),
    y: pad.getState_Y(),
    rotation: pad.getState_Rotation(),
}));
const configurationName = await eda.pcb_Drc.getCurrentRuleConfigurationName();
const configuration = configurationName && await eda.pcb_Drc.getRuleConfiguration(configurationName)
    || await eda.pcb_Drc.getCurrentRuleConfiguration();
const rules = {
    configuration, net: await eda.pcb_Drc.getNetRules(),
    region: await eda.pcb_Drc.getRegionRules(), net_by_net: await eda.pcb_Drc.getNetByNetRules(),
};
const origin = await eda.pcb_Document.getCanvasOrigin();
const activeBoard = await verifyActiveTarget();

return {
    tree, activeBoard, tab, componentIds, physicalPads, rules, origin,
    netlist: {
        project: netlist.projectId,
        components: Object.values(netlist.components).map(({props}) => [props.Designator, props.Footprint]),
        trackWidths: netlist.designRule?.trackPhysics ?? {},
        netRules: netlist.designRule?.netRule ?? {},
    },
    layout: layout.components,
    route: {
        components: route.components,
        footprintPads: Object.fromEntries(Object.entries(route.footprints).map(([key, value]) => [
            key, Object.fromEntries(Object.entries(value.pads).map(([id, pad]) => [id, pad.number])),
        ])),
    },
};
