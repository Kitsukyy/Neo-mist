"use strict";

/**
 * Presentation-side adapter for the desktop agent contract.
 *
 * `transport` is deliberately injected: the Qt/WebChannel method names and
 * engine lifetime are owned by the desktop host, not guessed here. It must
 * implement start(payload, onEvent), respond(payload), cancel(payload), and
 * inspect(payload); optional resume(payload) must invoke the engine's normal
 * recovery path and fresh Policy Gate checks.
 */
class AgentTaskAdapter {
  constructor(transport) {
    for (const method of ["start", "respond", "cancel", "inspect"]) {
      if (typeof transport?.[method] !== "function") {
        throw new TypeError(`transport.${method} must be a function`);
      }
    }
    this.transport = transport;
    this.tasks = new Map();
  }

  async start(input, onEvent = () => {}) {
    const task = validateStart(input);
    if (this.tasks.has(task.task_id)) throw new Error("task_id already active");
    const record = {
      ...task,
      run_id: null,
      state: "starting",
      pending: new Map(),
      delivered: new Set(),
    };
    this.tasks.set(task.task_id, record);
    try {
      const created = await this.transport.start({
        intent: "agent_task",
        task_id: task.task_id,
        conversation_id: task.conversation_id,
        session_id: task.session_id,
        project_id: task.project_id,
        selected_model: task.selected_model,
        task_text: task.task_text,
        workspace_root: task.workspace_root,
      }, (event) => this._receive(record, event, onEvent));
      if (!created || typeof created !== "object") throw new Error("Engine did not acknowledge the task");
      if (created.project_id !== record.project_id || created.session_id !== record.session_id) {
        throw new Error("Engine returned a mismatched session or project binding");
      }
      if (created.run_id) {
        if (record.run_id && record.run_id !== created.run_id) throw new Error("Engine returned a mismatched run_id");
        record.run_id = created.run_id;
      }
      record.profile_id = created.profile_id ?? null;
      record.project_binding = created.project_binding ?? null;
      record.workspace_sha256 = created.workspace_sha256 ?? null;
      record.state = created.state ?? "preparing";
      return publicTask(record);
    } catch (error) {
      this.tasks.delete(task.task_id);
      throw error;
    }
  }

  async respond(taskId, actionId, decision) {
    if (decision !== "allow" && decision !== "deny") throw new TypeError("decision must be allow or deny");
    const task = this._task(taskId);
    const pending = task.pending.get(actionId);
    if (!pending || pending.status !== "pending") throw new Error("authorization is not pending");
    pending.status = "responding";
    try {
      // This is only a human decision sent to the engine. It creates no local grant.
      const result = await this.transport.respond({
        task_id: task.task_id,
        run_id: task.run_id,
        action_id: actionId,
        call_id: pending.call_id,
        decision,
        conversation_id: task.conversation_id,
        session_id: task.session_id,
        project_id: task.project_id,
        profile_id: task.profile_id,
        project_binding: task.project_binding,
        workspace_sha256: task.workspace_sha256,
        workspace_root: task.workspace_root,
      });
      pending.status = decision === "allow" ? "allowed" : "denied";
      return result;
    } catch (error) {
      pending.status = "pending";
      throw error;
    }
  }

  async cancel(taskId) {
    const task = this._task(taskId);
    return this.transport.cancel({
      task_id: task.task_id,
      run_id: task.run_id,
      conversation_id: task.conversation_id,
      session_id: task.session_id,
      project_id: task.project_id,
      profile_id: task.profile_id,
      project_binding: task.project_binding,
      workspace_sha256: task.workspace_sha256,
      workspace_root: task.workspace_root,
    });
  }

  /** Read durable engine state after close/reopen; never retries an operation. */
  async inspect(runId, expectedProjectId, expected = {}) {
    const result = await this.transport.inspect({
      run_id: runId,
      task_id: expected.task_id,
      conversation_id: expected.conversation_id,
      session_id: expected.session_id,
      project_id: expectedProjectId,
      profile_id: expected.profile_id,
      project_binding: expected.project_binding,
      workspace_root: expected.workspace_root,
      workspace_sha256: expected.workspace_sha256,
    });
    if (!result || result.run_id !== runId) throw new Error("Engine receipt/run mismatch");
    if (result.project_id !== expectedProjectId) throw new Error("Project binding changed; resume refused");
    if (expected.profile_id && result.profile_id !== expected.profile_id) throw new Error("Profile binding changed; resume refused");
    if (expected.session_id && result.session_id !== expected.session_id) throw new Error("Session binding changed; resume refused");
    if (expected.project_binding && stableJson(result.project_binding) !== stableJson(expected.project_binding)) {
      throw new Error("Project revision changed; resume refused");
    }
    if (expected.workspace_sha256 && result.workspace_sha256 !== expected.workspace_sha256) {
      throw new Error("Workspace binding changed; resume refused");
    }
    const unknown = (result.operations || []).some((operation) =>
      operation.state === "unknown" || operation.effect_state === "unknown" ||
      operation.state === "executing");
    if (unknown) return { ...result, resume_decision: "review_required", automatic_replay: false };
    return { ...result, resume_decision: "inspect_only", automatic_replay: false };
  }

  _receive(task, event, onEvent) {
    if (!isObject(event) || typeof event.type !== "string") return false;
    if (event.task_id !== task.task_id || event.conversation_id !== task.conversation_id ||
        event.session_id !== task.session_id || event.project_id !== task.project_id) return false;
    if (task.profile_id && event.profile_id !== task.profile_id) return false;
    if (task.project_binding && stableJson(event.project_binding) !== stableJson(task.project_binding)) return false;
    if (task.workspace_sha256 && event.workspace_sha256 !== task.workspace_sha256) return false;
    if (task.workspace_root && event.workspace_root && event.workspace_root !== task.workspace_root) return false;
    if (task.run_id && event.run_id !== task.run_id) return false;
    if (!task.run_id && event.run_id) task.run_id = event.run_id;
    if (!task.profile_id && event.profile_id) task.profile_id = event.profile_id;
    if (!task.project_binding && event.project_binding) task.project_binding = event.project_binding;
    if (!task.workspace_sha256 && event.workspace_sha256) task.workspace_sha256 = event.workspace_sha256;
    if (event.type === "authorization_required") {
      if (typeof event.action_id !== "string" || !event.action_id ||
          typeof event.call_id !== "string" || !event.call_id ||
          typeof event.tool !== "string" || typeof event.safe_summary !== "string") return false;
      if (task.pending.has(event.action_id)) return false;
      task.pending.set(event.action_id, { status: "pending", call_id: event.call_id });
    } else if (!["started", "progress", "action_started", "action_result", "verification", "agent_message",
      "notice", "completed", "needs_input", "failed", "cancelled"].includes(event.type)) {
      return false;
    }
    const id = event.event_id || `${event.type}:${event.sequence ?? ""}:${event.action_id ?? ""}`;
    if (task.delivered.has(id)) return false;
    task.delivered.add(id);
    task.state = event.state || task.state;
    const viewEvent = { type: event.type };
    for (const field of ["event_id", "sequence", "state", "reason", "summary", "action_id", "call_id", "tool",
      "safe_summary", "capability", "effects", "execution_mode", "resource", "receipt", "error", "result",
      "text", "report", "operations", "automatic_replay", "restores_permissions", "conversation_id",
      "profile_id", "project_binding", "workspace_root", "workspace_sha256", "workspace", "model_id",
      "model_provider", "simulated", "available_tools"]) {
      if (Object.hasOwn(event, field)) viewEvent[field] = event[field];
    }
    Object.assign(viewEvent, {
      task_id: task.task_id,
      run_id: task.run_id,
      session_id: task.session_id,
      project_id: task.project_id,
    });
    onEvent(viewEvent);
    return true;
  }

  _task(id) {
    const task = this.tasks.get(id);
    if (!task) throw new Error("unknown task_id");
    return task;
  }
}

function validateStart(input) {
  if (!isObject(input)) throw new TypeError("task input required");
  for (const field of ["task_id", "conversation_id", "session_id", "selected_model", "task_text", "workspace_root"]) {
    if (typeof input[field] !== "string" || !input[field].trim()) throw new TypeError(`${field} required`);
  }
  if (input.project_id !== null && (typeof input.project_id !== "string" || !input.project_id.trim())) {
    throw new TypeError("project_id must be a project key or null");
  }
  return Object.freeze({
    task_id: input.task_id,
    conversation_id: input.conversation_id,
    session_id: input.session_id,
    project_id: input.project_id,
    selected_model: input.selected_model,
    task_text: input.task_text,
    workspace_root: input.workspace_root,
  });
}

function publicTask(task) {
  return {
    task_id: task.task_id,
    run_id: task.run_id,
    conversation_id: task.conversation_id,
    session_id: task.session_id,
    project_id: task.project_id,
    profile_id: task.profile_id,
    project_binding: task.project_binding,
    workspace_sha256: task.workspace_sha256,
    workspace_root: task.workspace_root,
    state: task.state,
  };
}

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function stableJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (isObject(value)) return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableJson(value[key])}`).join(",")}}`;
  return JSON.stringify(value);
}

module.exports = { AgentTaskAdapter };
