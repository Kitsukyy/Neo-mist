"""Cold desktop resume keeps the canonical project and eligible behavior state."""
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from mist.bootstrap import create_application
from mist.sessions import SessionStore


class DesktopSessionStoreTests(unittest.TestCase):
    def test_cold_resume_restores_profile_project_history_and_learned_preference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session_id = uuid4()
            first = create_application(audit_path=root / "audit.jsonl", memory_dir=root / "state",
                                       identity_dir=root / "identity")
            try:
                first.projects.create("project-a", "Projeto A", "Escopo A", first._source())
                first.use_project("project-a")
                first.session_id = session_id
                first.handle("Prefiro respostas breves")
                store = SessionStore(first.require_memory(), owner=first.relationship.owner)
                store.save(first, "Conversa A")
                identity = first.relationship.owner
                history = first.history
            finally:
                first.close()

            resumed = create_application(audit_path=root / "audit.jsonl", memory_dir=root / "state",
                                         identity_dir=root / "identity")
            try:
                store = SessionStore(resumed.require_memory(), owner=resumed.relationship.owner)
                title, fresh = store.resume(resumed, str(session_id))
                self.assertTrue(fresh)
                self.assertEqual(title, "Conversa A")
                self.assertEqual(resumed.relationship.owner, identity)
                self.assertEqual(resumed.session_id, session_id)
                self.assertEqual(resumed.project, "project-a")
                self.assertEqual(resumed.history, history)
                preferences = resumed.preferences.load(session_id, "project-a")
                self.assertTrue(any(item.candidate.preference.dimension == "style"
                                    and item.candidate.preference.value == "concise" for item in preferences))
            finally:
                resumed.close()

    def test_resume_refuses_another_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_application(audit_path=root / "audit.jsonl", memory_dir=root / "state",
                                     identity_dir=root / "identity")
            app.projects.create("project-a", "Projeto A", "", app._source())
            app.use_project("project-a")
            app.handle("Primeira mensagem")
            session_id = app.session_id
            SessionStore(app.require_memory(), owner=app.relationship.owner).save(app, "A")
            # A different owner cannot access the persisted conversation row.
            foreign = SessionStore(app.require_memory(), owner=str(uuid4()))
            with self.assertRaises(Exception):
                foreign.metadata(str(session_id))
            app.close()

    def test_project_memory_does_not_cross_two_reopened_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = create_application(audit_path=root / "audit.jsonl", memory_dir=root / "state",
                                       identity_dir=root / "identity", memory_backend="nemos")
            session_a, session_b = uuid4(), uuid4()
            try:
                first.projects.create("project-a", "Projeto A", "", first._source())
                first.projects.create("project-b", "Projeto B", "", first._source())
                store = SessionStore(first.require_memory(), owner=first.relationship.owner)
                first.use_project("project-a")
                first.session_id = session_a
                first.remember("Marcador exclusivo alfa-742")
                store.save(first, "Conversa A")
                first.use_project("project-b")
                first.session_id = session_b
                first.remember("Marcador exclusivo beta-318")
                store.save(first, "Conversa B")
            finally:
                first.close()

            resumed = create_application(audit_path=root / "audit.jsonl", memory_dir=root / "state",
                                         identity_dir=root / "identity", memory_backend="nemos")
            try:
                store = SessionStore(resumed.require_memory(), owner=resumed.relationship.owner)
                store.resume(resumed, str(session_a))
                self.assertEqual(resumed.project, "project-a")
                self.assertEqual(resumed.memory.retrieve("alfa-742", "project-a")[0].candidate.content,
                                 "Marcador exclusivo alfa-742")
                self.assertEqual(resumed.memory.retrieve("beta-318", "project-a"), ())
                store.resume(resumed, str(session_b))
                self.assertEqual(resumed.project, "project-b")
                self.assertEqual(resumed.memory.retrieve("beta-318", "project-b")[0].candidate.content,
                                 "Marcador exclusivo beta-318")
                self.assertEqual(resumed.memory.retrieve("alfa-742", "project-b"), ())
                resumed.handle("Qual é o marcador exclusivo do projeto B, beta-318?")
                assembly = resumed.last_memory_assembly.text
                self.assertIn("beta-318", assembly)
                self.assertNotIn("alfa-742", assembly)
            finally:
                resumed.close()

    def test_nemos_preference_is_applied_by_the_motor_after_cold_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session_id = uuid4()
            first = create_application(audit_path=root / "audit", memory_dir=root / "state",
                identity_dir=root / "identity", memory_backend="nemos")
            try:
                first.session_id = session_id
                first.handle("Prefiro respostas breves")
                SessionStore(first.require_memory(), owner=first.relationship.owner).save(first, "Conversa curta")
            finally:
                first.close()

            resumed = create_application(audit_path=root / "audit", memory_dir=root / "state",
                identity_dir=root / "identity", memory_backend="nemos")
            try:
                store = SessionStore(resumed.require_memory(), owner=resumed.relationship.owner)
                _, fresh = store.resume(resumed, str(session_id))
                self.assertTrue(fresh)
                resumed.handle("Resuma a arquitetura do projeto.")
                self.assertEqual(resumed.last_preference_state.style.value, "concise")
                self.assertIn("declared", resumed.last_preference_state.rules)
            finally:
                resumed.close()


if __name__ == "__main__":
    unittest.main()
