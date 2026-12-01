import io
import json
import queue
import threading
import unittest
from types import SimpleNamespace

from mist.desktop_agent_worker import (JsonLineChannel, _public_outcome,
    _validate_inspection_binding, _validate_start)
from mist.execution import Execution
from mist.errors import MistError
from mist.tools import workspace_registry


class BlockingInput:
    def __init__(self):
        self.lines = queue.Queue()

    def __iter__(self):
        return self

    def __next__(self):
        value = self.lines.get(timeout=2)
        if value is None:
            raise StopIteration
        return value


class DesktopAgentWorkerProtocolTests(unittest.TestCase):
    def setUp(self):
        self.task = "11111111-1111-4111-8111-111111111111"
        self.conversation = "22222222-2222-4222-8222-222222222222"
        self.call = "33333333-3333-4333-8333-333333333333"

    def permission(self):
        return SimpleNamespace(call_id=self.call, arguments={"path": "hello.txt"},
            name="edit_file", capability="write", effects="workspace",
            execution_mode=None, preview="Editar hello.txt: READY → HELLO")

    def channel(self, input_stream):
        output = io.StringIO()
        execution = Execution()
        channel = JsonLineChannel(self.task, execution, input_stream=input_stream, output_stream=output)
        channel.context = {"conversation_id": self.conversation, "session_id": self.conversation,
                           "project_id": "agent-test", "profile_id": "profile-1",
                           "project_binding": {"key": "agent-test", "revision": 1}}
        return channel, execution, output

    def test_start_requires_agent_task_and_existing_workspace(self):
        with self.assertRaises(ValueError):
            _validate_start({"kind": "chat", "task_id": self.task})
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            request = {"kind": "agent_task", "task_id": self.task,
                       "conversation_id": self.conversation, "project_id": "agent-test",
                       "text": "Read and edit hello.txt", "workspace_root": root}
            task_id, conversation, project, resolved = _validate_start(request)
            self.assertEqual(task_id, self.task)
            self.assertEqual(conversation, self.conversation)
            self.assertEqual(project, "agent-test")
            self.assertEqual(resolved.as_posix(), root)

    def test_authorization_is_per_action_and_returns_only_explicit_allow(self):
        source = BlockingInput()
        channel, execution, output = self.channel(source)
        result = []
        thread = threading.Thread(target=lambda: result.append(channel.decide(
            self.permission(), session_id=self.conversation, project_id="agent-test")))
        thread.start()
        source.lines.put(json.dumps({"type": "authorization_response", "task_id": self.task,
                                    "conversation_id": self.conversation, "session_id": self.conversation,
                                    "project_id": "agent-test", "action_id": self.call,
                                    "decision": "allow"}) + "\n")
        thread.join(timeout=2)
        source.lines.put(None)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [True])
        event = json.loads(output.getvalue().splitlines()[0])
        self.assertEqual(event["type"], "authorization_required")
        self.assertEqual(event["call_id"], self.call)
        self.assertEqual(event["project_id"], "agent-test")
        self.assertEqual(event["project_binding"]["key"], "agent-test")

    def test_authorization_uses_tool_description_when_preview_is_empty(self):
        source = BlockingInput()
        channel, execution, output = self.channel(source)
        permission = self.permission()
        permission.preview = ""
        result = []
        thread = threading.Thread(target=lambda: result.append(channel.decide(
            permission, session_id=self.conversation, project_id="agent-test",
            tool_description="Ler texto UTF-8 dentro da pasta autorizada.")))
        thread.start()
        source.lines.put(json.dumps({"type": "authorization_response", "task_id": self.task,
                                    "conversation_id": self.conversation, "session_id": self.conversation,
                                    "project_id": "agent-test", "action_id": self.call,
                                    "decision": "deny"}) + "\n")
        thread.join(timeout=2)
        source.lines.put(None)
        event = json.loads(output.getvalue().splitlines()[0])
        self.assertEqual(event["safe_summary"], "Ler texto UTF-8 dentro da pasta autorizada.")
        self.assertEqual(result, [False])

    def test_deny_does_not_authorize_and_cancel_interrupts_pending_prompt(self):
        source = BlockingInput()
        channel, execution, _ = self.channel(source)
        result = []
        thread = threading.Thread(target=lambda: result.append(channel.decide(
            self.permission(), session_id=self.conversation, project_id="agent-test")))
        thread.start()
        source.lines.put(json.dumps({"type": "authorization_response", "task_id": self.task,
                                    "conversation_id": self.conversation, "session_id": self.conversation,
                                    "project_id": "agent-test", "action_id": self.call,
                                    "decision": "deny"}) + "\n")
        thread.join(timeout=2)
        source.lines.put(None)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [False])

        source = BlockingInput()
        channel, execution, _ = self.channel(source)
        failure = []
        thread = threading.Thread(target=lambda: self._capture_decision_error(
            channel, execution, failure))
        thread.start()
        source.lines.put(json.dumps({"type": "cancel", "task_id": self.task,
                                    "conversation_id": self.conversation, "session_id": self.conversation,
                                    "project_id": "agent-test"}) + "\n")
        thread.join(timeout=2)
        source.lines.put(None)
        self.assertFalse(thread.is_alive())
        self.assertTrue(execution.cancelled.is_set())
        self.assertEqual(failure, ["CANCELLED"])

    def _capture_decision_error(self, channel, execution, errors):
        try:
            channel.decide(self.permission(), session_id=self.conversation,
                           project_id="agent-test")
        except MistError as exc:
            errors.append(exc.code.value)

    def test_receipt_projection_keeps_result_and_marks_unknown_effect(self):
        operation = {"call": self.call, "state": "unknown", "effects": "unknown",
                     "request": json.dumps({"call_id": self.call, "name": "edit_file",
                                            "arguments": {"path": "hello.txt", "new": "HELLO"}}),
                     "outcome": None}
        projected = _public_outcome(operation)
        self.assertEqual(projected["tool"], "edit_file")
        self.assertEqual(projected["effect_state"], "unknown")
        self.assertIsNone(projected["receipt"])

    def test_inspection_requires_the_original_profile_project_and_workspace(self):
        binding = {"key": "agent-test", "revision": 1}
        metadata = {"project": "agent-test", "relationship_owner": "profile-1",
                    "project_binding": binding}
        _validate_inspection_binding(metadata, owner="profile-1", project_id="agent-test",
            project_binding=binding, workspace_sha256="a" * 64, expected_profile="profile-1",
            expected_binding=binding, expected_workspace="a" * 64)
        for overrides in ({"project_id": "other"}, {"expected_profile": "other"},
                          {"expected_workspace": "b" * 64}):
            values = {"owner": "profile-1", "project_id": "agent-test", "project_binding": binding,
                      "workspace_sha256": "a" * 64, "expected_profile": "profile-1",
                      "expected_binding": binding, "expected_workspace": "a" * 64}
            values.update(overrides)
            with self.assertRaises(ValueError):
                _validate_inspection_binding(metadata, **values)

    def test_desktop_tool_catalog_is_the_registry_not_a_ui_claim(self):
        registry = workspace_registry()
        tools = {item["name"]: item for item in registry.discover(agent_only=True)}
        self.assertIn("read_file", tools)
        self.assertIn("edit_file", tools)
        self.assertIn("search_files", tools)
        self.assertIn("run_command", tools)
        self.assertIn("python_install_dependencies_online", tools)
        self.assertFalse(any(name.startswith("browser_") for name in tools))
        self.assertEqual(tools["edit_file"]["capability"], "write")
        self.assertEqual(tools["edit_file"]["effects"], "workspace")
        self.assertEqual(tools["run_command"]["capability"], "execute")
        self.assertEqual(tools["run_command"]["effects"], "external")


if __name__ == "__main__":
    unittest.main()
