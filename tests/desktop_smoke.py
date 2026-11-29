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


def smoke(config=None, preview=None):
    run = QApplication.exec
    replies = []
    seen_replies = set()
    sent = 0
    failure = []
    settings, _, _ = load_config(config)
    simulated = all(model.provider == "fake" for model in settings.models)
    second_conversation = False
    reopened_first = False
    project_phase = 0
    project_a = None
    project_b = None
    polls = 0

    def check():
        view = next((w for w in QApplication.topLevelWidgets() if isinstance(w, QWebEngineView)), None)
        if not view:
            return

        def inspect(raw):
            nonlocal sent, second_conversation, reopened_first, project_phase, project_a, project_b, polls
            if not raw:
                return
            state = json.loads(raw)
            if state['error']:
                failure.append(state['error'])
                QApplication.quit()
                return
            for answer in state['answers']:
                if answer['key'] not in seen_replies:
                    seen_replies.add(answer['key'])
                    replies.append(answer)
            project_by_name = {item['name']: item for item in state['projects']}
            polls += 1
            if project_phase and polls % 25 == 0:
                print(f"CHAT smoke waiting phase={project_phase} route={state['route']} title={state['project_title']!r} selected={state['selected_project']!r} engine={state['engine_project']!r} project_a={project_a!r} projects={list(project_by_name)}", flush=True)
            if project_phase == 0 and state['ready']:
                print("CHAT smoke: creating project A", flush=True)
                view.page().runJavaScript("""
                  (()=>{document.querySelector('[data-nav=projects]').click();
                    document.querySelector('#createProject').click();
                    document.querySelector('#projectCustomName').value='Projeto A';
                    document.querySelector('#projectCustomName').dispatchEvent(new Event('input',{bubbles:true}));
                    document.querySelector('#projectCustomDescription').value='Fixture de sessão NEMOS A';
                    document.querySelector('#projectCustomDescription').dispatchEvent(new Event('input',{bubbles:true}));
                    document.querySelector('#projectCustomizeForm').requestSubmit();})()
                """)
                project_phase = 1
                return
            if project_phase == 1 and 'Projeto A' in project_by_name and state['project_title'] == 'Projeto A':
                print("CHAT smoke: A created; creating project B", flush=True)
                project_a = project_by_name['Projeto A']['id']
                view.page().runJavaScript("""
                  (()=>{document.querySelector('#closeProjectDetail').click();
                    document.querySelector('#createProject').click();
                    document.querySelector('#projectCustomName').value='Projeto B';
                    document.querySelector('#projectCustomName').dispatchEvent(new Event('input',{bubbles:true}));
                    document.querySelector('#projectCustomDescription').value='Fixture de sessão NEMOS B';
                    document.querySelector('#projectCustomDescription').dispatchEvent(new Event('input',{bubbles:true}));
                    document.querySelector('#projectCustomizeForm').requestSubmit();})()
                """)
                project_phase = 2
                return
            if project_phase == 2 and 'Projeto B' in project_by_name and state['project_title'] == 'Projeto B':
                print("CHAT smoke: B created; reopening A", flush=True)
                project_b = project_by_name['Projeto B']['id']
                view.page().runJavaScript("window.MistDesktop.activateProject(" +
                    json.dumps({"id": project_b, "name": "Projeto B", "description": "Fixture de sessão NEMOS B"}) + ")")
                project_phase = 7
                return
            if project_phase == 7 and state['engine_project'] == project_b:
                print("CHAT smoke: B activated in the motor; reopening A", flush=True)
                view.page().runJavaScript("""
                  (()=>{document.querySelector('#closeProjectDetail').click();
                    document.querySelector('#projectsGrid button[aria-label="Abrir projeto Projeto A"]').click();})()
                """)
                project_phase = 3
                return
            if project_phase == 3 and state['project_title'] == 'Projeto A':
                print("CHAT smoke: A reopened; starting project conversation", flush=True)
                view.page().runJavaScript("document.querySelector('#projectDetailAdd').click()")
                project_phase = 4
                return
            if project_phase == 4 and state['project_menu_open']:
                print("CHAT smoke: project conversation menu open", flush=True)
                view.page().runJavaScript("document.querySelector('#projectActionNew').click()")
                project_phase = 5
                return
            if project_phase == 5 and state['route'] == 'chat' and state['engine_project'] == project_a:
                print("CHAT smoke: project A chat selected", flush=True)
                project_phase = 6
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
                    const row=Array.from(document.querySelectorAll('.chat-row,.project-chat-row'))
                      .find(n=>n.dataset.chatId===first.id);
                    row?.querySelector('.chat-item,.project-conversation')?.click();
                    return first.id;
                  })()
                """, lambda value: None)
                reopened_first = True
                return
            if len(replies) == 3 and reopened_first and state['selected_has_first']:
                QApplication.quit()
                return
            if project_phase == 6 and state['ready'] and sent == len(replies) and sent < 3:
                if preview and not sent:
                    view.grab().save(str(preview))
                prompt = ('Olá, Mist!' if not sent else
                          'Continue considerando a nossa primeira mensagem.' if sent == 1 else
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
              .map(item=>({key:item.chatId+':'+item.index,model:item.message.model,text:item.message.text}));
            const selected=saved.chats?.find(c=>c.id===saved.selected);
            const first=saved.chats?.find(c=>c.messages.filter(m=>m.role==='user').length===2);
            const projects=JSON.parse(localStorage.getItem('mist-projects-v1') || '[]');
            const error=document.querySelector('.v2-response-label')?.textContent==='Resposta interrompida.'
              ? document.querySelector('#toast').textContent : '';
            return JSON.stringify({ready:!!window.MistDesktop,answers,error,projects,
              selected_project:selected?.projectId||null,engine_project:window.MistDesktop?.activeProjectKey||null,
              project_title:document.querySelector('#projectDetailTitle')?.textContent||'',
              project_menu_open:!document.querySelector('#projectConversationActions')?.hidden,
              route:document.querySelector('.view.active')?.dataset.view||'',
              selected_has_first:!!(selected&&first&&selected.id===first.id&&selected.messages.length===4)});
          })()
        """, inspect)

    def test_loop(self):
        timer = QTimer()
        timer.timeout.connect(check)
        timer.start(150)
        QTimer.singleShot(150000 if config else 25000, QApplication.quit)
        return run()

    from contextlib import nullcontext
    shared_home = os.environ.get("MIST_ACCEPTANCE_DATA_HOME")
    if shared_home:
        Path(shared_home).mkdir(parents=True, exist_ok=True)
        profile_context = nullcontext(shared_home)
    else:
        profile_context = tempfile.TemporaryDirectory()
    with profile_context as tmp:
        env = dict(XDG_DATA_HOME=str(tmp), XDG_CONFIG_HOME=str(Path(tmp) / "config-home"),
                   XDG_CACHE_HOME=str(Path(tmp) / "cache"))
        run_config = config
        if run_config is None:
            run_config = Path(tmp) / "config"
            run_config.mkdir()
            defaults = Path(desktop.__file__).parent / "defaults"
            for name in ("constitution.json", "personality.json", "settings.json"):
                (run_config / name).write_bytes((defaults / name).read_bytes())
            settings_path = run_config / "settings.json"
            settings = json.loads(settings_path.read_text())
            settings.setdefault("memory", {})["backend"] = "nemos"
            settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n")
        with patch.dict(os.environ, env), patch.object(QApplication, "exec", test_loop):
            assert desktop.main(["--config-dir", str(run_config)]) == 0
        assert not failure, failure
        assert len(replies) == 3, "Missing replies after switching between conversations"
        assert list(Path(tmp).rglob("audit.jsonl")), "Engine audit missing"
        memory_db = (next(Path(tmp).rglob("memory.sqlite3"), None) or
                     next(Path(tmp).rglob("nemos.sqlite3"), None))
        assert memory_db is not None, "Persistent engine memory/session store missing"
        with sqlite3.connect(memory_db) as database:
            rows = database.execute("SELECT id,project,data FROM conversations ORDER BY title").fetchall()
        assert len(rows) == 2, "Conversation switching did not persist two isolated engine sessions"
        sessions = [json.loads(row[2]) for row in rows]
        assert sorted(row[1] for row in rows if row[1] is not None) == [project_a], \
            f"The conversation did not retain canonical project A: {rows}"
        assert project_a != project_b, "Projects A and B received the same ID"
        assert sorted(len(session["history"]) for session in sessions) == [2, 4], "Turn history leaked or was lost during conversation switching"
        assert len({session["relationship_owner"] for session in sessions}) == 1, "Conversations used different profile owners"
        project_sessions = [row for row in rows if row[1] == project_a]
        assert len(project_sessions) == 1, f"Project A conversation missing from motor: {rows}"
        fixture = {"project_a": project_a, "project_b": project_b,
                   "conversation_id": project_sessions[0][0],
                   "owner": sessions[rows.index(project_sessions[0])]["relationship_owner"]}
        (Path(tmp) / "fixture.json").write_text(json.dumps(fixture, ensure_ascii=False, indent=2) + "\n")
        for reply in replies:
            print(reply["model"], reply["text"][:180], flush=True)
            assert simulated == ("FakeModel" in reply["text"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-dir", type=Path)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    smoke(args.config_dir, args.preview)
    print("PASS desktop → two sessions → switch/reopen → persisted isolated replies")
