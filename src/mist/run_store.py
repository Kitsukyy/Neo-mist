"""Durable agent journal in the existing memory database.

Receipts are committed before publishing them. A held OS lock, rather than a
timestamp/heartbeat, determines ownership. No tool is replayed by this module.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import sqlite3
from threading import RLock
from uuid import UUID

from mist.errors import ErrorCode, MistError
from mist.memory import private_file


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def effect_arguments(name,arguments):
    # Waiting/lifetime changes a launched app's lifecycle, not its effect.
    # Preserve the full request for authorization/audit, including legacy rows.
    if name=='open_python_app':return {k:v for k,v in arguments.items() if k not in ('background','timeout_seconds')}
    # Capturing logs does not authorize another execution. This also preserves
    # old requests from before the capture policy became explicit in the schema.
    if name in ('run_command','run_host_command','verify_cli'):
        return {k:v for k,v in arguments.items() if k!='output_policy'}
    return arguments

class RunStore:
    def __init__(self, memory):
        self.directory = memory.directory
        self.lock = RLock()
        self._db = sqlite3.connect(str(getattr(memory,'database_path',self.directory/'memory.sqlite3')), isolation_level=None,
                                   check_same_thread=False, timeout=5)
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA trusted_schema=OFF')
        self._db.execute('PRAGMA synchronous=FULL')
        self._db.execute('PRAGMA secure_delete=ON')
        self._native=getattr(memory,'backend',None)=='nemos'
        if self._native:
            self._db.execute('ATTACH DATABASE ? AS registry',(str(self.directory/'registry.sqlite3'),))
            self._db.execute('PRAGMA registry.synchronous=FULL')
            self._db.execute('PRAGMA registry.journal_mode=DELETE')
        with self.transaction() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS agent_runs(
                id TEXT PRIMARY KEY, session TEXT NOT NULL, state TEXT NOT NULL,
                metadata TEXT NOT NULL, checkpoint TEXT, report TEXT,
                updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
            db.execute('''CREATE TABLE IF NOT EXISTS agent_run_events(
                run TEXT NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(run,seq))''')
            db.execute('''CREATE TABLE IF NOT EXISTS agent_operations(
                run TEXT NOT NULL, call TEXT NOT NULL, fingerprint TEXT NOT NULL,
                effects TEXT NOT NULL, state TEXT NOT NULL, request TEXT NOT NULL,
                outcome TEXT, PRIMARY KEY(run,call))''')
            db.execute('''CREATE TABLE IF NOT EXISTS agent_messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL,
                text TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued')''')

    @contextmanager
    def transaction(self):
        with self.lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                changes=self._db.total_changes
                yield self._db
                if self._native and self._db.total_changes!=changes:
                    self._db.execute('UPDATE registry.operational SET revision=revision+1')
                self._db.execute('COMMIT')
            except BaseException as exc:
                if self._db.in_transaction:self._db.execute('ROLLBACK')
                if isinstance(exc, (sqlite3.Error, OSError)):
                    raise MistError(ErrorCode.MEMORY_UNAVAILABLE) from None
                raise

    def _event(self, db, run, kind, data):
        # Physical SQLite integrity does not establish event ownership.
        run=self._require_run(db,run)['id']
        if not isinstance(kind,str) or not 1<=len(kind)<=64 or any(ord(c)<32 for c in kind):
            raise MistError(ErrorCode.INVALID_INPUT)
        db.execute('''INSERT INTO agent_run_events VALUES(?,
            (SELECT COALESCE(MAX(seq),0)+1 FROM agent_run_events WHERE run=?),?,?)''',
            (run,run,kind,encode(data)))

    @staticmethod
    def _key(value):
        try:return str(UUID(str(value)))
        except (ValueError,TypeError,AttributeError):raise MistError(ErrorCode.INVALID_INPUT) from None

    @staticmethod
    def _require_run(db,run):
        try:key=str(UUID(str(run)))
        except (ValueError,TypeError,AttributeError):raise MistError(ErrorCode.INVALID_INPUT) from None
        row=db.execute('SELECT * FROM agent_runs WHERE id=?',(key,)).fetchone()
        if row is None:raise MistError(ErrorCode.INVALID_INPUT)
        return row

    def event(self, run, kind, data):
        run=self._key(run)
        with self.transaction() as db:self._event(db,str(run),kind,data)

    def lease(self, key):
        key=str(UUID(str(key)))
        fd=private_file(self.directory/('agent-'+key+'.lock'))
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd);raise MistError(ErrorCode.AGENT_BUSY) from None
        return fd

    @staticmethod
    def release(fd):
        fcntl.flock(fd,fcntl.LOCK_UN);os.close(fd)

    def create(self, run, session, metadata):
        run=self._key(run)
        session=self._key(session)
        with self.transaction() as db:
            db.execute('INSERT INTO agent_runs(id,session,state,metadata) VALUES(?,?,?,?)',
                       (str(run),str(session),'preparing',encode(metadata)))
            self._event(db,str(run),'created',metadata)

    def get(self, run, session=None):
        key=str(UUID(str(run)))
        with self.lock:
            row=self._db.execute('SELECT * FROM agent_runs WHERE id=?',(key,)).fetchone()
        if row is None or session is not None and row['session']!=str(session):
            raise MistError(ErrorCode.INVALID_INPUT)
        result=dict(row)
        for field in ('metadata','checkpoint','report'):
            result[field]=json.loads(result[field]) if result[field] is not None else None
        return result

    def list(self, session):
        with self.lock:
            return [dict(r) for r in self._db.execute('SELECT id,state,updated FROM agent_runs WHERE session=? ORDER BY rowid DESC LIMIT 100',
                                                     (str(session),))]

    def events(self, run, *, kinds=None, after=0):
        if type(after) is not int or after<0:raise ValueError('Invalid event cursor')
        with self.lock:
            clause=(' AND kind IN ('+','.join('?' for _ in kinds)+')') if kinds else ''
            return [dict(seq=r['seq'],kind=r['kind'],data=json.loads(r['data'])) for r in
                    self._db.execute('SELECT * FROM agent_run_events WHERE run=? AND seq>?'+clause+' ORDER BY seq',
                                     (str(UUID(str(run))),after,*(kinds or ())))]

    def state(self, run, state, data):
        run=self._key(run)
        from mist.agent_contracts import AgentState
        try:state=AgentState(state)
        except (ValueError,TypeError):raise MistError(ErrorCode.INVALID_INPUT) from None
        with self.transaction() as db:
            db.execute('UPDATE agent_runs SET state=?,report=NULL,updated=CURRENT_TIMESTAMP WHERE id=?',(str(state),str(run)))
            self._event(db,str(run),'state',data)

    def state_if_no_messages(self, run, state, data_factory):
        """Commit a safe boundary only if no instruction arrived before it."""
        run=self._key(run)
        with self.transaction() as db:
            pending=db.execute("SELECT 1 FROM agent_messages WHERE run=? AND state='queued' LIMIT 1",
                                (str(run),)).fetchone()
            if pending:return False
            data=data_factory()
            db.execute('UPDATE agent_runs SET state=?,report=NULL,updated=CURRENT_TIMESTAMP WHERE id=?',
                       (str(state),str(run)))
            self._event(db,str(run),'state',data)
        return True

    def checkpoint(self, run, data, message_ids=()):
        run=self._key(run)
        with self.transaction() as db:
            db.execute('UPDATE agent_runs SET checkpoint=?,updated=CURRENT_TIMESTAMP WHERE id=?',(encode(data),str(run)))
            for key in message_ids:
                db.execute("UPDATE agent_messages SET state='incorporated' WHERE run=? AND id=? AND state='queued'",(str(run),key))
            self._event(db,str(run),'checkpoint',{'safe':True,'messages':list(message_ids)})

    def finish(self, run, report, *, capture_pending=False):
        run=self._key(run)
        from mist.agent_contracts import AgentRun
        try:validated=AgentRun.model_validate_json(encode(report))
        except (ValueError,TypeError):raise MistError(ErrorCode.INVALID_INPUT) from None
        with self.transaction() as db:
            row=self._require_run(db,run)
            if str(validated.run_id)!=str(run) or str(validated.session_id)!=row['session']:
                raise MistError(ErrorCode.INVALID_INPUT)
            db.execute("UPDATE agent_operations SET state='unknown' WHERE run=? AND state='executing'",(str(run),))
            db.execute("UPDATE agent_operations SET state='not_executed' WHERE run=? AND state='planned'",(str(run),))
            db.execute('UPDATE agent_runs SET state=?,report=?,updated=CURRENT_TIMESTAMP WHERE id=?',
                       (report['state'],encode(report),str(run)))
            self._event(db,str(run),'report',report)
            if capture_pending:
                from mist.memory_consistency import report_digest
                self._event(db,str(run),'memory_capture',{'version':1,'status':'pending','report_sha256':report_digest(report)})

    def context_requests(self,session,*,max_chars=131072):
        """Original/accepted human inputs for inference-view provenance only.

        No receipt, grant, model answer or unincorporated queued instruction is
        returned. Read bounded text columns rather than whole run snapshots.
        """
        session=self._key(session)
        if type(max_chars) is not int or not 1<=max_chars<=131072:raise MistError(ErrorCode.INVALID_INPUT)
        result=[];seen=set();size=0
        with self.lock:
            queries=(("SELECT json_extract(metadata,'$.text') FROM agent_runs WHERE session=? ORDER BY rowid DESC LIMIT 100",),
                ("SELECT m.text FROM agent_messages m JOIN agent_runs r ON r.id=m.run WHERE r.session=? AND m.state='incorporated' ORDER BY m.id DESC LIMIT 128",))
            for (query,) in queries:
                for row in self._db.execute(query,(session,)):
                    value=row[0]
                    if not isinstance(value,str) or not value or value in seen or size+len(value)>max_chars:continue
                    seen.add(value);result.append(value);size+=len(value)
        return tuple(result)

    def operations(self, run):
        run=self._key(run)
        with self.lock:
            return [dict(r) for r in self._db.execute('SELECT * FROM agent_operations WHERE run=? ORDER BY rowid',(str(run),))]

    def plan(self, run, request, effects, version=None, prevent_replay=False):
        run=self._key(run)
        fingerprint=hashlib.sha256(encode([request.name,effect_arguments(request.name,request.arguments),version]).encode()).hexdigest()
        with self.transaction() as db:
            if prevent_replay and effects!='none':
                for old in db.execute("SELECT request,outcome FROM agent_operations WHERE run=? AND state='completed'",(str(run),)):
                    previous=json.loads(old['request'])
                    if (previous['name']==request.name and effect_arguments(previous['name'],previous['arguments'])==effect_arguments(request.name,request.arguments)
                            and old['outcome'] and json.loads(old['outcome'])['status']=='succeeded'):
                        raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)
            # Completed effects and unknown attempts must never be automatically replayed.
            if effects!='none' and db.execute("SELECT 1 FROM agent_operations WHERE run=? AND fingerprint=? AND state IN ('executing','completed','unknown')",
                                             (str(run),fingerprint)).fetchone():
                raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)
            db.execute('INSERT INTO agent_operations VALUES(?,?,?,?,?,?,NULL)',
                       (str(run),str(request.call_id),fingerprint,effects,'planned',request.model_dump_json()))
            self._event(db,str(run),'operation_planned',request.model_dump(mode='json'))

    def confirmed_replay(self, run, request):
        """Describe an earlier success, never authorize or replay an operation.

        Called only after plan rejected a duplicate. A newer unknown, failed or
        unfinished matching attempt must not be hidden by an older success.
        Historical success is not proof of the current workspace contents.
        """
        run=self._key(run)
        with self.lock:
            self._require_run(self._db,run)
            rows=self._db.execute('SELECT request,state,outcome FROM agent_operations WHERE run=? ORDER BY rowid DESC',(run,))
            for row in rows:
                previous=json.loads(row['request'])
                if previous['name']!=request.name or effect_arguments(previous['name'],previous['arguments'])!=effect_arguments(request.name,request.arguments):continue
                if row['state']!='completed' or not row['outcome']:return None
                outcome=json.loads(row['outcome'])
                if outcome['status']!='succeeded' or outcome['effect_state']=='unknown':return None
                data=outcome.get('data') or {};process=data.get('process',data)
                if not isinstance(process,dict):return None
                live_launch=(request.name=='open_python_app' and process.get('status')=='running'
                    and process.get('background') is True and process.get('execution_started')=='yes'
                    and type(process.get('pid')) is int)
                if process.get('cleanup_complete') is False and not live_launch:return None
                return {'call_id':outcome['call_id'],'status':'succeeded',
                    'effect_state':outcome['effect_state'],'executed_again':False,
                    'current_workspace_verified':False,'current_process_verified':False,'exit_code':process.get('exit_code'),
                    'text':str(data.get('text',''))[:2048]}
        return None

    def starting(self, run, request):
        run=self._key(run)
        with self.transaction() as db:
            cursor=db.execute("UPDATE agent_operations SET state='executing' WHERE run=? AND call=? AND state='planned'",(str(run),str(request.call_id)))
            if cursor.rowcount!=1:raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)
            self._event(db,str(run),'operation_started',{'call_id':str(request.call_id)})

    def outcome(self, run, outcome):
        run=self._key(run)
        state=('unknown' if outcome.effect_state=='unknown' or outcome.status=='indeterminate' else
               'not_executed' if outcome.status=='denied' else 'completed')
        with self.transaction() as db:
            previous=db.execute('SELECT state,request,outcome FROM agent_operations WHERE run=? AND call=?',(str(run),str(outcome.call_id))).fetchone()
            if previous is None:
                if outcome.effect_state!='none' or outcome.status=='succeeded':
                    raise MistError(ErrorCode.INVALID_INPUT)
            elif json.loads(previous['request'])['name']!=outcome.name:
                raise MistError(ErrorCode.INVALID_INPUT)
            if previous is not None and previous['outcome'] is not None:
                if json.loads(previous['outcome'])!=outcome.model_dump(mode='json'):
                    raise MistError(ErrorCode.INVALID_INPUT)
                return  # Idempotent delivery does not duplicate events.
            if previous is not None and previous['state']=='planned':
                if outcome.status=='succeeded' or outcome.effect_state!='none':
                    raise MistError(ErrorCode.INVALID_INPUT)
                state='not_executed'
            db.execute('UPDATE agent_operations SET state=?,outcome=? WHERE run=? AND call=?',
                       (state,outcome.model_dump_json(),str(run),str(outcome.call_id)))
            self._event(db,str(run),'tool_outcome',outcome.model_dump(mode='json'))
            if outcome.status=='denied':
                permission_denied=outcome.error.code=='permission_denied'
                self._event(db,str(run),'authorization' if permission_denied else 'operation_blocked',
                    {'decision':'denied' if permission_denied else 'not_executed',
                     'call_id':str(outcome.call_id),'reason':outcome.error.code})

    def enqueue(self, run, text):
        run=self._key(run)
        if not isinstance(text,str) or not text.strip() or '\0' in text or len(text)>128000:
            raise MistError(ErrorCode.INVALID_INPUT)
        with self.transaction() as db:
            row=db.execute('SELECT state FROM agent_runs WHERE id=?',(str(UUID(str(run))),)).fetchone()
            if row is None or row[0] in ('completed','cancelled','failed','exhausted','stalled'):
                raise MistError(ErrorCode.INVALID_INPUT)
            if db.execute("SELECT count(*) FROM agent_messages WHERE run=? AND state='queued'",(str(run),)).fetchone()[0]>=16:
                raise MistError(ErrorCode.AGENT_LIMIT)
            cursor=db.execute('INSERT INTO agent_messages(run,text) VALUES(?,?)',(str(run),text))
            self._event(db,str(run),'instruction_queued',{'id':cursor.lastrowid,'text':text})
            return cursor.lastrowid

    def enqueue_reply(self, run, text):
        """Persist an operator reply only while this run is waiting for input."""
        run=self._key(run)
        if not isinstance(text,str) or not text.strip() or '\0' in text or len(text)>128000:
            raise MistError(ErrorCode.INVALID_INPUT)
        key=str(UUID(str(run)))
        with self.transaction() as db:
            row=db.execute('SELECT state FROM agent_runs WHERE id=?',(key,)).fetchone()
            if row is None or row['state'] not in ('needs_input','exhausted','stalled','failed'):
                raise MistError(ErrorCode.INVALID_INPUT)
            if db.execute("SELECT count(*) FROM agent_messages WHERE run=? AND state='queued'",(key,)).fetchone()[0]>=16:
                raise MistError(ErrorCode.AGENT_LIMIT)
            cursor=db.execute('INSERT INTO agent_messages(run,text) VALUES(?,?)',(key,text))
            self._event(db,key,'instruction_queued',{'id':cursor.lastrowid,'text':text,'source':'operator_reply'})
            return cursor.lastrowid

    def messages(self, run):
        run=self._key(run)
        with self.lock:
            return [dict(r) for r in self._db.execute("SELECT id,text FROM agent_messages WHERE run=? AND state='queued' ORDER BY id",(str(run),))]

    def incorporated_messages(self, run):
        """Recover accepted instructions from checkpoints predating objective retention."""
        run=self._key(run)
        with self.lock:
            return [dict(r) for r in self._db.execute(
                "SELECT id,text FROM agent_messages WHERE run=? AND state='incorporated' ORDER BY id",(str(run),))]

    def recover(self, run, *, runtime=None):
        """Recover orphaned effects under the run lease and preserve owned apps."""
        run=self._key(run)
        from mist.runtime_linux import LinuxBackend
        live_calls = runtime.active_application_calls(self, run) if runtime is not None else frozenset()
        cleanup = []
        retained = []
        for event in self.events(run, kinds=('runtime_resource',)):
            resource = event['data']
            call_id = resource.get('call_id') if isinstance(resource, dict) else None
            if isinstance(call_id, str) and call_id in live_calls:
                retained.append(resource)
            else:
                cleanup.append({'resource':resource,'complete':LinuxBackend.recover_resource(resource)})
        with self.transaction() as db:
            db.execute("UPDATE agent_operations SET state='unknown' WHERE run=? AND state='executing'",(str(run),))
            db.execute("UPDATE agent_operations SET state='not_executed' WHERE run=? AND state='planned'",(str(run),))
            db.execute("UPDATE agent_runs SET state='interrupted',report=NULL WHERE id=?",(str(run),))
            self._event(db,str(run),'recovery',{'automatic_replay':False,'cleanup':cleanup,
                'retained_live_applications':retained})
        if any(not result['complete'] for result in cleanup):raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)

    def close(self):
        with self.lock:self._db.close()


class RunJournal:
    def __init__(self, store, run, files, recovered=False):
        self.store,self.run,self.files,self.recovered=store,run,files,recovered
    def plan(self,request,definition):
        try:version=self.files.verification_snapshot()[0]
        except Exception:version=None
        if definition is not None:
            try:
                arguments=definition.input_model.model_validate_json(encode(request.arguments)).model_dump(mode='json')
                request=request.model_copy(update={'arguments':arguments})
            except (ValueError,TypeError):pass
        self.store.plan(self.run,request,definition.spec.effects if definition else 'none',version,
                        self.recovered and not (definition and definition.spec.verification))
    def starting(self,request):self.store.starting(self.run,request)
    def confirmed_replay(self,request,definition):
        if definition is None or definition.spec.verification:return None
        try:
            arguments=definition.input_model.model_validate_json(encode(request.arguments)).model_dump(mode='json')
        except (ValueError,TypeError):return None
        return self.store.confirmed_replay(self.run,request.model_copy(update={'arguments':arguments}))
    def outcome(self,outcome):self.store.outcome(self.run,outcome)
    def event(self,kind,data):self.store.event(self.run,kind,data)
