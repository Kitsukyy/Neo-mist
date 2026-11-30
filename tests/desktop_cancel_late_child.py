"""Click Interromper, then verify a late local-provider response is discarded."""
import json
import os
from pathlib import Path
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

from mist import desktop

config = Path(os.environ["MIST_TEST_CONFIG"])
calls_file = Path(os.environ["MIST_TEST_PROVIDER_CALLS"])
cancel_file = Path(os.environ["MIST_TEST_CANCEL_FILE"])
late_file = Path(os.environ["MIST_TEST_LATE_FILE"])
run_app = QApplication.exec
phase = ["send"]
cancelled_at = [None]
failure = []
last_state = [""]


def inspect():
    view = next((widget for widget in QApplication.topLevelWidgets()
                 if isinstance(widget, QWebEngineView)), None)
    if view is None:
        return

    def evaluate(raw):
        if not raw:
            return
        state = json.loads(raw)
        last_state[0] = raw
        if not state.get("ready"):
            return
        if phase[0] == "send" and not state.get("has_user"):
            view.page().runJavaScript("""(()=>{const field=document.querySelector('#message');
              field.value='Mensagem que será interrompida';field.dispatchEvent(new Event('input',{bubbles:true}));
              document.querySelector('#composer').requestSubmit();})()""")
            phase[0] = "waiting-provider"
            return
        if phase[0] == "waiting-provider" and state.get("calls") == 1 and state.get("generation") == "pending":
            view.page().runJavaScript("document.querySelector('.v2-response-state .v2-text-button')?.click()")
            phase[0] = "waiting-cancel"
            return
        if phase[0] == "waiting-cancel" and state.get("generation") == "interrupted":
            if state.get("assistant"):
                failure.append("Uma resposta foi gravada antes de a resposta atrasada ser liberada.")
                QApplication.quit()
                return
            cancel_file.write_text("cancelled")
            cancelled_at[0] = time.monotonic()
            phase[0] = "waiting-late-response"
        if phase[0] == "waiting-late-response" and late_file.exists():
            if time.monotonic() - cancelled_at[0] < 0.7:
                return
            if state.get("assistant"):
                failure.append("Uma resposta atrasada apareceu depois de Interromper.")
            elif state.get("generation") != "interrupted":
                failure.append("O estado interrompido não foi preservado depois da resposta atrasada.")
            if failure:
                QApplication.quit()
                return
            view.page().runJavaScript("""(()=>{const field=document.querySelector('#message');
              field.value='Nova mensagem após a interrupção';field.dispatchEvent(new Event('input',{bubbles:true}));
              document.querySelector('#composer').requestSubmit();})()""")
            phase[0] = "waiting-new-response"
            return
        if phase[0] == "waiting-new-response" and state.get("calls") == 2 and state.get("assistant"):
            users = state.get("users", [])
            replies = state.get("assistant", [])
            if (len(users) != 2 or users[0] != "interrupted" or users[1] != "completed"
                    or len(replies) != 1 or "Resposta atrasada após cancelamento" in replies[0]
                    or "Continuação manual concluída" not in replies[0]):
                failure.append("O novo envio não isolou a resposta atrasada: " + raw)
            phase[0] = "done"
            QApplication.quit()

    view.page().runJavaScript("""(()=>{
      if(document.documentElement.dataset.mistReady!=='v2')return '';
      const saved=JSON.parse(localStorage.getItem('mist-workspace-v3')||'{}');
      const chat=(saved.chats||[]).find(item=>item.id===saved.selected);
      const messages=chat?.messages||[],user=messages.find(message=>message.role==='user');
      const node=document.querySelector('.v2-response-state');
      return JSON.stringify({ready:true,has_user:!!user,generation:user?.generationState||'',
        users:messages.filter(message=>message.role==='user').map(message=>message.generationState||''),
        assistant:messages.filter(message=>message.role==='assistant').map(message=>message.text),
        activity:node?.querySelector('.v2-response-label')?.textContent||'',
        button:node?.querySelector('.v2-text-button')?.textContent||'',calls:Number(%s)});
    })()""" % calls_file.read_text().strip(), evaluate)


def test_loop(_app):
    timer = QTimer()
    timer.timeout.connect(inspect)
    timer.start(100)
    QTimer.singleShot(45000, QApplication.quit)
    return run_app()


if __name__ == "__main__":
    from unittest.mock import patch
    with patch.object(QApplication, "exec", test_loop):
        result = desktop.main(["--config-dir", str(config)])
    if failure:
        raise AssertionError(failure)
    if phase[0] != "done":
        raise AssertionError(f"Cancellation did not discard the late response: {last_state[0]}")
    if result != 0:
        raise SystemExit(result)
