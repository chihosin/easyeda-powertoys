import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../src/py/easyeda_powertoys/bridge/focus.js", import.meta.url),"utf8");
const run = new (Object.getPrototypeOf(async function(){}).constructor)("eda","__CLI__",source);
const target={project:"p",pcb:"b",tab:"tab"};
function fixture() {
    const state={selected:[],changes:[],doc:"b",body:"⚡→☀✓".repeat(120000)};
    const eda={
        sys_Environment:{isHalfOfflineMode:()=>true},
        sys_FileManager:{getDocumentSource:()=> '{"type":"DOCHEAD"}||{"uuid":"b","docType":"PCB","updateTime":1}|\n'+state.body},
        dmt_SelectControl:{getCurrentDocumentInfo:()=>({uuid:state.doc,tabId:"tab",documentType:3,parentProjectUuid:"p"})},
        pcb_SelectControl:{
            getAllSelectedPrimitives_PrimitiveId:()=>state.selected,
            doSelectPrimitives:ids=>{state.changes.push("select");state.selected=ids;if(state.switch)state.doc="other";},
            clearSelected:()=>{state.changes.push("clear");state.selected=[];},
        },
        dmt_EditorControl:{zoomToSelectedPrimitives:()=>{state.changes.push("zoom");return {left:1,right:2,top:3,bottom:0};}},
    };
    return {state,call:(args={})=>run(eda,{args:{...target,...args}})};
}

test("Pro reads Unicode board locally and checks the exact selection before clearing",async()=>{
    const {state,call}=fixture();
    const {source:expected}=await call();
    assert.equal(expected, createHash("sha256").update('{"uuid":"b","docType":"PCB"}\n'+state.body).digest("hex"));
    const args={ids:["a","b"],expected};
    await call(args);
    assert.deepEqual((await call({...args,clear:true})).selection,[]);
    assert.deepEqual(state.changes,["select","zoom","zoom","clear"]);
});

test("Concurrent edit, selection or tab changes never trigger a fallback action",async()=>{
    const {state,call}=fixture();
    const {source:expected}=await call();
    const args={expected,ids:["new"],clear:true};
    state.body+="x";
    await assert.rejects(call(args),/DESIGN_CHANGED/);
    state.body=state.body.slice(0,-1);
    state.selected=["user"];
    await assert.rejects(call(args),/SELECTION_CHANGED/);
    assert.deepEqual(state.changes,[]);
    state.selected=[];
    state.switch=true;
    await assert.rejects(call(args),/TARGET_MISMATCH/);
    assert.deepEqual(state.changes,["select"]);
});
