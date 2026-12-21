const {project, pcb, ids, clear, expected} = __CLI__.args;
const editor = eda.dmt_EditorControl;
const selection = eda.pcb_SelectControl;
let tab = __CLI__.args.tab;

function assert(condition, message) {
    if (!condition) throw Error(message);
}
async function current() {
    const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    assert(eda.sys_Environment.isHalfOfflineMode() && doc?.documentType === 3 &&
        doc.uuid === pcb && doc.parentProjectUuid === project && doc.tabId === tab,
        "TARGET_MISMATCH: Active editor, mode or project changed.");
}
async function source() {
    await current();
    const text = await eda.sys_FileManager.getDocumentSource();
    await current();
    const split = text.indexOf("\n");
    const [raw, data] = text.slice(0,split).trimEnd().split("||");
    assert(split > 0 && JSON.parse(raw).type === "DOCHEAD" && data.endsWith("|"),
        "TARGET_MISMATCH: Missing PCB header.");
    const header = JSON.parse(data.slice(0,-1));
    assert(header.uuid === pcb && header.docType === "PCB", "TARGET_MISMATCH: Source mismatch.");
    delete header.client;
    delete header.updateTime;
    delete header.version;
    return sha256(JSON.stringify(header) + text.slice(split));
}
async function selected() {
    await current();
    const value = await selection.getAllSelectedPrimitives_PrimitiveId();
    assert(Array.isArray(value), "UNSUPPORTED_METHOD: Missing editor selection.");
    return value;
}
function same(a,b) {
    return a.length === b.length && new Set(a).size === b.length && a.every(id => b.includes(id));
}

if (__CLI__.args.open === true) {
    assert(eda.sys_Environment.isHalfOfflineMode() &&
        (await eda.dmt_Project.getCurrentProjectInfo())?.uuid === project &&
        await eda.dmt_Project.waitForReady(project,15000),
        "PROJECT_NOT_READY: Wrong project or desktop mode.");
    tab = await editor.openDocument(pcb);
    assert(tab && await editor.waitForDocumentReady(tab,15000) && await editor.activateDocument(tab),
        "DOCUMENT_NOT_READY: Cannot open the selected PCB.");
}
const before = await source();
const old = await selected();
if (!expected) return {tab, selection:old, source:before};
assert(before === expected, "DESIGN_CHANGED: Editor changed before selection.");
assert(old.length === 0 || same(old,ids), "SELECTION_CHANGED: Another selection exists.");
let bounds = null;
if (ids.length) {
    await current();
    if (!old.length) await selection.doSelectPrimitives(ids);
    assert(same(await selected(),ids), "SELECTION_CHANGED: Selection did not match the requested items.");
    await current();
    bounds = await editor.zoomToSelectedPrimitives(tab);
    assert(bounds && ["left","right","top","bottom"].every(key=>Number.isFinite(bounds[key])),
        "UNSUPPORTED_METHOD: Missing viewport bounds.");
}
if (clear) {
    assert(same(await selected(),ids), "SELECTION_CHANGED: Selection changed before clearing.");
    await current();
    await selection.clearSelected();
}
const after = await selected();
assert(same(after,clear ? [] : ids), "SELECTION_CHANGED: Unexpected final selection.");
assert(await source() === expected, "DESIGN_CHANGED: Editor changed during focus.");
return {tab, previous:old, selected:ids, selection:after, bounds_mil:bounds};

// The headless editor has TextEncoder but no SubtleCrypto. Keep the board
// source inside the editor, including when it exceeds the CLI request limit.
function sha256(text) {
    const k = [
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2,
    ];
    const bytes = new TextEncoder().encode(text);
    const data = new Uint8Array(Math.ceil((bytes.length+9)/64)*64);
    data.set(bytes);
    data[bytes.length] = 0x80;
    const view = new DataView(data.buffer);
    view.setUint32(data.length-8,Math.floor(bytes.length/0x20000000));
    view.setUint32(data.length-4,bytes.length*8);
    const state = new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
        0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);
    const w = new Uint32Array(64);
    const rot = (n,s) => n>>>s | n<<(32-s);
    for(let i=0; i<data.length; i+=64) {
        for(let j=0;j<16;j++) w[j]=view.getUint32(i+4*j);
        for(let j=16;j<64;j++) {
            const x=w[j-15], y=w[j-2];
            w[j]=w[j-16]+(rot(x,7)^rot(x,18)^(x>>>3))+w[j-7]+(rot(y,17)^rot(y,19)^(y>>>10));
        }
        let [a,b,c,d,e,f,g,h]=state;
        for(let j=0;j<64;j++) {
            const t=h+(rot(e,6)^rot(e,11)^rot(e,25))+((e&f)^(~e&g))+k[j]+w[j];
            const u=(rot(a,2)^rot(a,13)^rot(a,22))+((a&b)^(a&c)^(b&c));
            h=g; g=f; f=e; e=(d+t)|0; d=c; c=b; b=a; a=(t+u)|0;
        }
        [a,b,c,d,e,f,g,h].forEach((v,j)=>state[j]+=v);
    }
    return Array.from(state,x=>x.toString(16).padStart(8,"0")).join("");
}
