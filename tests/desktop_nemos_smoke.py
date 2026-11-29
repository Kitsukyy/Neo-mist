"""Exercise NEMOS memory actions through the installed Qt WebChannel UI."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication

from mist import desktop


SNAPSHOT = r"""
(() => {
  const panel=document.querySelector('.nemos-memory-panel');
  const list=document.querySelector('.nemos-memory-list');
  const inspector=document.querySelector('.nemos-memory-inspector');
  return JSON.stringify({
    ready:document.documentElement.dataset.mistReady==='v2' && !!window.MistDesktop,
    panel:!!panel, list:list?.textContent||'', status:panel?.querySelector('[role=status]')?.textContent||'',
    error:panel?.querySelector('[role=alert]')?.textContent||'',
    inspectorHidden:inspector?.hidden ?? true, inspector:inspector?.textContent||'',
    editor:!!inspector?.querySelector('.nemos-memory-editor textarea'),
    conflict:!!inspector?.querySelector('.nemos-memory-conflict'),
    draft:inspector?.querySelector('.nemos-memory-editor textarea')?.value||''
  });
})()
"""


def smoke_stage(stage, data_home, config):
    state_path = []
    fixture_path = Path(data_home) / "fixture.json" if data_home else None
    fixture = json.loads(fixture_path.read_text()) if fixture_path and fixture_path.exists() else {}
    project_a = fixture.get("project_a", "project-a")
    project_b = fixture.get("project_b", "project-b")
    phase = ["open-memory" if stage == "edit" else "wait-reopen"]
    phase_started = [time.monotonic()]
    last_reported = [None]
    snapshots = [0]
    failure = []
    original_init = desktop.Engine.__init__
    run = QApplication.exec

    def seed_and_init(engine, config_dir, state):
        state_path[:] = [Path(state)]
        print(f"NEMOS UI engine start stage={stage} state={state}", flush=True)
        if stage == "edit" and not fixture.get("memory_id"):
            from mist.bootstrap import create_application
            app = create_application(audit_path=Path(state) / "audit.jsonl",
                memory_dir=Path(state) / "memory", identity_dir=Path(state) / "identity",
                memory_backend="nemos")
            try:
                print("NEMOS UI seeding preference", flush=True)
                if fixture:
                    from uuid import UUID
                    app.session_id = UUID(fixture["conversation_id"])
                app.handle("Prefiro respostas breves.")
                if fixture:
                    if str(app.relationship.owner) != fixture["owner"]:
                        raise AssertionError("Desktop profile owner changed before NEMOS memory seeding")
                    app.require_projects().get(project_a, active=True)
                    app.require_projects().get(project_b, active=True)
                else:
                    app.projects.create(project_a, "Projeto A", "Dados exclusivos A", app._source())
                    app.projects.create(project_b, "Projeto B", "Dados exclusivos B", app._source())
                from uuid import UUID, uuid4
                store = app.require_memory()
                from mist.memory_types import MemoryCandidate, MemorySource, now
                for project, text in ((project_a, "Segredo de projeto exclusivo PINE-611"),
                                      (project_b, "Segredo de projeto exclusivo MAPLE-274")):
                    source = MemorySource(origin="user",
                        session_id=UUID(fixture["conversation_id"]) if fixture and project == project_a else uuid4(),
                        message_id=uuid4(), timestamp=now())
                    record = store.remember(MemoryCandidate(content=text, source=source, project=project))
                    if fixture and project == project_a:
                        fixture["project_memory_id"] = str(record.id)
                if fixture:
                    from mist import memory_controls
                    fixture["memory_id"] = str(app.last_memory_changes[0].id)
                    fixture["memory_revision"] = 1
                    fixture["owner"] = str(app.relationship.owner)
                    fixture_path.write_text(json.dumps(fixture, ensure_ascii=False, indent=2) + "\n")
                print("NEMOS UI seed complete", flush=True)
            finally:
                app.close()
        original_init(engine, config_dir, state)

    def read_snapshot(view, callback):
        view.page().runJavaScript(SNAPSHOT, callback)

    def command(view, script):
        view.page().runJavaScript(script)

    def advance(next_phase):
        phase[0] = next_phase
        phase_started[0] = time.monotonic()

    def check():
        view = next((widget for widget in QApplication.topLevelWidgets()
                     if isinstance(widget, QWebEngineView)), None)
        if view is None:
            return

        def inspect(raw):
            if not raw:
                return
            try:
                snapshot = json.loads(raw)
            except (ValueError, TypeError):
                return
            if snapshot["error"]:
                failure.append(snapshot["error"])
                QApplication.quit()
                return
            if not snapshot["ready"]:
                return

            current = phase[0]
            snapshots[0] += 1
            if last_reported[0] != current:
                print(f"NEMOS UI stage={stage} phase={current}; status={snapshot['status']!r}; list={snapshot['list'][:140]!r}", flush=True)
                last_reported[0] = current
            elif snapshots[0] % 20 == 0:
                print(f"NEMOS UI waiting phase={current}; status={snapshot['status']!r}; error={snapshot['error']!r}; inspector={snapshot['inspector'][:100]!r}", flush=True)
            if current == "open-memory":
                command(view, "document.querySelector('[data-nav=memory]').click()")
                advance("wait-global")
            elif current == "wait-global" and "Prefiro respostas breves." in snapshot["list"]:
                command(view, """
                  (()=>{const input=document.querySelector('.nemos-memory-search input');
                    input.value='respostas breves';input.dispatchEvent(new Event('input'));})()
                """)
                advance("wait-search")
            elif current == "wait-search" and time.monotonic()-phase_started[0] > 0.6 and "Prefiro respostas breves." in snapshot["list"] and "Consultando" not in snapshot["status"]:
                command(view, """
                  (()=>{const card=[...document.querySelectorAll('.nemos-memory-card')]
                    .find(node=>node.textContent.includes('Prefiro respostas breves.'));
                    card?.querySelector('button')?.click();})()
                """)
                advance("wait-origin")
            elif current == "wait-origin" and "Fontes" in snapshot["inspector"]:
                command(view, """
                  (()=>{const card=[...document.querySelectorAll('.nemos-memory-card')]
                    .find(node=>node.textContent.includes('Prefiro respostas breves.'));
                    [...(card?.querySelectorAll('button')||[])].find(button=>button.textContent==='Corrigir')?.click();})()
                """)
                advance("wait-editor")
            elif current == "wait-editor" and snapshot["editor"]:
                command(view, """
                  (()=>{const field=document.querySelector('.nemos-memory-editor textarea');
                    field.value='Correção: prefiro respostas breves';
                    field.dispatchEvent(new Event('input',{bubbles:true}));})()
                """)
                advance("wait-pre-conflict-draft" if fixture else "submit-without-race")
            elif current == "submit-without-race":
                command(view, "document.querySelector('.nemos-memory-editor').requestSubmit()")
                advance("wait-revised")
            elif current == "wait-pre-conflict-draft" and "correção:" in snapshot["draft"].casefold():
                # Advance the stored head through the real worker only after
                # the DOM confirms the stale editor contains the user's draft.
                result = subprocess.run([sys.executable, "-m", "mist.desktop_worker",
                    "--config-dir", str(config), "--state", str(state_path[0])],
                    input=json.dumps({"kind": "memory", "operation": "correct",
                        "id": fixture["memory_id"], "revision": 1,
                        "text": "Correção: prefiro explicações detalhadas"}),
                    text=True, capture_output=True, check=True, timeout=20,
                    env=dict(os.environ))
                external = json.loads(result.stdout)
                if external.get("error"):
                    failure.append("Correção concorrente no motor falhou: " + external["error"])
                    QApplication.quit()
                    return
                command(view, "document.querySelector('.nemos-memory-editor').requestSubmit()")
                advance("wait-conflict")
            elif current == "wait-conflict" and snapshot["conflict"]:
                if "correção:" not in snapshot["draft"].casefold():
                    failure.append("A GUI não preservou o rascunho após conflito de revisão: " + repr(snapshot["draft"]))
                    QApplication.quit()
                    return
                command(view, "[...document.querySelectorAll('.nemos-memory-conflict button')].find(b=>b.textContent.includes('Recarregar'))?.click()")
                advance("wait-reload-conflict")
            elif current == "wait-reload-conflict" and "Revisão 2" in snapshot["inspector"] and snapshot["editor"]:
                if "correção:" not in snapshot["draft"].casefold():
                    failure.append("A recarga da revisão descartou o rascunho preservado: " + repr(snapshot["draft"]))
                    QApplication.quit()
                    return
                command(view, "document.querySelector('.nemos-memory-editor').requestSubmit()")
                advance("wait-revised")
            elif current == "wait-revised" and "Correção: prefiro respostas breves" in snapshot["list"] and ("Revisão 3" in snapshot["list"] if fixture else "Revisão 2" in snapshot["list"]):
                command(view, """
                  (()=>{const card=[...document.querySelectorAll('.nemos-memory-card')]
                    .find(node=>node.textContent.includes('Correção: prefiro respostas breves'));
                    card?.querySelector('button')?.click();})()
                """)
                advance("wait-reopen-origin")
            elif current == "wait-reopen-origin" and ("Revisão 3" in snapshot["inspector"] if fixture else "Revisão 2" in snapshot["inspector"]) and "Histórico de revisões" in snapshot["inspector"]:
                command(view, """
                  (()=>{const input=document.querySelector('.nemos-memory-search input');
                    input.value='';input.dispatchEvent(new Event('input'));})()
                """)
                advance("wait-global-again")
            elif current == "wait-global-again" and time.monotonic()-phase_started[0] > 0.6 and "Consultando" not in snapshot["status"]:
                if "PINE-611" not in snapshot["list"]:
                    command(view, "window.MistDesktop.activateProject(" + json.dumps(
                        {"id": project_a, "name": "Projeto A", "description": "Dados exclusivos A"}) + ")")
                advance("wait-project-a")
            elif current == "wait-project-a" and "PINE-611" in snapshot["list"]:
                command(view, """
                  (()=>{const card=[...document.querySelectorAll('.nemos-memory-card')]
                    .find(node=>node.textContent.includes('PINE-611'));
                    card?.querySelector('button')?.click();})()
                """)
                advance("wait-project-a-inspector")
            elif current == "wait-project-a-inspector" and "PINE-611" in snapshot["inspector"]:
                if fixture and ("session:" + fixture["conversation_id"]) not in snapshot["inspector"]:
                    failure.append("A origem da memória A não aponta para a conversa A.")
                    QApplication.quit()
                    return
                if fixture:
                    command(view, """
                      (()=>{const card=[...document.querySelectorAll('.nemos-memory-card')]
                        .find(node=>node.textContent.includes('PINE-611'));
                        [...(card?.querySelectorAll('button')||[])].find(button=>button.textContent==='Corrigir')?.click();})()
                    """)
                    advance("wait-project-a-editor")
                else:
                    command(view, "window.MistDesktop.activateProject(" + json.dumps(
                        {"id": project_b, "name": "Projeto B", "description": "Dados exclusivos B"}) + ")")
                    advance("wait-project-b")
            elif current == "wait-project-a-editor" and snapshot["editor"]:
                command(view, """
                  (()=>{const field=document.querySelector('.nemos-memory-editor textarea');
                    field.value='Correção: contexto exclusivo A PINE-611 revisado';
                    field.dispatchEvent(new Event('input',{bubbles:true}));
                    document.querySelector('.nemos-memory-editor').requestSubmit();})()
                """)
                advance("wait-project-a-corrected")
            elif current == "wait-project-a-corrected" and "Correção: contexto exclusivo A PINE-611 revisado" in snapshot["list"] and "Revisão 2" in snapshot["list"]:
                command(view, "window.MistDesktop.activateProject(" + json.dumps(
                    {"id": project_b, "name": "Projeto B", "description": "Dados exclusivos B"}) + ")")
                advance("wait-project-b")
            elif current == "wait-project-b" and "MAPLE-274" in snapshot["list"]:
                if not snapshot["inspectorHidden"] or "PINE-611" in snapshot["list"] or "PINE-611" in snapshot["inspector"]:
                    failure.append("A troca para B deixou a origem de A aberta ou exibiu o registro de A.")
                    QApplication.quit()
                    return
                advance("passed")
                QApplication.quit()
            elif current == "wait-reopen" and "Correção: prefiro respostas breves" in snapshot["list"] and ("Revisão 3" in snapshot["list"] if fixture else "Revisão 2" in snapshot["list"]):
                advance("passed")
                QApplication.quit()

        read_snapshot(view, inspect)

    def test_loop(_application):
        timer = QTimer()
        timer.timeout.connect(check)
        timer.start(150)
        QTimer.singleShot(30000, QApplication.quit)
        return run()

    with tempfile.TemporaryDirectory() as tmp:
        profile_home = str(data_home or Path(tmp) / "data")
        env = dict(XDG_DATA_HOME=profile_home, XDG_CONFIG_HOME=str(Path(tmp) / "config"),
                   XDG_CACHE_HOME=str(Path(tmp) / "cache"))
        from unittest.mock import patch
        with patch.dict(os.environ, env), patch.object(desktop.Engine, "__init__", seed_and_init), \
             patch.object(QApplication, "exec", test_loop):
            print("NEMOS UI launching desktop", flush=True)
            assert desktop.main(["--config-dir", str(config)]) == 0

    assert not failure, failure
    assert phase[0] == "passed", f"NEMOS UI smoke stopped at {phase[0]}"
    if stage in ("edit", "reopen") and fixture:
        assert state_path
        from mist.bootstrap import create_application
        from mist import memory_controls
        app = create_application(config, state_path[0] / "audit.jsonl",
            memory_dir=state_path[0] / "memory", identity_dir=state_path[0] / "identity",
            memory_backend="nemos")
        try:
            revised = memory_controls.listing(app, query="respostas breves")["items"]
            expected_revision = 3 if fixture else 2
            assert len(revised) == 1 and revised[0]["revision"] == expected_revision, revised
            assert app.require_projects().get(project_a, active=True).key == project_a
            assert app.require_projects().get(project_b, active=True).key == project_b
            from mist.sessions import SessionStore
            from mist.schemas import Sensitivity
            assert str(app.relationship.owner) == fixture["owner"]
            sessions = SessionStore(app.require_memory(), owner=app.relationship.owner)
            metadata = sessions.metadata(fixture["conversation_id"])
            transcript = sessions.transcript(fixture["conversation_id"])
            assert metadata["project"] == project_a, metadata
            assert len(transcript) >= 4, len(transcript)
            app.use_project(project_a)
            app.handle("Qual é a preferência para respostas breves?", Sensitivity.LOCAL_ONLY)
            selection = next((item for item in app.last_preference_state.selections
                if str(item.id) == fixture["memory_id"]), None)
            assert selection is not None and selection.revision == expected_revision and \
                selection.selected and selection.value == "concise", app.last_preference_state
            assert app.last_identity_decision.style.value == "concise" and \
                app.last_identity_decision.style_source == "preference", app.last_identity_decision
            inspected_project = memory_controls.inspect(app, fixture["project_memory_id"])
            assert inspected_project["record"]["revision"] == 2 and \
                inspected_project["record"]["assertion"]["content"] == \
                    "Correção: contexto exclusivo A PINE-611 revisado", inspected_project
            assert inspected_project["record"]["scope"]["project"] == \
                str(app.require_memory().bridge.scope(project_a).project), inspected_project
            original = next(item for item in inspected_project["history"]
                            if item["record"]["revision"] == 1)
            assert fixture["conversation_id"] in original["record"]["evidence"][0]["source"]["reference"], original
            app.use_project(project_a)
            app.handle("Qual é o contexto do projeto A PINE-611 revisado?", Sensitivity.LOCAL_ONLY)
            assembly = app.last_memory_assembly.text if app.last_memory_assembly else ""
            assert "Correção: contexto exclusivo A PINE-611 revisado" in assembly and \
                "Segredo de projeto exclusivo PINE-611" not in assembly, assembly
            app.use_project(project_b)
            app.handle("Qual é o contexto do projeto A PINE-611 revisado?", Sensitivity.LOCAL_ONLY)
            other_project_assembly = app.last_memory_assembly.text if app.last_memory_assembly else ""
            assert "PINE-611" not in other_project_assembly, other_project_assembly
        finally:
            app.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=("edit", "reopen"))
    parser.add_argument("--data-home", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--config-dir", type=Path, default=Path(__file__).parents[1] / "examples" / "local")
    args = parser.parse_args()
    if args.stage:
        smoke_stage(args.stage, args.data_home, args.config_dir)
        print(f"PASS installed NEMOS UI stage {args.stage}")
        return
    if args.data_root:
        data_home = str(args.data_root)
        stages = ("edit", "reopen")
    else:
        temp_data_home = tempfile.TemporaryDirectory()
        data_home = temp_data_home.name
        stages = ("edit", "reopen")
    try:
        env = dict(os.environ)
        for stage in stages:
            subprocess.run([sys.executable, __file__, "--stage", stage,
                            "--data-home", data_home, "--config-dir", str(args.config_dir)],
                           check=True, env=env, timeout=45)
    finally:
        if not args.data_root:
            temp_data_home.cleanup()
    print("PASS installed NEMOS → list/search/origin/CAS correction → project switch → process reopen")


if __name__ == "__main__":
    main()
