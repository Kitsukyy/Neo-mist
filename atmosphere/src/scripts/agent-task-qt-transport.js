"use strict";

/**
 * QWebChannel transport for AgentTaskAdapter. The host registers the isolated
 * AgentTaskEngine as `channel.objects.agent`; chat remains on `objects.engine`.
 */
class QtAgentTaskTransport {
  constructor(agentEngine, { timeoutMs = 30000 } = {}) {
    if (!agentEngine || typeof agentEngine.start !== "function" ||
        typeof agentEngine.respond !== "function" || typeof agentEngine.cancel !== "function" ||
        typeof agentEngine.inspect !== "function" || !agentEngine.agentEvent?.connect) {
      throw new TypeError("agent QWebChannel object is incomplete");
    }
    this.engine = agentEngine;
    this.timeoutMs = timeoutMs;
    this.tasks = new Map();
    this.inspections = new Map();
    this.eventHandler = (raw) => this._receive(raw);
    this.engine.agentEvent.connect(this.eventHandler);
  }

  start(payload, onEvent) {
    if (this.tasks.has(payload.task_id)) return Promise.reject(new Error("task_id already attached"));
    this.tasks.set(payload.task_id, { onEvent, timer: null });
    return this._rpc("start", payload).then((ack) => {
      if (!ack.accepted || ack.task_id !== payload.task_id ||
          ack.session_id !== payload.session_id || ack.project_id !== payload.project_id) {
        throw new Error(ack.error || "Agent engine start was rejected");
      }
      return ack;
    }).catch((error) => {
      this.tasks.delete(payload.task_id);
      throw error;
    });
  }

  respond(payload) { return this._rpc("respond", payload); }
  cancel(payload) { return this._rpc("cancel", payload); }

  chooseWorkspace() {
    return new Promise((resolve, reject) => {
      this.engine.chooseWorkspace((path) => {
        if (typeof path !== "string") reject(new Error("Native folder picker returned an invalid path"));
        else resolve(path || null);
      });
    });
  }

  inspect(payload) {
    if (this.inspections.has(payload.task_id)) return Promise.reject(new Error("inspection already pending"));
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.inspections.delete(payload.task_id);
        reject(new Error("Receipt inspection timed out; no operation was retried"));
      }, this.timeoutMs);
      this.inspections.set(payload.task_id, { resolve, reject, timer, run_id: payload.run_id });
      this._rpc("inspect", payload).then((ack) => {
        if (!ack.accepted || ack.task_id !== payload.task_id || ack.run_id !== payload.run_id) {
          throw new Error(ack.error || "Agent receipt inspection was rejected");
        }
      }).catch((error) => this._rejectInspection(payload.task_id, error));
    });
  }

  detach(taskId) { this.tasks.delete(taskId); }

  close() {
    for (const [taskId] of this.tasks) {
      this.tasks.delete(taskId);
    }
    for (const [taskId] of this.inspections) {
      this._rejectInspection(taskId, new Error("Receipt inspection detached"));
    }
    this.engine.agentEvent.disconnect(this.eventHandler);
  }

  _rpc(method, payload) {
    return new Promise((resolve, reject) => {
      this.engine[method](JSON.stringify(payload), (raw) => {
        try {
          const result = typeof raw === "string" ? JSON.parse(raw) : raw;
          if (!result || typeof result !== "object") throw new Error("Invalid Qt response");
          if (result.error) throw new Error(result.error);
          resolve(result);
        } catch (error) { reject(error); }
      });
    });
  }

  _receive(raw) {
    let event;
    try { event = typeof raw === "string" ? JSON.parse(raw) : raw; }
    catch { return; }
    if (!event || typeof event !== "object" || typeof event.type !== "string") return;
    if (event.type === "inspection") {
      const pending = this.inspections.get(event.task_id);
      if (!pending || event.run_id !== pending.run_id) return;
      clearTimeout(pending.timer);
      this.inspections.delete(event.task_id);
      pending.resolve(event);
      return;
    }
    if (event.type === "failed" && this.inspections.has(event.task_id)) {
      this._rejectInspection(event.task_id,
        new Error(event.error?.message || event.error?.code || "Receipt inspection failed"));
      return;
    }
    const task = this.tasks.get(event.task_id);
    if (task) task.onEvent(event);
  }

  _rejectInspection(taskId, error) {
    const pending = this.inspections.get(taskId);
    if (!pending) return;
    clearTimeout(pending.timer);
    this.inspections.delete(taskId);
    pending.reject(error);
  }
}

if (typeof module !== "undefined" && module.exports) module.exports = { QtAgentTaskTransport };
