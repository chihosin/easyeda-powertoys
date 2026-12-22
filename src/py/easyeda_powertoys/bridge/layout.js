// EasyEDA Pro invoke runs this as an async function body.
const args = __CLI__.args;
const doc = eda.pcb_Document;

function fail(code, message) {
    throw new Error(`${code}: ${message}`);
}

async function assertTarget(tab) {
    const current = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    const board = await eda.dmt_Board.getCurrentBoardInfo();
    if (current?.documentType !== 3 || current.uuid !== args.pcb ||
        current.parentProjectUuid !== args.project || current.tabId !== tab ||
        board?.name !== args.board || board.parentProjectUuid !== args.project ||
        board.pcb?.uuid !== args.pcb) {
        fail("TARGET_MISMATCH", "The active PCB does not match the selected project and Board.");
    }
}

const tab = await eda.dmt_EditorControl.openDocument(args.pcb);
if (!tab || !await eda.dmt_EditorControl.activateDocument(tab) ||
    !await eda.dmt_EditorControl.waitForDocumentReady(tab)) {
    fail("DOCUMENT_NOT_READY", "The selected PCB did not activate.");
}
await assertTarget(tab);
let switched = false;
const listener = `easyeda-powertoys-layout-${Date.now()}-${Math.random()}`;
eda.dmt_Event.addEditorTabEventListener(listener, "all", (event, item) => {
    if ((event === "toggle" && item?.tabId !== tab) ||
        (event === "close" && item?.tabId === tab)) switched = true;
});

async function checkTarget() {
    await assertTarget(tab);
    if (switched) fail("TARGET_MISMATCH", "The selected PCB tab changed.");
}

async function section(read) {
    try {
        const data = await read();
        if (data == null) return {status: "error", message: "The editor returned no data."};
        return {status: Array.isArray(data) && !data.length ? "empty" : "read", data};
    } catch (error) {
        return {status: "error", message: error?.message ?? String(error)};
    }
}

async function exportJson(method) {
    const api = eda.pcb_ManufactureData;
    const file = await api[method]();
    if (!file) throw new Error(`${method} returned no file.`);
    return JSON.parse(await file.text());
}

async function placedFootprintSources() {
    const embedded = await section(() => eda.sys_FileManager.getDocumentFootprintSources());
    const native = embedded.status === "read" ? embedded.data : [];
    if (!Array.isArray(native)) fail("INVALID_RESPONSE", "Expected native footprint sources.");
    const rows = [...native];
    const known = new Set(rows.map(row => row.footprintUuid));
    const components = await eda.pcb_PrimitiveComponent.getAll();
    const requested = new Set(components.map(component => component.getState_Footprint()?.uuid));
    for (const uuid of requested) {
        if (typeof uuid !== "string" || !uuid || known.has(uuid)) continue;
        await checkTarget();
        const result = await section(() => eda.lib_Footprint.getDocumentSource(uuid, "project"));
        if (result.status === "read" && typeof result.data === "string" && result.data.length) {
            rows.push({footprintUuid: uuid, documentSource: result.data});
        }
    }
    return rows;
}

async function pouredGeometry() {
    const rows = await eda.pcb_PrimitivePoured.getAll();
    return rows.map(row => ({
        pour: row.getState_PourPrimitiveId(),
        layer: row.getState_Layer(),
        fills: row.getState_PourFills().map(fill => ({
            fill: fill.fill,
            width: fill.lineWidth,
            source: fill.path.getSourceStrictComplex(),
        })),
    })).sort((a, b) => a.pour < b.pour ? -1 : a.pour > b.pour ? 1 : 0);
}

function pose(primitive) {
    return {
        x: primitive.getState_X(), y: primitive.getState_Y(),
        rotation: primitive.getState_Rotation(),
        side: primitive.getState_Layer() === 1 ? "top" : "bottom",
        locked: primitive.getState_PrimitiveLock(),
    };
}

function matches(actual, expected) {
    const delta = (actual.rotation - expected.rotation + 180) % 360;
    return Math.abs(actual.x - expected.x) <= 0.0002 &&
        Math.abs(actual.y - expected.y) <= 0.0002 &&
        Math.abs((delta + 360) % 360 - 180) <= 0.0002 &&
        actual.side === expected.side && actual.locked === expected.locked;
}

async function modify() {
    const pending = [];
    for (const move of args.moves) {
        const primitive = await eda.pcb_PrimitiveComponent.get(move.id);
        if (!primitive || primitive.getState_Designator() !== move.designator) {
            fail("PLACEMENT_CONFLICT", `Missing component ${move.designator}.`);
        }
        const actual = pose(primitive);
        if (matches(actual, move.pose)) continue;
        if (actual.locked || !matches(actual, move.expected)) {
            fail("PLACEMENT_CONFLICT", `Unexpected old pose or lock for ${move.designator}.`);
        }
        pending.push(move);
    }
    if (!pending.length) return {status: "already_at_target", write_calls: 0};
    if (pending.length !== args.moves.length) {
        fail("PLACEMENT_CONFLICT", "Only a subset of components already has its target pose.");
    }
    await checkTarget();
    const group = await doc.beginCommandGroup("easyeda_powertoys placement");
    if (!group?.groupId) fail("PLACEMENT_FAILED", "Could not begin the placement command group.");
    try {
        for (const move of pending) {
            await checkTarget();
            const {x, y, rotation} = move.pose;
            if (!await eda.pcb_PrimitiveComponent.modify(move.id, {x, y, rotation})) {
                fail("PLACEMENT_FAILED", `Could not modify ${move.designator}.`);
            }
            const live = await eda.pcb_PrimitiveComponent.get(move.id);
            if (!live || !matches(pose(live), move.pose)) {
                fail("PLACEMENT_FAILED", `Native readback differs for ${move.designator}.`);
            }
        }
        await checkTarget();
        if (!await doc.commitCommandGroup(group.groupId)) {
            fail("PLACEMENT_FAILED", "Could not commit the placement command group.");
        }
    } catch (error) {
        if (!switched) await doc.rollbackCommandGroup(group.groupId);
        throw error;
    }
    await checkTarget();
    const repouredLayers = [];
    if (args.repour_moved_layers === true) {
        const layerIds = new Set(pending.map(move => move.pose.side === "top" ? 1 : 2));
        for (const layer of layerIds) {
            await checkTarget();
            const fills = await eda.pcb_PrimitivePour.rebuildCopperRegionsByLayer(layer);
            if (!Array.isArray(fills) || !fills.length) {
                fail("PLACEMENT_FAILED", `No copper regions rebuilt on layer ${layer}.`);
            }
            repouredLayers.push(layer);
        }
        await checkTarget();
    }
    if (!await doc.save()) fail("PLACEMENT_FAILED", "The editor reported PCB save failure.");
    return {status: "saved", write_calls: pending.length + repouredLayers.length,
        component_writes: pending.length, repoured_layers: repouredLayers};
}

try {
    if (args.operation === "apply") return await modify();
    if (args.operation !== "snapshot") fail("INVALID_ARGS", "Unknown layout operation.");
    const source = await section(() => eda.sys_FileManager.getDocumentSource());
    const placement = await section(() => exportJson("getAutoLayoutJsonFile"));
    const routing = await section(() => exportJson("getAutoRouteJsonFile"));
    const poured = routing.status === "read" ? undefined : await section(pouredGeometry);
    const pad_geometry = await section(async () => (await eda.pcb_PrimitivePad.getAll()).map(pad => ({
        id: pad.getState_PrimitiveId(),
        shape: pad.getState_Pad(),
        hole: pad.getState_Hole(),
        hole_x: pad.getState_HoleOffsetX(),
        hole_y: pad.getState_HoleOffsetY(),
        hole_rotation: pad.getState_HoleRotation(),
        plated: pad.getState_Metallization(),
        special: pad.getState_SpecialPad() ?? [],
    })));
    const footprints = await section(placedFootprintSources);
    const via_geometry = await section(async () => (await eda.pcb_PrimitiveVia.getAll()).map(via => ({
        id: via.getState_PrimitiveId(),
        x: via.getState_X(),
        y: via.getState_Y(),
        hole_diameter: via.getState_HoleDiameter(),
        diameter: via.getState_Diameter(),
        type: via.getState_ViaType(),
        blind_rule: via.getState_DesignRuleBlindViaName(),
        net: via.getState_Net() ?? "",
    })).sort((a, b) => a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
    const drc = await section(() => eda.pcb_Drc.checkDetailed());
    await checkTarget();
    // Large response chunks can split a UTF-8 code point in the local CLI.
    // Keep this JSON payload ASCII across the native result channel.
    const payload = JSON.stringify({source, placement, routing, poured, pad_geometry, via_geometry, footprints, drc})
        .replace(/[^\x00-\x7f]/g, c => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
    return {payload};
} finally {
    eda.dmt_Event.removeEventListener(listener);
}
