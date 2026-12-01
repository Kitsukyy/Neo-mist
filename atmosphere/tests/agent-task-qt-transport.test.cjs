"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { QtAgentTaskTransport } = require("../src/scripts/agent-task-qt-transport.js");

class Signal {
  constructor() { this.listeners = new Set(); }
  connect(fn) { this.listeners.add(fn); }
  disconnect(fn) { this.listeners.delete(fn); }
  emit(value) { for (const fn of this.listeners) fn(value); }
}

function fakeEngine() {
  const agentEvent = new Signal();
  const calls = [];
  const engine = { agentEvent };
  for (const method of ["start", "respond", "cancel", "inspect"]) {
    engine[method] = (raw, callback) => {
      const payload = JSON.parse(raw);
      calls.push([method, payload]);
      const result = method === "start" ? {accepted:true,task_id:payload.task_id,
        session_id:payload.session_id,project_id:payload.project_id} :
        method === "inspect" ? {accepted:true,task_id:payload.task_id,run_id:payload.run_id} :
        {accepted:true};
      queueMicrotask(() => callback(JSON.stringify(result)));
      if (method === "inspect") queueMicrotask(() => agentEvent.emit(JSON.stringify({type:"inspection",
        ...payload,status:"review_required",automatic_replay:false,operations:[]})));
    };
  }
  return {engine,calls,agentEvent};
}

test("Qt transport separates worker events from chat and waits for durable inspection", async () => {
  const {engine,calls,agentEvent}=fakeEngine();
  const transport=new QtAgentTaskTransport(engine);
  const events=[];
  const payload={intent:"agent_task",task_id:"task-1",conversation_id:"conversation-1",
    session_id:"session-1",project_id:"project-A",selected_model:"local",task_text:"edit",
    workspace_root:"/tmp/synthetic"};
  const ack=await transport.start(payload,event=>events.push(event));
  assert.equal(ack.accepted,true);
  agentEvent.emit(JSON.stringify({type:"started",task_id:"task-1",conversation_id:"conversation-1",
    session_id:"session-1",project_id:"project-A"}));
  assert.equal(events.length,1);
  const recovered=await transport.inspect({task_id:"task-1",run_id:"run-1",project_id:"project-A"});
  assert.equal(recovered.status,"review_required");
  assert.equal(calls.filter(([method])=>method==="start").length,1);
  assert.equal(calls.filter(([method])=>method==="inspect").length,1);
  transport.close();
  assert.equal(agentEvent.listeners.size,0);
});

test("Qt transport rejects malformed host responses", async () => {
  const {engine}=fakeEngine();
  engine.start=(raw,callback)=>queueMicrotask(()=>callback(JSON.stringify({error:"denied"})));
  const transport=new QtAgentTaskTransport(engine);
  await assert.rejects(()=>transport.start({task_id:"task-1"},()=>{}),/denied/);
  transport.close();
});
