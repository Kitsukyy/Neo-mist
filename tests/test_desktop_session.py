"""Desktop turns reopen the engine session under the same profile and project."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from mist import desktop_worker
from mist.errors import ErrorCode, MistError


class Catalog:
    def __init__(self):
        self.items = {}

    def get(self, key, *, active=False):
        if key not in self.items:
            raise MistError(ErrorCode.PROJECT_NOT_FOUND)
        return self.items[key]

    def create(self, key, name, objective, source):
        self.items[key] = SimpleNamespace(key=key, name=name, objective=objective)


class App:
    def __init__(self):
        self.session_id = uuid4()
        self.project = None
        self.relationship = SimpleNamespace(owner="profile-1")
        self.settings = SimpleNamespace(max_input_chars=32000)
        self.projects = Catalog()
        self.history = []
        self.memory = object()
        self.model = None
        self.closed = False

    def require_memory(self):
        return self.memory

    def require_projects(self):
        return self.projects

    def _source(self):
        return object()

    def use_project(self, key):
        self.project = key

    def set_project(self, key):
        self.project = key

    def set_model(self, model):
        self.model = model

    def handle(self, text, sensitivity):
        self.history.append(text)
        return SimpleNamespace(text="Resposta", simulated=False, model=self.model)

    def close(self):
        self.closed = True


class SessionStore:
    def __init__(self, memory, owner):
        self.owner = owner
        self.saved = []
        self.resumed = []

    def metadata(self, key):
        return None

    def save(self, app, title):
        self.saved.append((str(app.session_id), app.project, title))

    def resume(self, app, key):
        self.resumed.append((str(app.session_id), key))


class DesktopSessionTests(unittest.TestCase):
    def test_first_turn_persists_model_project_profile_and_conversation_id(self):
        app = App()
        conversation_id = str(uuid4())
        store = SessionStore(None, "profile-1")
        with patch.object(desktop_worker, "open_app", return_value=app), \
             patch("mist.sessions.SessionStore", return_value=store):
            result = desktop_worker.generate({
                "conversation_id": conversation_id,
                "project": {"id": "project-a", "name": "Projeto A", "description": "Contexto A"},
                "title": "Conversa A", "text": "Mensagem inicial", "model": "local-granite"},
                None, None)
        self.assertEqual(app.session_id, __import__("uuid").UUID(conversation_id))
        self.assertEqual(app.project, "project-a")
        self.assertEqual(app.model, "local-granite")
        self.assertEqual(len(store.saved), 2)
        self.assertEqual(result["conversation_id"], conversation_id)
        self.assertEqual(result["project"], "project-a")
        self.assertEqual(result["profile"], "profile-1")
        self.assertTrue(app.closed)

    def test_existing_session_cannot_be_rebound_to_another_project(self):
        app = App()
        conversation_id = str(uuid4())
        app.projects.items["project-b"] = SimpleNamespace(key="project-b")
        store = SessionStore(None, "profile-1")
        store.metadata = lambda key: {"id": key, "project": "project-a", "title": "A"}
        with patch.object(desktop_worker, "open_app", return_value=app), \
             patch("mist.sessions.SessionStore", return_value=store):
            with self.assertRaises(MistError) as error:
                desktop_worker.generate({"conversation_id": conversation_id, "project": "project-b",
                                         "text": "Mensagem", "model": "auto"}, None, None)
        self.assertIs(error.exception.code, ErrorCode.AUTHORIZATION_DENIED)
        self.assertFalse(store.resumed)
        self.assertTrue(app.closed)

    def test_local_provider_failure_is_clear_and_has_no_fallback_route(self):
        error = MistError(ErrorCode.PROVIDER_UNAVAILABLE)
        result = desktop_worker.error_result(error)
        self.assertEqual(result["code"], "provider_unavailable")
        self.assertIn("provedor selecionado está indisponível", result["error"])
        self.assertNotIn("external", result)


if __name__ == "__main__":
    unittest.main()
