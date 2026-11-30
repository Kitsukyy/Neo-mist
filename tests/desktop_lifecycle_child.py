"""Two-process UI driver for the delayed local-provider lifecycle test."""
import json
import os
import sys
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

from mist import desktop

mode=sys.argv[1]
config=Path(os.environ["MIST_TEST_CONFIG"])
calls_file=Path(os.environ["MIST_TEST_PROVIDER_CALLS"])
state_file=Path(os.environ["MIST_TEST_UI_STATE"])
run_app=QApplication.exec
seen=[]
failure=[]


def inspect():
    view=next((widget for widget in QApplication.topLevelWidgets() if isinstance(widget,QWebEngineView)),None)
    if view is None:return
    def evaluate(raw):
        if not raw:return
        state=json.loads(raw)
        state_file.write_text(json.dumps({"mode":mode,"calls":calls_file.read_text().strip(),
            "activity":state.get("activityLabel"),"continue":state.get("continueVisible"),
            "actionHandler":state.get("actionHandler"),"selected":state.get("selected"),
            "toast":state.get("toast"),"reply":state.get("simulatedReply"),
            "generationStates":[(message.get("role"),message.get("generationState"))
                for chat in state.get("chats",[]) for message in chat.get("messages",[])]}))
        if mode=="start":
            if state["ready"] and not seen:
                seen.append(True)
                view.page().runJavaScript("""(()=>{const field=document.querySelector('#message');
                  field.value='Turno pendente de teste';field.dispatchEvent(new Event('input',{bubbles:true}));
                  document.querySelector('#composer').requestSubmit();})()""")
            if calls_file.read_text().strip()=="1":QApplication.quit()
        elif state["ready"]:
            if state["activityLabel"]!="Resposta interrompida.":return
            if not state["retryableTurn"] or not state["continueVisible"]:
                failure.append("Interrupted request was not preserved with manual Continue")
                QApplication.quit();return
            if calls_file.read_text().strip()!="1":
                failure.append("Reopen sent a pending turn without explicit action")
                QApplication.quit();return
            if not seen:
                seen.append(True)
                view.page().runJavaScript("""(()=>{const button=document.querySelector('.v2-response-state .v2-text-button');
                    if(!button)return 'missing';button.click();return JSON.stringify({text:button.textContent,
                    handler:typeof button.onclick, label:document.querySelector('.v2-response-label')?.textContent});})()""",
                    lambda result: state_file.write_text(state_file.read_text().rstrip('}') + ',"click":' + json.dumps(result) + '}'))
            if calls_file.read_text().strip()=="2" and state["simulatedReply"]:QApplication.quit()
    view.page().runJavaScript("""(()=>{if(document.documentElement.dataset.mistReady!=='v2')return '';
      const saved=JSON.parse(localStorage.getItem('mist-workspace-v3')||'{}'),chats=saved.chats||[];
      const selectedChat=chats.find(chat=>chat.id===saved.selected);
      const node=document.querySelector('.v2-response-state');
      return JSON.stringify({ready:true,chats,selected:saved.selected,toast:document.querySelector('#toast')?.textContent||'',
       activityLabel:node?.querySelector('.v2-response-label')?.textContent||'',
       retryableTurn:!!selectedChat?.messages.some(message=>message.role==='user'&&message.text==='Turno pendente de teste'&&['pending','failed','interrupted'].includes(message.generationState)),
       continueVisible:!node.hidden&&node.querySelector('.v2-response-label')?.textContent==='Resposta interrompida.'&&node.querySelector('button')?.textContent==='Continuar',
       actionHandler:typeof node.querySelector('.v2-text-button')?.onclick,calls:Number(%s),
       simulatedReply:chats.some(chat=>chat.messages.some(message=>message.role==='assistant'&&message.text.includes('[RESPOSTA SIMULADA DO TESTE]')))})})()""" % calls_file.read_text().strip(),evaluate)


def test_loop(_app):
    timer=QTimer();timer.timeout.connect(inspect);timer.start(100)
    def timeout():
        if mode=="reopen" and calls_file.read_text().strip()!="2":
            failure.append("Manual Continue did not reach the local test provider: "+state_file.read_text())
        QApplication.quit()
    QTimer.singleShot(55000,timeout)
    return run_app()


if __name__=="__main__":
    from unittest.mock import patch
    with patch.object(QApplication,"exec",test_loop):
        result=desktop.main(["--config-dir",str(config)])
    if failure:raise AssertionError(failure)
    if result!=0:raise SystemExit(result)
