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
    editor:!!inspector?.querySelector('.nemos-memory-editor textarea')
  });
})()
"""


def smoke_stage(stage, data_home, config):
    state_path = []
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
        if stage == "edit" and not (Path(state) / "memory" / "nemos.sqlite3").exists():
            from mist.bootstrap import create_application
            app = create_application(audit_path=Path(state) / "audit.jsonl",
                memory_dir=Path(state) / "memory", identity_dir=Path(state) / "identity",
                memory_backend="nemos")
            try:
                print("NEMOS UI seeding preference", flush=True)
                app.handle("Prefiro respostas breves.")
                print("NEMOS UI seeding projects", flush=True)
                app.projects.create("project-a", "Projeto A", "Dados exclusivos A", app._source())
                app.projects.create("project-b", "Projeto B", "Dados exclusivos B", app._source())
                from datetime import datetime, timezone
                from uuid import uuid4
                from nemos import (Assertion, CreateCommand, EpistemicState, Evidence, MemoryKind,
                    MemoryRecord, Origin, Sensitivity, Source, Temporal)
                store = app.require_memory()
                for project, text in (("project-a", "Segredo de projeto exclusivo PINE-611"),
                                      ("project-b", "Segredo de projeto exclusivo MAPLE-274")):
                    scope = store.bridge.scope(project)
                    record_id, evidence_id = uuid4(), uuid4()
                    at = datetime.now(timezone.utc)
                    evidence = Evidence(id=evidence_id, scope=scope, observed_at=at,
                        source=Source(origin=Origin.USER,
                            reference="mist-acceptance-fixture:" + str(record_id)))
                    record = MemoryRecord(schema_version=2, namespace=store.api.storage.namespace,
                        id=record_id, revision=1, scope=scope, kind=MemoryKind.SEMANTIC,
                        sensitivity=Sensitivity.LOCAL_ONLY,
                        assertion=Assertion(content=text, state=EpistemicState.INFERRED,
                            evidence_ids=(evidence_id,)), temporal=Temporal(recorded_at=at,
                            updated_at=at), evidence=(evidence,), primary_evidence_id=evidence_id)
                    store.api.storage.create(CreateCommand(record=record,
                        grant=store.bridge.grant(scope)))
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
                    field.dispatchEvent(new Event('input'));
                    document.querySelector('.nemos-memory-editor').requestSubmit();})()
                """)
                advance("wait-revised")
            elif current == "wait-revised" and "Correção: prefiro respostas breves" in snapshot["list"] and "Revisão 2" in snapshot["list"]:
                command(view, """
                  (()=>{const card=[...document.querySelectorAll('.nemos-memory-card')]
                    .find(node=>node.textContent.includes('Correção: prefiro respostas breves'));
                    card?.querySelector('button')?.click();})()
                """)
                advance("wait-reopen-origin")
            elif current == "wait-reopen-origin" and "Revisão 2" in snapshot["inspector"] and "Histórico de revisões" in snapshot["inspector"]:
                command(view, """
                  (()=>{const input=document.querySelector('.nemos-memory-search input');
                    input.value='';input.dispatchEvent(new Event('input'));})()
                """)
                advance("wait-global-again")
            elif current == "wait-global-again" and time.monotonic()-phase_started[0] > 0.6 and "PINE-611" not in snapshot["list"] and "Consultando" not in snapshot["status"]:
                command(view, "window.MistDesktop.activateProject({id:'project-a',name:'Projeto A',description:'Dados exclusivos A'})")
                advance("wait-project-a")
            elif current == "wait-project-a" and "PINE-611" in snapshot["list"]:
                command(view, """
                  (()=>{const card=[...document.querySelectorAll('.nemos-memory-card')]
                    .find(node=>node.textContent.includes('PINE-611'));
                    card?.querySelector('button')?.click();})()
                """)
                advance("wait-project-a-inspector")
            elif current == "wait-project-a-inspector" and "PINE-611" in snapshot["inspector"]:
                command(view, "window.MistDesktop.activateProject({id:'project-b',name:'Projeto B',description:'Dados exclusivos B'})")
                advance("wait-project-b")
            elif current == "wait-project-b" and "MAPLE-274" in snapshot["list"]:
                if not snapshot["inspectorHidden"] or "PINE-611" in snapshot["list"] or "PINE-611" in snapshot["inspector"]:
                    failure.append("A troca para B deixou a origem de A aberta ou exibiu o registro de A.")
                    QApplication.quit()
                    return
                advance("passed")
                QApplication.quit()
            elif current == "wait-reopen" and "Correção: prefiro respostas breves" in snapshot["list"] and "Revisão 2" in snapshot["list"]:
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
        env = dict(XDG_DATA_HOME=str(data_home or tmp), XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
        from unittest.mock import patch
        with patch.dict(os.environ, env), patch.object(desktop.Engine, "__init__", seed_and_init), \
             patch.object(QApplication, "exec", test_loop):
            print("NEMOS UI launching desktop", flush=True)
            assert desktop.main(["--config-dir", str(config)]) == 0

    assert not failure, failure
    assert phase[0] == "passed", f"NEMOS UI smoke stopped at {phase[0]}"
    if stage == "edit":
        assert state_path
        from mist.bootstrap import create_application
        from mist import memory_controls
        app = create_application(config, state_path[0] / "audit.jsonl",
            memory_dir=state_path[0] / "memory", identity_dir=state_path[0] / "identity",
            memory_backend="nemos")
        try:
            revised = memory_controls.listing(app, query="respostas breves")["items"]
            assert len(revised) == 1 and revised[0]["revision"] == 2, revised
            assert app.require_projects().get("project-a", active=True).key == "project-a"
            assert app.require_projects().get("project-b", active=True).key == "project-b"
        finally:
            app.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=("edit", "reopen"))
    parser.add_argument("--data-home", type=Path)
    parser.add_argument("--config-dir", type=Path, default=Path(__file__).parents[1] / "examples" / "local")
    args = parser.parse_args()
    if args.stage:
        smoke_stage(args.stage, args.data_home, args.config_dir)
        print(f"PASS installed NEMOS UI stage {args.stage}")
        return
    with tempfile.TemporaryDirectory() as data_home:
        env = dict(os.environ)
        for stage in ("edit", "reopen"):
            subprocess.run([sys.executable, __file__, "--stage", stage,
                            "--data-home", data_home, "--config-dir", str(args.config_dir)],
                           check=True, env=env, timeout=45)
    print("PASS installed NEMOS → list/search/origin/CAS correction → project switch → process reopen")


if __name__ == "__main__":
    main()
