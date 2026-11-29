"""Offline, non-activating legacy migration into an isolated NEMOS directory.

Planning is read-only and holds existing OS leases. Applying revalidates every
source byte and the plan before writing a new staged destination. Nothing points
an existing application at the result or changes its authority automatically.
"""
from contextlib import contextmanager,closing
from functools import wraps
from dataclasses import dataclass
from datetime import datetime,timezone
import fcntl,hashlib,json,os,shutil,sqlite3,stat,tempfile
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID,uuid5

from nemos import LogicalRef,RecordRef,Relation,RelationKind,MemoryRecord,NemosError
from nemos.api import Nemos
from nemos.migration import SnapshotImport,ImportedHistory,UnscopedDeletion,ImportedAuditEvent
from mist.memory import MemoryStore
from mist.memory_types import MemoryItem
from mist.nemos_bridge import MemoryBridge
from mist import persistence_validation

OPERATIONS=frozenset({'conversation_drafts','conversations','conversation_turns','agent_runs','agent_run_events','agent_operations','agent_messages'})
BASE=frozenset({'meta','items','versions','relations','events','search','search_data','search_idx','search_content','search_docsize','search_config','sqlite_sequence'})

class MigrationError(ValueError):
    """A code only: no private path, content or untrusted SQL in diagnostics."""
    def __init__(self,code):self.code=code;super().__init__(code)

def safe_operation(function):
    @wraps(function)
    def run(*args,**kwargs):
        try:return function(*args,**kwargs)
        except MigrationError:raise
        except (NemosError,OSError,sqlite3.Error,ValueError,TypeError,KeyError,AttributeError):raise MigrationError('migration_contract_invalid') from None
    return run

def digest(path):
    hasher=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):hasher.update(block)
    return hasher.hexdigest()

def private(path,*,directory=False):
    path=Path(path)
    if any(p.is_symlink() for p in (path,*path.parents)):raise MigrationError('unsafe_path')
    st=path.stat()
    if st.st_uid!=os.getuid() or st.st_mode&0o077 or (not directory and st.st_nlink!=1):raise MigrationError('private_storage_required')
    if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):raise MigrationError('unsafe_storage_type')

@contextmanager
def source(directory):
    root=Path(directory).absolute();private(root,directory=True);leases=[];db=None
    try:
        for name in ('memory.sqlite3','registry.sqlite3','memory.lock'):private(root/name)
        for file in (root/'memory.lock',*sorted(root.glob('agent-*.lock'))):
            private(file);fd=os.open(file,os.O_RDONLY|os.O_NOFOLLOW);leases.append(fd)
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise MigrationError('source_busy') from None
        # A WAL image requires its live sidecars; do not pretend these plain-file
        # fingerprints represent one complete, stationary legacy source.
        if any(root.glob('*-wal')) or any(root.glob('*-journal')):raise MigrationError('source_not_quiescent')
        db=sqlite3.connect((root/'memory.sqlite3').as_uri()+'?mode=ro',uri=True,isolation_level=None)
        db.row_factory=sqlite3.Row;db.execute('PRAGMA trusted_schema=OFF');db.execute('PRAGMA query_only=ON')
        db.execute('ATTACH DATABASE ? AS registry',((root/'registry.sqlite3').as_uri()+'?mode=ro',))
        files=['memory.sqlite3','registry.sqlite3']
        if (root/'projects.sqlite3').exists():
            private(root/'projects.sqlite3');files.append('projects.sqlite3')
            db.execute('ATTACH DATABASE ? AS projects',((root/'projects.sqlite3').as_uri()+'?mode=ro',))
        db.execute('BEGIN')
        for schema in ('main','registry',*(['projects'] if 'projects.sqlite3' in files else [])):
            if db.execute(f'PRAGMA {schema}.user_version').fetchone()[0]!=1:raise MigrationError('unsupported_source_schema')
            if db.execute(f'PRAGMA {schema}.quick_check').fetchone()[0]!='ok':raise MigrationError('source_integrity')
            if db.execute(f'PRAGMA {schema}.foreign_key_check').fetchone():raise MigrationError('source_references')
        hashes=tuple((name,digest(root/name)) for name in files)
        yield root,db,hashes
        if any(digest(root/name)!=value for name,value in hashes):raise MigrationError('source_changed')
    except MigrationError:raise
    except (OSError,sqlite3.Error,ValueError,TypeError):raise MigrationError('source_invalid') from None
    finally:
        if db is not None:db.close()
        for fd in reversed(leases):os.close(fd)

@dataclass(frozen=True)
class OperationalTable:
    name: str
    columns: tuple[str,...]
    rows: tuple[tuple,...]

@dataclass(frozen=True)
class MigrationPlan:
    profile: str
    files: tuple[tuple[str,str],...]
    batch: SnapshotImport
    operational: tuple[OperationalTable,...]
    def summary(self):
        return {'format_version':1,'source_sha256':dict(self.files),'fingerprint':self.batch.fingerprint,
                'records':len(self.batch.histories),'revisions':sum(len(h.records) for h in self.batch.histories),
                'exclusions':len(self.batch.exclusions),'source_audit_events':len(self.batch.audit),'unversioned_relations':sum(r.target.revision is None for h in self.batch.histories for v in h.records for r in v.relations),
                'operational_rows':{table.name:len(table.rows) for table in self.operational},'activated':False}

def _plan(db,hashes,profile,imported_at):
    import re
    if not isinstance(profile,str) or not re.fullmatch(r'[a-f0-9]{64}',profile):raise MigrationError('invalid_profile')
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if tables-BASE-OPERATIONS:raise MigrationError('unknown_operational_domain')
    if db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view') LIMIT 1").fetchone():raise MigrationError('unsupported_source_sql')
    rows=db.execute('SELECT namespace FROM meta').fetchall()
    if len(rows)!=1:raise MigrationError('namespace_mismatch')
    namespace=UUID(rows[0][0])
    rows=db.execute('SELECT namespace FROM registry.meta').fetchall()
    if len(rows)!=1 or rows[0][0]!=str(namespace):raise MigrationError('namespace_mismatch')
    if 'projects.sqlite3' in dict(hashes):
        rows=db.execute('SELECT namespace FROM projects.meta').fetchall()
        if len(rows)!=1 or rows[0][0]!=str(namespace):raise MigrationError('project_namespace_mismatch')
        ptables={r[0] for r in db.execute("SELECT name FROM projects.sqlite_master WHERE type='table'")}
        if ptables!={'meta','catalog','tasks','events'}:raise MigrationError('unknown_project_domain')
        if db.execute("SELECT 1 FROM projects.sqlite_master WHERE type IN ('trigger','view') LIMIT 1").fetchone():raise MigrationError('unsupported_source_sql')
        persistence_validation.projects(db,namespace=namespace)
    actor=uuid5(namespace,'mist.migration.importer')
    proxy=SimpleNamespace(storage=SimpleNamespace(namespace=namespace))
    mapper=MemoryBridge(proxy,owner=namespace,actor=actor,profile=profile,source_namespace=namespace)
    rows=db.execute('SELECT * FROM items ORDER BY id LIMIT 10001').fetchall()
    if len(rows)>10000:raise MigrationError('migration_capacity')
    validator=object.__new__(MemoryStore)
    items=tuple(MemoryStore._item_record(validator,row) for row in rows);heads={item.id:item for item in items}
    if len(heads)!=len(items):raise MigrationError('duplicate_id')
    registry={UUID(row['id']):(row['revision'],row['status']) for row in db.execute('SELECT * FROM registry.heads')}
    deleted=tuple(UnscopedDeletion(id=row['id'],deleted_at=row['time']) for row in db.execute('SELECT * FROM registry.deleted ORDER BY id'))
    if registry!={item.id:(item.revision,item.status.value) for item in items}:raise MigrationError('legacy_head_mismatch')
    versions={key:[] for key in heads}
    rows=db.execute('SELECT * FROM versions ORDER BY id,revision LIMIT 100001').fetchall()
    if len(rows)>100000:raise MigrationError('migration_capacity')
    for row in rows:
        item=MemoryItem.model_validate_json(row['data'])
        if item.id not in heads or str(item.id)!=row['id'] or item.revision!=row['revision']:raise MigrationError('legacy_history_mismatch')
        versions[item.id].append(item)
    expected_links={(str(parent),str(version.id)) for history in versions.values() for version in history for parent in version.candidate.parents}
    actual_links={tuple(row) for row in db.execute('SELECT parent,child FROM relations')}
    if actual_links!=expected_links:raise MigrationError('legacy_relation_mismatch')
    search=tuple(tuple(row) for row in db.execute('SELECT id,content FROM search'))
    expected_search={(str(item.id),item.candidate.content) for item in items if item.status.value=='active'}
    if len(search)!=len(expected_search) or set(search)!=expected_search:raise MigrationError('legacy_search_mismatch')
    histories=[]
    for item in items:
        history=versions[item.id]
        if not history or history[-1]!=item:raise MigrationError('legacy_head_history_mismatch')
        records=[]
        for version in history:
            c=version.candidate;typed=c.preference or c.relationship
            mapper.profile=typed.owner if typed else profile
            mapper._validated_item(version)
            scope=mapper.scope(c.project);relations=[]
            for key in c.parents:
                parent=heads.get(key)
                if parent is None:raise MigrationError('missing_historical_source')
                parent_scope=mapper.scope(parent.candidate.project)
                if c.relationship is not None and c.relationship.field=='confirmation':
                    exact=c.relationship.reference_revision
                    known=next((v for v in versions[key] if v.revision==exact),None)
                    consent=known.candidate.relationship if known else None
                    if (key!=c.relationship.reference or consent is None or consent.field!='familiarity' or consent.value!='open'
                            or consent.owner!=c.relationship.owner or (consent.scope=='session' and known.candidate.source.session_id!=c.source.session_id)):
                        raise MigrationError('unverified_confirmation_source')
                    ref=RecordRef(namespace=namespace,id=key,revision=exact,scope=parent_scope)
                else:ref=LogicalRef(namespace=namespace,id=key,revision=None,scope=parent_scope)
                relations.append(Relation(kind=RelationKind.DERIVED_FROM,target=ref))
            record=mapper._record(version,scope,()).model_copy(update={'schema_version':3,'relations':tuple(relations)})
            records.append(MemoryRecord.model_validate_json(record.model_dump_json()))
        histories.append(ImportedHistory(records=tuple(records)))
    operations=[]
    for table in sorted(tables&OPERATIONS):
        columns=tuple(row['name'] for row in db.execute('PRAGMA table_info('+table+')'))
        rows=db.execute('SELECT * FROM '+table+' ORDER BY rowid LIMIT 100001').fetchall()
        if len(rows)>100000:raise MigrationError('migration_capacity')
        operations.append(OperationalTable(table,columns,tuple(tuple(row) for row in rows)))
    persistence_validation.operational(operations)
    fingerprint=hashlib.sha256(json.dumps(dict(hashes),sort_keys=True).encode()).hexdigest()
    audit=tuple(ImportedAuditEvent(id=row['id'],operation=row['operation'],at=row['time'],record_id=row['item'],revision=row['revision']) for row in db.execute('SELECT * FROM events ORDER BY rowid LIMIT 1000001'))
    if len(audit)>1000000:raise MigrationError('migration_capacity')
    batch=SnapshotImport(namespace=namespace,source_namespace=namespace,fingerprint=fingerprint,actor=actor,imported_at=imported_at,
        histories=tuple(histories),exclusions=deleted,audit=audit,grants=tuple(mapper.grant(scope) for scope in sorted(mapper._scopes,key=lambda s:s.model_dump_json())))
    return MigrationPlan(profile,hashes,batch,tuple(operations))

@safe_operation
def plan_legacy(directory,*,profile,imported_at=None):
    with source(directory) as (_,db,hashes):
        try:return _plan(db,hashes,profile,imported_at or datetime.now(timezone.utc))
        except MigrationError:raise
        except (ValueError,TypeError,KeyError):raise MigrationError('legacy_contract_invalid') from None

@safe_operation
def apply_isolated(directory,destination,plan):
    """Create a reviewable candidate. No source cutover or activation is performed."""
    destination=Path(destination).absolute();private(destination.parent,directory=True)
    if destination.exists() or destination.is_symlink():raise MigrationError('destination_exists')
    with source(directory) as (root,db,hashes):
        try:current=_plan(db,hashes,plan.profile,plan.batch.imported_at)
        except MigrationError:raise
        except (ValueError,TypeError,KeyError):raise MigrationError('legacy_contract_invalid') from None
        if current!=plan:raise MigrationError('plan_changed')
        # Private staging is removed on every failure. The destination only
        # becomes visible after import, operational copies and verification.
        with tempfile.TemporaryDirectory(prefix='.mist-migrate-',dir=destination.parent) as tmp:
            stage=Path(tmp)/'candidate';stage.mkdir(mode=0o700)
            with Nemos(stage,namespace=plan.batch.namespace,authorize=lambda g,s,o:g.actor==plan.batch.actor and s.owner==plan.batch.namespace,admin=lambda action:action in ('import','diagnostics')) as api:
                api.snapshot_importer.apply(plan.batch)
            if 'projects.sqlite3' in dict(hashes):
                fd=os.open(stage/'projects.sqlite3',os.O_RDWR|os.O_CREAT|os.O_EXCL,0o600);os.close(fd)
                with closing(sqlite3.connect(stage/'projects.sqlite3')) as target:db.backup(target,name='projects')
            from mist.nemos_memory import NemosMemoryStore
            from mist.sessions import SessionStore
            from mist.run_store import RunStore
            from mist.projects import ProjectStore
            host=NemosMemoryStore(stage,profile=plan.profile)
            try:
                SessionStore(host);journal=RunStore(host);journal.close()
                if 'projects.sqlite3' in dict(hashes):ProjectStore(host)
                with host.transaction():
                    for table in plan.operational:
                        columns=tuple(row['name'] for row in host._db.execute('PRAGMA table_info('+table.name+')'))
                        if columns!=table.columns:raise MigrationError('operational_schema_mismatch')
                        marks=','.join('?' for _ in columns)
                        host._db.executemany('INSERT INTO '+table.name+' VALUES('+marks+')',table.rows)
                    for history in plan.batch.histories:
                        for record in history.records:
                            expected=MemoryItem.model_validate_json(record.application.payload)
                            typed=expected.candidate.preference or expected.candidate.relationship
                            view=host._mapper(record,profile=typed.owner if typed else plan.profile).unproject(record)
                            if view!=expected:raise MigrationError('projection_mismatch')
                host.api.diagnostics()
            finally:host.close()
            # Recheck immediately before publication; the original source stays untouched.
            if any(digest(root/name)!=value for name,value in hashes):raise MigrationError('source_changed')
            manifest=plan.summary();manifest['candidate_sha256']={file.name:digest(file) for file in stage.glob('*.sqlite3')}
            fd=os.open(stage/'migration-manifest.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w') as stream:json.dump(manifest,stream,indent=2);stream.write('\n');stream.flush();os.fsync(stream.fileno())
            for file in stage.glob('*.sqlite3'):
                fd=os.open(file,os.O_RDONLY|os.O_NOFOLLOW)
                try:os.fsync(fd)
                finally:os.close(fd)
            fd=os.open(stage,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
            # renameat2 RENAME_NOREPLACE avoids overwriting a directory that
            # appeared after the initial destination check on Linux.
            import ctypes
            libc=ctypes.CDLL(None,use_errno=True)
            libc.renameat2.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
            libc.renameat2.restype=ctypes.c_int
            if libc.renameat2(-100,os.fsencode(stage),-100,os.fsencode(destination),1)!=0:raise MigrationError('destination_publish_failed')
            fd=os.open(destination.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
            return manifest

@safe_operation
def rollback_isolated(directory,candidate):
    """Withdraw an unchanged, unactivated candidate; never replay old user data.

    Once either side has written new state, reconciliation is required and this
    operation refuses. The candidate is quarantined rather than deleted.
    """
    from mist.recovery import offline,rename,sync
    candidate=Path(candidate).absolute()
    with source(directory) as (root,db,hashes),offline(candidate):
        path=candidate/'migration-manifest.json';private(path)
        manifest=json.loads(path.read_text())
        if (type(manifest.get('format_version')) is not int or manifest['format_version']!=1
                or manifest.get('activated') is not False or manifest.get('source_sha256')!=dict(hashes)):
            raise MigrationError('rollback_source_changed')
        expected=manifest.get('candidate_sha256')
        if not isinstance(expected,dict) or set(expected)!={p.name for p in candidate.glob('*.sqlite3')}:
            raise MigrationError('rollback_candidate_changed')
        if any(digest(candidate/name)!=value for name,value in expected.items()):raise MigrationError('rollback_candidate_changed')
        from uuid import uuid4
        quarantine=candidate.parent/('.'+candidate.name+'.withdrawn-'+str(uuid4()))
        rename(candidate,quarantine,1);sync(candidate.parent)
        return {'candidate_withdrawn':True,'source_activated':False,'quarantine':str(quarantine)}
