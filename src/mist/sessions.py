"""Conversation persistence next to memory, independent of any user interface."""
import json
from uuid import UUID, uuid4

from mist.errors import ErrorCode, MistError
from mist.output import strict_json
from mist.schemas import ConversationMessage, Role, Sensitivity

# A context can contain 128000 characters and many small messages. JSON escaping
# and per-message metadata must fit too; keep a finite serialized limit and check
# it both before committing and in SQL before loading an existing snapshot.
MAX_SESSION_SNAPSHOT_BYTES = 16 * 1024 * 1024


class SessionStore:
    def __init__(self, memory, *, owner=None):
        self.memory = memory
        self.owner = owner
        with memory.transaction():
            memory._db.execute('''CREATE TABLE IF NOT EXISTS conversations(
                id TEXT PRIMARY KEY, title TEXT NOT NULL, project TEXT,
                updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, data TEXT NOT NULL)''')
            memory._db.execute('''CREATE TABLE IF NOT EXISTS conversation_turns(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, data TEXT NOT NULL)''')
            memory._db.execute('CREATE INDEX IF NOT EXISTS conversation_turns_session ON conversation_turns(session,seq)')
            memory._db.execute('CREATE TABLE IF NOT EXISTS conversation_drafts(session TEXT PRIMARY KEY, text TEXT NOT NULL)')

    def save_draft(self, key, text):
        key = str(UUID(str(key)))
        self._require_owner(key)
        if not isinstance(text, str) or len(text) > 128000:
            raise MistError(ErrorCode.INVALID_INPUT)
        if self.memory._db.execute('SELECT 1 FROM conversations WHERE id=?',(key,)).fetchone() is None:
            raise MistError(ErrorCode.INVALID_INPUT)
        with self.memory.transaction():
            if text:
                self.memory._db.execute('INSERT OR REPLACE INTO conversation_drafts(session,text) VALUES(?,?)',(key,text))
            else:
                self.memory._db.execute('DELETE FROM conversation_drafts WHERE session=?',(key,))

    def draft(self, key):
        key = str(UUID(str(key)))
        self._require_owner(key)
        row = self.memory._db.execute('SELECT text FROM conversation_drafts WHERE session=?',(key,)).fetchone()
        return row['text'] if row else ''

    def append_turn(self, app, raw):
        messages = [ConversationMessage.model_validate_json(json.dumps(item)) for item in strict_json(raw)]
        if len(messages) != 2 or messages[0].role is not Role.USER or messages[1].role is not Role.ASSISTANT:
            raise MistError(ErrorCode.INVALID_INPUT)
        self._append_transcript_record(app, raw)

    def append_assistant_message(self, app, text):
        """Record a local reply after its user turn was already persisted."""
        message = ConversationMessage(role=Role.ASSISTANT, content=text, sensitivity=Sensitivity.LOCAL_ONLY)
        self._append_transcript_record(app, json.dumps([message.model_dump(mode='json')], ensure_ascii=False))

    def _append_transcript_record(self, app, raw):
        with self.memory.transaction():
            self.memory._db.execute('INSERT INTO conversation_turns(session,data) VALUES(?,?)',
                                     (str(app.session_id), raw))

    def _require_owner(self, key):
        if self.owner is None:return
        row=self.memory._db.execute("SELECT json_extract(data,'$.relationship_owner') FROM conversations WHERE id=?",(str(key),)).fetchone()
        if row is not None and row[0] not in (None,self.owner):
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)

    def transcript(self, key):
        key = str(UUID(key))
        self._require_owner(key)
        rows = self.memory._db.execute('SELECT data FROM conversation_turns WHERE session=? ORDER BY seq',
                                       (key,)).fetchall()
        if rows:
            return tuple(ConversationMessage.model_validate_json(json.dumps(item))
                         for row in rows for item in strict_json(row[0]))
        row = self.memory._db.execute('SELECT data FROM conversations WHERE id=?', (key,)).fetchone()
        return tuple(ConversationMessage.model_validate_json(json.dumps(item))
                     for item in strict_json(row[0]).get('history', [])) if row else ()

    def _revision(self):
        # Context derived from forgotten/corrected memory cannot be resurrected on resume.
        return self.memory.context_fingerprint() if hasattr(self.memory,'context_fingerprint') else self.memory.revision_fingerprint()

    def matches_current_history(self,app):
        """Verify the current view against this owner's persisted conversation."""
        key=str(app.session_id);self._require_owner(key)
        row=self.memory._db.execute('SELECT data FROM conversations WHERE id=?',(key,)).fetchone()
        return bool(row and strict_json(row[0]).get('history')==[m.model_dump(mode='json') for m in app.history])

    def save(self, app, title):
        app._refresh_identity()
        data = json.dumps({'version': 1, 'history': [m.model_dump(mode='json') for m in app.history],
                           'mode': app.mode.value, 'model': app.selected_model,
                           'style': app.style.value, 'effort': app.effort.value if app.effort is not None else None,
                           'speed': app.speed.value, 'revision': self._revision(),
                           'identity': app._identity_signature,
                           'relationship_owner':app.relationship.owner,
                           'initiative_level':app.initiative_level,
                           'learn_preferences':app.settings.memory.learn_preferences,
                           'agent_experiences':app.settings.memory.agent_experiences,
                           'project_continuity_context':app._continuity_snapshot is not None,
                           'initiative':app._initiative_state.model_dump(mode='json') if app._initiative_state else None,
                           'temperament': app._temperament_state.model_dump(mode='json') if app._temperament_state is not None else None,
                           'context': (value.model_dump(mode='json') if (value := app.context_awareness.continuity(app._context_state)) is not None else None)}, ensure_ascii=False)
        if len(data.encode('utf-8'))>MAX_SESSION_SNAPSHOT_BYTES:
            raise MistError(ErrorCode.MEMORY_UNAVAILABLE)
        with self.memory.transaction():
            self.memory._db.execute('''INSERT INTO conversations(id,title,project,data) VALUES(?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,project=excluded.project,
                data=excluded.data,updated=CURRENT_TIMESTAMP''',
                (str(app.session_id), title[:100], app.project, data))

    def list(self, project=None):
        return [dict(row) for row in self.memory._db.execute(
            "SELECT id,title,project,updated FROM conversations WHERE project IS ? AND (? IS NULL OR json_extract(data,'$.relationship_owner') IS NULL OR json_extract(data,'$.relationship_owner')=?) ORDER BY updated DESC,rowid DESC LIMIT 100",
            (project,self.owner,self.owner)).fetchall()]

    def metadata(self, key):
        """Return owner-authorized routing metadata for one persisted session."""
        try:
            key = str(UUID(str(key)))
        except (ValueError, TypeError, AttributeError):
            raise MistError(ErrorCode.INVALID_INPUT) from None
        self._require_owner(key)
        row = self.memory._db.execute('SELECT id,title,project FROM conversations WHERE id=?', (key,)).fetchone()
        return dict(row) if row else None

    def resume(self, app, key):
        try:
            key = str(UUID(key))
            row = self.memory._db.execute('SELECT * FROM conversations WHERE id=? AND length(CAST(data AS BLOB))<=?',
                                          (key,MAX_SESSION_SNAPSHOT_BYTES)).fetchone()
            if row is None:
                raise ValueError()
            doc = strict_json(row['data'])
            if doc.get('relationship_owner',app.relationship.owner)!=app.relationship.owner:
                raise MistError(ErrorCode.AUTHORIZATION_DENIED)
            if doc['version'] != 1:
                raise ValueError()
            history = [ConversationMessage.model_validate_json(json.dumps(m)) for m in doc['history']]
            if len(history) % 2 or any(m.role is not (Role.USER if i % 2 == 0 else Role.ASSISTANT)
                                       for i, m in enumerate(history)):
                raise ValueError()
            # Validate settings and scope before replacing active state.
            if doc['model'] is not None and doc['model'] not in app.router.models:
                raise ValueError()
            from mist.schemas import Effort, RouterMode, Speed, Style
            mode, style = RouterMode(doc['mode']), Style(doc['style'])
            effort = Effort(doc['effort']) if doc.get('effort') is not None else None
            speed = Speed(doc.get('speed', Speed.NORMAL.value))
            if row['project'] and app.projects is not None:
                try:
                    app.projects.get(row['project'], active=True)
                except MistError as exc:
                    if exc.code is not ErrorCode.PROJECT_NOT_FOUND:
                        raise
            initiative_level=doc.get('initiative_level',app.settings.initiative_level)
            if initiative_level not in ('off','conservative','balanced','proactive'):raise ValueError()
            learn_preferences=doc.get('learn_preferences',app._configured_learn_preferences)
            if type(learn_preferences) is not bool:raise ValueError()
            continuity_context=doc.get('project_continuity_context',False)
            if type(continuity_context) is not bool:raise ValueError()
            restored_initiative=app.initiative.restore(doc.get('initiative'),UUID(key),row['project'])
            restored_context = app.context_awareness.restore(doc.get('context'), UUID(key))
            restored_temperament = app.temperament.restore(doc.get('temperament'),UUID(key),
                restored_context,app.personality.profile,app.identity.resolve().sha256)
            app._refresh_identity()
            app.set_project(row['project'])
            app.session_id = UUID(key)
            app.mode, app.style, app.selected_model = mode, style, doc['model']
            app.effort = effort
            if app.speed is not speed:
                app.set_speed(speed.value)
            app.settings=app.settings.model_copy(update={'memory':app.settings.memory.model_copy(
                update={'learn_preferences':learn_preferences})})
            # Legacy snapshots have no binding: keep the transcript for display,
            # but do not resurrect model context under an unverified identity.
            # Rebuild continuity from the live stores after cold resume; do not
            # resurrect an old catalog/task projection in generation history.
            fresh = (app.memory is self.memory and not continuity_context and doc.get('agent_experiences',False)==app.settings.memory.agent_experiences
                     and doc['revision'] == self._revision() and doc.get('identity') == app.identity_signature()
                     and doc.get('relationship_owner',app.relationship.owner)==app.relationship.owner)
            app._history = history if fresh else []
            if hasattr(self.memory,'context_fingerprint'):app._context_memory_signature=(id(self.memory),self._revision())
            app._context_state = restored_context if fresh else None
            app._temperament_state = restored_temperament if fresh else None
            app._relationship_state = app.last_relationship_state = None
            app.last_preference_state = None
            app.initiative_level=initiative_level
            app._initiative_state=restored_initiative if doc.get('identity')==app.identity_signature() else None
            app.last_initiative_decision=app.last_initiative_notice=None
            return row['title'], fresh
        except (ValueError, KeyError, TypeError, RecursionError, UnicodeError):
            raise MistError(ErrorCode.INVALID_INPUT) from None

    def new(self, app):
        app.reset()
        app.session_id = uuid4()

    def delete(self, key):
        try:
            key = str(UUID(key))
        except (ValueError, TypeError, AttributeError):
            raise MistError(ErrorCode.INVALID_INPUT) from None
        self._require_owner(key)
        from mist.run_store import RunStore
        runs=RunStore(self.memory);lease=None
        try:
            lease=runs.lease(key)
            with self.memory.transaction():
                for table in ('agent_run_events','agent_operations','agent_messages'):
                    self.memory._db.execute(f'DELETE FROM {table} WHERE run IN (SELECT id FROM agent_runs WHERE session=?)',(key,))
                self.memory._db.execute('DELETE FROM agent_runs WHERE session=?',(key,))
                self.memory._db.execute('DELETE FROM conversation_drafts WHERE session=?', (key,))
                self.memory._db.execute('DELETE FROM conversation_turns WHERE session=?', (key,))
                self.memory._db.execute('DELETE FROM conversations WHERE id=?', (key,))
        finally:
            if lease is not None:runs.release(lease)
            runs.close()
