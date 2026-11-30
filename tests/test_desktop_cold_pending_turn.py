"""Cold restart of a pending request uses a deterministic local provider double."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]


class DelayedProvider:
    def __init__(self, calls_file, port, late_response_file=None):
        self.calls_file = Path(calls_file)
        self.late_response_file = Path(late_response_file) if late_response_file else None
        self.release_first = threading.Event()
        self.count = 0
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                with owner.lock:
                    owner.count += 1
                    count = owner.count
                    owner.calls_file.write_text(str(count))
                    owner.requests.append(request)
                if count == 1:
                    owner.release_first.wait(20)
                    body = (json.dumps({"message":{"role":"assistant","content":
                        "[RESPOSTA SIMULADA DO TESTE] Resposta atrasada após cancelamento."},"done":True})+"\n").encode()
                    if owner.late_response_file:
                        owner.late_response_file.write_text("attempted")
                    try:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/x-ndjson")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except OSError:
                        pass
                    return
                body = (json.dumps({"message":{"role":"assistant","content":
                    "[RESPOSTA SIMULADA DO TESTE] Continuação manual concluída."},"done":True})+"\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        self.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.release_first.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


class RecoveringProvider:
    """Local transport double: one unavailable response, then a successful response."""
    def __init__(self, calls_file, port):
        self.calls_file = Path(calls_file)
        self.count = 0
        self.models = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                owner.count += 1
                owner.models.append(request.get("model"))
                owner.calls_file.write_text(str(owner.count))
                if owner.count == 1:
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = (json.dumps({"message":{"role":"assistant","content":
                    "[RESPOSTA SIMULADA DO TESTE] O provedor recuperou."},"done":True})+"\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


@unittest.skipUnless(os.environ.get("DISPLAY"), "Qt WebEngine lifecycle needs a display")
class DesktopColdPendingTurnTests(unittest.TestCase):
    def test_close_reopen_marks_pending_interrupted_and_requires_manual_continue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config"
            config.mkdir()
            source_config = ROOT / "examples/ollama"
            settings = json.loads((source_config / "settings.json").read_text())
            settings["models"][0]["model_id"] = "delayed-test-double"
            settings["provider_timeout_seconds"] = 40
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            settings["local_ollama_port"] = port
            (config / "settings.json").write_text(json.dumps(settings))
            for name in ("constitution.json", "personality.json"):
                shutil.copy(source_config / name, config / name)
            calls_file = root / "provider-calls"
            calls_file.write_text("0")
            provider = DelayedProvider(calls_file, port)
            try:
                provider.start()
                environment = dict(os.environ)
                environment.update({
                    "PYTHONPATH": str(ROOT / "src"), "QTWEBENGINE_DISABLE_SANDBOX":"1",
                    "XDG_DATA_HOME":str(root/"data"), "XDG_CONFIG_HOME":str(root/"settings-home"),
                    "XDG_CACHE_HOME":str(root/"cache"), "MIST_TEST_CONFIG":str(config),
                    "MIST_TEST_PROVIDER_CALLS":str(calls_file), "MIST_TEST_UI_STATE":str(root/"ui-state.json"),
                })
                command=[os.environ.get("PYTHON","python"),str(ROOT/"tests/desktop_lifecycle_child.py")]
                first=subprocess.run(command+["start"],cwd=ROOT,env=environment,capture_output=True,text=True,timeout=90)
                self.assertEqual(first.returncode,0,first.stdout+first.stderr)
                self.assertEqual(calls_file.read_text(),"1","First turn did not reach the local provider double")
                first_selected = json.loads((root/"ui-state.json").read_text())["selected"]
                self.assertTrue(first_selected, "First conversation was not selected before closing")
                provider.release_first.set()
                second=subprocess.run(command+["reopen"],cwd=ROOT,env=environment,capture_output=True,text=True,timeout=90)
                self.assertEqual(second.returncode,0,second.stdout+second.stderr)
                self.assertEqual(calls_file.read_text(),"2","Reopen auto-submitted or Continue did not send once")
                self.assertEqual(json.loads((root/"ui-state.json").read_text())["selected"], first_selected,
                                 "Reopen selected a different conversation")
                self.assertEqual(provider.count,2)
                self.assertEqual(provider.requests[1]["model"],"delayed-test-double")
            finally:
                provider.close()

    def test_cancelled_generation_discards_a_late_provider_response(self):
        import time
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config"
            config.mkdir()
            source_config = ROOT / "examples/ollama"
            settings = json.loads((source_config / "settings.json").read_text())
            settings["models"][0]["model_id"] = "delayed-test-double"
            settings["provider_timeout_seconds"] = 40
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            settings["local_ollama_port"] = port
            (config / "settings.json").write_text(json.dumps(settings))
            for name in ("constitution.json", "personality.json"):
                shutil.copy(source_config / name, config / name)
            calls_file = root / "provider-calls"
            calls_file.write_text("0")
            cancel_file = root / "cancel-requested"
            late_file = root / "late-response-attempted"
            provider = DelayedProvider(calls_file, port, late_file)
            child = None
            try:
                provider.start()
                environment = dict(os.environ)
                environment.update({
                    "PYTHONPATH": str(ROOT / "src"), "QTWEBENGINE_DISABLE_SANDBOX":"1",
                    "XDG_DATA_HOME":str(root/"data"), "XDG_CONFIG_HOME":str(root/"settings-home"),
                    "XDG_CACHE_HOME":str(root/"cache"), "MIST_TEST_CONFIG":str(config),
                    "MIST_TEST_PROVIDER_CALLS":str(calls_file),
                    "MIST_TEST_CANCEL_FILE":str(cancel_file), "MIST_TEST_LATE_FILE":str(late_file),
                })
                command = [os.environ.get("PYTHON", "python"), str(ROOT / "tests/desktop_cancel_late_child.py")]
                child = subprocess.Popen(command, cwd=ROOT, env=environment,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and not cancel_file.exists() and child.poll() is None:
                    time.sleep(0.1)
                if not cancel_file.exists():
                    provider.release_first.set()
                    stdout, stderr = child.communicate(timeout=45)
                    self.fail("GUI did not cancel the active request. " + stdout + stderr)
                self.assertEqual(calls_file.read_text(), "1")
                provider.release_first.set()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not late_file.exists():
                    time.sleep(0.05)
                self.assertTrue(late_file.exists(), "Test provider never attempted its delayed response")
                stdout, stderr = child.communicate(timeout=45)
                self.assertEqual(child.returncode, 0, stdout + stderr)
                self.assertEqual(provider.count, 2)
                self.assertEqual([request["model"] for request in provider.requests],
                                 ["delayed-test-double", "delayed-test-double"])
            finally:
                if child is not None and child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
                provider.close()

    def test_provider_error_is_shown_and_same_route_recovers_after_continue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config"
            config.mkdir()
            source_config = ROOT / "examples/ollama"
            settings = json.loads((source_config / "settings.json").read_text())
            settings["provider_timeout_seconds"] = 15
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            settings["local_ollama_port"] = port
            (config / "settings.json").write_text(json.dumps(settings))
            for name in ("constitution.json", "personality.json"):
                shutil.copy(source_config / name, config / name)
            calls_file = root / "provider-calls"
            calls_file.write_text("0")
            provider = RecoveringProvider(calls_file, port)
            try:
                provider.start()
                environment = dict(os.environ)
                environment.update({
                    "PYTHONPATH": str(ROOT / "src"), "QTWEBENGINE_DISABLE_SANDBOX":"1",
                    "XDG_DATA_HOME":str(root/"data"), "XDG_CONFIG_HOME":str(root/"settings-home"),
                    "XDG_CACHE_HOME":str(root/"cache"), "MIST_TEST_CONFIG":str(config),
                    "MIST_TEST_PROVIDER_CALLS":str(calls_file),
                })
                command = [os.environ.get("PYTHON", "python"), str(ROOT / "tests/desktop_provider_recovery_child.py")]
                result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True,
                                        text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(provider.count, 2)
                self.assertEqual(calls_file.read_text(), "2")
                self.assertEqual(provider.models, ["smollm2:135m", "smollm2:135m"])
            finally:
                provider.close()


if __name__ == "__main__":
    unittest.main()
