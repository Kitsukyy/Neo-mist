"""Isolated Qt process bridge for the desktop agent worker.

Register ``AgentTaskEngine`` as a second QWebChannel object named ``agent``.
The class has no dependency on the chat Engine and leaves the existing chat,
memory, and cancellation contract untouched.
"""
import json
import sys
from pathlib import Path
from uuid import UUID

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QFileDialog


class AgentTaskEngine(QObject):
    agentEvent = pyqtSignal(str)

    def __init__(self, state, config=None, parent=None, *, python=sys.executable,
                 module="mist.desktop_agent_worker", max_workers=3, env=None, choose_workspace=None,
                 allow_external=False):
        super().__init__(parent)
        self.state = Path(state)
        self.config = Path(config) if config else None
        self.python = python
        self.module = module
        self.max_workers = max_workers
        self.allow_external = allow_external
        self.env = dict(env) if env is not None else None
        self._choose_workspace = choose_workspace or (lambda: QFileDialog.getExistingDirectory(
            None, "Escolher pasta de trabalho para a tarefa", str(Path.home())))
        self.jobs = {}
        self.bindings = {}
        self.request_bindings = {}
        self.buffers = {}
        self.inspections = {}

    def _arguments(self):
        args = ["-m", self.module, "--state", str(self.state)]
        if self.config:
            args.extend(["--config-dir", str(self.config)])
        if self.allow_external:
            args.append("--allow-external")
        return args

    @staticmethod
    def _parse(raw):
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            raise ValueError("JSON inválido") from None
        if not isinstance(value, dict):
            raise ValueError("Objeto JSON esperado")
        return value

    @pyqtSlot(str, result=str)
    def start(self, raw):
        try:
            payload = self._parse(raw)
            if payload.get("intent") != "agent_task" and payload.get("kind") != "agent_task":
                raise ValueError("Tarefa do agente explícita necessária")
            task_id = str(UUID(str(payload.get("task_id"))))
            if task_id in self.jobs or len(self.jobs) >= self.max_workers:
                raise ValueError("Limite de tarefas do agente atingido")
            for key in ("conversation_id", "session_id", "project_id", "task_text", "selected_model", "workspace_root"):
                if key not in payload or payload[key] is None or payload[key] == "":
                    raise ValueError(f"Campo obrigatório: {key}")
            if payload["conversation_id"] != payload["session_id"]:
                raise ValueError("Sessão e conversa devem ter o mesmo UUID")
            UUID(str(payload["conversation_id"]))
            workspace = Path(str(payload["workspace_root"])).expanduser().resolve(strict=True)
            if not workspace.is_dir():
                raise ValueError("A pasta escolhida precisa existir")
            payload["workspace_root"] = str(workspace)
            if payload["selected_model"] in ("fake-fast", "fake-primary") or payload.get("simulated") is True:
                raise ValueError("Tarefas do agente não aceitam modelo simulado")
            process = QProcess(self)
            process.setProgram(self.python)
            process.setArguments(self._arguments())
            if self.env is not None:
                environment = QProcessEnvironment.systemEnvironment()
                for key, value in self.env.items():
                    environment.insert(str(key), str(value))
                process.setProcessEnvironment(environment)
            process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
            self.jobs[task_id] = process
            self.request_bindings[task_id] = {key: payload.get(key) for key in (
                "conversation_id", "session_id", "project_id", "workspace_root")}
            self.buffers[task_id] = ""
            process.readyReadStandardOutput.connect(lambda key=task_id: self._read_events(key))
            process.finished.connect(lambda code, status, key=task_id: self._finished(key, code, status))
            process.errorOccurred.connect(lambda error, key=task_id: self._process_error(key, error))
            process.started.connect(lambda key=task_id, request=payload: self._send_start(key, request))
            process.start()
            # The first worker event supplies canonical profile/project/workspace
            # bindings; the bridge emits it asynchronously on `event`.
            return json.dumps({"accepted": True, "task_id": task_id,
                "conversation_id": payload["conversation_id"], "session_id": payload["session_id"],
                "project_id": payload["project_id"], "state": "starting"})
        except Exception as exc:
            return json.dumps({"error": str(exc)[:500]})

    @pyqtSlot(result=str)
    def chooseWorkspace(self):
        """Return a canonical folder selected in the native desktop dialog."""
        try:
            selected = self._choose_workspace()
            if not selected:
                return ""
            workspace = Path(selected).expanduser().resolve(strict=True)
            return str(workspace) if workspace.is_dir() else ""
        except (OSError, RuntimeError, TypeError):
            return ""

    def _send_start(self, task_id, payload):
        process = self.jobs.get(task_id)
        if process is None or process.state() == QProcess.ProcessState.NotRunning:
            return
        encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n"
        process.write(encoded.encode("utf-8"))

    @pyqtSlot(str, result=str)
    def respond(self, raw):
        try:
            message = self._parse(raw)
            message["type"] = "authorization_response"
            task_id = str(UUID(str(message.get("task_id"))))
            process = self._bound_process(task_id, message)
            if message.get("decision") not in ("allow", "deny") or not message.get("action_id"):
                raise ValueError("Decisão de autorização inválida")
            self._write(process, message)
            return json.dumps({"accepted": True, "task_id": task_id, "action_id": message["action_id"]})
        except Exception as exc:
            return json.dumps({"error": str(exc)[:500]})

    @pyqtSlot(str, result=str)
    def cancel(self, raw):
        try:
            message = self._parse(raw)
            message["type"] = "cancel"
            task_id = str(UUID(str(message.get("task_id"))))
            process = self._bound_process(task_id, message)
            self._write(process, message)
            return json.dumps({"requested": True, "task_id": task_id})
        except Exception as exc:
            return json.dumps({"error": str(exc)[:500]})

    @pyqtSlot(str, result=str)
    def inspect(self, raw):
        try:
            payload = self._parse(raw)
            payload["kind"] = "agent_inspect"
            task_id = str(UUID(str(payload.get("task_id"))))
            if task_id in self.inspections:
                raise ValueError("Consulta de recibo já está em andamento")
            for key in ("run_id", "conversation_id", "session_id", "project_id", "profile_id",
                        "project_binding", "workspace_root", "workspace_sha256"):
                if key not in payload or payload[key] is None or payload[key] == "":
                    raise ValueError(f"Vínculo obrigatório para inspeção: {key}")
            process = QProcess(self)
            process.setProgram(self.python)
            process.setArguments(self._arguments())
            if self.env is not None:
                environment = QProcessEnvironment.systemEnvironment()
                for key, value in self.env.items():
                    environment.insert(str(key), str(value))
                process.setProcessEnvironment(environment)
            self.inspections[task_id] = {"process": process, "buffer": ""}
            process.readyReadStandardOutput.connect(lambda key=task_id: self._read_inspection(key))
            process.finished.connect(lambda code, status, key=task_id: self._finish_inspection(key, code, status))
            process.errorOccurred.connect(lambda error, key=task_id: self._inspection_error(key, error))
            process.started.connect(lambda key=task_id, request=payload: self._send_inspection(key, request))
            process.start()
            return json.dumps({"accepted": True, "task_id": task_id, "run_id": payload["run_id"]})
        except Exception as exc:
            return json.dumps({"error": str(exc)[:500]})

    def _send_inspection(self, task_id, payload):
        item = self.inspections.get(task_id)
        if item is None:
            return
        process = item["process"]
        process.write((json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n").encode())
        process.closeWriteChannel()

    def _read_events(self, task_id):
        process = self.jobs.get(task_id)
        if process is None:
            return
        current = self.buffers.get(task_id, "") + bytes(process.readAllStandardOutput()).decode("utf-8", "replace")
        lines = current.split("\n")
        self.buffers[task_id] = lines.pop()
        for line in lines:
            self._emit_event(task_id, line)

    def _emit_event(self, task_id, raw):
        if not raw:
            return
        try:
            event = self._parse(raw)
        except ValueError:
            self.agentEvent.emit(json.dumps({"type": "transport_error", "task_id": task_id,
                                        "error": {"code": "invalid_worker_event"}}))
            return
        if event.get("task_id") not in (None, task_id):
            return
        event["task_id"] = task_id
        requested = self.request_bindings.get(task_id, {})
        for key, value in requested.items():
            if key in event and event[key] != value:
                return
            event.setdefault(key, value)
        if event.get("type") == "started":
            self.bindings[task_id] = {key: event.get(key) for key in (
                "conversation_id", "session_id", "project_id", "profile_id", "project_binding",
                "workspace_root", "workspace_sha256")}
        elif task_id in self.bindings:
            binding = self.bindings[task_id]
            for key in ("conversation_id", "session_id", "project_id", "profile_id", "project_binding",
                        "workspace_root", "workspace_sha256"):
                if key in event and event[key] != binding.get(key):
                    return
        if event.get("run_id"):
            binding = self.bindings.get(task_id)
            if binding is not None:
                if binding.get("run_id") not in (None, event["run_id"]):
                    return
                binding["run_id"] = event["run_id"]
        self.agentEvent.emit(json.dumps(event, ensure_ascii=True, separators=(",", ":")))

    def _finished(self, task_id, code, status):
        self._read_events(task_id)
        remainder = self.buffers.pop(task_id, "")
        if remainder:
            self._emit_event(task_id, remainder)
        process = self.jobs.pop(task_id, None)
        if process is not None:
            process.deleteLater()
        self.bindings.pop(task_id, None)
        self.request_bindings.pop(task_id, None)

    def _process_error(self, task_id, error):
        process = self.jobs.get(task_id)
        if process and error == QProcess.ProcessError.FailedToStart:
            event = {"type": "failed", "task_id": task_id,
                "error": {"code": "worker_start_failed", "message": "Não foi possível iniciar o agente."}}
            event.update(self.request_bindings.get(task_id, {}))
            self.agentEvent.emit(json.dumps(event))

    def _bound_process(self, task_id, payload):
        process = self.jobs.get(task_id)
        binding = self.bindings.get(task_id)
        if process is None or binding is None:
            raise ValueError("Tarefa não está anexada; consulte o recibo persistido")
        for key, value in binding.items():
            if payload.get(key) != value:
                raise ValueError(f"Vínculo {key} divergente")
        if payload.get("run_id") is not None and payload.get("run_id") != binding.get("run_id"):
            raise ValueError("Vínculo run_id divergente")
        return process

    @staticmethod
    def _write(process, message):
        if process.state() != QProcess.ProcessState.Running:
            raise ValueError("Worker encerrado; consulte o recibo antes de nova ação")
        process.write((json.dumps(message, ensure_ascii=True, separators=(",", ":")) + "\n").encode())

    def _read_inspection(self, task_id):
        item = self.inspections.get(task_id)
        if item is None:
            return
        process = item["process"]
        current = item["buffer"] + bytes(process.readAllStandardOutput()).decode("utf-8", "replace")
        lines = current.split("\n")
        item["buffer"] = lines.pop()
        for line in lines:
            self.agentEvent.emit(line)

    def _finish_inspection(self, task_id, code, status):
        item = self.inspections.pop(task_id, None)
        if item is None:
            return
        remainder = item["buffer"] + bytes(item["process"].readAllStandardOutput()).decode("utf-8", "replace")
        if remainder.strip():
            self.agentEvent.emit(remainder)
        item["process"].deleteLater()

    def _inspection_error(self, task_id, error):
        if task_id in self.inspections and error == QProcess.ProcessError.FailedToStart:
            self.agentEvent.emit(json.dumps({"type": "failed", "task_id": task_id,
                "error": {"code": "inspection_start_failed", "message": "Não foi possível consultar o recibo."}}))

    def close(self, timeout_ms=2500):
        """Cooperatively cancel live tasks, then reap them within a short bound."""
        for task_id, process in list(self.jobs.items()):
            if process.state() == QProcess.ProcessState.Running:
                binding = self.bindings.get(task_id, {})
                self._write(process, {"type": "cancel", "task_id": task_id,
                    "conversation_id": binding.get("conversation_id"), "session_id": binding.get("session_id"),
                    "project_id": binding.get("project_id"), "run_id": binding.get("run_id")})
                process.closeWriteChannel()
        for process in list(self.jobs.values()):
            if process.state() != QProcess.ProcessState.NotRunning and not process.waitForFinished(timeout_ms):
                # Forced exit cannot establish whether an in-flight effect was
                # applied. RunStore is authoritative and must be inspected later.
                process.terminate()
                process.waitForFinished(500)
                if process.state() != QProcess.ProcessState.NotRunning:
                    process.kill()
                    process.waitForFinished(500)
            process.deleteLater()
        self.jobs.clear()
        self.bindings.clear()
        self.request_bindings.clear()
        for item in list(self.inspections.values()):
            process = item["process"]
            if process.state() != QProcess.ProcessState.NotRunning:
                process.terminate()
                if not process.waitForFinished(500):
                    process.kill()
                    process.waitForFinished(500)
            process.deleteLater()
        self.inspections.clear()
