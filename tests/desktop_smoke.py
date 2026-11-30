"""Verify an installed desktop from the composer to a rendered engine reply."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch

from PyQt6.QtCore import QTimer
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

from mist import desktop
from mist.config import load_config


def smoke(config, preview=None, allow_nvidia_nim=False, model_id="nvidia-kimi-k3.1-pro"):
    run = QApplication.exec
    replies = []
    seen_replies = set()
    sent = 0
    failure = []
    latest_state = {}
    settings, _, _ = load_config(config)
    assert not any(model.provider == "fake" for model in settings.models), "Inference smoke cannot use FakeModel"
    assert any(model.id == model_id for model in settings.models), "Selected model is absent from the provider config"
    second_conversation = False
    reopened_first = False
    selected_model = False

    def check():
        view = next((w for w in QApplication.topLevelWidgets() if isinstance(w, QWebEngineView)), None)
        if not view:
            return

        def inspect(raw):
            nonlocal sent, second_conversation, reopened_first, selected_model
            if not raw:
                return
            state = json.loads(raw)
            latest_state.clear(); latest_state.update(state)
            if state['error']:
                failure.append(state['error'])
                QApplication.quit()
                return
            for answer in state['answers']:
                if answer['key'] not in seen_replies:
                    seen_replies.add(answer['key'])
                    replies.append(answer)
                    print(f"desktop real reply {len(replies)}: {answer['model']} {answer['text'][:100]!r}", flush=True)
            if len(replies) == 2 and not second_conversation:
                view.page().runJavaScript("document.querySelector('#newChat').click()")
                second_conversation = True
                return
            if len(replies) == 3 and not reopened_first:
                view.page().runJavaScript("""
                  (() => {
                    const saved=JSON.parse(localStorage.getItem('mist-workspace-v3') || '{}');
                    const first=saved.chats.find(c=>c.messages.filter(m=>m.role==='user').length===2);
                    if(!first)return '';
                    const row=Array.from(document.querySelectorAll('.chat-row')).find(n=>n.dataset.chatId===first.id);
                    row?.querySelector('.chat-item')?.click();
                    return first.id;
                  })()
                """, lambda value: None)
                reopened_first = True
                return
            if len(replies) == 3 and reopened_first and state['selected_has_first']:
                QApplication.quit()
                return
            if state['ready'] and sent == len(replies) and sent < 3:
                if not selected_model:
                    view.page().runJavaScript("window.MistModels.select(" + json.dumps(model_id) + ")")
                    selected_model = True
                    return
                if preview and not sent:
                    view.grab().save(str(preview))
                prompt = ('Quanto é 19 + 23?' if not sent else
                          'E se eu acrescentar 8 ao resultado anterior?' if sent == 1 else
                          'Esta é a conversa B. Guarde o marcador exclusivo BETA-482.')
                sent += 1
                view.page().runJavaScript("""
                  (() => {
                    const field=document.querySelector('#message');
                    field.value=%s;
                    field.dispatchEvent(new Event('input',{bubbles:true}));
                    document.querySelector('#composer').requestSubmit();
                  })();
                """ % json.dumps(prompt))

        view.page().runJavaScript("""
          (() => {
            if(document.documentElement.dataset.mistReady !== 'v2')return '';
            const saved=JSON.parse(localStorage.getItem('mist-workspace-v3') || '{}');
            const answers=(saved.chats || []).flatMap(chat=>(chat.messages || []).map((m,index)=>({chatId:chat.id,index,message:m})))
              .filter(item=>item.message.role==='assistant' && item.message.model)
              .map(item=>({key:item.chatId+':'+item.index,model:item.message.model,text:item.message.text,simulated:item.message.simulated}));
            const selected=saved.chats?.find(c=>c.id===saved.selected);
            const first=saved.chats?.find(c=>c.messages.filter(m=>m.role==='user').length===2);
            const error=document.querySelector('.v2-response-label')?.textContent==='Resposta interrompida.'
              ? document.querySelector('#toast').textContent : '';
            return JSON.stringify({ready:!!window.MistDesktop,answers,error,selected_has_first:!!(selected&&first&&selected.id===first.id&&selected.messages.length===4)});
          })()
        """, inspect)

    def test_loop(self):
        timer = QTimer()
        timer.timeout.connect(check)
        timer.start(150)
        QTimer.singleShot(180000, QApplication.quit)
        return run()

    with tempfile.TemporaryDirectory() as tmp:
        env = dict(XDG_DATA_HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
        with patch.dict(os.environ, env), patch.object(QApplication, "exec", test_loop):
            args = ["--config-dir", str(config)]
            if allow_nvidia_nim:
                args.append("--allow-nvidia-nim")
            assert desktop.main(args) == 0
        assert not failure, failure
        assert len(replies) == 3, f"Missing replies after switching between conversations; sent={sent}; state={latest_state}"
        assert list(Path(tmp).rglob("audit.jsonl")), "Engine audit missing"
        memory_db = next(Path(tmp).rglob("memory.sqlite3"), None) or next(Path(tmp).rglob("nemos.sqlite3"), None)
        assert memory_db is not None, "Persistent engine memory/session store missing"
        with sqlite3.connect(memory_db) as database:
            rows = database.execute("SELECT id,project,data FROM conversations ORDER BY title").fetchall()
        assert len(rows) == 2, "Conversation switching did not persist two isolated engine sessions"
        sessions = [json.loads(row[2]) for row in rows]
        assert all(row[1] is None for row in rows), "Global desktop sessions changed project scope"
        assert sorted(len(session["history"]) for session in sessions) == [2, 4], "Turn history leaked or was lost during conversation switching"
        assert len({session["relationship_owner"] for session in sessions}) == 1, "Conversations used different profile owners"
        for reply in replies:
            print(reply["model"], reply["text"][:180], flush=True)
            assert reply["simulated"] is False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", type=Path)
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--allow-nvidia-nim", action="store_true")
    parser.add_argument("--model-id", default="nvidia-kimi-k3.1-pro")
    args = parser.parse_args()
    if args.config_dir is None:
        parser.error("--config-dir com um provedor real é obrigatório")
    smoke(args.config_dir, args.preview, args.allow_nvidia_nim, args.model_id)
    print("PASS desktop → two sessions → switch/reopen → persisted isolated replies")
