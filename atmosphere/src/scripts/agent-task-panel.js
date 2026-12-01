"use strict";

/** Minimal isolated desktop component for explicit agent-task execution. */
function mountAgentTaskPanel({ document, container, adapter, getContext, chooseWorkspace,
  storage = globalThis.localStorage, autoRecover = true }) {
  if (!document?.createElement || !container?.appendChild || !adapter ||
      typeof getContext !== "function" || typeof chooseWorkspace !== "function") {
    throw new TypeError("document, container, adapter and host context callbacks are required");
  }
  const root = document.createElement("section");
  root.className = "mist-agent-task-panel";
  root.setAttribute("aria-label", "Tarefa do agente");
  const heading = node(document, "h3", "Tarefa do agente");
  const contextLabel = node(document, "p", "Projeto e pasta serão obtidos do host desktop.");
  const prompt = document.createElement("textarea");
  prompt.setAttribute("aria-label", "Solicitação da tarefa do agente");
  prompt.placeholder = "Descreva uma tarefa curta para o agente";
  const start = button(document, "Iniciar tarefa", "start");
  const cancel = button(document, "Cancelar tarefa", "cancel");
  cancel.disabled = true;
  const status = node(document, "p", "Aguardando uma tarefa.");
  status.setAttribute("role", "status");
  const actions = document.createElement("ol");
  actions.setAttribute("aria-label", "Ações e recibos");
  root.append(heading, contextLabel, prompt, start, cancel, status, actions);
  container.appendChild(root);

  let active = null;
  let pinnedContext = null;

  function persistBinding() {
    if (!storage || !active?.run_id || !pinnedContext?.profile_id || !pinnedContext?.project_binding ||
        !pinnedContext?.workspace_sha256) return;
    const binding = { ...pinnedContext, ...active };
    try { storage.setItem("mist.agent.run.v1", JSON.stringify(binding)); } catch { /* storage is optional */ }
  }

  start.addEventListener("click", async () => {
    if (active) return;
    const text = prompt.value.trim();
    if (!text) { status.textContent = "Descreva a tarefa antes de iniciar."; return; }
    start.disabled = true;
    status.textContent = "Preparando tarefa…";
    try {
      const context = await getContext();
      const workspace = context?.workspace_root || await chooseWorkspace();
      if (!context || !context.project_id || !context.conversation_id || !context.session_id ||
          !context.selected_model || !workspace) {
        throw new Error("Abra uma conversa de projeto e escolha a pasta de trabalho pelo seletor do desktop.");
      }
      pinnedContext = { ...context, workspace_root: workspace };
      const taskId = crypto.randomUUID();
      active = { task_id: taskId, run_id: null, project_id: pinnedContext.project_id };
      cancel.disabled = false;
      prompt.disabled = true;
      contextLabel.textContent = `Projeto desta execução: ${pinnedContext.project_name || pinnedContext.project_id}`;
      const task = await adapter.start({
        intent: "agent_task", task_id: taskId,
        conversation_id: pinnedContext.conversation_id, session_id: pinnedContext.session_id,
        project_id: pinnedContext.project_id, selected_model: pinnedContext.selected_model,
        task_text: text, workspace_root: workspace,
      }, (event) => onEvent(event));
      if (active) {
        active.run_id = task.run_id || active.run_id;
        persistBinding();
        status.textContent = `Execução ${active.run_id || "iniciada"} · projeto ${active.project_id}`;
      }
    } catch (error) {
      active = null;
      pinnedContext = null;
      start.disabled = false;
      cancel.disabled = true;
      status.textContent = error.message || "Não foi possível iniciar a tarefa.";
    }
  });

  cancel.addEventListener("click", async () => {
    if (!active) return;
    try {
      await adapter.cancel(active.task_id);
      status.textContent = `Cancelamento solicitado · projeto ${active.project_id}`;
    } catch (error) { status.textContent = error.message || "Não foi possível solicitar cancelamento."; }
  });

  function onEvent(event) {
    if (!active || event.task_id !== active.task_id || event.project_id !== active.project_id) return;
    if (event.run_id) active.run_id = event.run_id;
    for (const field of ["profile_id", "project_binding", "workspace_root", "workspace_sha256"]) {
      if (event[field] !== undefined) pinnedContext[field] = event[field];
    }
    persistBinding();
    if (event.type === "authorization_required") {
      status.textContent = `Autorização necessária · ${event.tool} · projeto ${active.project_id}`;
      const item = document.createElement("li");
      item.append(node(document, "strong", `${event.tool} · ${event.capability}/${event.effects}`));
      item.append(node(document, "p", `Recurso: ${event.resource || "conforme prévia do motor"}`));
      item.append(node(document, "p", event.safe_summary));
      item.append(node(document, "p", `Projeto associado: ${active.project_id}`));
      const allow = button(document, "Permitir esta ação", "allow");
      const deny = button(document, "Negar esta ação", "deny");
      allow.addEventListener("click", () => decide(event, "allow", allow, deny));
      deny.addEventListener("click", () => decide(event, "deny", allow, deny));
      item.append(allow, deny);
      actions.appendChild(item);
      return;
    }
    if (event.type === "action_started") {
      add(`${event.tool} começou · ${active.project_id}`);
    } else if (event.type === "action_result") {
      add(`Resultado de ${event.receipt?.name || "ação"}: ${event.receipt?.status || "registrado"}`,
          event.receipt);
    } else if (event.type === "progress") {
      status.textContent = `${event.state || event.kind || "Agente em execução"} · projeto ${active.project_id}`;
    } else if (["completed", "failed", "cancelled", "needs_input"].includes(event.type)) {
      add(`${event.type} · projeto ${active.project_id}`, event.report || event.error || event.operations);
      status.textContent = `${event.type} · projeto ${active.project_id}`;
      active = null;
      pinnedContext = null;
      start.disabled = false;
      cancel.disabled = true;
      prompt.disabled = false;
    } else if (event.type === "agent_message") {
      add(event.text || "Resposta do agente");
    }
  }

  async function decide(event, decision, allow, deny) {
    allow.disabled = deny.disabled = true;
    status.textContent = `${decision === "allow" ? "Ação autorizada" : "Ação negada"} · ${active.project_id}`;
    try { await adapter.respond(active.task_id, event.action_id, decision); }
    catch (error) {
      allow.disabled = deny.disabled = false;
      status.textContent = error.message || "A decisão não chegou ao motor; verifique a execução.";
    }
  }

  function add(text, detail) {
    const item = document.createElement("li");
    item.append(node(document, "span", text));
    if (detail !== undefined) item.append(node(document, "pre", JSON.stringify(detail, null, 2)));
    actions.appendChild(item);
  }

  const controller = {
    element: root,
    getActiveTask: () => active ? { ...active, project_id: pinnedContext?.project_id || active.project_id } : null,
    handleEvent: onEvent,
    async recover(runId, binding) {
      status.textContent = `Consultando recibo ${runId} no projeto ${binding.project_id}…`;
      const result = await adapter.inspect(runId, binding.project_id, binding);
      status.textContent = result.resume_decision === "review_required"
        ? `Efeito sem confirmação: revise o recurso antes de qualquer nova tentativa · ${binding.project_id}`
        : `Estado consultado: ${result.state || result.status} · ${binding.project_id}`;
      add(`Inspeção do run ${runId}: ${result.state || result.status}`, {
        automatic_replay: result.automatic_replay,
        resume_decision: result.resume_decision,
        operations: result.operations,
      });
      return result;
    },
    async recoverLast() {
      if (!storage) return null;
      let binding;
      try { binding = JSON.parse(storage.getItem("mist.agent.run.v1") || "null"); }
      catch { binding = null; }
      if (!binding?.run_id || !binding?.project_id || !binding?.session_id || !binding?.profile_id ||
          !binding?.project_binding || !binding?.workspace_root || !binding?.workspace_sha256) return null;
      return controller.recover(binding.run_id, binding);
    },
    async destroy() {
      const cancellation = active ? adapter.cancel(active.task_id) : Promise.resolve();
      root.remove();
      return cancellation;
    },
  };
  if (autoRecover && storage) setTimeout(() => controller.recoverLast().catch((error) => {
    status.textContent = error.message || "Não foi possível consultar a execução anterior.";
  }), 0);
  return controller;
}

function node(document, tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function button(document, text, action) {
  const element = node(document, "button", text);
  element.type = "button";
  element.dataset.action = action;
  return element;
}

if (typeof module !== "undefined" && module.exports) module.exports = { mountAgentTaskPanel };
