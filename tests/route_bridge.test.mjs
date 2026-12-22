import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../src/py/easyeda_powertoys/bridge/route.js", import.meta.url), "utf8");
const run = new Function("eda", "__CLI__", `return (async () => { ${source} })()`);
const target = {project: "project", board: "board", pcb: "pcb"};

function capture(getRatlines) {
    const empty = {getAll: async () => []};
    const eda = {
        dmt_Project: {waitForReady: async () => true},
        dmt_Board: {getBoardInfo: async () => ({parentProjectUuid: target.project, pcb: {uuid: target.pcb}})},
        dmt_EditorControl: {openDocument: async () => "tab", activateDocument: async () => true,
            waitForDocumentReady: async () => true},
        dmt_SelectControl: {getCurrentDocumentInfo: async () => ({uuid: target.pcb, parentProjectUuid: target.project, tabId: "tab"})},
        pcb_Document: {startCalculatingRatline: async () => true, getRatlines, getCanvasOrigin: async () => ({offsetX: 0, offsetY: 0})},
        pcb_Layer: {getStackup: async () => ({layers: [{kind: "copper", layerId: 1}, {kind: "copper", layerId: 2}]})},
        pcb_Drc: {getCurrentRuleConfiguration: async () => ({}), getNetRules: async () => [],
            getRegionRules: async () => [], getNetByNetRules: async () => ({}),
            checkDetailed: async () => ({state: "passed", failedItems: 0, totalCount: 0, violations: [], groups: []})},
    };
    for (const kind of ["Line", "Via", "Pad", "Component", "Polyline", "Fill", "Arc", "Region", "Pour", "Poured"]) {
        eda[`pcb_Primitive${kind}`] = empty;
    }
    return run(eda, {args: {...target, operation: "observe"}});
}

const gap = i => ({primitiveId: `r-${i}`, net: "LED_A", startId: `p-${i}`, endId: `p-${i + 1}`});

test("routing capture consumes every native ratline page", async () => {
    const rows = Array.from({length: 201}, (_, i) => gap(i));
    const cursors = [];
    const captureResult = await capture(async ({cursor}) => {
        cursors.push(cursor);
        return cursor === undefined
            ? {items: rows.slice(0, 200), total: 201, hasMore: true, nextCursor: "last"}
            : {items: rows.slice(200), total: 201, hasMore: false};
    });
    assert.deepEqual(cursors, [undefined, "last"]);
    assert.deepEqual(JSON.parse(captureResult.payload).ratlines, rows);
});

test("a stopped or repeated native pagination cursor fails the capture", async () => {
    await assert.rejects(capture(async ({cursor}) => ({items: [gap(cursor ? 1 : 0)],
        total: 3, hasMore: true, nextCursor: "stuck"})), /Invalid ratline cursor/);
    await assert.rejects(capture(async ({cursor}) => cursor
        ? {items: [], total: 2, hasMore: false}
        : {items: [gap(0)], total: 2, hasMore: true, nextCursor: "last"}), /Incomplete ratline results/);
});
