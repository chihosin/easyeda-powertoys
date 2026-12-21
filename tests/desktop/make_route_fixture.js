// This script runs on the new disposable file created by make_route_fixture.py.
const {project} = __CLI__.args;
if (!await eda.dmt_Project.waitForReady(project) ||
    (await eda.dmt_Project.getCurrentProjectInfo())?.uuid !== project) throw Error("Wrong test project.");
const board = await eda.dmt_Board.createBoard();
if (!board || !await eda.dmt_Project.waitForReady(project)) throw Error("Board creation failed.");
const info = await eda.dmt_Board.getBoardInfo(board);
if (info.parentProjectUuid !== project || !info.pcb?.uuid) throw Error("Missing PCB membership.");
const pcb = info.pcb.uuid;
const tab = await eda.dmt_EditorControl.openDocument(pcb);
if (!tab || !await eda.dmt_EditorControl.waitForDocumentReady(tab)) throw Error("PCB not ready.");
const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
if (doc?.uuid !== pcb || doc.parentProjectUuid !== project || doc.tabId !== tab) throw Error("Wrong PCB.");
const edge = eda.pcb_MathPolygon.createPolygon([0,0,"L",1200,0,1200,800,0,800,0,0]);
await eda.pcb_PrimitivePolyline.create("",11,edge,5,true);
for (const [number,x,y,layer,net] of [
    ["1",200,240,1,"SIG"], ["2",1000,240,1,"SIG"],
    ["3",200,560,1,"KEEP"], ["4",1000,560,2,"KEEP"]
]) {
    await eda.pcb_PrimitivePad.create(layer,number,x,y,0,["ELLIPSE",64,64],net,null,0,0,0,false,0);
}
await eda.pcb_PrimitiveLine.create("KEEP",1,200,560,600,560,12,true);
await eda.pcb_PrimitiveVia.create("KEEP",600,560,16,32,0,null,null,true);
await eda.pcb_PrimitiveLine.create("KEEP",2,600,560,1000,560,12,true);
if (!await eda.pcb_Document.save()) throw Error("Fixture save failed.");
return {project,board,pcb,net:"SIG"};
