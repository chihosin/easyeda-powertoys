// Each invocation is bound to a single headless EasyEDA project or a bare creation session.
const args = __CLI__.args;
const writes = {components: [], wires: [], imports: 0};
let stage = "target";

function requireThat(condition, code, message, differences) {
    if (!condition) throw Object.assign(new Error(message), {code, differences});
}

function sourceValue(result, description) {
    requireThat(result?.ok === true, result?.error?.code ?? "SOURCE_FAILED",
        description, result?.error);
    return result.value;
}

function list(value, description) {
    requireThat(Array.isArray(value), "READ_INCOMPLETE", description);
    return value;
}

function canonical(value) {
    if (Array.isArray(value)) return value.map(canonical);
    if (value !== null && typeof value === "object") {
        return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
    }
    return value;
}

function equal(value, expected) {
    return JSON.stringify(canonical(value)) === JSON.stringify(canonical(expected));
}

const bindingKeys = ["Manufacturer", "Manufacturer Part", "Supplier", "Supplier Part",
    "3D Model", "3D Model Title", "3D Model Transform"];

function checkProperties(ref, stage, expected, props) {
    const differences = Object.entries(expected).flatMap(([key, value]) => {
        const actual = props[key];
        if (equal(value, actual)) return [];
        return [{key, expected: value, actual: actual ?? null,
            reason: actual == null || actual === "" ? "missing" : "changed"}];
    });
    requireThat(!differences.length, "PROPERTY_CONFLICT",
        "Device properties differ on " + stage + " for " + ref, {ref, stage, differences});
    return Object.fromEntries(Object.keys(expected).map(key => [key, props[key]]));
}

async function lookup(lcsc) {
    const devices = list(await eda.lib_Device.getByLcscIds(lcsc, undefined, true),
        "Cannot read the library result for " + lcsc);
    requireThat(devices.length > 0, "PART_NOT_FOUND", "No exact LCSC result for " + lcsc);
    return await Promise.all(devices.map(async device => {
        const symbol = device.symbol;
        const footprint = device.footprint;
        requireThat(device.uuid && device.name && device.libraryUuid && symbol?.uuid
            && footprint?.uuid && device.otherProperty?.["Supplier Part"] === lcsc,
        "LIBRARY_IDENTITY", "Incomplete device identity for " + lcsc);
        const [symbolGeometry, footprintGeometry] = await Promise.all([
            eda.lib_Symbol.getGeometry(symbol.uuid, symbol.libraryUuid),
            eda.lib_Footprint.getGeometry(footprint.uuid, footprint.libraryUuid),
        ]);
        requireThat(!!symbolGeometry && !!footprintGeometry, "PART_GEOMETRY_MISSING",
            "Symbol or footprint geometry is unavailable for " + lcsc, {symbol, footprint});
        const properties = {...device.otherProperty};
        if (!properties["3D Model"] && device.model3DUuid) properties["3D Model"] = device.model3DUuid;
        if (!properties["3D Model Title"] && device.model3DName) properties["3D Model Title"] = device.model3DName;
        const model_3d = {
            uuid: properties["3D Model"] || null,
            title: properties["3D Model Title"] || null,
            transform: properties["3D Model Transform"] || null,
        };
        return {
            properties, model_3d,
            missing_source: bindingKeys.filter(key => !properties[key]),
            lcsc, device: device.uuid, name: device.name, library: device.libraryUuid,
            symbol: symbol.uuid, footprint: footprint.uuid,
            pins: list(symbolGeometry.pins, "No symbol pins for " + lcsc),
            pads: list(footprintGeometry.pads, "No footprint pads for " + lcsc),
            footprintGeometry,
        };
    }));
}

function padMapping(part, pins, pads) {
    for (const [number, connection] of Object.entries(part.pins)) {
        const symbols = pins.filter(pin => pin.pinNumber === number);
        const physical = pads.filter(pad => pad.padNumber === number);
        requireThat(symbols.length === 1 && physical.length === 1, "PIN_PAD_AMBIGUOUS",
            "Expected one symbol pin and one physical pad for " + part.ref + "." + number,
            {pins: symbols.map(pin => pin.pinId), pads: physical.map(pad => pad.padId)});
        requireThat(symbols[0].pinName === connection.name, "PIN_NAME_MISMATCH",
            "Symbol pin name changed for " + part.ref + "." + number,
            {expected: connection.name, actual: symbols[0].pinName});
    }
    requireThat(pins.length === Object.keys(part.pins).length && pads.length === pins.length,
        "PIN_PAD_MISMATCH", "Unexpected symbol pins or pads on " + part.ref,
        {pins: pins.map(x => x.pinNumber), pads: pads.map(x => x.padNumber)});
}

async function resolveParts(spec) {
    const byLcsc = new Map();
    const parts = [];
    for (const part of spec.components) {
        if (!byLcsc.has(part.lcsc)) byLcsc.set(part.lcsc, await lookup(part.lcsc));
        const choices = byLcsc.get(part.lcsc).filter(item => item.device === part.device);
        requireThat(choices.length === 1, "DEVICE_IDENTITY",
            "Cannot uniquely resolve the specified device for " + part.ref,
            {expected: part.device, matches: byLcsc.get(part.lcsc).map(item => item.device)});
        const library = choices[0];
        requireThat(library.symbol === part.symbol && library.footprint === part.footprint,
            "LIBRARY_IDENTITY", "Symbol or footprint changed for " + part.ref,
            {expected: {symbol: part.symbol, footprint: part.footprint},
                actual: {symbol: library.symbol, footprint: library.footprint}});
        padMapping(part, library.pins, library.pads);
        const expected = Object.fromEntries(Object.entries(library.properties).filter(([key, value]) =>
            !["Name", "Designator", "Symbol", "Footprint", "Device"].includes(key)
            && value != null && value !== ""));
        for (const [key, value] of Object.entries(part.property_overrides ?? {})) {
            requireThat(Object.hasOwn(expected, key) || bindingKeys.includes(key),
                "UNKNOWN_PROPERTY", "Unknown property override for " + part.ref, {key});
            expected[key] = value;
        }
        parts.push({...part, library, expected});
    }
    return parts;
}

function requireLocalMode() {
    requireThat(eda.sys_Environment.isHalfOfflineMode(), "LOCAL_MODE_REQUIRED",
        "This operation requires the client's local project mode.");
}

function pause(ms) {
    return new Promise(resolve => eda.sys_Timer.setTimeoutTimer("circuit-" + Math.random(), ms, resolve));
}

async function readyProject(project) {
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
        const active = await eda.dmt_Project.getCurrentProjectInfo();
        if (active?.uuid) {
            requireThat(active.uuid === project, "TARGET_MISMATCH", "Active project does not match", {
                expected: project, actual: active.uuid,
            });
            if (await eda.dmt_Project.waitForReady(project, Math.max(1, deadline - Date.now()))) {
                const ready = await eda.dmt_Project.getCurrentProjectInfo();
                requireThat(ready?.uuid === project, "TARGET_MISMATCH",
                    "The project changed while loading its document tree");
                return;
            }
        }
        await pause(100);
    }
    requireThat(false, "PROJECT_NOT_READY", "Cannot read project " + project);
}

async function selectTarget(project, expected) {
    await readyProject(project);
    const boards = list(await eda.dmt_Board.getAllBoardsInfo(), "Cannot enumerate Boards");
    const schematics = list(await eda.dmt_Schematic.getAllSchematicsInfo(), "Cannot enumerate schematics");
    const pcbs = list(await eda.dmt_Pcb.getAllPcbsInfo(), "Cannot enumerate PCBs");
    requireThat(boards.length === 1 && schematics.length === 1 && pcbs.length === 1
        && schematics[0].page?.length === 1, "OUT_OF_SCOPE_DOCUMENTS",
    "Circuit building requires one Board with one schematic page and one PCB", {
        boards: boards.map(board => board.name), schematics: schematics.map(doc => doc.uuid),
        pcbs: pcbs.map(doc => doc.uuid),
    });
    const [board] = boards;
    const [schematic] = schematics;
    const [pcb] = pcbs;
    const [page] = schematic.page;
    const target = {project, board: board.name, schematic: schematic.uuid, page: page.uuid, pcb: pcb.uuid};
    requireThat(board.parentProjectUuid === project
        && board.schematic?.uuid === schematic.uuid && board.pcb?.uuid === pcb.uuid
        && schematic.parentBoardName === board.name && schematic.parentProjectUuid === project
        && pcb.parentBoardName === board.name && pcb.parentProjectUuid === project
        && page.parentSchematicUuid === schematic.uuid
        && Object.values(target).every(value => typeof value === "string" && value.length > 0)
        && (!expected || equal(expected, target)),
    "TARGET_MISMATCH", "Board, schematic, page or PCB membership differs", {expected, actual: target});
    return {
        target, source: {projectId: project, schematicName: schematic.name, pageName: page.name},
    };
}

async function confirmActive(project, uuid) {
    const document = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    requireThat(document?.uuid === uuid && document?.parentProjectUuid === project,
        "TARGET_MISMATCH", "Unexpected active document", {expected: uuid, actual: document});
}

async function selectDocument(project, uuid) {
    const tab = await eda.dmt_EditorControl.openDocument(uuid);
    requireThat(tab && await eda.dmt_EditorControl.waitForDocumentReady(tab, 10000)
        && await eda.dmt_EditorControl.activateDocument(tab),
    "DOCUMENT_NOT_READY", "Cannot open and activate " + uuid);
    await confirmActive(project, uuid);
}

async function waitForSchematic(project, page) {
    await confirmActive(project, page);
    const consistency = await eda.sch_Document.waitForAllDocsConsistent({timeoutMs: 5000});
    requireThat(consistency?.ok === true, "SCHEMATIC_NOT_READY",
        "The editor could not finish loading the source changes", consistency);
}

async function waitForDisk(project) {
    const persisted = sourceValue(await eda.sch_SourceDocument.waitForPersistReady({
        projectId: project, timeoutMs: 10000,
    }), "The local project has pending writes");
    requireThat(persisted?.notApplicable !== true && persisted?.pendingDocs?.length === 0,
        "PERSIST_NOT_READY", "The desktop did not confirm a local folder save", persisted);
}

async function documentRecords(uuid) {
    const text = await eda.sys_FileManager.getDocumentSource();
    requireThat(typeof text === "string" && text.length, "READ_INCOMPLETE",
        "Could not read document source for " + uuid);
    // The native EDA 3.0 source has one header||data| record per line.
    const records = text.split("\n").filter(line => line.trim()).map(line => {
        const separator = line.indexOf("||");
        requireThat(separator > 0, "READ_INCOMPLETE", "Unknown source record in " + uuid);
        const header = JSON.parse(line.slice(0, separator));
        requireThat(typeof header.type === "string", "READ_INCOMPLETE", "Unknown source record type");
        if (!["DOCHEAD", "ATTR", "LINE", "PAD_NET"].includes(header.type)) return header;
        return {...header, data: JSON.parse(line.slice(separator + 2).trimEnd().replace(/\|$/, ""))};
    });
    requireThat(records[0]?.type === "DOCHEAD" && records[0]?.data.uuid === uuid,
        "TARGET_MISMATCH", "Source read returned a different document than " + uuid);
    return records.slice(1);
}

function wireForPin(pin, net, ref) {
    const side = new Map([["left", [-35, 0]], ["right", [35, 0]], ["top", [0, 35]], ["bottom", [0, -35]]]);
    const delta = side.get(pin.side);
    requireThat(delta && Number.isFinite(pin.x) && Number.isFinite(pin.y),
        "PIN_GEOMETRY", "Cannot find the outward wire endpoint for " + ref + "." + pin.pinNumber);
    return {ref, number: pin.pinNumber, net,
        line: [pin.x, pin.y, pin.x + delta[0], pin.y + delta[1]]};
}

function plannedWires(parts, pinsByRef) {
    const wires = [];
    for (const part of parts) {
        const pins = pinsByRef.get(part.ref);
        padMapping(part, pins, part.library.pads);
        for (const pin of pins) {
            wires.push(wireForPin(pin, part.pins[pin.pinNumber].net, part.ref));
        }
    }
    // Named stubs only touch their own pin. Crossing a pin without ending
    // there does not join it and can look connected on screen.
    for (const wire of wires) {
        const [x1, y1, x2, y2] = wire.line;
        for (const other of wires) {
            if (wire === other) continue;
            const [u1, v1, u2, v2] = other.line;
            const overlap = Math.max(Math.min(x1, x2), Math.min(u1, u2))
                <= Math.min(Math.max(x1, x2), Math.max(u1, u2))
                && Math.max(Math.min(y1, y2), Math.min(v1, v2))
                <= Math.min(Math.max(y1, y2), Math.max(v1, v2));
            requireThat(!overlap, "WIRE_GEOMETRY_CONFLICT",
                "Wire stubs touch or cross at " + wire.ref + "." + wire.number, {wire, other});
        }
    }
    return wires;
}

function wireKeys(wires) {
    return wires.map(({net, line}) => {
        requireThat(Array.isArray(line) && line.length === 4 && line.every(Number.isFinite),
            "WIRE_GEOMETRY_CONFLICT", "Expected a single straight named stub", {net, line});
        const [x1, y1, x2, y2] = line;
        const points = [[x1, y1], [x2, y2]].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
        return JSON.stringify([net, points]);
    }).sort();
}

async function readSchematic(target, parts) {
    const {project, page} = target.target;
    await waitForSchematic(project, page);
    const items = list(await eda.sch_PrimitiveComponent.getAll(), "Cannot read schematic components");
    const wires = list(await eda.sch_PrimitiveWire.getAll(), "Cannot read schematic wires");
    const source = await documentRecords(page);
    const unexpected = source.filter(record => !["META", "CANVAS", "ATTR", "COMPONENT", "WIRE", "LINE"].includes(record.type));
    requireThat(unexpected.length === 0, "SCHEMATIC_SCOPE_CONFLICT",
        "Unexpected source objects on the schematic", unexpected.map(({type, id}) => ({type, id})));
    const componentIds = items.map(item => item.getState_PrimitiveId()).sort();
    const wireIds = wires.map(wire => wire.getState_PrimitiveId()).sort();
    const owners = new Set([...componentIds, ...wireIds]);
    requireThat(equal(source.filter(record => record.type === "COMPONENT").map(record => record.id).sort(), componentIds)
        && equal(source.filter(record => record.type === "WIRE").map(record => record.id).sort(), wireIds)
        && equal(source.filter(record => record.type === "LINE").map(record => record.data?.lineGroup).sort(), wireIds)
        && source.filter(record => record.type === "ATTR").every(record => owners.has(record.data?.parentId)),
    "SCHEMATIC_SCOPE_CONFLICT", "Schematic source has extra or incomplete symbol and wire records");
    const components = items.filter(item => item.getState_ComponentType() !== "sheet");
    const netlist = JSON.parse(await eda.sch_Netlist.getNetlist("JLCEDA"));
    requireThat(netlist.projectId === project && netlist.components
        && typeof netlist.components === "object" && !Array.isArray(netlist.components),
    "READ_INCOMPLETE", "Cannot read a unique native schematic netlist");
    const byId = Object.entries(netlist.components);
    if (!components.length && !wires.length && !byId.length) {
        return {kind: "blank"};
    }

    const refs = components.map(item => item.getState_Designator()).sort();
    const expectedRefs = parts.map(part => part.ref).sort();
    requireThat(equal(refs, expectedRefs) && byId.length === refs.length,
        "SCHEMATIC_SCOPE_CONFLICT", "Schematic components differ from the circuit",
        {expected: expectedRefs, actual: refs, netlist: byId.map(([, item]) => item.props?.Designator)});
    const result = [];
    const pinsByRef = new Map();

    for (const part of parts) {
        const c = components.find(item => item.getState_Designator() === part.ref);
        const primitiveId = c.getState_PrimitiveId();
        const placed = sourceValue(await eda.sch_SourcePrimitiveComponent.get({
            ...target.source, primitiveId,
        }), "Cannot read schematic component " + part.ref);
        const matches = byId.filter(([, item]) => item.props?.Designator === part.ref);
        requireThat(matches.length === 1 && placed.properties?.["Unique ID"] === matches[0][0],
            "SCHEMATIC_IDENTITY", "Schematic source and netlist disagree for " + part.ref);
        const [uniqueId, item] = matches[0];
        const props = item.props;
        requireThat(props["Supplier Part"] === part.lcsc && props.DeviceName === part.library.name
            && props["Convert to PCB"] === "yes"
            && props.Device === placed.properties.Device && props.Symbol === placed.properties.Symbol
            && props.Footprint === placed.properties.Footprint && !!props.Device
            && !!props.Symbol && !!props.Footprint && !!props.FootprintName
            && equal([placed.x, placed.y, placed.rotation, !!placed.mirror], [...part.anchor, 0, false]),
        "SCHEMATIC_COMPONENT_CONFLICT", "Device, footprint or anchor differs for " + part.ref, {props});
        const [localShape, localSymbol] = await Promise.all([
            eda.lib_Footprint.getGeometry(props.Footprint, "project"),
            eda.lib_Symbol.getGeometry(props.Symbol, "project"),
        ]);
        const {uuid: originalUuid, ...libraryShape} = part.library.footprintGeometry;
        const {uuid: localUuid, ...placedShape} = localShape ?? {};
        requireThat(originalUuid === part.footprint && localUuid === props.Footprint
            && equal(libraryShape, placedShape), "FOOTPRINT_CONFLICT",
        "Project library footprint geometry differs for " + part.ref,
        {expected: originalUuid, actual: localUuid});
        requireThat(equal(localSymbol?.pins, part.library.pins), "SYMBOL_CONFLICT",
            "Project library symbol pins differ for " + part.ref, {symbol: props.Symbol});
        const pinInfo = item.pinInfoMap;
        requireThat(pinInfo && typeof pinInfo === "object", "READ_INCOMPLETE",
            "No native pin map for " + part.ref);
        const observed = Object.fromEntries(Object.entries(pinInfo).map(([number, pin]) => [
            number, {number: pin.number, name: pin.name, net: pin.net},
        ]));
        const expected = Object.fromEntries(Object.entries(part.pins).map(([number, pin]) => [
            number, {number, ...pin},
        ]));
        requireThat(equal(observed, expected), "SCHEMATIC_NET_CONFLICT",
            "Schematic pin connections differ for " + part.ref, {expected, actual: observed});
        const nativePins = sourceValue(await eda.sch_SourcePin.getGeometry({
            ...target.source, primitiveId,
        }), "Cannot read placed pins for " + part.ref);
        pinsByRef.set(part.ref, nativePins);
        result.push({
            ref: part.ref, lcsc: part.lcsc, primitive: primitiveId, unique_id: uniqueId,
            properties: checkProperties(part.ref, "schematic", part.expected, props),
            missing_source: part.library.missing_source,
            local_device: props.Device, local_footprint: props.Footprint,
            footprint_name: props.FootprintName, library_footprint: part.footprint, pins: observed,
        });
    }

    const observed = wireKeys(wires.map(wire => ({net: wire.getState_Net(), line: wire.getState_Line()})));
    const expected = wireKeys(plannedWires(parts, pinsByRef));
    requireThat(equal(observed, expected), "SCHEMATIC_WIRE_CONFLICT",
        "Schematic wires differ from the pin endpoint plan", {expected, actual: observed});
    const drc = list(await eda.sch_Drc.check(true, false, true), "No detailed schematic electrical check result");
    requireThat(drc.length === 0, "SCHEMATIC_DRC_FAILED", "Schematic electrical check found violations", drc);
    return {kind: "matched", components: result, drc};
}

async function placeSchematic(target, parts) {
    // Preflight geometric collisions against library pins before writing. Then
    // regenerate from the actual installed/positioned symbols before adding wires.
    const predictedPins = new Map(parts.map(part => [
        part.ref, part.library.pins.map(pin => ({
            ...pin, x: part.anchor[0] + pin.x, y: part.anchor[1] + pin.y,
        })),
    ]));
    plannedWires(parts, predictedPins);

    const actualPins = new Map();
    for (const part of parts) {
        const added = sourceValue(await eda.sch_SourcePrimitiveComponent.add({
            ...target.source,
            name: part.library.name, libraryUuid: part.library.library,
            x: part.anchor[0], y: part.anchor[1], designator: part.ref,
        }), "Could not place " + part.ref);
        writes.components.push({ref: part.ref, primitive: added.primitiveId});
        requireThat(added.designator === part.ref, "SCHEMATIC_IDENTITY",
            "The editor placed an unexpected reference", added);
        actualPins.set(part.ref, sourceValue(await eda.sch_SourcePin.getGeometry({
            ...target.source, primitiveId: added.primitiveId,
        }), "Could not read placed pin endpoints for " + part.ref));
    }

    for (const wire of plannedWires(parts, actualPins)) {
        const added = sourceValue(await eda.sch_SourcePrimitiveWire.add({
            ...target.source, net: wire.net, line: wire.line,
        }), "Could not connect " + wire.ref + "." + wire.number);
        writes.wires.push({ref: wire.ref, pin: wire.number, primitive: added.primitiveId});
        requireThat(added.net === wire.net, "SCHEMATIC_NET_CONFLICT",
            "The editor assigned a different net", {wire, added});
    }
}

async function readAfterWrite(target, parts) {
    let lastError;
    for (let attempt = 0; attempt < 10; attempt++) {
        try {
            const schematic = await readSchematic(target, parts);
            if (schematic.kind === "matched") return schematic;
        } catch (error) {
            lastError = error;
            if (!["SCHEMATIC_SCOPE_CONFLICT", "SCHEMATIC_NET_CONFLICT", "SCHEMATIC_WIRE_CONFLICT",
                "SCHEMATIC_DRC_FAILED"].includes(error.code)) throw error;
        }
        await pause(400);
    }
    if (lastError) throw lastError;
    requireThat(false, "SCHEMATIC_NOT_READY", "The schematic did not reflect the completed source writes");
}

const pcbSettings = ["META", "CANVAS", "LAYER", "LAYER_PHYS", "RULE", "RULE_SELECTOR", "ACTIVE_LAYER",
    "RULE_TEMPLATE", "D3_ATTRIBUTE", "PREFERENCE", "PANELIZE", "SILK_OPTS"];

async function readPcb(target, schematic) {
    const {project, pcb} = target.target;
    await confirmActive(project, pcb);
    const source = await documentRecords(pcb);
    const extras = source.filter(record => !pcbSettings.includes(record.type)
        && !(record.type === "PRIMITIVE" && record.id?.startsWith('["PRIMITIVE",'))
        && !["COMPONENT", "PAD_NET", "NET", "ATTR"].includes(record.type));
    requireThat(args.operation === "check" || !extras.length, "PCB_SCOPE_CONFLICT", "PCB contains objects outside the circuit import",
        extras.map(({type, id}) => ({type, id})));
    const components = list(await eda.pcb_PrimitiveComponent.getAll(), "Cannot read PCB components");
    const nets = list(await eda.pcb_Net.getAllNetsName(), "Cannot read PCB net names").sort();
    if (!components.length && !nets.length
        && !source.some(record => ["COMPONENT", "PAD_NET", "NET", "ATTR"].includes(record.type))) {
        return {kind: "blank", components: [], nets};
    }

    const expected = schematic.components ?? [];
    const refs = components.map(component => component.getState_Designator()).sort();
    requireThat(expected.length && equal(refs, expected.map(item => item.ref).sort()),
        "PCB_SCOPE_CONFLICT", "PCB components differ. Full import could add, delete or replace components",
        {expected: expected.map(item => item.ref), actual: refs});
    const componentIds = components.map(component => component.getState_PrimitiveId()).sort();
    requireThat(equal(source.filter(record => record.type === "COMPONENT").map(record => record.id).sort(), componentIds)
        && (args.operation === "check" || source.filter(record => record.type === "ATTR").every(record => componentIds.includes(record.data?.parentId))),
    "PCB_SCOPE_CONFLICT", "PCB source contains component records with unexpected owners");
    const result = [];
    const netNames = new Set();
    let pcbNetlist;
    for (const item of expected) {
        const component = components.find(candidate => candidate.getState_Designator() === item.ref);
        const primitive = component.getState_PrimitiveId();
        const device = component.getState_Component();
        const footprint = component.getState_Footprint();
        const actual = {
            unique_id: component.getState_UniqueId(), lcsc: component.getState_SupplierId(),
            device: typeof device?.uuid === "string" ? device.uuid : device?.uuid?.uuid,
            footprint: footprint?.uuid, footprint_name: footprint?.name,
        };
        const identity = {
            unique_id: item.unique_id, lcsc: item.lcsc, device: item.local_device,
            footprint: item.local_footprint, footprint_name: item.footprint_name,
        };
        requireThat(equal(actual, identity) && device?.libraryUuid === project && footprint?.libraryUuid === project,
            "PCB_FOOTPRINT_CONFLICT", "PCB device or footprint differs for " + item.ref,
            {expected: identity, actual});
        pcbNetlist ??= JSON.parse(await eda.pcb_Net.getNetlist("JLCEDA"));
        const props = pcbNetlist.components?.[item.unique_id]?.props;
        requireThat(pcbNetlist.projectId === project && props?.Designator === item.ref
            && props.Device === actual.device && props.Footprint === actual.footprint,
        "PCB_FOOTPRINT_CONFLICT", "PCB netlist identity differs for " + item.ref);
        actual.properties = checkProperties(item.ref, "PCB", item.properties, props);
        const pads = list(await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(primitive),
            "Cannot read physical pads for " + item.ref).map(pad => ({
            id: pad.getState_PrimitiveId(), number: pad.getState_PadNumber(),
            owner: pad.getState_ParentComponentPrimitiveId(), net: pad.getState_Net(),
        }));
        requireThat(new Set(pads.map(pad => pad.id)).size === pads.length
            && pads.length === Object.keys(item.pins).length,
        "PCB_PAD_AMBIGUOUS", "PCB physical pad count or identity differs for " + item.ref, pads);
        for (const [number, pin] of Object.entries(item.pins)) {
            const matching = pads.filter(pad => pad.number === number);
            requireThat(matching.length === 1 && matching[0].owner === primitive && matching[0].net === pin.net,
                "PCB_PAD_CONFLICT", "PCB pad ownership, number or net differs for " + item.ref + "." + number,
                {expected: {owner: primitive, number, name: pin.name, net: pin.net}, actual: matching});
            netNames.add(pin.net);
        }
        result.push({ref: item.ref, primitive, ...actual, pads: pads.sort((a, b) => a.number.localeCompare(b.number))});
    }
    requireThat(equal(nets, [...netNames].sort()), "PCB_NET_CONFLICT",
        "PCB contains extra or missing nets", {expected: [...netNames].sort(), actual: nets});
    const padNetRecords = source.filter(record => record.type === "PAD_NET").map(record => {
        const [type, owner, number, pad] = JSON.parse(record.id);
        requireThat(type === "PAD_NET" && typeof pad === "string", "PCB_PAD_CONFLICT",
            "Unexpected native pad-net identity", record.id);
        return JSON.stringify([owner + pad, number, owner, record.data?.padNet]);
    }).sort();
    const actualPadNets = result.flatMap(component => component.pads.map(pad =>
        JSON.stringify([pad.id, pad.number, pad.owner, pad.net]))).sort();
    requireThat(equal(padNetRecords, actualPadNets), "PCB_PAD_CONFLICT",
        "PCB source pad-net records differ from the physical component pads",
        {expected: actualPadNets, actual: padNetRecords});
    return {kind: "matched", components: result, nets};
}

try {
    if (args.operation === "library") {
        stage = "library";
        return {status: "inspected", lcsc: args.lcsc, matches: await lookup(args.lcsc)};
    }
    const readOnly = args.operation === "verify" || args.operation === "check";
    if (!readOnly) requireLocalMode();
    if (args.operation === "create") {
        requireThat(!(await eda.dmt_Project.getCurrentProjectInfo())?.uuid,
            "TARGET_MISMATCH", "Project creation requires a bare desktop session");
        const roots = list(await eda.sys_FileSystem.getProjectsPaths(), "Cannot read local project directories");
        requireThat(roots.length > 0, "LOCAL_MODE_REQUIRED", "No local project directory is configured");
        const project = await eda.dmt_Project.createProject(
            args.name, args.name, undefined, undefined, undefined, undefined, "eprj3",
        );
        requireThat(project, "PROJECT_CREATE_FAILED", "Could not create local project " + args.name);
        return {status: "created", project, roots};
    }

    if (args.operation === "initialise") {
        // On Pro 4.1.128 waitForReady can succeed while the default Board
        // is still appearing. Never infer permission to create a second one.
        const deadline = Date.now() + 10000;
        let observed = false;
        for (;;) {
            requireLocalMode();
            try {
                const {target} = await selectTarget(args.project);
                await waitForDisk(args.project);
                return {status: "created", project: args.project, target};
            } catch (error) {
                if (error.code !== "OUT_OF_SCOPE_DOCUMENTS") throw error;
                const counts = Object.values(error.differences).map(items => items.length);
                if (counts.some(n => n > 1)) throw error;
                observed ||= counts.some(n => n > 0);
                if (Date.now() >= deadline) {
                    if (args.autoBoard !== false || observed) throw error;
                    break;
                }
                await pause(150);
            }
        }
        // Older desktops may leave an empty tree for explicit initialisation.
        await readyProject(args.project);
        requireLocalMode();
        const empty = await Promise.all([
            eda.dmt_Board.getAllBoardsInfo(),
            eda.dmt_Schematic.getAllSchematicsInfo(),
            eda.dmt_Pcb.getAllPcbsInfo(),
        ]);
        requireThat(empty.every(docs => Array.isArray(docs) && docs.length === 0),
            "TARGET_MISMATCH", "Project document tree changed before creation");
        requireThat(await eda.dmt_Board.createBoard(), "BOARD_CREATE_FAILED",
            "Could not create the linked Board, schematic and PCB");
        await waitForDisk(args.project);
        const {target} = await selectTarget(args.project);
        return {status: "created", project: args.project, target};
    }

    if (args.operation === "target") {
        const selected = await selectTarget(args.project, args.target);
        return {status: "target", target: selected.target};
    }

    const target = await selectTarget(args.target.project, args.target);
    const {project, page, pcb, schematic: schUuid} = target.target;
    stage = "library";
    const parts = await resolveParts(args.spec);
    stage = "schematic_preflight";
    await selectDocument(project, page);
    let schematic = await readSchematic(target, parts);
    if (!readOnly && schematic.kind === "blank") {
        for (const part of parts) {
            checkProperties(part.ref, "library", part.property_overrides ?? {}, part.library.properties);
        }
    }
    stage = "pcb_preflight";
    await selectDocument(project, pcb);
    let board = await readPcb(target, schematic);

    if (readOnly) {
        requireThat(schematic.kind === "matched" && board.kind === "matched",
            "PERSISTENCE_MISMATCH", "The reopened project does not contain the requested circuit",
            {schematic: schematic.kind, pcb: board.kind});
    } else if (board.kind === "blank") {
        if (schematic.kind === "blank") {
            stage = "schematic_write";
            await selectDocument(project, page);
            await placeSchematic(target, parts);
            await waitForDisk(project);
            schematic = await readAfterWrite(target, parts);
            await confirmActive(project, page);
            requireThat(await eda.sch_Document.save(), "SCHEMATIC_SAVE_FAILED", "The schematic save failed");
            await waitForDisk(project);
        }

        stage = "pcb_import";
        await selectDocument(project, pcb);
        board = await readPcb(target, schematic);
        requireThat(board.kind === "blank", "PCB_SCOPE_CONFLICT", "PCB changed during schematic preparation");
        await confirmActive(project, pcb);
        writes.imports++;
        requireThat(await eda.pcb_Document.importChanges(schUuid, true), "PCB_IMPORT_FAILED", "The native import failed");
        stage = "pcb_verify";
        board = await readPcb(target, schematic);
        requireThat(board.kind === "matched", "PCB_IMPORT_INCOMPLETE", "The imported PCB still reads blank");
        await confirmActive(project, pcb);
        requireThat(await eda.pcb_Document.save(), "PCB_SAVE_FAILED", "The native PCB save failed");
        await waitForDisk(project);
    }
    const status = readOnly ? "verified" : writes.imports ? "applied" : "already_matched";
    return {status, target: target.target, writes, observed: {schematic, pcb: board}};
} catch (error) {
    return {
        status: "failed", stage, writes, target: args.target,
        error: {code: error.code ?? "NATIVE_OPERATION_FAILED", message: error.message ?? String(error)},
        differences: error.differences,
    };
}
