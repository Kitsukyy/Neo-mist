"""Verify routing and disclosure decisions without generating a model reply."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mist.desktop_worker import generate
from mist.desktop_worker import error_result
from mist.errors import ErrorCode, MistError
from mist.schemas import Sensitivity


class DesktopWorkerProviderTests(unittest.TestCase):
    def worker_app(self):
        app = SimpleNamespace(
            selected_model=None,
            settings=SimpleNamespace(primary_model="ollama-local", models=()),
            router=SimpleNamespace(models={
                "ollama-local": SimpleNamespace(external=False),
                "nvidia-current": SimpleNamespace(external=True),
            }),
            _history=[], close=lambda: None,
        )
        app.set_model = lambda value: setattr(app, "selected_model", value)
        app.handle = unittest.mock.Mock(return_value=SimpleNamespace(
            text="Resposta de teste", simulated=False, model="nvidia/model"))
        return app

    def test_nim_requires_explicit_worker_permission_and_external_sensitivity(self):
        app = self.worker_app()
        with patch("mist.desktop_worker.create_application", return_value=app) as create:
            result = generate({"model":"nvidia-current", "messages":[
                {"role":"user", "text":"Pergunta"}]}, Path("config"), Path("state"), allow_nvidia_nim=True)
        self.assertEqual(result["model"], "nvidia/model")
        self.assertTrue(create.call_args.kwargs["allow_external"])
        self.assertTrue(create.call_args.kwargs["allow_configured_external_models"])
        app.handle.assert_called_once_with("Pergunta", Sensitivity.EXTERNAL_ALLOWED)

    def test_local_model_remains_local(self):
        app = self.worker_app()
        with patch("mist.desktop_worker.create_application", return_value=app) as create:
            generate({"model":"ollama-local", "messages":[
                {"role":"user", "text":"Pergunta local"}]}, Path("config"), Path("state"))
        self.assertFalse(create.call_args.kwargs["allow_external"])
        app.handle.assert_called_once_with("Pergunta local", Sensitivity.LOCAL_ONLY)

    def test_provider_error_is_clear_and_the_selected_route_can_recover(self):
        failed = self.worker_app()
        recovered = self.worker_app()
        failed.handle.side_effect = MistError(ErrorCode.PROVIDER_UNAVAILABLE)
        request = {"model":"nvidia-current", "messages":[{"role":"user", "text":"Tente novamente"}]}
        with patch("mist.desktop_worker.create_application", side_effect=[failed, recovered]) as create:
            try:
                generate(request, Path("config"), Path("state"), allow_nvidia_nim=True)
            except MistError as error:
                message = error_result(error)
            result = generate(request, Path("config"), Path("state"), allow_nvidia_nim=True)
        self.assertEqual(message["code"], "provider_unavailable")
        self.assertIn("provedor selecionado", message["error"])
        self.assertNotIn("fallback", message)
        self.assertEqual(result["text"], "Resposta de teste")
        self.assertEqual([call.kwargs["allow_external"] for call in create.call_args_list], [True, True])
        recovered.handle.assert_called_once_with("Tente novamente", Sensitivity.EXTERNAL_ALLOWED)


if __name__ == "__main__":
    unittest.main()
