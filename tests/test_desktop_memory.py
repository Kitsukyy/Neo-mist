"""Desktop adapter forwards NEMOS operations with the selected project and revision."""
import unittest
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from mist import desktop_worker
from mist.bootstrap import create_application
from mist.errors import ErrorCode, MistError
from nemos import (Assertion, CreateCommand, EpistemicState, Evidence, MemoryKind,
                   MemoryRecord, Origin, Scope, Sensitivity, Source, Temporal)
from mist.memory_types import MemoryCandidate, MemorySource, now


class App:
    def __init__(self):
        self.project = None
        self.closed = False

    def use_project(self, project):
        self.project = project

    def close(self):
        self.closed = True


class DesktopMemoryTests(unittest.TestCase):
    def test_list_uses_current_project_and_requested_page(self):
        app = App()
        with patch.object(desktop_worker, "open_app", return_value=app), \
             patch.object(desktop_worker, "select_project", side_effect=lambda target, project: setattr(target, "project", project)), \
             patch("mist.memory_controls.status", return_value={"backend": "nemos"}), \
             patch("mist.memory_controls.listing", return_value={"items": [], "more": True}) as listing:
            result = desktop_worker.memory_operation(
                {"operation": "list", "project": "project-a", "offset": 200}, None, None)
        listing.assert_called_once_with(app, limit=200, offset=200)
        self.assertEqual(app.project, "project-a")
        self.assertEqual(result["offset"], 200)
        self.assertTrue(result["more"])
        self.assertTrue(app.closed)

    def test_inspect_uses_canonical_record_id(self):
        app = App()
        record_id = "04f2b661-ae4c-47ce-9538-0eed08a05b54"
        with patch.object(desktop_worker, "open_app", return_value=app), \
             patch.object(desktop_worker, "select_project", side_effect=lambda target, project: setattr(target, "project", project)), \
             patch("mist.memory_controls.inspect", return_value={"summary": {"id": record_id}}) as inspect:
            result = desktop_worker.memory_operation(
                {"operation": "inspect", "project": "project-b", "id": record_id}, None, None)
        inspect.assert_called_once_with(app, record_id)
        self.assertEqual(result["summary"]["id"], record_id)
        self.assertEqual(app.project, "project-b")
        self.assertTrue(app.closed)

    def test_correction_forwards_compare_and_swap_revision(self):
        app = App()
        record_id = "04f2b661-ae4c-47ce-9538-0eed08a05b54"
        with patch.object(desktop_worker, "open_app", return_value=app), \
             patch.object(desktop_worker, "select_project", side_effect=lambda target, project: setattr(target, "project", project)), \
             patch("mist.memory_controls.mutate", return_value={"id": record_id}) as mutate:
            result = desktop_worker.memory_operation({
                "operation": "correct", "project": "project-a", "id": record_id,
                "revision": 7, "text": "Prefer respostas curtas."}, None, None)
        mutate.assert_called_once_with(app, record_id, 7, "correct", text="Prefer respostas curtas.")
        self.assertEqual(result["id"], record_id)
        self.assertTrue(app.closed)

    def test_search_forwards_query_and_same_project_scope(self):
        app = App()
        with patch.object(desktop_worker, "open_app", return_value=app), \
             patch.object(desktop_worker, "select_project", side_effect=lambda target, project: setattr(target, "project", project)), \
             patch("mist.memory_controls.status", return_value={"backend": "nemos"}), \
             patch("mist.memory_controls.listing", return_value={"items": [], "more": True}) as listing:
            result = desktop_worker.memory_operation({
                "operation": "search", "project": "project-a", "offset": 200,
                "query": "prioridade alta"}, None, None)
        listing.assert_called_once_with(app, limit=200, offset=200, query="prioridade alta")
        self.assertEqual(app.project, "project-a")
        self.assertTrue(result["more"])
        self.assertTrue(app.closed)

    def test_project_api_uses_motor_project_store_key(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            created = desktop_worker.project_operation({
                "operation": "create", "key": "atmosphere-project-id",
                "name": "Projeto local", "objective": "Objetivo local"}, None, state)
            opened = desktop_worker.project_operation({
                "operation": "open", "key": "atmosphere-project-id"}, None, state)
            catalog = desktop_worker.project_operation({"operation": "list"}, None, state)
        self.assertEqual(created["key"], "atmosphere-project-id")
        self.assertEqual(opened["key"], created["key"])
        self.assertEqual(opened["revision"], created["revision"])
        self.assertIn({"key": "atmosphere-project-id", "name": "Projeto local",
                       "objective": "Objetivo local", "state": "active",
                       "revision": created["revision"]}, catalog["items"])

    def test_native_search_uses_authorized_global_and_active_project_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_application(audit_path=root / "audit", memory_dir=root / "state",
                                     memory_backend="nemos")
            self.addCleanup(app.close)
            app.require_projects().create("alpha", "Alpha", "", app._source())
            app.require_projects().create("beta", "Beta", "", app._source())
            store = app.require_memory()

            def add(content, project=None):
                scope = store.bridge.scope(project)
                grant = store.bridge.grant(scope)
                identifier, evidence_id = uuid4(), uuid4()
                at = datetime.now(timezone.utc)
                evidence = Evidence(id=evidence_id, scope=scope, observed_at=at,
                    source=Source(origin=Origin.USER,
                        reference="mist-research-selection:synthetic/" + str(identifier)))
                record = MemoryRecord(schema_version=2, namespace=store.api.storage.namespace,
                    id=identifier, revision=1, scope=scope, kind=MemoryKind.SEMANTIC,
                    sensitivity=Sensitivity.LOCAL_ONLY,
                    assertion=Assertion(content=content, state=EpistemicState.INFERRED,
                        evidence_ids=(evidence_id,)),
                    temporal=Temporal(recorded_at=at, updated_at=at), evidence=(evidence,),
                    primary_evidence_id=evidence_id)
                store.api.storage.create(CreateCommand(record=record, grant=grant))
                return record

            global_record = add("Aurora global prioridade")
            alpha_record = add("Aurora alpha prioridade", "alpha")
            beta_record = add("Aurora beta prioridade", "beta")
            from mist import memory_controls
            app.use_project("alpha")
            bridged = store.remember(MemoryCandidate(content="Aurora memória recuperável",
                source=MemorySource(origin="user", session_id=uuid4(), message_id=uuid4(),
                                    timestamp=now()), project="alpha"))
            visible = memory_controls.listing(app, limit=1, offset=0, query="prioridade")
            self.assertTrue(visible["more"])
            visible_ids = {item["id"] for item in visible["items"]}
            visible_ids.update(item["id"] for item in memory_controls.listing(
                app, limit=1, offset=1, query="prioridade")["items"])
            self.assertEqual(visible_ids, {str(global_record.id), str(alpha_record.id)})
            self.assertNotIn(str(beta_record.id), visible_ids)
            bridged_search = memory_controls.listing(app, query="recuperável")
            self.assertEqual(bridged_search["items"][0]["id"], str(bridged.id))
            self.assertTrue(bridged_search["items"][0]["can_correct"])

            inspected = memory_controls.inspect(app, str(alpha_record.id))
            self.assertEqual(inspected["summary"]["scope"]["project"],
                             str(store.bridge.scope("alpha").project))
            memory_controls.mutate(app, alpha_record.id, 1, "correct", text="Aurora alpha revisada")
            self.assertEqual(memory_controls.listing(app, query="revisada")["items"][0]["revision"], 2)
            with self.assertRaises(MistError) as raised:
                memory_controls.mutate(app, alpha_record.id, 1, "correct", text="rascunho obsoleto")
            self.assertEqual(raised.exception.code, ErrorCode.TOOL_CONFLICT)
            memory_controls.mutate(app, bridged.id, 1, "correct", text="Aurora memória corrigida")
            assembly = store.assemble_context("Aurora memória corrigida", "alpha",
                settings=app.settings.memory, counter=SimpleNamespace(
                    count=lambda text: len(text.encode("utf-8"))), token_budget=2000)
            self.assertEqual(assembly.items[0].candidate.content, "Aurora memória corrigida")

            app.set_project(None)
            candidate = app.preferences.candidate("Prefiro respostas breves.", app.session_id, None)
            preference = store.learn_preference(candidate)[0]
            app.use_project("alpha")
            memory_controls.mutate(app, preference.id, preference.revision, "correct",
                                   text="Correção: prefiro explicações detalhadas")
            corrected_search = memory_controls.listing(app, query="EXPLICAÇÕES")
            corrected = next(item for item in corrected_search["items"]
                             if item["id"] == str(preference.id))
            self.assertEqual(corrected["revision"], 2)
            app.use_project("beta")
            beta_search = {item["id"] for item in
                           memory_controls.listing(app, query="EXPLICAÇÕES")["items"]}
            self.assertIn(str(preference.id), beta_search)
            self.assertNotIn(str(alpha_record.id), beta_search)

    def test_native_mist_preference_is_searchable_inspectable_and_correctable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_application(audit_path=root / "audit", memory_dir=root / "state",
                                     identity_dir=root / "identity", memory_backend="nemos")
            self.addCleanup(app.close)
            app.handle("Prefiro respostas breves.")
            item = app.last_memory_changes[0]
            from mist import memory_controls
            results = memory_controls.listing(app, query="respostas breves")
            self.assertEqual([entry["id"] for entry in results["items"]], [str(item.id)])
            self.assertTrue(results["items"][0]["can_correct"])
            origin = memory_controls.inspect(app, str(item.id))
            self.assertEqual(origin["record"]["assertion"]["content"], "Prefiro respostas breves.")
            memory_controls.mutate(app, item.id, 1, "correct",
                                   text="Correção: prefiro explicações detalhadas.")
            revised = memory_controls.inspect(app, str(item.id))
            self.assertEqual(revised["record"]["revision"], 2)
            self.assertEqual(revised["record"]["assertion"]["content"],
                             "Correção: prefiro explicações detalhadas.")
            self.assertEqual(memory_controls.listing(app, query="detalhadas")["items"][0]["revision"], 2)

    def test_listing_hides_another_conversations_session_only_preference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = create_application(audit_path=root / "audit", memory_dir=root / "state",
                identity_dir=root / "identity", memory_backend="nemos")
            first.handle("Nesta sessão: prefiro respostas breves")
            self.assertEqual(len(first.last_memory_changes), 1)
            first.close()

            resumed = create_application(audit_path=root / "audit", memory_dir=root / "state",
                identity_dir=root / "identity", memory_backend="nemos")
            self.addCleanup(resumed.close)
            from mist import memory_controls
            hidden = memory_controls.listing(resumed, query="respostas breves")
            self.assertEqual(hidden["items"], [])


if __name__ == "__main__":
    unittest.main()
