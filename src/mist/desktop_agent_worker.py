"""Interactive JSONL worker for desktop agent tasks.

The host owns the selected profile, project key, workspace folder, and Qt
process lifecycle. This worker delegates inference, tools, authorization,
receipts, and recovery to the existing Console/Orchestrator/Policy Gate.
"""
from __future__ import annotations

import json
import queue
import sys
import threading
from pathlib import Path
from uuid import UUID, uuid4

from mist.desktop_worker import open_app, select_project
from mist.errors import MistError
from mist.execution import Execution, Progress
from mist.schemas import Sensitivity


class JsonLineChannel:
    """Bounded stdin decision channel and newline-delimited event writer."""

    def __init__(self, task_id, execution, *, input_stream=None, output_stream=None):
        self.task_id = task_id
        self.execution = execution
        self.input_stream = input_stream or sys.stdin
        self.output_stream = output_stream or sys.stdout
        self._write_lock = threading.Lock()
        self._condition = threading.Condition()
        self._decisions = {}
        self._closed = False
        self._sequence = 0
        self.context = {}
        self._reader = threading.Thread(target=self._read, name="mist-agent-input", daemon=True)
        self._reader.start()

    def emit(self, kind, **data):
        with self._write_lock:
            self._sequence += 1
            event = {"type": kind, "event_id": str(uuid4()), "sequence": self._sequence,
                     "task_id": self.task_id, **self.context, **data}
            self.output_stream.write(json.dumps(event, ensure_ascii=True, separators=(",", ":")) + "\n")
            self.output_stream.flush()
        return event

    def _read(self):
        try:
            for raw in self.input_stream:
                if len(raw.encode("utf-8", errors="replace")) > 1_000_000:
                    continue
                try:
                    message = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if not isinstance(message, dict) or message.get("task_id") != self.task_id:
                    continue
                expected = {"conversation_id": self.context.get("conversation_id"),
                            "session_id": self.context.get("session_id"),
                            "project_id": self.context.get("project_id")}
                if any(value is not None and message.get(key) != value for key, value in expected.items()):
                    continue
                run_id = str(self.execution.run_id) if self.execution.run_id else None
                if message.get("run_id") not in (None, run_id):
                    continue
                kind = message.get("type")
                if kind == "cancel":
                    self.execution.cancel()
                elif (kind == "authorization_response"
                      and isinstance(message.get("action_id"), str)
                      and message.get("decision") in ("allow", "deny")):
                    with self._condition:
                        self._decisions[message["action_id"]] = message["decision"]
                        self._condition.notify_all()
        finally:
            with self._condition:
                self._closed = True
                self._condition.notify_all()
            self.execution.cancel()

    def decide(self, permission, *, session_id, project_id, tool_description=None):
        action_id = str(permission.call_id)
        arguments = permission.arguments
        path = arguments.get("path") or arguments.get("cwd") or arguments.get("project")
        summary = permission.preview or tool_description or (
            f"O agente solicitou a ferramenta {permission.name} para a capacidade {permission.capability}."
        )
        self.emit("authorization_required", run_id=str(self.execution.run_id) if self.execution.run_id else None,
                  session_id=session_id, project_id=project_id, action_id=action_id, call_id=action_id,
                  tool=permission.name, capability=permission.capability, effects=permission.effects,
                  execution_mode=permission.execution_mode, resource=path if isinstance(path, str) else None,
                  safe_summary=summary[:12000])
        with self._condition:
            while action_id not in self._decisions and not self._closed:
                self.execution.check()
                self._condition.wait(timeout=0.1)
            if self._closed or self.execution.cancelled.is_set():
                self.execution.check()
                return False
            return self._decisions.pop(action_id) == "allow"


def _validate_start(payload):
    if not isinstance(payload, dict) or (payload.get("kind") != "agent_task"
                                         and payload.get("intent") != "agent_task"):
        raise ValueError("agent_task request required")
    task_id = str(UUID(str(payload.get("task_id"))))
    conversation_id = str(UUID(str(payload.get("conversation_id"))))
    project_id = payload.get("project_id")
    if project_id is not None and (not isinstance(project_id, str) or not project_id):
        raise ValueError("Invalid project key")
    text = payload.get("task_text", payload.get("text"))
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Task text required")
    root = Path(payload.get("workspace_root", "")).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Workspace must be an existing directory")
    return task_id, conversation_id, project_id, root


def _public_outcome(operation):
    try:
        request = json.loads(operation["request"])
        outcome = json.loads(operation["outcome"]) if operation.get("outcome") else None
    except (TypeError, ValueError):
        return {"call_id": operation.get("call"), "state": operation.get("state"),
                "effect_scope": operation.get("effects"), "effect_state": "unknown",
                "receipt": None}
    state = operation.get("state")
    effect_state = (outcome.get("effect_state") if outcome else
                    "unknown" if state in ("executing", "unknown") else "none")
    return {"call_id": request.get("call_id"), "tool": request.get("name"),
            "state": state, "effect_scope": operation.get("effects"), "effect_state": effect_state,
            "receipt": outcome}


def _validate_inspection_binding(metadata, *, owner, project_id, project_binding, workspace_sha256,
                                 expected_profile, expected_binding, expected_workspace):
    if (str(owner) != expected_profile
            or metadata.get("project") != project_id
            or metadata.get("relationship_owner") != expected_profile
            or metadata.get("project_binding") != expected_binding
            or project_binding != expected_binding
            or workspace_sha256 != expected_workspace):
        raise ValueError("Run profile, project, or workspace binding mismatch")


def _available_tools(console):
    return [{"name": item["name"], "version": item["version"],
             "capability": item["capability"], "effects": item["effects"]}
            for item in console.tools.discover(agent_only=True)]


def _observer(channel, execution, session_id, project_id):
    def observe(progress: Progress):
        kind, text = progress.kind, progress.text
        run_id = str(execution.run_id or "")
        binding = None
        workspace = None
        if execution.run_store is not None and execution.run_id is not None:
            try:
                row = execution.run_store.get(execution.run_id, session_id)
                binding = {key: row["metadata"].get(key) for key in
                           ("project", "project_binding", "relationship_owner", "workspace")}
                workspace = row["metadata"].get("workspace")
            except (MistError, KeyError, TypeError):
                pass
        if kind == "agent_event":
            try:
                event = json.loads(text)
            except (ValueError, TypeError):
                return
            channel.emit("progress", run_id=str(event.get("run_id") or execution.run_id or ""),
                         session_id=session_id, project_id=project_id,
                         project_binding=binding.get("project_binding") if binding else None,
                         workspace=workspace, state=event.get("state"), reason=event.get("reason"),
                         sequence=event.get("sequence"), kind=event.get("kind"))
        elif kind == "tool_call":
            try:
                call = json.loads(text)
            except (ValueError, TypeError):
                return
            channel.emit("action_started", run_id=str(execution.run_id or ""), session_id=session_id,
                         project_id=project_id, project_binding=binding.get("project_binding") if binding else None,
                         workspace=workspace, call_id=call.get("call_id"), tool=call.get("name"))
        elif kind == "tool_outcome":
            try:
                outcome = json.loads(text)
            except (ValueError, TypeError):
                return
            channel.emit("action_result", run_id=str(execution.run_id or ""), session_id=session_id,
                         project_id=project_id, project_binding=binding.get("project_binding") if binding else None,
                         workspace=workspace, call_id=outcome.get("call_id"), receipt=outcome)
        elif kind == "verification_event":
            try:
                result = json.loads(text)
            except (ValueError, TypeError):
                return
            channel.emit("verification", run_id=str(execution.run_id or ""), session_id=session_id,
                         project_id=project_id, project_binding=binding.get("project_binding") if binding else None,
                         workspace=workspace, result=result)
        elif kind == "agent_final":
            channel.emit("agent_message", run_id=str(execution.run_id or ""), session_id=session_id,
                         project_id=project_id, text=text)
        elif kind == "notice":
            channel.emit("notice", run_id=str(execution.run_id or ""), session_id=session_id,
                         project_id=project_id, text=text[:4000])
    return observe


def run_task(payload, config, state, *, input_stream=None, output_stream=None, allow_external=False):
    """Run a real agent task with explicit per-action approval over JSONL."""
    task_id, conversation_id, project_id, root = _validate_start(payload)
    app = open_app(config, Path(state), allow_external)
    execution = Execution()
    channel = JsonLineChannel(task_id, execution, input_stream=input_stream, output_stream=output_stream)
    console = None
    try:
        app.session_id = UUID(conversation_id)
        select_project(app, project_id)
        from mist.sessions import SessionStore
        sessions = SessionStore(app.require_memory(), owner=app.relationship.owner)
        metadata = sessions.metadata(conversation_id)
        if metadata is None:
            sessions.save(app, str(payload.get("title") or "Tarefa do agente")[:100])
        elif metadata["project"] != project_id:
            raise ValueError("Session project binding mismatch")
        else:
            sessions.resume(app, conversation_id)
        model = payload.get("selected_model", payload.get("model", "auto"))
        if model != "auto":
            app.set_model(model)
        selected = app.router.models.get(app.selected_model)
        if selected is None:
            selected = app.router.select(payload.get("task_text", payload.get("text")), app.mode)
        if selected is None or selected.provider == "fake":
            raise ValueError("A tarefa do agente requer um modelo não simulado.")

        from mist.console import Console
        def approve(permission, permission_execution):
            definition = console.tools.registry.get(permission.name) if console and console.tools else None
            description = definition.spec.description if definition is not None else None
            return channel.decide(permission, session_id=conversation_id, project_id=project_id,
                                  tool_description=description)

        console = Console(app, root=str(root), tools=True, approve=approve, persistent=False)
        # This desktop task requires a person to decide each tool call. Keep the
        # exact existing Policy Gate and Authorizer path, with no inherited grant.
        console.tools.autonomy.level = 0
        console.tools.autonomy.grants = ()
        console.tools.autonomy.broad_workspace = None
        from mist.authorization import workspace_binding_sha256
        from mist.continuity import run_project_binding
        channel.context = {
            "conversation_id": conversation_id,
            "session_id": conversation_id,
            "project_id": project_id,
            "profile_id": str(app.relationship.owner),
            "project_binding": run_project_binding(app),
            "workspace_root": console.tools.files.root,
            "workspace_sha256": workspace_binding_sha256(console.tools.files),
        }
        execution.observer = _observer(channel, execution, conversation_id, project_id)
        channel.emit("started", conversation_id=conversation_id, session_id=conversation_id,
                     project_id=project_id, profile_id=str(app.relationship.owner),
                     project_binding=channel.context["project_binding"], workspace=str(root),
                     workspace_sha256=channel.context["workspace_sha256"],
                     model_id=selected.id, model_provider=selected.provider, simulated=False,
                     available_tools=_available_tools(console))
        result = console.dispatch(payload.get("task_text", payload.get("text")), execution, literal=True)
        report = console.last_agent_run
        run_id = str(report.run_id) if report is not None else str(execution.run_id or "")
        store = app._run_store
        record = store.get(run_id, conversation_id) if run_id else None
        operations = store.operations(run_id) if run_id else []
        if record is None:
            channel.emit("failed", run_id=run_id, session_id=conversation_id, project_id=project_id,
                         error={"code": "run_missing", "message": "O motor não registrou o run."})
            return 1
        report_data = record.get("report") or (report.model_dump(mode="json") if report else {})
        final_state = record["state"]
        terminal = ("completed" if final_state == "completed" else
                    "cancelled" if final_state == "cancelled" else
                    "needs_input" if final_state == "needs_input" else "failed")
        channel.emit(terminal, run_id=run_id, conversation_id=conversation_id,
                     session_id=conversation_id, project_id=project_id,
                     profile_id=str(app.relationship.owner), report=report_data,
                     result_text=execution.agent_final_text or str(result or ""),
                     operations=[_public_outcome(row) for row in operations])
        return 0 if final_state == "completed" else 1
    except BaseException as exc:
        report = getattr(console, "last_agent_run", None) if console is not None else None
        if (getattr(getattr(exc, "code", None), "value", None) == "CANCELLED"
                and report is not None and getattr(report.state, "value", None) == "cancelled"):
            run_id = str(report.run_id)
            store = getattr(app, "_run_store", None)
            record = store.get(run_id, conversation_id) if store is not None else None
            operations = store.operations(run_id) if store is not None and record is not None else []
            channel.emit("cancelled", run_id=run_id, conversation_id=conversation_id,
                         session_id=conversation_id, project_id=project_id,
                         profile_id=str(app.relationship.owner),
                         report=record.get("report") if record else report.model_dump(mode="json"),
                         operations=[_public_outcome(row) for row in operations])
            return 1
        error = {"code": getattr(getattr(exc, "code", None), "value", "agent_worker_error"),
                 "message": str(exc)[:1000] or "A tarefa do agente falhou."}
        channel.emit("failed", conversation_id=conversation_id, session_id=conversation_id,
                     project_id=project_id, run_id=str(execution.run_id or ""), error=error)
        return 1
    finally:
        if console is not None:
            console.close()
        else:
            app.close()


def inspect_run(payload, config, state, *, output_stream=None, allow_external=False):
    """Read a durable run and its receipts; this mode never resumes or retries."""
    task_id = str(UUID(str(payload.get("task_id"))))
    conversation_id = str(UUID(str(payload.get("conversation_id"))))
    session_id = str(UUID(str(payload.get("session_id"))))
    if session_id != conversation_id:
        raise ValueError("Session and conversation binding mismatch")
    run_id = str(UUID(str(payload.get("run_id"))))
    project_id = payload.get("project_id")
    expected_profile = payload.get("profile_id")
    expected_binding = payload.get("project_binding")
    expected_workspace = payload.get("workspace_sha256")
    if not isinstance(expected_profile, str) or not expected_profile:
        raise ValueError("Profile binding required for inspection")
    if not isinstance(expected_workspace, str) or len(expected_workspace) != 64:
        raise ValueError("Workspace binding required for inspection")
    root = Path(payload.get("workspace_root", "")).expanduser().resolve(strict=True)
    app = open_app(config, Path(state), allow_external)
    owns_store = False
    store = None
    try:
        app.session_id = UUID(conversation_id)
        select_project(app, project_id)
        from mist.sessions import SessionStore
        sessions = SessionStore(app.require_memory(), owner=app.relationship.owner)
        sessions.resume(app, conversation_id)
        from mist.tools import AutonomyManager, ToolSystem
        tools = ToolSystem(root, AutonomyManager(None, level=0), audit=app.gateway.audit)
        from mist.run_store import RunStore
        store = getattr(app, "_run_store", None)
        if store is None:
            store = RunStore(app.memory)
            owns_store = True
        from mist.run_manager import RunManager
        manager = RunManager(app, store, tools.files)
        inspection = manager.inspect(run_id)
        record = store.get(run_id, conversation_id)
        from mist.authorization import workspace_binding_sha256
        metadata = record.get("metadata", {})
        actual_workspace = workspace_binding_sha256(tools.files)
        _validate_inspection_binding(metadata, owner=app.relationship.owner, project_id=project_id,
            project_binding=metadata.get("project_binding"), workspace_sha256=actual_workspace,
            expected_profile=expected_profile, expected_binding=expected_binding,
            expected_workspace=expected_workspace)
        event = {"type": "inspection", "task_id": task_id, "run_id": run_id,
                 "conversation_id": conversation_id, "session_id": conversation_id,
                 "project_id": project_id, "profile_id": str(app.relationship.owner),
                 "project_binding": metadata.get("project_binding"),
                 "workspace_root": tools.files.root,
                 "workspace_sha256": actual_workspace,
                 "status": inspection.status, "state": inspection.state.value,
                 "automatic_replay": False, "restores_permissions": False,
                 "operations": [_public_outcome(item) for item in store.operations(run_id)],
                 "report": record.get("report")}
        stream = output_stream or sys.stdout
        stream.write(json.dumps(event, ensure_ascii=True, separators=(",", ":")) + "\n")
        stream.flush()
        return 0
    finally:
        if "tools" in locals():
            tools.close()
        if owns_store and store is not None:
            store.close()
        app.close()


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Interactive local Mist agent worker")
    parser.add_argument("--config-dir", type=Path)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--allow-external", action="store_true")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.readline()
        if not raw or len(raw.encode("utf-8")) > 1_000_000:
            raise ValueError("Invalid initial request")
        payload = json.loads(raw)
        if payload.get("kind") == "agent_inspect":
            return inspect_run(payload, args.config_dir, args.state, allow_external=args.allow_external)
        return run_task(payload, args.config_dir, args.state, allow_external=args.allow_external)
    except BaseException as exc:
        print(json.dumps({"type": "failed", "error": {"code": "invalid_request",
                    "message": str(exc)[:1000] or "Invalid request"}}, ensure_ascii=True), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
