"""Qt UI driver for a visible provider error followed by a manual retry."""
import json
import os
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

from mist import desktop

config = Path(os.environ["MIST_TEST_CONFIG"])
calls_file = Path(os.environ["MIST_TEST_PROVIDER_CALLS"])
run_app = QApplication.exec
phase = ["send"]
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
              field.value='Pergunta após indisponibilidade';field.dispatchEvent(new Event('input',{bubbles:true}));
              document.querySelector('#composer').requestSubmit();})()""")
            phase[0] = "waiting-error"
            return
        if phase[0] == "waiting-error" and state.get("generation") == "failed":
            if "provedor selecionado está indisponível" not in state.get("toast", ""):
                failure.append("A interface não mostrou um erro compreensível do provedor: " + state.get("toast", ""))
                QApplication.quit()
                return
            if state.get("calls") != 1:
                failure.append("O primeiro envio não foi a única chamada antes da nova tentativa.")
                QApplication.quit()
                return
            view.page().runJavaScript("document.querySelector('.v2-response-state .v2-text-button')?.click()")
            phase[0] = "waiting-recovery"
            return
        if phase[0] == "waiting-recovery" and state.get("reply"):
            if state.get("calls") != 2 or state.get("reply_model") != "smollm2:135m":
                failure.append("A recuperação mudou de rota ou enviou mais de uma nova tentativa: " + raw)
            elif "[RESPOSTA SIMULADA DO TESTE]" not in state["reply"]:
                failure.append("A resposta de teste não foi registrada após a recuperação.")
            phase[0] = "done"
            QApplication.quit()

    view.page().runJavaScript("""(()=>{
      if(document.documentElement.dataset.mistReady!=='v2')return '';
      const saved=JSON.parse(localStorage.getItem('mist-workspace-v3')||'{}');
      const chat=(saved.chats||[]).find(item=>item.id===saved.selected);
      const messages=chat?.messages||[],user=messages.find(message=>message.role==='user');
      const reply=messages.find(message=>message.role==='assistant');
      return JSON.stringify({ready:true,has_user:!!user,generation:user?.generationState||'',
        reply:reply?.text||'',reply_model:reply?.model||'',selected_model:window.MistModels.getSelected().id,
        toast:document.querySelector('#toast')?.textContent||'',
        calls:Number(%s)});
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
        raise AssertionError(f"Provider recovery did not complete: phase={phase[0]} state={last_state[0]}")
    if result != 0:
        raise SystemExit(result)
