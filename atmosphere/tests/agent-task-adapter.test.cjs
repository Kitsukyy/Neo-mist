"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { AgentTaskAdapter } = require("../src/scripts/agent-task-adapter.js");
const projectBinding = (key) => ({ key, revision: "rev-4" });
const workspaceHash = "a".repeat(64);

function harness() {
  const calls = [];
  const runs = new Map();
  const transport = {
    async start(payload, onEvent) {
      calls.push(["start", payload]);
      const run = { payload, onEvent };
      runs.set(payload.task_id, run);
      return {
        run_id: `run-${payload.task_id}`,
        session_id: payload.session_id,
        project_id: payload.project_id,
        profile_id: "profile-local",
        project_binding: payload.project_id ? projectBinding(payload.project_id) : null,
        workspace_sha256: workspaceHash,
        state: "preparing",
      };
    },
    async respond(payload) { calls.push(["respond", payload]); return { accepted: true }; },
    async cancel(payload) { calls.push(["cancel", payload]); return { requested: true }; },
    async inspect(payload) {
      calls.push(["inspect", payload]);
      return runs.get(payload.run_id)?.inspection || {
        run_id: payload.run_id,
        project_id: "project-A",
        profile_id: "profile-local",
        session_id: payload.session_id,
        project_binding: projectBinding("project-A"),
        workspace_sha256: workspaceHash,
        operations: [],
      };
    },
  };
  return { adapter: new AgentTaskAdapter(transport), calls, runs };
}

function task(taskId, projectId) {
  return {
    task_id: taskId,
    conversation_id: `conversation-${taskId}`,
    session_id: `session-${taskId}`,
    project_id: projectId,
    selected_model: "local-model",
    task_text: "Read hello.txt, change one word, and verify it.",
    workspace_root: "/tmp/agent-test",
  };
}

test("starts an explicit agent task and freezes project/session binding", async () => {
  const { adapter, calls } = harness();
  const result = await adapter.start(task("t1", "project-A"));
  assert.equal(calls[0][1].intent, "agent_task");
  assert.equal(result.project_id, "project-A");
  assert.equal(result.project_binding.key, "project-A");
  assert.equal(result.workspace_sha256, workspaceHash);
  assert.equal(result.session_id, "session-t1");
});

test("keeps events and authorization on the original project after UI switches project", async () => {
  const { adapter, calls, runs } = harness();
  const events = [];
  await adapter.start(task("t1", "project-A"), (event) => events.push(event));
  // The UI may now select project B for a new task. That cannot rewrite t1.
  await adapter.start(task("t2", "project-B"));
  const emit = runs.get("t1").onEvent;
  assert.equal(emit({ type: "authorization_required", task_id: "t1", conversation_id: "conversation-t1", profile_id: "profile-local", run_id: "run-t1",
    session_id: "session-t1", project_id: "project-B", action_id: "a1", call_id: "c1", tool: "edit_file",
    project_binding: projectBinding("project-B"), workspace_sha256: workspaceHash,
    safe_summary: "Edit hello.txt" }), false);
  assert.equal(emit({ type: "authorization_required", task_id: "t1", conversation_id: "conversation-t1", profile_id: "profile-local", run_id: "run-t1",
    session_id: "session-t1", project_id: "project-A", action_id: "a1", call_id: "c1", tool: "edit_file",
    project_binding: projectBinding("project-A"), workspace_sha256: workspaceHash,
    safe_summary: "Edit hello.txt", arguments: { content: "unfiltered" } }), true);
  assert.equal(events[0].project_id, "project-A");
  assert.equal(events[0].call_id, "c1");
  assert.equal(Object.hasOwn(events[0], "arguments"), false);
  await adapter.respond("t1", "a1", "deny");
  assert.equal(calls.at(-1)[0], "respond");
  assert.equal(calls.at(-1)[1].project_id, "project-A");
  assert.equal(calls.at(-1)[1].project_binding.key, "project-A");
  assert.equal(calls.at(-1)[1].decision, "deny");
});

test("requires explicit per-action authorization and never creates a local grant", async () => {
  const { adapter, calls, runs } = harness();
  await adapter.start(task("t1", null));
  await assert.rejects(() => adapter.respond("t1", "missing", "allow"), /not pending/);
  runs.get("t1").onEvent({ type: "authorization_required", task_id: "t1", conversation_id: "conversation-t1", profile_id: "profile-local", run_id: "run-t1",
    session_id: "session-t1", project_id: null, action_id: "a1", call_id: "c1", tool: "edit_file",
    project_binding: null, workspace_sha256: workspaceHash, safe_summary: "Edit hello.txt" });
  await adapter.respond("t1", "a1", "allow");
  assert.equal(calls.at(-1)[1].decision, "allow");
  assert.equal(Object.hasOwn(calls.at(-1)[1], "grant"), false);
  await assert.rejects(() => adapter.respond("t1", "a1", "allow"), /not pending/);
});

test("cancel targets the active run and waits for engine outcome", async () => {
  const { adapter, calls } = harness();
  await adapter.start(task("t1", "project-A"));
  const result = await adapter.cancel("t1");
  assert.equal(result.requested, true);
  assert.deepEqual(calls.at(-1), ["cancel", {
    task_id: "t1", run_id: "run-t1", conversation_id: "conversation-t1", session_id: "session-t1",
    project_id: "project-A", profile_id: "profile-local", project_binding: projectBinding("project-A"),
    workspace_sha256: workspaceHash, workspace_root: "/tmp/agent-test",
  }]);
});

test("reopen inspection refuses unknown effects and does not retry", async () => {
  const { adapter, calls, runs } = harness();
  runs.set("run-t1", { inspection: {
    run_id: "run-t1", project_id: "project-A", profile_id: "profile-local",
    session_id: "session-t1", project_binding: projectBinding("project-A"),
    workspace_sha256: workspaceHash, operations: [
      { state: "unknown", effect_state: "unknown" },
    ],
  } });
  const expected = { task_id: "t1", conversation_id: "conversation-t1", session_id: "session-t1",
    profile_id: "profile-local", project_binding: projectBinding("project-A"),
    workspace_root: "/tmp/agent-test", workspace_sha256: workspaceHash };
  const recovered = await adapter.inspect("run-t1", "project-A", expected);
  assert.equal(recovered.resume_decision, "review_required");
  assert.equal(recovered.automatic_replay, false);
  assert.equal(calls.filter(([name]) => name === "inspect").length, 1);
  assert.equal(calls.some(([name]) => name === "start"), false);
  await assert.rejects(() => adapter.inspect("run-t1", "project-B", expected), /binding changed/);
  assert.equal(calls.at(-1)[1].workspace_sha256, workspaceHash);
  assert.equal(calls.at(-1)[1].conversation_id, "conversation-t1");
});

test("deduplicates repeated events and passes terminal receipts with the captured project", async () => {
  const { adapter, runs } = harness();
  const events = [];
  await adapter.start(task("t1", "project-A"), (event) => events.push(event));
  const event = { event_id: "evt-1", type: "completed", task_id: "t1", conversation_id: "conversation-t1", profile_id: "profile-local", run_id: "run-t1",
    session_id: "session-t1", project_id: "project-A", project_binding: projectBinding("project-A"),
    workspace_sha256: workspaceHash, receipt: { status: "succeeded", path: "hello.txt" } };
  assert.equal(runs.get("t1").onEvent(event), true);
  assert.equal(runs.get("t1").onEvent(event), false);
  assert.equal(events.length, 1);
  assert.equal(events[0].project_id, "project-A");
  assert.deepEqual(events[0].receipt, event.receipt);
});
