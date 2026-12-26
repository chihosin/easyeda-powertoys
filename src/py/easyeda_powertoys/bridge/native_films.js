// Export the selected native PCB without editing its documents.
const {project, board, pcb} = __CLI__.args;
const editor = eda.dmt_EditorControl;

function requireLocalMode() {
    if (__CLI__.args.operation === "manufacture" && eda.sys_Environment?.isHalfOfflineMode?.() !== true) {
        throw Error("INVALID_MODE: Manufacturing requires a HALF_OFFLINE session.");
    }
}

requireLocalMode();
const deadline = Date.now() + 15000;
let ready = false;
while (Date.now() < deadline) {
    const current = await eda.dmt_Project.getCurrentProjectInfo();
    if (current?.uuid && current.uuid !== project) {
        throw Error("TARGET_MISMATCH: The session owns a different project.");
    }
    if (current?.uuid && await eda.dmt_Project.waitForReady(project, Math.max(1, deadline - Date.now()))) {
        ready = true;
        break;
    }
    await new Promise(resolve => eda.sys_Timer.setTimeoutTimer("easyeda-films-" + Math.random(), 100, resolve));
}
if (!ready) throw Error("PROJECT_NOT_READY: The selected project is not ready.");

const matches = (await eda.dmt_Board.getAllBoardsInfo()).filter(item => item.name === board);
if (matches.length !== 1 || matches[0].parentProjectUuid !== project || matches[0].pcb?.uuid !== pcb) {
    throw Error("TARGET_MISMATCH: The selected Board does not uniquely own the PCB.");
}
requireLocalMode();
const tab = await editor.openDocument(pcb);
if (!tab || !await editor.waitForDocumentReady(tab, 15000) || !await editor.activateDocument(tab)) {
    throw Error("DOCUMENT_NOT_READY: Cannot activate the selected PCB.");
}

async function confirmTarget() {
    const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    requireLocalMode();
    if (doc?.documentType !== 3 || doc.uuid !== pcb || doc.parentProjectUuid !== project || doc.tabId !== tab) {
        throw Error("TARGET_MISMATCH: The active PCB changed during Gerber export.");
    }
}

await confirmTarget();
if (typeof eda.pcb_ManufactureData?.getGerberFile !== "function") {
    throw Error("UNSUPPORTED_METHOD: Native Gerber export is unavailable.");
}
async function readFile(file, name) {
    if (!file?.size) throw Error("MISSING_EXPORT: Native " + name + " is empty.");
    const data = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(Error("Cannot read native " + name));
        reader.readAsDataURL(file);
    });
    await confirmTarget();
    return {byte_count: file.size, base64: data.slice(data.indexOf(",") + 1)};
}
if (__CLI__.args.operation === "manufacture") {
    const manufacture = eda.pcb_ManufactureData;
    async function designSource() {
        const text = await eda.sys_FileManager.getDocumentSource();
        if (typeof text !== "string") throw Error("EMPTY_SOURCE: Missing PCB source.");
        const split = text.indexOf("\n");
        const [rawKey, rawHeader] = text.slice(0, split).trimEnd().split("||");
        if (split < 0 || JSON.parse(rawKey).type !== "DOCHEAD" || !rawHeader?.endsWith("|")) {
            throw Error("EMPTY_SOURCE: Expected a native document header.");
        }
        const header = JSON.parse(rawHeader.slice(0, -1));
        if (header.uuid !== pcb || header.docType !== "PCB") throw Error("TARGET_MISMATCH: Wrong PCB source.");
        // Pro synthesizes these three envelope fields on each read of the same saved file.
        delete header.client;
        delete header.updateTime;
        delete header.version;
        return rawKey + "||" + JSON.stringify(header) + text.slice(split);
    }
    const before = await designSource();
    const drc = await eda.pcb_Drc.checkDetailed();
    if (drc?.state !== "passed" || drc.totalCount !== 0 || drc.failedItems !== 0 ||
        !Array.isArray(drc.violations) || drc.violations.length) {
        throw Error("INCOMPLETE_DESIGN: Full native DRC must pass before manufacturing.");
    }
    await confirmTarget();
    const gerber = await readFile(await manufacture.getGerberFile("Gerber", false, "mm",
        {integerNumber:4,decimalNumber:5}, {metallicDrillingInformation:true,
        nonMetallicDrillingInformation:true,drillTable:false,flyingProbeTestingFile:false}), "Gerber");
    const bom = await readFile(await manufacture.getBomFile("BOM", "csv"), "BOM");
    const placements = await readFile(await manufacture.getPickAndPlaceFile("placements", "csv", "mm"), "placements");
    const files = {gerber,bom,placements};
    if (__CLI__.args.ipc2581c) {
        if (typeof manufacture.getIpc2581CFile !== "function")
            throw Error("UNSUPPORTED_METHOD: IPC-2581C is unavailable.");
        files.ipc = await readFile(await manufacture.getIpc2581CFile("Board", "xml", "mm", "Device"), "IPC-2581C");
        if (files.ipc.byte_count <= 2) throw Error("MISSING_EXPORT: Empty IPC-2581C.");
    }
    const after = await designSource();
    await confirmTarget();
    if (before !== after) throw Error("DESIGN_CHANGED: Active PCB changed during manufacturing export.");
    return {target:{project,board,pcb}, client_version:eda.sys_Environment.getEditorCurrentVersion(),
        status:"exported", drc, files};
}
const file = await eda.pcb_ManufactureData.getGerberFile("easyeda-powertoys-native-films");
await confirmTarget();
if (!file?.size) return {status: "empty"};
const gerber = await readFile(file, "Gerber");
return {status:"exported",target:{project,board,pcb},client_version:eda.sys_Environment.getEditorCurrentVersion(),
    byte_count:gerber.byte_count, zip_base64:gerber.base64};
