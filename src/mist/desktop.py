"""Desktop window and single-purpose bridge to the Mist engine."""
import argparse
import json
from pathlib import Path
import sys

from PyQt6.QtCore import QFile, QIODevice, QObject, QProcess, QStandardPaths, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QIcon
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from mist import __version__
from mist.config import load_config

ASSETS = Path(__file__).with_name("atmosphere")


class Engine(QObject):
    completed = pyqtSignal(str, str)

    def __init__(self, config, state, allow_nvidia_nim=False, external_model_ids=()):
        super().__init__()
        self.config = config
        self.state = state
        self.allow_nvidia_nim = allow_nvidia_nim
        self.external_model_ids = set(external_model_ids)
        self.jobs = {}
        self.queue = []
        self.active = None
        self.closing = False

    @pyqtSlot(str, str)
    def submit(self, key, payload):
        if key in self.jobs or len(self.jobs) >= 16 or len(payload) > 1_000_000:
            self.completed.emit(key, json.dumps({"error": "Capacidade local excedida."}))
            return
        self.jobs[key] = None
        self.queue.append((key, payload))
        self._start_next()

    def _start_next(self):
        if self.closing or self.active is not None or not self.queue:
            return
        key, payload = self.queue.pop(0)
        process = QProcess(self)
        self.jobs[key] = process
        self.active = key

        def finish():
            if self.jobs.pop(key, None) is not process:
                return
            try:
                result = json.loads(bytes(process.readAllStandardOutput()))
            except (ValueError, UnicodeError):
                result = {"error": "O processo do motor local foi interrompido."}
            self.completed.emit(key, json.dumps(result))
            process.deleteLater()
            self.active = None
            self._start_next()

        process.finished.connect(finish)
        process.errorOccurred.connect(lambda error: finish() if error == QProcess.ProcessError.FailedToStart else None)
        args = ["-m", "mist.desktop_worker", "--state", str(self.state)]
        if self.config:
            args.extend(["--config-dir", str(self.config)])
        try:
            request = json.loads(payload)
        except (ValueError, TypeError):
            request = {}
        allow_external = (self.allow_nvidia_nim and request.get("kind") not in ("memory", "project")
                          and request.get("model") in self.external_model_ids)
        if allow_external:
            args.append("--allow-nvidia-nim")
        process.start(sys.executable, args)
        process.write(payload.encode())
        process.closeWriteChannel()

    @pyqtSlot(str, str, str, str)
    def memory(self, key, project, operation, arguments):
        if operation not in ("list", "search", "inspect", "correct"):
            self.completed.emit(key, json.dumps({"error": "Operação de memória indisponível."}))
            return
        try:
            payload = json.loads(arguments)
            payload.update({"kind": "memory", "project": project or None, "operation": operation})
        except (ValueError, AttributeError):
            self.completed.emit(key, json.dumps({"error": "Solicitação de memória inválida."}))
            return
        self.submit(key, json.dumps(payload, ensure_ascii=False))

    @pyqtSlot(str, str, str)
    def project(self, key, operation, arguments):
        if operation not in ("list", "get", "open", "create"):
            self.completed.emit(key, json.dumps({"error": "Operação de projeto indisponível."}))
            return
        try:
            payload = json.loads(arguments)
            payload.update({"kind": "project", "operation": operation})
        except (ValueError, AttributeError):
            self.completed.emit(key, json.dumps({"error": "Solicitação de projeto inválida."}))
            return
        self.submit(key, json.dumps(payload, ensure_ascii=False))

    @pyqtSlot(str)
    def cancel(self, key):
        process = self.jobs.get(key)
        if key != self.active:
            self.queue = [(queued_key, payload) for queued_key, payload in self.queue if queued_key != key]
            self.jobs.pop(key, None)
            return
        if process:
            process.kill()

    def close(self):
        self.closing = True
        self.queue.clear()
        active = self.jobs.get(self.active)
        self.jobs.clear()
        if active:
            active.kill()
            active.waitForFinished(3000)
        self.active = None


class Page(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, is_main_frame):
        if is_main_frame:
            return url.toLocalFile() == str(ASSETS / "index.html")
        return url.toString() in ("about:blank", "about:srcdoc")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Mist Atmosphere desktop")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config-dir", type=Path, help="Pasta de configuração do motor local")
    parser.add_argument("--allow-nvidia-nim", action="store_true",
                        help="Permite NVIDIA NIM somente para modelos NIM selecionados explicitamente")
    args = parser.parse_args(argv)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Mist Atmosphere")
    app.setWindowIcon(QIcon(str(ASSETS / "logo.png")))
    try:
        settings, _, _ = load_config(args.config_dir)
        if not args.allow_nvidia_nim and not any(not model.external for model in settings.models):
            raise ValueError("Esta configuração só inclui modelos NVIDIA NIM. Reabra com --allow-nvidia-nim para habilitá-los.")
    except Exception as exc:
        QMessageBox.critical(None, "Configuração da Mist", str(exc))
        return 2
    state = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    external_model_ids = {model.id for model in settings.models if model.provider == "nvidia" and model.external}
    engine = Engine(args.config_dir, state, allow_nvidia_nim=args.allow_nvidia_nim,
                    external_model_ids=external_model_ids)
    profile = QWebEngineProfile("Atmosphere", app)
    view = QWebEngineView()
    page = Page(profile, view)
    view.setPage(page)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
    channel = QWebChannel(page)
    channel.registerObject("engine", engine)
    page.setWebChannel(channel)
    library = QFile(":/qtwebchannel/qwebchannel.js")
    if not library.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError("Qt WebChannel indisponível.")
    display = {
        "nvidia-nemotron-3.5-super": ("Nemotron 3.5 Super", "Modelo NVIDIA NIM com foco em raciocínio."),
        "nvidia-nemotron-3.5-lightning": ("Nemotron 3.5 Lightning 30B A3B",
            "Opção de baixa latência; avalie a qualidade no seu cenário."),
        "nvidia-kimi-k3.1-pro": ("Kimi K3.1 Pro", "Modelo NVIDIA NIM para respostas gerais."),
        "smollm2-local": ("SmolLM2 135M", "Modelo local via Ollama."),
    }
    catalog = [dict(id=m.id, name=display.get(m.id, (m.id, ""))[0],
                    description=display.get(m.id, (m.id, ""))[1],
                    provider={"nvidia": "NVIDIA NIM", "ollama": "Ollama local",
                              "llamacpp": "llama.cpp local", "fake": "Simulador offline"}.get(m.provider, m.provider),
                    demo=m.provider == "fake", available=not m.external or args.allow_nvidia_nim,
                    disabledReason="NVIDIA NIM desativado nesta sessão." if m.external and not args.allow_nvidia_nim else "",
                    capabilities=["text"]) for m in settings.models]
    script = QWebEngineScript()
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setRunsOnSubFrames(False)
    script.setSourceCode(bytes(library.readAll()).decode() + "\nwindow.mistDesktopCatalog=" +
                         json.dumps(catalog) + ";\n" + (ASSETS / "bridge.js").read_text() +
                         "\n" + (ASSETS / "nemos-memory.js").read_text())
    page.scripts().insert(script)

    def download(request):
        name, _ = QFileDialog.getSaveFileName(view, "Salvar arquivo", request.downloadFileName())
        if name:
            path = Path(name)
            request.setDownloadDirectory(str(path.parent))
            request.setDownloadFileName(path.name)
            request.accept()

    profile.downloadRequested.connect(download)
    app.aboutToQuit.connect(engine.close)
    view.setWindowTitle("Mist " + __version__)
    view.resize(1180, 800)
    view.load(QUrl.fromLocalFile(str(ASSETS / "index.html")))
    view.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
