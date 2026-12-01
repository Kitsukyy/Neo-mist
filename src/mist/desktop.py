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
from mist.desktop_agent_qt import AgentTaskEngine

ASSETS = Path(__file__).with_name("atmosphere")


class Engine(QObject):
    completed = pyqtSignal(str, str)

    def __init__(self, config, state, allow_external=False):
        super().__init__()
        self.config = config
        self.state = state
        self.allow_external = allow_external
        self.jobs = {}

    @pyqtSlot(str, str)
    def submit(self, key, payload):
        if key in self.jobs or len(self.jobs) >= 4 or len(payload) > 1_000_000:
            self.completed.emit(key, json.dumps({"error": "Capacidade local excedida."}))
            return
        process = QProcess(self)
        self.jobs[key] = process

        def finish():
            if self.jobs.pop(key, None) is not process:
                return
            try:
                result = json.loads(bytes(process.readAllStandardOutput()))
            except (ValueError, UnicodeError):
                result = {"error": "O processo do motor local foi interrompido."}
            self.completed.emit(key, json.dumps(result))
            process.deleteLater()

        process.finished.connect(finish)
        process.errorOccurred.connect(lambda error: finish() if error == QProcess.ProcessError.FailedToStart else None)
        args = ["-m", "mist.desktop_worker", "--state", str(self.state)]
        if self.config:
            args.extend(["--config-dir", str(self.config)])
        if self.allow_external:
            args.append("--allow-external")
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
        if process:
            process.kill()

    def close(self):
        for process in list(self.jobs.values()):
            process.kill()
            process.waitForFinished(3000)


class Page(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, is_main_frame):
        if is_main_frame:
            return url.toLocalFile() == str(ASSETS / "index.html")
        return url.toString() in ("about:blank", "about:srcdoc")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Mist Atmosphere desktop")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config-dir", type=Path, help="Pasta de configuração do motor local")
    parser.add_argument("--allow-external", action="store_true",
                        help="Permitir que mensagens classificadas como externas sejam enviadas ao provedor configurado")
    args = parser.parse_args(argv)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Mist Atmosphere")
    app.setWindowIcon(QIcon(str(ASSETS / "logo.png")))
    try:
        settings, _, _ = load_config(args.config_dir)
        if any(model.external for model in settings.models) and not args.allow_external:
            raise ValueError("Esta configuração usa um provedor externo. Reabra com --allow-external para autorizar o envio de mensagens classificadas como externas.")
    except Exception as exc:
        QMessageBox.critical(None, "Configuração da Mist", str(exc))
        return 2
    state = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    engine = Engine(args.config_dir, state, args.allow_external)
    agent_engine = AgentTaskEngine(state, args.config_dir, allow_external=args.allow_external)
    profile = QWebEngineProfile("Atmosphere", app)
    view = QWebEngineView()
    page = Page(profile, view)
    view.setPage(page)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
    channel = QWebChannel(page)
    channel.registerObject("engine", engine)
    channel.registerObject("agent", agent_engine)
    page.setWebChannel(channel)
    library = QFile(":/qtwebchannel/qwebchannel.js")
    if not library.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError("Qt WebChannel indisponível.")
    catalog = [dict(id=m.id, name=m.id, provider=m.provider, demo=m.provider == "fake", capabilities=["text"]) for m in settings.models]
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
    app.aboutToQuit.connect(agent_engine.close)
    view.setWindowTitle("Mist " + __version__)
    view.resize(1180, 800)
    view.load(QUrl.fromLocalFile(str(ASSETS / "index.html")))
    view.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
