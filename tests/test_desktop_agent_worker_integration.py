"""Run the real worker/orchestrator/policy path with a deterministic model stub."""
import hashlib
import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
