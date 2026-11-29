"""Run the real worker/orchestrator/policy path with a deterministic model stub."""
import hashlib
import json
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from PyQt6.QtCore import QCoreApplication
from mist.desktop_agent_qt import AgentTaskEngine
from mist.desktop_agent_worker import inspect_run, run_task
from mist.desktop_worker import open_app
from mist.ollama import OllamaProvider


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "examples" / "ollama"


class JsonLinesIn:
    def __init__(self):
        self.lines = queue.Queue()

    def __iter__(self):
        return self

    def __next__(self):
        item = self.lines.get(timeout=25)
        if item is None:
            raise StopIteration
        return item

    def send(self, event):
        self.lines.put(json.dumps(event) + "\n")

    def close(self):
        self.lines.put(None)


class JsonLinesOut:
    def __init__(self):
        self.events = queue.Queue()
        self.buffer = ""

    def write(self, value):
        self.buffer += value
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            if line:
                self.events.put(json.loads(line))

    def flush(self):
        pass


class DesktopAgentWorkerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="mist-agent-e2e-")
        self.root = Path(self.temporary.name)
        self.workspace = self.root / "synthetic-project"
        self.workspace.mkdir()
        (self.workspace / "sample.txt").write_text("color=blue\n", encoding="utf-8")
        self.state = self.root / "app-state"
        self.project = "synthetic-agent-project"
        application = open_app(CONFIG, self.state)
        application.require_projects().create(self.project, "Projeto sintético", "", application._source())
        application.close()

    def tearDown(self):
        self.temporary.cleanup()

    def start_task(self, outcome):
        task_id = str(uuid4())
        session_id = str(uuid4())
        payload = {"intent": "agent_task", "task_id": task_id,
            "conversation_id": session_id, "session_id": session_id,
            "project_id": self.project, "selected_model": "smollm2-local",
            "task_text": "Leia sample.txt e troque color=blue por color=green. Verifique o arquivo.",
            "workspace_root": str(self.workspace)}
        input_stream = JsonLinesIn()
        output_stream = JsonLinesOut()
        generated = 0
        decisions = []
        errors = []
        expected_digest = hashlib.sha256(b"color=blue\n").hexdigest()

        def model_stub(provider, envelope, execution):
            nonlocal generated
            generated += 1
            if generated == 1:
                return json.dumps({"message": "Vou ler o arquivo.", "tool": "read_file",
                    "arguments": {"path": "sample.txt"}})
            if generated == 2:
                return json.dumps({"message": "Proponho trocar azul por verde.", "tool": "edit_file",
                    "arguments": {"path": "sample.txt", "old": "color=blue", "new": "color=green",
                                  "expected_digest": expected_digest}})
            if outcome in ("deny", "cancel"):
                return json.dumps({"message": "A alteração foi negada; o arquivo permanece igual.",
                    "tool": "", "arguments": {"status": "needs_input", "reason": "Edição negada pelo operador."}})
            if generated == 3:
                return json.dumps({"message": "Vou verificar o conteúdo gravado.", "tool": "verify_file",
                    "arguments": {"path": "sample.txt", "expected_text": "color=green\n"}})
            return json.dumps({"message": "O arquivo foi alterado e conferido.", "tool": "", "arguments": {}})

        def worker():
            try:
                with patch.object(OllamaProvider, "generate_stream", model_stub):
                    result = run_task(payload, CONFIG, self.state, input_stream=input_stream,
                                      output_stream=output_stream)
                errors.append(("result", result))
            except BaseException as exc:
                errors.append(("exception", exc))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        events = []
        binding = None
        terminal = {"completed", "needs_input", "failed", "cancelled"}
        while thread.is_alive():
            try:
                event = output_stream.events.get(timeout=15)
            except queue.Empty:
                break
            events.append(event)
            if event["type"] == "started":
                binding = event
            if event["type"] == "authorization_required":
                decisions.append(event)
                decision = ("cancel" if outcome == "cancel" and event["tool"] == "edit_file" else
                            "deny" if outcome == "deny" and event["tool"] == "edit_file" else "allow")
                input_stream.send({"type": "cancel" if decision == "cancel" else "authorization_response",
                    "task_id": task_id, "run_id": event.get("run_id"), "action_id": event["action_id"],
                    "conversation_id": session_id, "session_id": session_id,
                    "project_id": self.project, "decision": decision})
            if event["type"] in terminal:
                break
        input_stream.close()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive(), "worker did not finish after terminal event")
        self.assertTrue(errors, "worker emitted no result")
        if errors[0][0] == "exception":
            raise errors[0][1]
        self.assertIsNotNone(binding, "worker emitted no canonical start binding")
        terminal_event = next((event for event in reversed(events) if event["type"] in terminal), None)
        self.assertIsNotNone(terminal_event, f"missing terminal event; seen {[e['type'] for e in events]}")
        self.assertEqual(binding["project_id"], self.project)
        self.assertEqual(binding["workspace_root"], str(self.workspace.resolve()))
        return payload, events, binding, terminal_event, decisions, output_stream

    def test_worker_denial_keeps_file_unchanged_and_records_run(self):
        _, events, binding, terminal, decisions, _ = self.start_task("deny")
        self.assertEqual((self.workspace / "sample.txt").read_text(encoding="utf-8"), "color=blue\n")
        self.assertTrue(any(item["tool"] == "edit_file" for item in decisions))
        self.assertIn(terminal["type"], ("needs_input", "failed"))
        self.assertTrue(terminal.get("operations"))
        self.assertEqual(binding["profile_id"], terminal["profile_id"])
        self.assertTrue(any(event["type"] == "action_result" and
            event.get("receipt", {}).get("status") == "denied" for event in events))

    def test_worker_authorization_edits_file_and_emits_real_receipt(self):
        _, events, binding, terminal, decisions, _ = self.start_task("allow")
        self.assertEqual((self.workspace / "sample.txt").read_text(encoding="utf-8"), "color=green\n")
        edit = next(item for item in decisions if item["tool"] == "edit_file")
        self.assertEqual((edit["capability"], edit["effects"], edit["resource"]),
                         ("write", "workspace", "sample.txt"))
        receipt = next(event["receipt"] for event in events if event["type"] == "action_result"
                       and event.get("receipt", {}).get("name") == "edit_file")
        self.assertEqual(receipt["status"], "succeeded")
        self.assertEqual(receipt["effect_state"], "applied")
        self.assertIn("+color=green", receipt.get("diff", receipt.get("data", {}).get("diff", "")),
                      json.dumps(receipt, sort_keys=True))
        self.assertEqual(terminal["type"], "completed", json.dumps({"terminal": terminal,
            "events": [{"type": event["type"], "tool": event.get("tool"), "reason": event.get("reason"),
                        "state": event.get("state"), "error": event.get("error")} for event in events]}, sort_keys=True))
        self.assertEqual(terminal["project_id"], binding["project_id"])

    def test_cancel_before_edit_and_reopen_inspects_without_replay(self):
        payload, events, binding, terminal, decisions, _ = self.start_task("cancel")
        self.assertEqual(terminal["type"], "cancelled", json.dumps({"terminal": terminal,
            "authorizations": [{"tool": item["tool"], "run_id": item.get("run_id")} for item in decisions],
            "events": [{"type": item["type"], "tool": item.get("tool"), "run_id": item.get("run_id")}
                       for item in events]}, sort_keys=True))
        self.assertEqual((self.workspace / "sample.txt").read_text(encoding="utf-8"), "color=blue\n")
        self.assertTrue(any(item["tool"] == "edit_file" for item in decisions))

        inspect_task = {**payload, "task_id": str(uuid4()), "kind": "agent_inspect",
            "run_id": terminal["run_id"], "profile_id": binding["profile_id"],
            "project_binding": binding["project_binding"], "workspace_root": binding["workspace_root"],
            "workspace_sha256": binding["workspace_sha256"]}
        inspected_output = JsonLinesOut()
        with patch.object(OllamaProvider, "generate_stream",
                          side_effect=AssertionError("inspection must not call the model")):
            self.assertEqual(inspect_run(inspect_task, CONFIG, self.state, output_stream=inspected_output), 0)
        inspected = inspected_output.events.get(timeout=2)
        self.assertEqual(inspected["type"], "inspection")
        self.assertFalse(inspected["automatic_replay"])
        edit_operation = next(row for row in inspected["operations"] if row["tool"] == "edit_file")
        self.assertEqual(edit_operation["state"], "not_executed")
        self.assertEqual((self.workspace / "sample.txt").read_text(encoding="utf-8"), "color=blue\n")

    def test_qprocess_worker_denies_allows_and_closes_then_inspects_without_replay(self):
        for outcome in ("deny", "allow", "close"):
            with self.subTest(outcome=outcome):
                self._qprocess_scenario(outcome)

    def _qprocess_scenario(self, outcome):
        with tempfile.TemporaryDirectory(prefix="mist-agent-qprocess-") as temporary:
            root = Path(temporary)
            workspace = root / "synthetic-project"
            workspace.mkdir()
            target = workspace / "sample.txt"
            target.write_text("color=blue\n", encoding="utf-8")
            state = root / "app-state"
            project = "qprocess-agent-project"
            application = open_app(CONFIG, state)
            application.require_projects().create(project, "Projeto QProcess", "", application._source())
            application.close()

            override_root = root / "provider-override"
            override = override_root / "mist"
            override.mkdir(parents=True)
            (override / "__init__.py").write_text(
                "from pkgutil import extend_path\n__path__ = extend_path(__path__, __name__)\n__version__ = '0.9.0'\n",
                encoding="utf-8")
            (override / "ollama.py").write_text('''\
import hashlib, json, os
from pathlib import Path
class OllamaProvider:
    def __init__(self, **kwargs): pass
    def generate_stream(self, envelope, execution):
        state = Path(os.environ["MIST_MODEL_STUB_STATE"])
        call = int(state.read_text() if state.exists() else "0") + 1
        state.write_text(str(call))
        mode = os.environ["MIST_MODEL_STUB_MODE"]
        expected = hashlib.sha256(b"color=blue\\n").hexdigest()
        if call == 1:
            action = {"message":"Vou ler o arquivo.","tool":"read_file","arguments":{"path":"sample.txt"}}
        elif call == 2:
            action = {"message":"Proponho trocar azul por verde.","tool":"edit_file","arguments":{
                "path":"sample.txt","old":"color=blue","new":"color=green","expected_digest":expected}}
        elif mode == "deny":
            action = {"message":"A edição foi negada pelo operador.","tool":"","arguments":{
                "status":"needs_input","reason":"Edição negada."}}
        elif call == 3:
            action = {"message":"Vou verificar o conteúdo gravado.","tool":"verify_file","arguments":{
                "path":"sample.txt","expected_text":"color=green\\n"}}
        else:
            action = {"message":"O arquivo foi alterado e verificado.","tool":"","arguments":{}}
        return json.dumps(action)
''', encoding="utf-8")
            env = {"PYTHONPATH": os.pathsep.join((str(override_root), str(ROOT / "src"))),
                   "MIST_MODEL_STUB_STATE": str(root / "model-state.txt"),
                   "MIST_MODEL_STUB_MODE": outcome}
            engine = AgentTaskEngine(state, CONFIG, python=sys.executable, env=env,
                                     choose_workspace=lambda: str(workspace))
            events = []
            engine.agentEvent.connect(lambda raw: events.append(json.loads(raw)))
            task_id, session_id = str(uuid4()), str(uuid4())
            payload = {"intent":"agent_task","task_id":task_id,"conversation_id":session_id,
                "session_id":session_id,"project_id":project,"selected_model":"smollm2-local",
                "task_text":"Leia sample.txt e troque color=blue por color=green. Verifique o arquivo.",
                "workspace_root":str(workspace)}
            ack = json.loads(engine.start(json.dumps(payload)))
            self.assertTrue(ack["accepted"], ack)
            cursor = 0
            terminal = {"completed", "needs_input", "failed", "cancelled"}
            captured = None
            while True:
                self._qprocess_pump(lambda: len(events) > cursor)
                event = events[cursor]
                cursor += 1
                if event["type"] == "authorization_required":
                    if outcome == "close" and event["tool"] == "edit_file":
                        captured = dict(engine.bindings[task_id])
                        break
                    decision = "deny" if outcome == "deny" and event["tool"] == "edit_file" else "allow"
                    response = {"task_id":task_id, **engine.bindings[task_id],
                                "action_id":event["action_id"],"call_id":event["call_id"],
                                "decision":decision}
                    self.assertTrue(json.loads(engine.respond(json.dumps(response)))["accepted"])
                elif event["type"] in terminal:
                    captured = dict(engine.bindings.get(task_id, {}))
                    break

            if outcome == "close":
                engine.close(timeout_ms=3000)
                self.assertEqual(target.read_text(encoding="utf-8"), "color=blue\n")
                inspect_engine = AgentTaskEngine(state, CONFIG, python=sys.executable, env=env)
                inspected_events = []
                inspect_engine.agentEvent.connect(lambda raw: inspected_events.append(json.loads(raw)))
                inspect_payload = {"task_id":str(uuid4()),"run_id":captured["run_id"],
                    "conversation_id":session_id,"session_id":session_id,"project_id":project,
                    "profile_id":captured["profile_id"],"project_binding":captured["project_binding"],
                    "workspace_root":captured["workspace_root"],"workspace_sha256":captured["workspace_sha256"]}
                self.assertTrue(json.loads(inspect_engine.inspect(json.dumps(inspect_payload)))["accepted"])
                self._qprocess_pump(lambda: any(event["type"] == "inspection" for event in inspected_events))
                inspection = next(event for event in inspected_events if event["type"] == "inspection")
                edit = next(operation for operation in inspection["operations"] if operation["tool"] == "edit_file")
                self.assertEqual((inspection["automatic_replay"], edit["state"]), (False, "not_executed"))
                self.assertEqual(target.read_text(encoding="utf-8"), "color=blue\n")
                inspect_engine.close()
            else:
                self._qprocess_pump(lambda: engine.jobs.get(task_id) is None)
                if outcome == "deny":
                    final = next(event for event in reversed(events) if event["type"] in terminal)
                    self.assertEqual(final["type"], "needs_input")
                    self.assertEqual(target.read_text(encoding="utf-8"), "color=blue\n")
                else:
                    final = next(event for event in reversed(events) if event["type"] in terminal)
                    self.assertEqual(final["type"], "completed")
                    self.assertEqual(target.read_text(encoding="utf-8"), "color=green\n")
                    edit = next(event["receipt"] for event in events if event["type"] == "action_result"
                                and event.get("receipt", {}).get("name") == "edit_file")
                    self.assertEqual(edit["effect_state"], "applied")
                engine.close()

    def _qprocess_pump(self, predicate, timeout=15):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.qt_app.processEvents()
            time.sleep(0.005)
        self.qt_app.processEvents()
        self.assertTrue(predicate(), "timed out waiting for the real QProcess worker")


if __name__ == "__main__":
    unittest.main()
