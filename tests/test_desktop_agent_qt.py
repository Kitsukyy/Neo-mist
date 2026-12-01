"""QProcess contract tests against a synthetic JSONL worker."""
import json
import os
import tempfile
import textwrap
import unittest
from pathlib import Path
from uuid import uuid4

from PyQt6.QtCore import QCoreApplication, QEventLoop, QTimer

from mist.desktop_agent_qt import AgentTaskEngine


class DesktopAgentQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "fake_agent_worker.py").write_text(textwrap.dedent('''\
            import json, sys
            request=json.loads(sys.stdin.readline())
            context={"task_id":request["task_id"],"conversation_id":request["conversation_id"],
              "session_id":request["session_id"],"project_id":request["project_id"],
              "profile_id":"profile-test","project_binding":{"key":request["project_id"],"revision":7},
              "workspace_root":request["workspace_root"],"workspace_sha256":"a"*64,"run_id":"run-test"}
            def emit(kind, **more):
              print(json.dumps({"type":kind,**context,**more}),flush=True)
            if request.get("kind")=="agent_inspect":
              emit("inspection",run_id=request["run_id"],status="review_required",state="interrupted",automatic_replay=False,
                   operations=[{"state":"unknown","effect_state":"unknown"}])
              raise SystemExit(0)
            emit("started",state="preparing")
            emit("authorization_required",action_id="call-test",call_id="call-test",tool="edit_file",
                 capability="write",effects="workspace",safe_summary="Editar hello.txt")
            decision=json.loads(sys.stdin.readline())
            if decision.get("type")=="cancel":
              emit("cancelled",state="cancelled")
            elif decision.get("decision")=="allow":
              emit("action_result",receipt={"status":"succeeded","effect_state":"applied"})
              emit("completed",state="completed")
            else:
              emit("failed",state="failed",error={"code":"permission_denied"})
        '''), encoding="utf-8")
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(self.root)
        self.engine = AgentTaskEngine(self.root / "state", python=os.sys.executable,
            module="fake_agent_worker", env=self.env, choose_workspace=lambda: str(self.root))
        self.events = []
        self.engine.agentEvent.connect(self.events.append)
        self.payload = {"intent":"agent_task","task_id":str(uuid4()),
            "conversation_id":str(uuid4()),"session_id":None,"project_id":"synthetic-project",
            "selected_model":"local-test-model","task_text":"Edite hello.txt",
            "workspace_root":str(self.root)}
        self.payload["session_id"] = self.payload["conversation_id"]

    def tearDown(self):
        self.engine.close(500)
        self.app.processEvents()
        self.temp.cleanup()

    def pump_until(self, predicate, timeout_ms=3000):
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(timeout_ms)
        while not predicate() and timer.isActive():
            self.app.processEvents()
            loop.processEvents()
        timer.stop()
        self.app.processEvents()
        self.assertTrue(predicate(), "timed out waiting for QProcess event")

    def binding(self):
        self.pump_until(lambda: any(json.loads(event).get("type")=="authorization_required" for event in self.events))
        auth = next(json.loads(event) for event in self.events
                    if json.loads(event).get("type")=="authorization_required")
        return {key: auth.get(key) for key in ("conversation_id","session_id","project_id","profile_id",
            "project_binding","workspace_root","workspace_sha256","run_id")}

    def test_second_qt_object_contract_streams_approval_and_receipt(self):
        payload = dict(self.payload)
        ack = json.loads(self.engine.start(json.dumps(payload)))
        self.assertTrue(ack["accepted"])
        context = self.binding()
        response = {"task_id":payload["task_id"],**context,"action_id":"call-test","call_id":"call-test",
                    "decision":"allow"}
        self.assertTrue(json.loads(self.engine.respond(json.dumps(response)))["accepted"])
        self.pump_until(lambda: any(json.loads(event).get("type")=="completed" for event in self.events))
        completed = next(json.loads(event) for event in self.events if json.loads(event).get("type")=="completed")
        self.assertEqual(completed["project_id"], "synthetic-project")
        self.assertTrue(any(json.loads(event).get("receipt",{}).get("effect_state")=="applied"
                             for event in self.events))
        inspection_task = str(uuid4())
        inspect_payload = {"task_id":inspection_task,"run_id":"run-test",
            "conversation_id":payload["conversation_id"],"session_id":payload["session_id"],
            "project_id":"synthetic-project","profile_id":"profile-test",
            "project_binding":{"key":"synthetic-project","revision":7},
            "workspace_root":str(self.root),"workspace_sha256":"a"*64}
        inspect_ack=json.loads(self.engine.inspect(json.dumps(inspect_payload)))
        self.assertTrue(inspect_ack["accepted"])
        self.pump_until(lambda: any(json.loads(event).get("type")=="inspection" for event in self.events))
        inspected=next(json.loads(event) for event in self.events if json.loads(event).get("type")=="inspection")
        self.assertEqual(inspected["run_id"],"run-test")
        self.assertFalse(inspected["automatic_replay"])

    def test_qt_cancel_stays_on_the_captured_project(self):
        payload = dict(self.payload)
        ack=json.loads(self.engine.start(json.dumps(payload)))
        self.assertTrue(ack["accepted"])
        context=self.binding()
        cancel_payload={"task_id":payload["task_id"],**context}
        self.assertTrue(json.loads(self.engine.cancel(json.dumps(cancel_payload)))["requested"])
        self.pump_until(lambda: any(json.loads(event).get("type")=="cancelled" for event in self.events))
        cancelled=next(json.loads(event) for event in self.events if json.loads(event).get("type")=="cancelled")
        self.assertEqual(cancelled["project_id"],"synthetic-project")

    def test_qt_bridge_rejects_simulated_model_and_wrong_project_binding(self):
        payload = dict(self.payload)
        payload["selected_model"]="fake-fast"
        self.assertIn("simulado", json.loads(self.engine.start(json.dumps(payload)))["error"])
        payload["selected_model"]="local-test-model"
        self.engine.start(json.dumps(payload))
        context = self.binding()
        context["project_id"]="another-project"
        result=self.engine.respond(json.dumps({"task_id":payload["task_id"],**context,
            "action_id":"call-test","decision":"allow"}))
        self.assertIn("divergente",json.loads(result)["error"])

    def test_native_workspace_selection_returns_only_a_real_directory(self):
        self.assertEqual(self.engine.chooseWorkspace(), str(self.root))
        self.engine._choose_workspace = lambda: ""
        self.assertEqual(self.engine.chooseWorkspace(), "")
        self.engine._choose_workspace = lambda: str(self.root / "missing")
        self.assertEqual(self.engine.chooseWorkspace(), "")


if __name__ == "__main__":
    unittest.main()
