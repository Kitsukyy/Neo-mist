"""Verify an installed desktop from the composer to a rendered engine reply."""
import argparse
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from PyQt6.QtCore import QTimer
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

from mist import desktop


def smoke(config=None, preview=None):
    run = QApplication.exec
    replies = []
    sent = 0
    failure = []

    def check():
        view = next((w for w in QApplication.topLevelWidgets() if isinstance(w, QWebEngineView)), None)
        if not view:
            return

        def inspect(raw):
            nonlocal sent
            if not raw:
                return
            state = json.loads(raw)
            if state['error']:
                failure.append(state['error'])
                QApplication.quit()
                return
            if len(state['answers']) > len(replies):
                replies.append(state['answers'][-1])
            if len(replies) == 2:
                QApplication.quit()
                return
            if state['ready'] and sent == len(replies):
                if preview and not sent:
                    view.grab().save(str(preview))
                prompt = 'Olá, Mist!' if not sent else 'Responda com uma palavra: quanto é dois mais dois?'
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
            const texts=document.querySelector('#messageList').textContent;
            const answers=(saved.chats?.[0]?.messages || []).filter(m=>m.role==='assistant' && m.model && texts.includes(m.text));
            const error=document.querySelector('.v2-response-label')?.textContent==='Resposta interrompida.'
              ? document.querySelector('#toast').textContent : '';
            return JSON.stringify({ready:!!window.MistDesktop,answers,error});
          })()
        """, inspect)

    def test_loop(self):
        timer = QTimer()
        timer.timeout.connect(check)
        timer.start(150)
        QTimer.singleShot(150000 if config else 25000, QApplication.quit)
        return run()

    with tempfile.TemporaryDirectory() as tmp:
        env = dict(XDG_DATA_HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
        with patch.dict(os.environ, env), patch.object(QApplication, "exec", test_loop):
            assert desktop.main(["--config-dir",str(config)] if config else []) == 0
        assert not failure, failure
        assert len(replies) == 2, "Missing reply in the desktop conversation"
        assert list(Path(tmp).rglob("audit.jsonl")), "Engine audit missing"
        for reply in replies:
            print(reply["model"], reply["text"][:180], flush=True)
            assert bool(config) != ("FakeModel" in reply["text"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", type=Path)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    smoke(args.config_dir, args.preview)
    print("PASS desktop → Atmosphere composer → local engine → two rendered replies")
