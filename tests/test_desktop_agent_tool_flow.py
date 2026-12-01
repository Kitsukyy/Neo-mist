"""Real tool-pipeline checks for the isolated desktop agent adapter."""
import json
import tempfile
import unittest
from pathlib import Path

from mist.audit import JsonAudit
from mist.execution import Execution
from mist.tools import AutonomyManager, ToolSystem


class DesktopAgentToolFlowTests(unittest.TestCase):
    def test_denial_then_authorized_edit_records_policy_and_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "synthetic-project"
            root.mkdir()
            target = root / "hello.txt"
            target.write_text("READY\n", encoding="utf-8")
            audit_path = Path(temporary) / "audit.jsonl"
            permissions = []

            def deny(permission, execution):
                permissions.append(permission)
                return False

            tools = ToolSystem(root, AutonomyManager(deny, level=0), audit=JsonAudit(audit_path))
            request = {"name": "edit_file", "arguments": {
                "path": "hello.txt", "old": "READY", "new": "HELLO"}}
            rejected = tools.invoke(request, Execution(), agent_only=True)
            self.assertEqual(rejected.status, "denied")
            self.assertEqual(rejected.error.code, "permission_denied")
            self.assertEqual(target.read_text(encoding="utf-8"), "READY\n")
            self.assertEqual(permissions[0].capability, "write")
            self.assertEqual(permissions[0].effects, "workspace")
            self.assertEqual(permissions[0].path, "hello.txt")

            decisions = []

            def allow(permission, execution):
                decisions.append(permission)
                return True

            tools.autonomy.approve = allow
            applied = tools.invoke(request, Execution(), agent_only=True)
            tools.close()

            self.assertEqual(applied.status, "succeeded")
            self.assertEqual(applied.effect_state, "applied")
            self.assertEqual(target.read_text(encoding="utf-8"), "HELLO\n")
            self.assertIn("-READY", applied.diff)
            self.assertIn("+HELLO", applied.diff)
            self.assertEqual(decisions[0].workspace_sha256, permissions[0].workspace_sha256)

            events = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
            phases = [(event["phase"], event["reason"]) for event in events]
            self.assertIn(("blocked", "authorization_denied"), phases)
            self.assertIn(("approved", "allowed"), phases)
            self.assertIn(("completed", "allowed"), phases)


if __name__ == "__main__":
    unittest.main()
