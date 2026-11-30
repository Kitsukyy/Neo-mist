"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { mountAgentTaskPanel } = require("../src/scripts/agent-task-panel.js");

class Element {
  constructor(tag) { this.tagName=tag; this.children=[]; this.attributes={}; this.listeners={}; this.dataset={};
    this.textContent=""; this.value=""; this.disabled=false; }
  setAttribute(key,value) { this.attributes[key]=value; }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); return node; }
  addEventListener(name,fn) { this.listeners[name]=fn; }
  click() { return this.listeners.click?.(); }
  remove() { this.removed=true; }
  find(action) { if(this.dataset.action===action)return this; for(const child of this.children){const found=child.find?.(action);if(found)return found;} return null; }
}

const document={createElement:(tag)=>new Element(tag)};
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test("panel asks before editing, keeps the captured project, and inspects without retry", async()=>{
  const container=new Element("main");
  let current={project_id:"project-A",project_name:"A",conversation_id:"conv-A",session_id:"conv-A",
    selected_model:"local",workspace_root:null};
  const calls=[];
  const values=new Map();
  const storage={setItem:(key,value)=>values.set(key,value),getItem:(key)=>values.get(key)||null};
  const adapter={
    async start(payload,onEvent){calls.push(["start",payload]);this.onEvent=onEvent;return {...payload,state:"preparing"};},
    async respond(...args){calls.push(["respond",...args]);return {accepted:true};},
    async cancel(...args){calls.push(["cancel",...args]);return {requested:true};},
    async inspect(...args){calls.push(["inspect",...args]);return {state:"interrupted",resume_decision:"review_required",
      automatic_replay:false,operations:[{state:"unknown",effect_state:"unknown"}]};},
  };
  const panel=mountAgentTaskPanel({document,container,adapter,getContext:async()=>current,
    chooseWorkspace:async()=>"/tmp/synthetic-project",storage,autoRecover:false});
  const prompt=panel.element.children.find(child=>child.tagName==="textarea");
  prompt.value="Mude READY para HELLO";
  await panel.element.find("start").click();
  await flush();
  assert.equal(calls[0][1].intent,"agent_task");
  assert.equal(calls[0][1].project_id,"project-A");
  assert.equal(calls[0][1].workspace_root,"/tmp/synthetic-project");
  const taskId=calls[0][1].task_id;
  current={...current,project_id:"project-B",project_name:"B"};
  adapter.onEvent({type:"authorization_required",task_id:taskId,project_id:"project-A",action_id:"call-1",
    conversation_id:"conv-A",session_id:"conv-A",profile_id:"profile",project_binding:{key:"project-A"},
    workspace_root:"/tmp/synthetic-project",workspace_sha256:"a".repeat(64),run_id:"run-1",
    tool:"edit_file",capability:"write",effects:"workspace",resource:"hello.txt",safe_summary:"READY → HELLO"});
  const allow=panel.element.find("allow");
  assert.ok(allow);
  const status=panel.element.children.find(child=>child.attributes.role==="status");
  assert.match(status.textContent,/projeto project-A/);
  const actionList=panel.element.children.find(child=>child.tagName==="ol");
  const projectLine=actionList.children[0].children.find(child=>child.tagName==="p"&&child.textContent.startsWith("Projeto associado:"));
  assert.equal(projectLine.textContent,"Projeto associado: project-A");
  await allow.click();
  assert.deepEqual(calls.find(row=>row[0]==="respond"),["respond",taskId,"call-1","allow"]);
  adapter.onEvent({type:"completed",task_id:taskId,project_id:"project-A",run_id:"run-1",report:{state:"completed"}});
  const recovered=await panel.recover("run-1",{task_id:taskId,project_id:"project-A",conversation_id:"conv-A",
    session_id:"conv-A",profile_id:"profile",project_binding:{key:"project-A"},workspace_root:"/tmp/synthetic-project",
    workspace_sha256:"a".repeat(64)});
  assert.equal(recovered.automatic_replay,false);
  assert.equal(calls.find(row=>row[0]==="inspect")[2],"project-A");
  assert.match(panel.element.children.find(child=>child.attributes.role==="status").textContent,/Efeito sem confirmação/);
  const reopened=mountAgentTaskPanel({document,container:new Element("main"),adapter,getContext:async()=>current,
    chooseWorkspace:async()=>"/tmp/unused",storage,autoRecover:false});
  const beforeStart=calls.filter(row=>row[0]==="start").length;
  const last=await reopened.recoverLast();
  assert.equal(last.resume_decision,"review_required");
  assert.equal(calls.filter(row=>row[0]==="start").length,beforeStart);
  assert.equal(calls.filter(row=>row[0]==="inspect").length,2);
});

test("destroying a live panel requests cooperative cancellation",async()=>{
  const calls=[];
  const adapter={async start(payload,onEvent){this.onEvent=onEvent;return payload;},
    async cancel(taskId){calls.push(taskId);return {requested:true};},
    async respond(){},async inspect(){}};
  const container=new Element("main");
  const panel=mountAgentTaskPanel({document,container,adapter,
    getContext:async()=>({project_id:"project",conversation_id:"conversation",session_id:"conversation",
      selected_model:"local",workspace_root:"/tmp/project"}),chooseWorkspace:async()=>"/tmp/project",autoRecover:false});
  panel.element.children.find(child=>child.tagName==="textarea").value="inspect a file";
  await panel.element.find("start").click();
  const active=panel.getActiveTask();
  await panel.destroy();
  assert.equal(calls[0],active.task_id);
  assert.equal(panel.element.removed,true);
});
