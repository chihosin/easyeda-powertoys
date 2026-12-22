// The caller owns an isolated local folder-project session.
const {board, pcb, spec, operation} = __CLI__.args;
const canvas = eda.pcb_Document;
const side = {top: 1, bottom: 2};
let stage = "target";
let writes = 0;
let group;
let target;

function requireThat(condition, code, message, differences) {
    if (!condition) throw Object.assign(new Error(message), {code, differences});
}

function approximately(a, b) {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length
        && a.every((value, i) => Number.isFinite(value) && Math.abs(value - b[i]) <= 0.12);
}

function check(condition, message, differences) {
    requireThat(condition, "BOARD_SETUP_CONFLICT", message, differences);
}

function record(item, fields) {
    return Object.fromEntries(fields.map(field => [field, item["getState_" + field]()]));
}

function key(a) {
    return JSON.stringify(a);
}

function sorted(records) {
    return records.sort((a, b) => key(a).localeCompare(key(b)));
}

function polygonPath(bounds) {
    const [x0, y0, x1, y1] = bounds;
    return [x0, y0, "L", x1, y0, x1, y1, x0, y1, x0, y0];
}

function complexPath(shape) {
    const path = shape?.getSourceStrictComplex?.() ?? shape?.getSource?.();
    check(Array.isArray(path) && path.length, "Cannot read native polygon data.");
    return Array.isArray(path[0]) ? path : [path];
}

function rectangleMatches(path, bounds) {
    if (!Array.isArray(path)) return false;
    const [x0, y0, x1, y1] = bounds;
    if (path.length === 7 && path[0] === "R") {
        return approximately(path.slice(1), [x0, y0, x1 - x0, y1 - y0, 0, 0]);
    }
    const values = path.filter(x => x !== "L");
    if (values.length !== 10 || !approximately(values.slice(0, 2), values.slice(-2))) return false;
    const corners = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
    for (let i = 0; i < values.length - 2; i += 2) {
        const current = values.slice(i, i + 2);
        const next = values.slice(i + 2, i + 4);
        const index = corners.findIndex(point => approximately(current, point));
        if (index < 0 || (current[0] !== next[0] && current[1] !== next[1])) return false;
        corners.splice(index, 1);
    }
    return true;
}

async function select() {
    const deadline = Date.now() + 15000;
    let project;
    while (Date.now() < deadline) {
        project = (await eda.dmt_Project.getCurrentProjectInfo())?.uuid;
        if (project && await eda.dmt_Project.waitForReady(project, Math.max(1, deadline - Date.now()))) break;
        project = undefined;
        await new Promise(resolve => eda.sys_Timer.setTimeoutTimer("board-setup-" + Math.random(), 100, resolve));
    }
    requireThat(project, "PROJECT_NOT_READY", "The isolated project is unavailable.");
    const targets = (await eda.dmt_Board.getAllBoardsInfo()).filter(item => item.name === board);
    requireThat(targets.length === 1 && targets[0].parentProjectUuid === project && targets[0].pcb?.uuid === pcb,
        "TARGET_MISMATCH", "The selected Board does not uniquely own the requested PCB.");
    const tab = await eda.dmt_EditorControl.openDocument(pcb);
    requireThat(tab && await eda.dmt_EditorControl.waitForDocumentReady(tab, 15000)
        && await eda.dmt_EditorControl.activateDocument(tab), "DOCUMENT_NOT_READY", "Cannot activate the selected PCB.");
    target = {project, board, pcb};
    return tab;
}

async function confirm(tab) {
    const document = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    requireThat(document?.uuid === pcb && document?.tabId === tab && document?.parentProjectUuid === target.project,
        "TARGET_MISMATCH", "The active PCB changed.");
}

async function readComponents() {
    const physical = await eda.pcb_PrimitiveComponent.getAll();
    const placed = {};
    for (const item of physical) {
        const data = record(item, ["PrimitiveId", "Designator", "X", "Y", "Rotation", "Layer",
            "PrimitiveLock", "SupplierId", "UniqueId", "Footprint"]);
        check(!Object.hasOwn(placed, data.Designator) && data.Footprint?.uuid,
            "Missing or duplicate component identity", data);
        const pins = (await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(data.PrimitiveId)).map(pad => record(pad,
            ["PrimitiveId", "ParentComponentPrimitiveId", "PadNumber", "Net", "X", "Y", "Layer"]));
        check(pins.every(pad => pad.ParentComponentPrimitiveId === data.PrimitiveId)
            && new Set(pins.map(pad => pad.PadNumber)).size === pins.length,
            "Ambiguous physical pad identities for " + data.Designator, pins);
        data.Footprint = data.Footprint.uuid;
        data.pads = sorted(pins);
        placed[data.Designator] = data;
    }
    const refs = Object.keys(placed).sort();
    check(key(refs) === key(spec.components.map(part => part.ref).sort()),
        "Unexpected PCB component references", {actual: refs});
    for (const part of spec.components) {
        const item = placed[part.ref];
        const map = Object.fromEntries(item.pads.map(pad => [pad.PadNumber, pad.Net]));
        check(item.SupplierId === part.lcsc && key(Object.entries(map).sort()) === key(Object.entries(part.pins).sort()),
            "PCB part or pad connectivity differs for " + part.ref, {actual: item, expected: part});
    }
    return placed;
}

function identities(placed) {
    return sorted(Object.values(placed).map(({PrimitiveId, Designator, SupplierId, UniqueId, Footprint, pads}) => ({
        PrimitiveId, Designator, SupplierId, UniqueId, Footprint,
        pads: pads.map(pad => [pad.PrimitiveId, pad.PadNumber, pad.Net]),
    })));
}

async function readGeometry() {
    const [outline, pads, fills, lines, arcs, vias, regions, pours, poured] = await Promise.all([
        eda.pcb_PrimitivePolyline.getAll(), eda.pcb_PrimitivePad.getAll(),
        eda.pcb_PrimitiveFill.getAll(), eda.pcb_PrimitiveLine.getAll(),
        eda.pcb_PrimitiveArc.getAll(), eda.pcb_PrimitiveVia.getAll(),
        eda.pcb_PrimitiveRegion.getAll(), eda.pcb_PrimitivePour.getAll(), eda.pcb_PrimitivePoured.getAll(),
    ]);
    return {
        outline: sorted(outline.map(item => ({
            ...record(item, ["PrimitiveId", "Layer", "PrimitiveLock"]),
            path: item.getState_Polygon().getSource(),
        }))),
        pads: sorted(pads.map(item => record(item, ["PrimitiveId", "Layer"]))),
        fills: sorted(fills.map(item => ({
            ...record(item, ["PrimitiveId", "Layer", "Net", "FillMode", "PrimitiveLock"]), path: complexPath(item.getState_ComplexPolygon()),
        }))),
        lines: sorted(lines.map(item => record(item, ["PrimitiveId", "Net", "Layer", "StartX", "StartY",
            "EndX", "EndY", "LineWidth", "PrimitiveLock"]))),
        arcs: sorted(arcs.map(item => record(item, ["PrimitiveId", "Layer"]))),
        vias: sorted(vias.map(item => record(item, ["PrimitiveId", "Net", "X", "Y",
            "ViaType", "HoleDiameter", "Diameter", "PrimitiveLock"]))),
        regions: sorted(regions.map(item => ({
            ...record(item, ["PrimitiveId", "Layer", "RuleType", "PrimitiveLock"]),
            path: complexPath(item.getState_ComplexPolygon()),
        }))),
        pours: sorted(pours.map(item => ({
            ...record(item, ["PrimitiveId", "Layer", "Net", "PourName", "PourFillMethod", "PrimitiveLock"]),
            path: complexPath(item.getState_ComplexPolygon()),
        }))),
        poured: sorted(poured.map(item => ({
            ...record(item, ["PrimitiveId", "PourPrimitiveId", "Layer"]),
            fills: item.getState_PourFills().map(fill => ({
                fill: fill.fill, lineWidth: fill.lineWidth, path: complexPath(fill.path),
            })),
        }))),
    };
}

async function checkSource(geometryCount) {
    const source = await eda.sys_FileManager.getDocumentSource();
    check(typeof source === "string" && source.length, "Cannot read the selected PCB source.");
    const metadata = new Set(["CANVAS", "META", "ACTIVE_LAYER", "LAYER", "LAYER_PHYS", "RULE",
        "RULE_SELECTOR", "PRIMITIVE", "RULE_TEMPLATE", "D3_ATTRIBUTE", "PREFERENCE", "PANELIZE",
        "SILK_OPTS", "NET", "PAD_NET", "COMPONENT", "ATTR"]);
    let selected = false, matches = 0;
    const geometry = {};
    for (const raw of source.split("\n")) {
        if (!raw.trim()) continue;
        const delimiter = raw.indexOf("||");
        check(delimiter > 0, "Unexpected PCB source record.");
        const {type, id} = JSON.parse(raw.slice(0, delimiter));
        if (type === "DOCHEAD") {
            const header = JSON.parse(raw.slice(delimiter + 2).trimEnd().replace(/\|$/, ""));
            selected = header.docType === "PCB" && header.uuid === pcb;
            if (selected) matches++;
        } else if (selected && !metadata.has(type)) {
            check(Object.hasOwn(geometryCount, type), "Unexpected editable source geometry.", {type, id});
            geometry[type] = (geometry[type] ?? 0) + 1;
        }
    }
    check(matches === 1 && key(Object.entries(geometry).sort()) === key(Object.entries(geometryCount).sort()),
        "The source geometry does not match the bounded setup.", {geometry, expected: geometryCount});
}

function coordinateFor(placed, end, net) {
    const pad = placed[end.ref].pads.find(item => item.PadNumber === end.pin);
    check(pad?.Net === net && (pad.Layer === 12 || pad.Layer === side[end.side]),
        "Protected route pad is unavailable on the specified layer.", {end, actual: pad});
    return [pad.X, pad.Y];
}

function routeFromPads(placed) {
    const route = spec.protected;
    const origin = coordinateFor(placed, route.from, route.net);
    const destination = coordinateFor(placed, route.to, route.net);
    const members = [[side[route.from.side], [origin, ...route.from_points, route.via.center]],
        [side[route.to.side], [route.via.center, ...route.to_points, destination]]];
    return members.flatMap(([layer, points]) => points.slice(1).map((end, i) => {
        const start = points[i];
        check(!approximately(start, end), "Protected route has a zero-length line.", {start, end});
        return {net: route.net, layer, start, end, width: route.width};
    }));
}

async function fullRatlines() {
    requireThat(await canvas.startCalculatingRatline(), "RATLINES_INCOMPLETE", "Cannot start PCB ratline calculation.");
    let cursor, total;
    const seen = new Set(), rows = [];
    while (true) {
        const page = await canvas.getRatlines({cursor, limit: 200});
        requireThat(Array.isArray(page?.items) && typeof page.hasMore === "boolean"
            && (total === undefined || page.total === undefined || total === page.total),
        "RATLINES_INCOMPLETE", "Native ratline results are incomplete.");
        total = page.total ?? total;
        rows.push(...page.items);
        if (!page.hasMore) break;
        cursor = page.nextCursor;
        requireThat(cursor && !seen.has(cursor) && page.items.length,
            "RATLINES_INCOMPLETE", "Native ratline cursor did not advance.");
        seen.add(cursor);
    }
    requireThat((total === undefined || total === rows.length)
        && new Set(rows.map(row => row.primitiveId)).size === rows.length,
    "RATLINES_INCOMPLETE", "Native ratline count does not match the reported total.");
    return rows;
}

function checkGeometry(geometry, placed) {
    for (const part of spec.components) {
        const item = placed[part.ref];
        check(approximately([item.X, item.Y, item.Rotation], [...part.center, part.rotation])
            && item.Layer === side[part.side] && item.PrimitiveLock === part.locked,
        "Placement or lock differs for " + part.ref, {actual: item, expected: part});
    }
    const {outline, fills, pads, arcs, regions, pours, poured, lines, vias} = geometry;
    check(outline.length === 1 && outline[0].Layer === 11 && outline[0].PrimitiveLock
        && rectangleMatches(outline[0].path, spec.outline), "PCB outline differs", outline);
    const hole = spec.mount_hole;
    const circular = fills[0]?.path?.[0];
    check(fills.length === 1 && fills[0].Layer === 12 && fills[0].PrimitiveLock && !fills[0].Net
        && fills[0].FillMode === 0 && fills[0].path.length === 1 && circular?.[0] === "CIRCLE"
        && approximately(circular.slice(1), [...hole.center, hole.diameter / 2]), "Mounting hole differs", fills);
    check(regions.length === 1 && regions[0].Layer === 12 && regions[0].PrimitiveLock
        && key([...regions[0].RuleType].sort()) === key([5, 6, 7])
        && regions[0].path.length === 1 && rectangleMatches(regions[0].path[0], spec.keepout.bounds),
    "Copper keepout differs", regions);
    const expectedPour = spec.pour;
    check(pours.length === 1 && pours[0].Layer === side[expectedPour.side] && pours[0].PrimitiveLock
        && pours[0].Net === expectedPour.net && pours[0].PourName === expectedPour.name
        && pours[0].PourFillMethod === "solid" && pours[0].path.length === 1
        && rectangleMatches(pours[0].path[0], expectedPour.bounds), "Copper pour definition differs", pours);
    check(poured.length === 1 && poured[0].Layer === pours[0].Layer && poured[0].PourPrimitiveId === pours[0].PrimitiveId
        && poured[0].fills.some(fill => fill.fill && fill.path.length),
    "Copper pour has no verified generated copper", poured);
    const cross = spec.protected;
    check(vias.length === 1 && vias[0].Net === cross.net && vias[0].PrimitiveLock && vias[0].ViaType === 0
        && approximately([vias[0].X, vias[0].Y, vias[0].HoleDiameter, vias[0].Diameter],
            [...cross.via.center, cross.via.hole, cross.via.diameter]), "Protected through via differs", vias);
    const expected = routeFromPads(placed);
    check(lines.length === expected.length && expected.every(segment => lines.some(item => {
        const starts = [item.StartX, item.StartY], ends = [item.EndX, item.EndY];
        return item.Net === segment.net && item.Layer === segment.layer && item.PrimitiveLock
            && approximately([item.LineWidth], [segment.width])
            && ((approximately(starts, segment.start) && approximately(ends, segment.end))
            || (approximately(starts, segment.end) && approximately(ends, segment.start)));
    })), "Native locked route differs", {expected, actual: lines});
    const padIds = new Set(Object.values(placed).flatMap(item => item.pads.map(pad => pad.PrimitiveId)));
    check(!arcs.length && pads.every(pad => padIds.has(pad.PrimitiveId)),
        "The PCB has additional traces or standalone pads", {arcs, pads});
}

async function apply(tab, original) {
    const result = await canvas.beginCommandGroup("Prepare bounded LED PCB");
    group = result?.groupId;
    requireThat(group, "COMMAND_GROUP_FAILED", "Could not start a native edit group.");
    for (const part of spec.components) {
        await confirm(tab);
        const moved = await eda.pcb_PrimitiveComponent.modify(original[part.ref].PrimitiveId, {
            x: part.center[0], y: part.center[1], layer: side[part.side], rotation: part.rotation,
            primitiveLock: part.locked,
        });
        requireThat(moved, "PLACEMENT_FAILED", "Could not place " + part.ref);
        writes++;
    }
    const placed = await readComponents();
    check(key(identities(original)) === key(identities(placed)), "Placement changed component or pad identity.");
    const polygon = path => eda.pcb_MathPolygon.createPolygon(path);
    const complex = path => eda.pcb_MathPolygon.createComplexPolygon([path]);

    stage = "mechanical";
    const frame = await eda.pcb_PrimitivePolyline.create("", 11, polygon(polygonPath(spec.outline)), 4, true);
    requireThat(frame, "OUTLINE_FAILED", "Could not create the board outline.");
    writes++;
    const hole = spec.mount_hole;
    const opening = await eda.pcb_PrimitiveFill.create(12,
        complex(["CIRCLE", ...hole.center, hole.diameter / 2]), "", 0, 0.1, true);
    requireThat(opening, "MOUNT_HOLE_FAILED", "Could not create the non-plated mounting hole.");
    writes++;
    const keepout = await eda.pcb_PrimitiveRegion.create(12, complex(polygonPath(spec.keepout.bounds)),
        [5, 6, 7], undefined, 0.1, true);
    requireThat(keepout, "KEEPOUT_FAILED", "Could not create the copper keepout.");
    writes++;

    stage = "protected_route";
    const route = spec.protected;
    const via = await eda.pcb_PrimitiveVia.create(route.net, ...route.via.center,
        route.via.hole, route.via.diameter, 0, null, null, true);
    requireThat(via, "PROTECTED_ROUTE_FAILED", "Could not create the locked through via.");
    writes++;
    for (const segment of routeFromPads(placed)) {
        const trace = await eda.pcb_PrimitiveLine.create(segment.net, segment.layer,
            ...segment.start, ...segment.end, segment.width, true);
        requireThat(trace, "PROTECTED_ROUTE_FAILED", "Could not create a locked trace segment.", segment);
        writes++;
    }

    stage = "pour";
    const p = spec.pour;
    const pour = await eda.pcb_PrimitivePour.create(p.net, side[p.side], complex(polygonPath(p.bounds)),
        "solid", false, p.name, 0, 6, true);
    requireThat(pour, "POUR_FAILED", "Could not create the copper pour boundary.");
    writes++;
    const rebuilt = await pour.rebuildCopperRegion();
    requireThat(rebuilt, "POUR_FAILED", "Native copper rebuild produced no fill.");
    writes++;

    await confirm(tab);
    checkGeometry(await readGeometry(), placed);
    stage = "save";
    requireThat(await canvas.commitCommandGroup(group), "COMMAND_GROUP_FAILED", "Could not commit the native edit group.");
    group = undefined;
    requireThat(await canvas.save(), "SAVE_FAILED", "Native PCB save failed.");
    const persistence = await eda.sch_SourceDocument.waitForPersistReady({projectId: target.project, timeoutMs: 10000});
    requireThat(persistence?.ok && persistence.value?.pendingDocs?.length === 0,
        "SAVE_FAILED", "Native folder-project writes did not settle.", persistence);
}

try {
    const tab = await select();
    await confirm(tab);
    const stack = await eda.pcb_Layer.getStackup();
    const stackup = stack.layers.filter(item => item.kind === "copper").map(item => item.layerId);
    check(key([...stackup].sort()) === key([1, 2]), "Expected a two-layer PCB.", stackup);
    const placed = await readComponents();
    const original = await readGeometry();
    if (operation === "apply") {
        stage = "preflight";
        await checkSource({});
        const padIds = new Set(Object.values(placed).flatMap(item => item.pads.map(pad => pad.PrimitiveId)));
        check(Object.entries(original).every(([key, rows]) => key === "pads"
            ? rows.every(pad => padIds.has(pad.PrimitiveId)) : rows.length === 0),
        "Setup requires a freshly synchronized PCB without existing board objects.", original);
        await apply(tab, placed);
    } else {
        check(operation === "verify", "Unknown board setup operation.");
    }
    stage = "verify";
    const components = await readComponents();
    const geometry = await readGeometry();
    checkGeometry(geometry, components);
    await checkSource({FILL: 1, REGION: 1, POUR: 1, POURED: 1, POLY: 1, VIA: 1, LINE: geometry.lines.length});
    await confirm(tab);
    const ratlines = await fullRatlines();
    const ratlineCounts = {};
    for (const line of ratlines) {
        requireThat(typeof line.net === "string", "RATLINES_INCOMPLETE", "Native ratline lacks a net name.", line);
        ratlineCounts[line.net] = (ratlineCounts[line.net] ?? 0) + 1;
    }
    requireThat(!ratlineCounts[spec.protected.net], "PROTECTED_ROUTE_OPEN",
        "The locked cross-layer net still has a ratline.", ratlineCounts);
    const drc = await eda.pcb_Drc.checkDetailed({includeGroups: true});
    requireThat(["passed", "failed"].includes(drc?.state) && drc.failedItems === 0
        && Array.isArray(drc.violations) && drc.totalCount === drc.violations.length,
    "DRC_INCOMPLETE", "The editor did not return a complete PCB rule check.", drc);
    requireThat(drc.violations.every(item => item.errorType === "No Connection"),
        "PRE_SOLVER_DRC", "Prepared PCB has rule findings beyond its intentionally open nets.", drc.violations);
    await confirm(tab);
    return {
        status: operation === "apply" ? "applied" : "verified", target, write_calls: writes,
        observed: {components, geometry, stackup, ratline_counts: ratlineCounts}, drc,
    };
} catch (error) {
    const rolledBack = group ? await canvas.rollbackCommandGroup(group).catch(() => false) : undefined;
    return {
        status: "failed", stage, target, write_calls: writes, rolled_back: rolledBack,
        error: {code: error.code ?? "NATIVE_SETUP_FAILED", message: error.message ?? String(error)},
        differences: error.differences,
    };
}
