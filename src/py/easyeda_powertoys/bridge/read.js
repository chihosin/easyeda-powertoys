// EasyEDA Pro invoke evaluates this file as the body of an async function.
const args = __CLI__.args;
const isId = (value) => typeof value === "string" && value.length > 0;

function fail(code, message) {
    throw new Error(`${code}: ${message}`);
}

function method(namespace, name) {
    const api = eda[namespace];
    if (typeof api?.[name] !== "function") {
        fail("UNSUPPORTED_METHOD", `Editor API ${namespace}.${name} is unavailable.`);
    }
    return api[name].bind(api);
}

function call(namespace, name, ...params) {
    return method(namespace, name)(...params);
}

function array(value, description) {
    if (!Array.isArray(value)) {
        fail("INVALID_RESPONSE", `Expected a list of ${description} from the editor.`);
    }
    return value;
}

function record(value, description) {
    if (value === null || typeof value !== "object" || Array.isArray(value)) {
        fail("INVALID_RESPONSE", `Expected an object for ${description} from the editor.`);
    }
    return value;
}

function documentItem(item) {
    if (!isId(item.uuid) || typeof item.name !== "string") {
        fail("INVALID_RESPONSE", "A project document has no UUID or name.");
    }
    return { uuid: item.uuid, name: item.name };
}

function schematicItem(schematic) {
    return {
        ...documentItem(schematic),
        pages: array(schematic.page, "schematic pages").map(documentItem),
    };
}

function boardItem(board) {
    if (!isId(board.name)) {
        fail("INVALID_RESPONSE", "A Board has no name.");
    }
    return {
        name: board.name,
        ...(isId(board.uuid) ? { uuid: board.uuid } : {}),
        schematics: board.schematic ? [schematicItem(board.schematic)] : [],
        pcbs: board.pcb ? [documentItem(board.pcb)] : [],
    };
}

async function readyProject(expectedProject) {
    const deadline = Date.now() + 15000;
    const current = method("dmt_Project", "getCurrentProjectInfo");
    const wait = method("dmt_Project", "waitForReady");
    // A cold open can return its session before the editor reports a project.
    while (Date.now() < deadline) {
        const project = await current();
        if (isId(project?.uuid)) {
            if (expectedProject && project.uuid !== expectedProject) {
                fail("TARGET_MISMATCH", `Expected project ${expectedProject}, found ${project.uuid}.`);
            }
            if (await wait(project.uuid, Math.max(1, deadline - Date.now()))) {
                const ready = await current();
                if (ready?.uuid === project.uuid) return ready;
                fail("TARGET_MISMATCH", "The project changed while waiting for its document tree.");
            }
        }
        await new Promise((resolve) => call("sys_Timer", "setTimeoutTimer",
            `easyeda-powertoys-project-${Math.random()}`, 100, resolve));
    }
    fail("PROJECT_NOT_READY", "No ready project was reported in this session within 15 seconds.");
}

async function projectTree(expectedProject) {
    const project = await readyProject(expectedProject);
    const boards = array(await call("dmt_Board", "getAllBoardsInfo"), "Boards");
    const currentProject = await call("dmt_Project", "getCurrentProjectInfo");
    if (
        currentProject?.uuid !== project.uuid ||
        boards.some((board) => board.parentProjectUuid !== project.uuid)
    ) {
        fail("TARGET_MISMATCH", "The project changed while reading its document tree.");
    }

    const unassigned = { schematics: [], pcbs: [] };
    for (const item of array(project.data, "project documents")) {
        if (item.itemType === "Schematic" || item.itemType === "CBB Schematic") {
            unassigned.schematics.push(schematicItem(item));
        }
        if (item.itemType === "PCB" || item.itemType === "CBB PCB") {
            unassigned.pcbs.push(documentItem(item));
        }
    }
    return {
        project: { uuid: project.uuid, name: project.friendlyName ?? project.name },
        boards: boards.map(boardItem),
        unassigned,
    };
}

async function activeIdentity(target, tab) {
    const document = await call("dmt_SelectControl", "getCurrentDocumentInfo");
    const board = await call("dmt_Board", "getCurrentBoardInfo");
    if (
        document?.documentType !== 3 ||
        document.parentProjectUuid !== target.project ||
        document.uuid !== target.pcb ||
        document.tabId !== tab ||
        board?.parentProjectUuid !== target.project ||
        board.name !== target.board ||
        board.pcb?.uuid !== target.pcb
    ) {
        fail("TARGET_MISMATCH", `Expected active PCB ${target.pcb} in Board "${target.board}".`);
    }
    return { project: document.parentProjectUuid, board: board.name, pcb: document.uuid, tab: document.tabId };
}

async function section(read) {
    try {
        const data = await read();
        const empty = Array.isArray(data) ? data.length === 0 : Object.keys(data).length === 0;
        return { status: empty ? "empty" : "read", data };
    } catch (error) {
        const message = error?.message ?? String(error);
        const status = message.startsWith("UNSUPPORTED_METHOD:") ? "unsupported" : "error";
        return { status, message };
    }
}

function pose(primitive) {
    const x = primitive.getState_X();
    const y = primitive.getState_Y();
    const rotation = primitive.getState_Rotation();
    if (![x, y, rotation].every(Number.isFinite)) {
        fail("INVALID_RESPONSE", `Invalid pose for ${primitive.getState_PrimitiveId()}.`);
    }
    return { x, y, rotation };
}

function componentRow(component, id) {
    const layer = component.getState_Layer();
    if (layer !== 1 && layer !== 2) {
        fail("INVALID_RESPONSE", `Unknown component layer ${layer} for ${id}.`);
    }
    const footprint = component.getState_Footprint();
    return {
        id,
        designator: component.getState_Designator() ?? null,
        footprint: footprint ? {
            uuid: footprint.uuid,
            name: footprint.name ?? null,
            libraryUuid: footprint.libraryUuid,
        } : null,
        ...pose(component),
        side: layer === 1 ? "top" : "bottom",
        locked: component.getState_PrimitiveLock(),
    };
}

function padRow(pad, owner) {
    const id = pad.getState_PrimitiveId();
    const number = pad.getState_PadNumber();
    const layer = pad.getState_Layer();
    const net = pad.getState_Net() ?? "";
    if (!isId(id) || typeof number !== "string" || !Number.isInteger(layer) || typeof net !== "string") {
        fail("INVALID_RESPONSE", `Invalid pad identity or net for ${id}.`);
    }
    return { id, component_id: owner, number, ...pose(pad), layer, net };
}

async function readPads(components, assertTab) {
    const pads = new Map();
    const physical = array(await call("pcb_PrimitivePad", "getAll"), "physical pads");
    for (const primitive of physical) {
        const pad = padRow(primitive, null);
        if (pads.has(pad.id)) {
            fail("INVALID_RESPONSE", `Duplicate physical pad ID ${pad.id}.`);
        }
        pads.set(pad.id, pad);
    }

    // The flat pad API includes component pads in current builds. The
    // component API supplies ownership and also covers builds with standalone-only flat results.
    for (const id of components.keys()) {
        assertTab();
        const pins = array(
            await call("pcb_PrimitiveComponent", "getAllPinsByPrimitiveId", id),
            `component pads for ${id}`,
        );
        for (const primitive of pins) {
            if (primitive.getState_ParentComponentPrimitiveId() !== id) {
                fail("INVALID_RESPONSE", `Unexpected pad owner when reading component ${id}.`);
            }
            const pad = padRow(primitive, id);
            const flat = pads.get(pad.id);
            if (flat && (
                flat.component_id !== null ||
                flat.number !== pad.number || flat.layer !== pad.layer ||
                flat.net !== pad.net
            )) {
                fail("INVALID_RESPONSE", `Conflicting readings for pad ${pad.id}.`);
            }
            // The flattened API reports the board-space pose directly.
            pads.set(pad.id, flat ? { ...flat, component_id: id } : pad);
        }
    }
    return [...pads.values()];
}

async function readOrigin() {
    const origin = await call("pcb_Document", "getCanvasOrigin");
    if (!Number.isFinite(origin?.offsetX) || !Number.isFinite(origin?.offsetY)) {
        fail("INVALID_RESPONSE", "The editor did not report a finite PCB canvas origin.");
    }
    return { x: origin.offsetX, y: origin.offsetY };
}

async function snapshot(target) {
    const tree = await projectTree(target.project);
    const candidates = tree.boards.filter(
        (board) => board.name === target.board && board.pcbs.some((pcb) => pcb.uuid === target.pcb),
    );
    if (candidates.length !== 1) {
        const code = candidates.length ? "TARGET_AMBIGUOUS" : "TARGET_NOT_FOUND";
        fail(code, `Expected one Board "${target.board}" containing PCB ${target.pcb}.`);
    }
    const [board] = candidates;
    const addListener = method("dmt_Event", "addEditorTabEventListener");
    const removeListener = method("dmt_Event", "removeEventListener");
    const tab = await call("dmt_EditorControl", "openDocument", target.pcb);
    if (
        !isId(tab) ||
        !(await call("dmt_EditorControl", "activateDocument", tab)) ||
        !(await call("dmt_EditorControl", "waitForDocumentReady", tab))
    ) {
        fail("DOCUMENT_NOT_READY", `PCB ${target.pcb} did not open and activate.`);
    }

    let switched = false;
    function assertTab() {
        if (switched) {
            fail("TARGET_MISMATCH", `The active editor tab changed while reading PCB ${target.pcb}.`);
        }
    }
    const listenerId = `easyeda-powertoys-read-${Date.now()}-${Math.random()}`;
    addListener(listenerId, "all", (event, item) => {
        if ((event === "toggle" && item?.tabId !== tab) || (event === "close" && item?.tabId === tab)) {
            switched = true;
        }
    });
    try {
        const identity_before = await activeIdentity(target, tab);
        assertTab();
        let components;
        const componentSection = await section(async () => {
            const primitives = array(await call("pcb_PrimitiveComponent", "getAll"), "components");
            const byId = new Map();
            for (const primitive of primitives) {
                const id = primitive.getState_PrimitiveId();
                if (!isId(id) || byId.has(id)) {
                    fail("INVALID_RESPONSE", `Missing or duplicate component ID ${id}.`);
                }
                byId.set(id, primitive);
            }
            components = byId;
            return Array.from(byId, ([id, primitive]) => componentRow(primitive, id));
        });
        assertTab();
        const pads = components
            ? await section(() => readPads(components, assertTab))
            : { status: componentSection.status, message: componentSection.message };
        assertTab();
        const rules = await section(readRules);
        assertTab();
        const origin = await section(readOrigin);
        const identity_after = await activeIdentity(target, tab);
        assertTab();
        return {
            target, project: tree.project, board, identity_before, identity_after,
            sections: { components: componentSection, pads, rules, origin },
        };
    } finally {
        removeListener(listenerId);
    }
}

if (args?.operation !== "inspect" && args?.operation !== "snapshot") {
    fail("INVALID_ARGS", "Expected an inspect or snapshot operation.");
}
const client_version = call("sys_Environment", "getEditorCurrentVersion", false);
if (!isId(client_version)) {
    fail("INVALID_RESPONSE", "The editor runtime did not report its version.");
}
if (args.operation === "inspect") {
    return { client_version, ...await projectTree() };
}
const { project, board, pcb } = args;
if (![project, board, pcb].every(isId)) {
    fail("INVALID_ARGS", "Snapshot requires the project UUID, Board name and PCB UUID.");
}
return { client_version, ...await snapshot({ project, board, pcb }) };
