import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../src/py/easyeda_powertoys/bridge/rules.js", import.meta.url),"utf8") + await readFile(
    new URL("../src/py/easyeda_powertoys/bridge/read.js", import.meta.url),
    "utf8",
);
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const run = new AsyncFunction("eda", "__CLI__", source);
const target = { project: "project-a", board: "Board", pcb: "pcb-a" };
const snapshot = { operation: "snapshot", ...target };

function pad(id, owner, number, x, y, rotation, layer, net) {
    return {
        getState_PrimitiveId: () => id,
        getState_ParentComponentPrimitiveId: () => owner,
        getState_PadNumber: () => number,
        getState_X: () => x,
        getState_Y: () => y,
        getState_Rotation: () => rotation,
        getState_Layer: () => layer,
        getState_Net: () => net,
    };
}

function editor() {
    const membership = { parentProjectUuid: target.project, parentBoardName: target.board };
    const pcb = { itemType: "PCB", uuid: target.pcb, name: "PCB", ...membership };
    const other = { ...pcb, uuid: "pcb-b" };
    const board = {
        name: target.board, uuid: "board-a", parentProjectUuid: target.project, pcb,
        schematic: {
            uuid: "schematic-a", name: "Schematic",
            page: [{ uuid: "sheet-a", name: "Page 1" }],
        },
    };
    const boards = [board, { ...board, uuid: "board-b", pcb: other, schematic: null }];
    let selected = pcb;
    const listeners = new Map();
    const tab = (doc) => `${doc.uuid}@${doc.parentProjectUuid}`;
    function focus(doc, dispatch = true) {
        selected = doc;
        if (dispatch) {
            for (const listener of listeners.values()) {
                listener("toggle", { tabId: tab(doc), title: doc.name });
            }
        }
    }
    const component = {
        getState_PrimitiveId: () => "comp-a",
        getState_Designator: () => "J1",
        getState_Footprint: () => ({ uuid: "fp-a", name: "HDR", libraryUuid: "lib-a" }),
        getState_X: () => 150,
        getState_Y: () => -150,
        getState_Rotation: () => 270,
        getState_Layer: () => 2,
        getState_PrimitiveLock: () => true,
    };
    const native = {
        sys_Environment: { getEditorCurrentVersion: () => "4.1.126" },
        dmt_Project: {
            getCurrentProjectInfo: async () => ({
                uuid: target.project,
                friendlyName: "Example",
                data: [...boards, { itemType: "PCB", name: "Unassigned", uuid: "pcb-unassigned" }],
            }),
            waitForReady: async () => true,
        },
        dmt_Board: {
            getAllBoardsInfo: async () => boards,
            getCurrentBoardInfo: async () => boards.find((candidate) => candidate.pcb === selected),
        },
        dmt_SelectControl: {
            getCurrentDocumentInfo: async () => ({ documentType: 3, ...selected, tabId: tab(selected) }),
        },
        dmt_EditorControl: {
            openDocument: async (uuid) => tab(boards.find((candidate) => candidate.pcb.uuid === uuid).pcb),
            activateDocument: async (id) => {
                focus(boards.find((candidate) => tab(candidate.pcb) === id).pcb);
                return true;
            },
            waitForDocumentReady: async () => true,
        },
        dmt_Event: {
            addEditorTabEventListener: (id, _type, listener) => listeners.set(id, listener),
            removeEventListener: (id) => listeners.delete(id),
        },
        pcb_PrimitiveComponent: {
            getAll: async () => [component],
            getAllPinsByPrimitiveId: async () => [
                pad("pad-a", "comp-a", "1", 150, -150, 89.99999999999997, 1, "GND"),
                pad("pad-b", "comp-a", "1", 250, -150, 0, 1, "GND"),
            ],
        },
        pcb_PrimitivePad: {
            getAll: async () => [
                pad("pad-free", null, "", 350, -150, 0, 12, undefined),
                pad("pad-a", null, "1", 150, -150, 90, 1, "GND"),
            ],
        },
        pcb_Drc: {
            getCurrentRuleConfiguration: async () => ({ name: "", config: { Track: { width: 8 } } }),
            getNetRules: async () => [{ type: "net", name: "GND", Track: "default" }],
            getRegionRules: async () => [],
            getNetByNetRules: async () => ({}),
        },
        pcb_Document: { getCanvasOrigin: async () => ({ offsetX: 50, offsetY: -100 }) },
    };
    return { native, focus, pcb, other };
}

test("inspection reports both same-name Boards by PCB UUID and lists the unassigned PCB", async () => {
    const { native } = editor();
    const result = await run(native, { args: { operation: "inspect" } });
    assert.deepEqual(result.project, { uuid: "project-a", name: "Example" });
    assert.deepEqual(result.boards.map(({ name, pcbs }) => [name, pcbs[0].uuid]), [
        ["Board", "pcb-a"], ["Board", "pcb-b"],
    ]);
    assert.deepEqual(result.boards[0].schematics[0].pages, [{ uuid: "sheet-a", name: "Page 1" }]);
    assert.deepEqual(result.unassigned.pcbs, [{ uuid: "pcb-unassigned", name: "Unassigned" }]);
});

test("snapshot resolves the exact target and preserves each physical pad and the PCB rules", async () => {
    const { native } = editor();
    const result = await run(native, { args: snapshot });
    assert.deepEqual(result.identity_before, { ...target, tab: "pcb-a@project-a" });
    assert.deepEqual(result.identity_after, result.identity_before);
    assert.deepEqual(result.sections.components.data[0], {
        id: "comp-a", designator: "J1", footprint: { uuid: "fp-a", name: "HDR", libraryUuid: "lib-a" },
        x: 150, y: -150, rotation: 270, side: "bottom", locked: true,
    });
    assert.deepEqual(result.sections.pads, {
        status: "read",
        data: [
            { id: "pad-free", component_id: null, number: "", x: 350, y: -150, rotation: 0, layer: 12, net: "" },
            { id: "pad-a", component_id: "comp-a", number: "1", x: 150, y: -150, rotation: 90, layer: 1, net: "GND" },
            { id: "pad-b", component_id: "comp-a", number: "1", x: 250, y: -150, rotation: 0, layer: 1, net: "GND" },
        ],
    });
    assert.deepEqual(result.sections.origin, { status: "read", data: { x: 50, y: -100 } });
    assert.deepEqual(result.sections.rules.data, {
        configuration: { name: "", config: { Track: { width: 8 } } },
        net: [{ type: "net", name: "GND", Track: "default" }],
        region: [],
        net_by_net: {},
    });
});

test("snapshot distinguishes empty reads, unavailable APIs and failed reads", async () => {
    const { native } = editor();
    native.pcb_PrimitiveComponent.getAll = async () => [];
    native.pcb_PrimitivePad.getAll = async () => [];
    delete native.pcb_Drc.getCurrentRuleConfiguration;
    native.pcb_Document.getCanvasOrigin = async () => { throw new Error("origin read failed"); };
    const result = await run(native, { args: snapshot });
    assert.deepEqual(result.sections.components, { status: "empty", data: [] });
    assert.deepEqual(result.sections.pads, { status: "empty", data: [] });
    assert.equal(result.sections.rules.status, "unsupported");
    assert.deepEqual(result.sections.origin, { status: "error", message: "origin read failed" });
});

test("snapshot rejects a different focused PCB even when titles match and the expected tab exists", async () => {
    const { native, focus, other } = editor();
    native.pcb_Document.getCanvasOrigin = async () => {
        focus(other, false);
        return { offsetX: 0, offsetY: 0 };
    };
    await assert.rejects(run(native, { args: snapshot }), /^Error: TARGET_MISMATCH:/);
});

test("snapshot rejects switching to a same-title PCB and back during a read", async () => {
    const { native, focus, other, pcb } = editor();
    native.pcb_Document.getCanvasOrigin = async () => {
        focus(other);
        focus(pcb);
        return { offsetX: 0, offsetY: 0 };
    };
    await assert.rejects(run(native, { args: snapshot }), /^Error: TARGET_MISMATCH:/);
});

test("snapshot rejects another focused tab for the same PCB UUID", async () => {
    const { native } = editor();
    const focusedDocument = native.dmt_SelectControl.getCurrentDocumentInfo;
    native.pcb_Document.getCanvasOrigin = async () => {
        native.dmt_SelectControl.getCurrentDocumentInfo = async () => ({
            ...await focusedDocument(), tabId: "split-pane-pcb-a@project-a",
        });
        return { offsetX: 0, offsetY: 0 };
    };
    await assert.rejects(run(native, { args: snapshot }), /^Error: TARGET_MISMATCH:/);
});

test("layout source preserves non-ASCII silk when the native CLI decodes output in separate chunks", async () => {
    const { native } = editor();
    const layout = new AsyncFunction("eda", "__CLI__", await readFile(
        new URL("../src/py/easyeda_powertoys/bridge/layout.js", import.meta.url), "utf8",
    ));
    const text = 'Design check… PCB rule violations\nBoard surface 🔍';
    native.sys_FileManager = { getDocumentSource: async () => text };
    const { payload } = await layout(native, { args: snapshot });
    const bytes = Buffer.from(payload);
    // Model a split inside *every* multibyte character, including astral code points.
    const received = Array.from(bytes, byte => Buffer.from([byte]).toString("utf8")).join("");
    assert.equal(JSON.parse(received).source.data, text);
});
