"""Desktop adapter forwards NEMOS operations with the selected project and revision."""
import unittest
from unittest.mock import patch

from mist import desktop_worker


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


if __name__ == "__main__":
    unittest.main()
