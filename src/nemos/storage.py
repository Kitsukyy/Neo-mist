"""Explicitly opened local SQLite store for NEMOS canonical records.

The caller supplies a trusted authorization callback. This module does not
identify users or grant permissions. Nothing opens this store from Mist.
"""
from contextlib import contextmanager, closing
import fcntl
import tempfile
import os
from pathlib import Path
import sqlite3
import stat
from threading import RLock
from typing import Callable
from uuid import UUID, uuid4

from pydantic import ValidationError
from nemos.contracts import (AssociateCommand, CreateCommand, DeleteCommand, DeleteResult, ErrorCode,
    InvalidateCommand, MutationResult, NemosError, ReadQuery, RelateCommand, RevisionCommand,
    StoreDiagnostics)
from nemos.models import (AccessGrant, EpistemicState, Lifecycle, MemoryKind, MemoryRecord, Operation,
    Evidence, RecordRef, Revision, Scope, Sensitivity, Tombstone)
from nemos.policy import require_access, validate_revision
from nemos.governance import ConsentCommand, DisclosureQuery, RetentionCommand
from nemos.serialization import dumps, loads


class StorageError(NemosError):
    """Error code only; paths and private data are never included."""


def _file(path: Path) -> None:
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise OSError('unsafe file')
    finally:
        os.close(fd)


def _admin_allows(callback, action: str) -> bool:
    if callback is None or not callable(callback):
        return False
    try:
        return callback(action) is True
    except Exception:
        return False


class SQLiteMemoryStore:
    """Single-owner local store with a separate, attached deletion registry.

    ``authorize`` is trusted application code called for every operation; a
    self-asserted AccessGrant is not authentication. One process owns the
    directory lock; the instance serializes its own threads.
    """
    def __init__(self, directory: Path, *, authorize: Callable[[AccessGrant, Scope, Operation], bool], admin=None, namespace: UUID | None = None, validate_existing=None):
        if not callable(authorize): raise TypeError('authorize callback required')
        if admin is not None and not callable(admin): raise NemosError(ErrorCode.INVALID_INPUT)
        if validate_existing is not None and not callable(validate_existing): raise NemosError(ErrorCode.INVALID_INPUT)
        self._validate_existing=validate_existing
        try:self._requested_namespace=UUID(str(namespace)) if namespace is not None else None
        except (ValueError,TypeError,AttributeError):raise NemosError(ErrorCode.INVALID_INPUT) from None
        self.directory = Path(directory).absolute()
        self._authorize = authorize
        self._admin = admin
        self._lock = RLock()
        self._fd = None
        self._db = None
        self._savepoint_sequence = 0
        try:
            if sqlite3.sqlite_version_info < (3, 42, 0): raise OSError('SQLite too old')
            if any(p.is_symlink() for p in (self.directory, *self.directory.parents)): raise OSError('symlink')
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            st = self.directory.stat()
            if not stat.S_ISDIR(st.st_mode) or st.st_mode & 0o077 or st.st_uid != os.getuid(): raise OSError('private directory required')
            lockfile = self.directory/'nemos.lock'
            _file(lockfile)
            self._fd = os.open(lockfile, os.O_RDWR | os.O_NOFOLLOW)
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            data, registry = self.directory/'nemos.sqlite3', self.directory/'registry.sqlite3'
            if data.exists() != registry.exists(): raise OSError('incomplete store')
            _file(data); _file(registry)
            self._db = sqlite3.connect(data.as_uri()+'?mode=rw', uri=True, isolation_level=None,
                                       check_same_thread=False, timeout=5)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA trusted_schema=OFF')
            self._db.execute('PRAGMA journal_mode=DELETE')
            self._db.execute('PRAGMA synchronous=FULL')
            self._db.execute('PRAGMA secure_delete=ON')
            self._db.execute('PRAGMA temp_store=MEMORY')
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.execute('ATTACH DATABASE ? AS registry', (str(registry),))
            self._db.execute('PRAGMA registry.journal_mode=DELETE')
            self._db.execute('PRAGMA registry.synchronous=FULL')
            self._db.execute('PRAGMA registry.secure_delete=ON')
            self._migrate()
        except (sqlite3.Error, OSError, ValueError, NemosError):
            self.close()
            raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None
        except BaseException:
            self.close()
            raise

    @contextmanager
    def _transaction(self):
        with self._lock:
            if self._db is None: raise StorageError(ErrorCode.STORAGE_UNAVAILABLE)
            nested=False
            marker=None
            try:
                nested=self._db.in_transaction
                if nested:
                    self._savepoint_sequence+=1
                    marker=f'nemos_operation_{self._savepoint_sequence}'
                self._db.execute('SAVEPOINT '+marker if nested else 'BEGIN IMMEDIATE')
                yield self._db
                self._db.execute('RELEASE SAVEPOINT '+marker if nested else 'COMMIT')
            except BaseException as exc:
                try:
                    if self._db is not None and self._db.in_transaction:
                        if nested:
                            self._db.execute('ROLLBACK TO SAVEPOINT '+marker)
                            self._db.execute('RELEASE SAVEPOINT '+marker)
                        else:self._db.execute('ROLLBACK')
                except (sqlite3.Error, OSError):
                    # A failed rollback has uncertain transaction state. Close
                    # the connection/lease rather than reporting partial success.
                    try:self.close()
                    except (sqlite3.Error, OSError):pass
                    raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None
                if isinstance(exc, (sqlite3.Error, OSError)):
                    raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None
                raise

    def _migrate(self):
        with self._transaction() as db:
            version = db.execute('PRAGMA main.user_version').fetchone()[0]
            existing = version != 0
            rv = db.execute('PRAGMA registry.user_version').fetchone()[0]
            if (version,rv) not in ((0,0),(1,1),(2,1),(3,1),(3,2),(4,2),(5,2),(5,3),(6,3),(7,3),(8,3),(9,3),(10,3),(11,3),(12,4),(13,5)): raise OSError('unsupported schema')
            if version == 0:
                namespace = str(self._requested_namespace or uuid4())
                db.execute('CREATE TABLE meta(namespace TEXT NOT NULL)')
                db.execute('INSERT INTO meta VALUES(?)', (namespace,))
                db.execute('CREATE TABLE registry.meta(namespace TEXT NOT NULL)')
                db.execute('INSERT INTO registry.meta VALUES(?)', (namespace,))
                db.execute('CREATE TABLE registry.heads(id TEXT PRIMARY KEY,revision INTEGER NOT NULL)')
                db.execute('CREATE TABLE registry.deleted(id TEXT PRIMARY KEY,scope TEXT NOT NULL,at TEXT NOT NULL,revision INTEGER NOT NULL)')
                db.execute('CREATE TABLE records(id TEXT PRIMARY KEY,revision INTEGER NOT NULL,scope TEXT NOT NULL,payload TEXT NOT NULL)')
                db.execute('CREATE TABLE revisions(id TEXT NOT NULL,revision INTEGER NOT NULL,payload TEXT NOT NULL, PRIMARY KEY(id,revision), FOREIGN KEY(id) REFERENCES records(id) ON DELETE CASCADE)')
                db.execute('CREATE TABLE revision_meta(id TEXT NOT NULL,revision INTEGER NOT NULL,data TEXT NOT NULL, PRIMARY KEY(id,revision), FOREIGN KEY(id,revision) REFERENCES revisions(id,revision) ON DELETE CASCADE)')
                db.execute('CREATE TABLE links(child TEXT NOT NULL,parent TEXT NOT NULL,kind TEXT NOT NULL, PRIMARY KEY(child,parent,kind), FOREIGN KEY(child) REFERENCES records(id) ON DELETE CASCADE, FOREIGN KEY(parent) REFERENCES records(id) ON DELETE RESTRICT)')
                db.execute('CREATE INDEX links_parent ON links(parent)')
                db.execute('CREATE INDEX records_scope ON records(scope)')
                db.execute('CREATE TABLE events(id TEXT PRIMARY KEY,operation TEXT NOT NULL,record_id TEXT NOT NULL,revision INTEGER NOT NULL)')
                db.execute("CREATE VIRTUAL TABLE search USING fts5(id UNINDEXED,content,tokenize='unicode61 remove_diacritics 2')")
                db.execute("INSERT INTO search(search,rank) VALUES('secure-delete',1)")
                db.execute('PRAGMA main.user_version=1')
                db.execute('PRAGMA registry.user_version=1')
                version = 1
                rv = 1
            if version == 1:
                db.execute('CREATE TABLE evidence_catalog(id TEXT PRIMARY KEY,record_id TEXT NOT NULL,payload TEXT NOT NULL, FOREIGN KEY(record_id) REFERENCES records(id) ON DELETE CASCADE)')
                for row in db.execute('SELECT id,payload FROM revisions').fetchall():
                    historical = loads(row['payload'])
                    for evidence in historical.evidence:
                        self._catalog_evidence(db, row['id'], evidence)
                db.execute('PRAGMA main.user_version=2')
                version=2
            if version == 2:
                db.execute('CREATE TABLE consents(scope TEXT NOT NULL,destination TEXT NOT NULL,allowed INTEGER NOT NULL,revision INTEGER NOT NULL,at TEXT NOT NULL,PRIMARY KEY(scope,destination))')
                db.execute('CREATE TABLE retention(record_id TEXT PRIMARY KEY,purge_after TEXT NOT NULL,FOREIGN KEY(record_id) REFERENCES records(id) ON DELETE CASCADE)')
                db.execute('CREATE TABLE governance_events(id TEXT PRIMARY KEY,actor TEXT NOT NULL,scope TEXT NOT NULL,operation TEXT NOT NULL,at TEXT NOT NULL,subject TEXT NOT NULL,revision INTEGER NOT NULL)')
                db.execute('PRAGMA main.user_version=3')
                version=3
            if version == 3:
                db.execute('ALTER TABLE events ADD COLUMN actor TEXT')
                db.execute('ALTER TABLE events ADD COLUMN scope TEXT')
                db.execute('ALTER TABLE events ADD COLUMN at TEXT')
                db.execute('PRAGMA main.user_version=4')
                version=4
            if version == 4:
                db.execute('CREATE TABLE revision_links(child TEXT NOT NULL,parent TEXT NOT NULL,kind TEXT NOT NULL,PRIMARY KEY(child,parent,kind),FOREIGN KEY(child) REFERENCES records(id) ON DELETE CASCADE,FOREIGN KEY(parent) REFERENCES records(id) ON DELETE RESTRICT)')
                db.execute('CREATE INDEX revision_links_parent ON revision_links(parent)')
                for row in db.execute('SELECT id,payload FROM revisions').fetchall():
                    historical=loads(row['payload'])
                    for relation in historical.relations:
                        db.execute('INSERT OR IGNORE INTO revision_links VALUES(?,?,?)',(row['id'],str(relation.target.id),relation.kind.value))
                db.execute('PRAGMA main.user_version=5')
                version=5
            if version == 5:
                db.execute('CREATE TABLE vector_models(model TEXT NOT NULL,version TEXT NOT NULL,dimension INTEGER NOT NULL,PRIMARY KEY(model,version))')
                db.execute('CREATE TABLE vectors(record_id TEXT NOT NULL,revision INTEGER NOT NULL,model TEXT NOT NULL,version TEXT NOT NULL,vector TEXT NOT NULL,PRIMARY KEY(record_id,model,version),FOREIGN KEY(record_id) REFERENCES records(id) ON DELETE CASCADE, FOREIGN KEY(model,version) REFERENCES vector_models(model,version))')
                db.execute('CREATE INDEX vectors_model ON vectors(model,version)')
                db.execute('PRAGMA main.user_version=6')
                version=6
            if version == 6:
                db.execute('CREATE TABLE graph_entities(id TEXT PRIMARY KEY,owner TEXT NOT NULL,revision INTEGER NOT NULL,scope TEXT NOT NULL,payload TEXT NOT NULL,active INTEGER NOT NULL,FOREIGN KEY(owner) REFERENCES records(id) ON DELETE CASCADE)')
                db.execute('CREATE TABLE graph_edges(id TEXT PRIMARY KEY,scope TEXT NOT NULL,source_owner TEXT NOT NULL,target_owner TEXT NOT NULL,evidence_owner TEXT NOT NULL,revision INTEGER NOT NULL,payload TEXT NOT NULL,active INTEGER NOT NULL,FOREIGN KEY(source_owner) REFERENCES records(id) ON DELETE CASCADE,FOREIGN KEY(target_owner) REFERENCES records(id) ON DELETE CASCADE,FOREIGN KEY(evidence_owner) REFERENCES records(id) ON DELETE CASCADE)')
                db.execute('CREATE TABLE graph_edge_versions(id TEXT NOT NULL,revision INTEGER NOT NULL,payload TEXT NOT NULL,actor TEXT NOT NULL,reason TEXT NOT NULL,PRIMARY KEY(id,revision),FOREIGN KEY(id) REFERENCES graph_edges(id) ON DELETE CASCADE)')
                db.execute('CREATE INDEX graph_edges_scope ON graph_edges(scope,active)')
                db.execute('PRAGMA main.user_version=7')
                version=7
            if version == 7:
                db.execute('CREATE TABLE attempts(id TEXT PRIMARY KEY,scope TEXT NOT NULL,procedure_owner TEXT NOT NULL,episode_owner TEXT NOT NULL,payload TEXT NOT NULL,active INTEGER NOT NULL,FOREIGN KEY(procedure_owner) REFERENCES records(id) ON DELETE CASCADE,FOREIGN KEY(episode_owner) REFERENCES records(id) ON DELETE CASCADE)')
                db.execute('CREATE INDEX attempts_scope ON attempts(scope,active)')
                db.execute('PRAGMA main.user_version=8')
                version=8
            if version == 8:
                db.execute('CREATE TABLE archived_sources(source_id TEXT PRIMARY KEY,summary_id TEXT NOT NULL,scope TEXT NOT NULL,FOREIGN KEY(source_id) REFERENCES records(id) ON DELETE CASCADE,FOREIGN KEY(summary_id) REFERENCES records(id) ON DELETE CASCADE)')
                db.execute('CREATE INDEX archived_summary ON archived_sources(summary_id)')
                db.execute('PRAGMA main.user_version=9')
                version=9
            if version == 9:
                db.execute('CREATE TABLE strategy_configs(scope TEXT PRIMARY KEY,version INTEGER NOT NULL,payload TEXT NOT NULL)')
                db.execute('CREATE TABLE strategy_history(scope TEXT NOT NULL,version INTEGER NOT NULL,payload TEXT NOT NULL,actor TEXT NOT NULL,at TEXT NOT NULL,PRIMARY KEY(scope,version))')
                db.execute('CREATE TABLE strategy_evaluations(scope TEXT NOT NULL,dataset_id TEXT NOT NULL,assessment TEXT NOT NULL,accepted INTEGER NOT NULL,actor TEXT NOT NULL,at TEXT NOT NULL,PRIMARY KEY(scope,dataset_id))')
                db.execute('PRAGMA main.user_version=10')
                version=10
            if version == 10:
                db.execute('CREATE TABLE attempt_verifications(id TEXT PRIMARY KEY,attempt_id TEXT NOT NULL,scope TEXT NOT NULL,payload TEXT NOT NULL,FOREIGN KEY(attempt_id) REFERENCES attempts(id) ON DELETE CASCADE)')
                db.execute('CREATE INDEX attempt_verifications_attempt ON attempt_verifications(attempt_id)')
                db.execute('PRAGMA main.user_version=11')
                version=11
            if rv == 1:
                db.execute('CREATE TABLE registry.governance(revision INTEGER NOT NULL)')
                db.execute('INSERT INTO registry.governance VALUES(0)')
                db.execute('PRAGMA registry.user_version=2')
                rv=2
            if rv == 2:
                db.execute('CREATE TABLE registry.ingestion(key TEXT NOT NULL,scope TEXT NOT NULL,fingerprint TEXT,record_id TEXT NOT NULL,revision INTEGER NOT NULL,status TEXT NOT NULL,PRIMARY KEY(key,scope))')
                db.execute('PRAGMA registry.user_version=3')
                rv=3
            if version==11 and rv==3:
                # One exclusion ledger; nulls explicitly mean unavailable legacy
                # scope/revision, never an invented global scope or revision 1.
                db.execute('ALTER TABLE registry.deleted RENAME TO deleted_v3')
                db.execute('CREATE TABLE registry.deleted(id TEXT PRIMARY KEY,scope TEXT,at TEXT NOT NULL,revision INTEGER,CHECK ((scope IS NULL)=(revision IS NULL)))')
                db.execute('INSERT INTO registry.deleted SELECT id,scope,at,revision FROM registry.deleted_v3')
                db.execute('DROP TABLE registry.deleted_v3')
                db.execute('ALTER TABLE events RENAME TO events_v11')
                db.execute('CREATE TABLE events(id TEXT PRIMARY KEY,operation TEXT NOT NULL,record_id TEXT,revision INTEGER,actor TEXT,scope TEXT,at TEXT,CHECK ((record_id IS NULL)=(revision IS NULL)))')
                db.execute('INSERT INTO events SELECT id,operation,record_id,revision,actor,scope,at FROM events_v11')
                db.execute('DROP TABLE events_v11')
                db.execute('CREATE TABLE migration_imports(fingerprint TEXT PRIMARY KEY,source_namespace TEXT NOT NULL,actor TEXT NOT NULL,at TEXT NOT NULL,records INTEGER NOT NULL,exclusions INTEGER NOT NULL)')
                db.execute('PRAGMA main.user_version=12')
                db.execute('PRAGMA registry.user_version=4')
                version=12;rv=4
            if version==12 and rv==4:
                db.execute('CREATE TABLE registry.operational(revision INTEGER NOT NULL)')
                db.execute('INSERT INTO registry.operational VALUES(0)')
                db.execute('PRAGMA main.user_version=13')
                db.execute('PRAGMA registry.user_version=5')
            main = db.execute('SELECT namespace FROM meta').fetchone()[0]
            reg = db.execute('SELECT namespace FROM registry.meta').fetchone()[0]
            if main != reg: raise OSError('namespace mismatch')
            self.namespace = UUID(main)
            if self._requested_namespace is not None and self.namespace!=self._requested_namespace:
                raise OSError('requested namespace differs from existing store')
            if self._validate_existing is not None and existing:
                db.execute('PRAGMA query_only=ON')
                try:self._validate_existing(db,self.namespace)
                finally:db.execute('PRAGMA query_only=OFF')
            for name in ('main','registry'):
                if self._db.execute(f'PRAGMA {name}.quick_check').fetchone()[0] != 'ok': raise OSError('integrity error')
            with self._transaction() as db:
                if db.execute('''SELECT 1 FROM records r LEFT JOIN registry.heads h ON h.id=r.id
                    WHERE h.id IS NULL OR h.revision!=r.revision OR r.id IN (SELECT id FROM registry.deleted) LIMIT 1''').fetchone():
                    raise OSError('registry mismatch')
                if db.execute('SELECT 1 FROM registry.heads h LEFT JOIN records r ON r.id=h.id WHERE r.id IS NULL LIMIT 1').fetchone():
                    raise OSError('missing head')
                if db.execute('PRAGMA foreign_key_check').fetchone(): raise OSError('broken references')
            self._verify_logical()

    def _allowed(self, grant: AccessGrant, scope: Scope, op: Operation):
        require_access(grant, scope, op)
        if self._authorize(grant, scope, op) is not True:
            raise NemosError(ErrorCode.SCOPE_DENIED)

    @staticmethod
    def _scope(scope: Scope) -> str:
        return scope.model_dump_json()

    def _get(self, db, namespace, key, scope):
        if namespace != self.namespace: raise NemosError(ErrorCode.NOT_FOUND)
        row = db.execute('SELECT payload,revision FROM records WHERE id=? AND scope=?', (str(key), self._scope(scope))).fetchone()
        if row is None: raise NemosError(ErrorCode.NOT_FOUND)
        try:
            value = loads(row['payload'])
            if value.id != key or value.namespace != namespace or value.scope != scope or value.revision != row['revision']: raise ValueError()
            return value
        except (ValueError, NemosError):
            raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None

    def _linked_record(self, db, namespace, key, grant=None):
        """Resolve a canonical linked scope, checking each public read separately.

        The no-grant form is private to structural verification and mutation
        planning; callers must authorize the complete mutation set before save.
        """
        if namespace != self.namespace:raise NemosError(ErrorCode.NOT_FOUND)
        row=db.execute('SELECT scope FROM records WHERE id=?',(str(key),)).fetchone()
        if row is None:raise NemosError(ErrorCode.NOT_FOUND)
        scope=Scope.model_validate_json(row['scope'])
        if grant is not None:self._allowed(grant,scope,Operation.READ)
        return self._get(db,namespace,key,scope)

    def _refs(self, db, record, grant):
        for relation in record.relations:
            ref=relation.target
            self._allowed(grant, ref.scope, Operation.READ)
            target=self._get(db, ref.namespace, ref.id, ref.scope)
            if ref.revision is not None and target.revision != ref.revision: raise NemosError(ErrorCode.REVISION_CONFLICT)
            ancestors=[str(target.id)]+[row[0] for row in db.execute('''WITH RECURSIVE lineage(id) AS (
                SELECT parent FROM links WHERE child=? UNION SELECT l.parent FROM links l JOIN lineage p ON l.child=p.id)
                SELECT id FROM lineage''',(str(target.id),))]
            for key in ancestors:
                item=self._linked_record(db,record.namespace,UUID(key),grant)
                if item.lifecycle is not Lifecycle.ACTIVE or item.assertion.state in (EpistemicState.INVALIDATED, EpistemicState.SUPERSEDED):
                    raise NemosError(ErrorCode.INVALID_INPUT)
                if (item.temporal.updated_at>record.temporal.updated_at or (item.temporal.observed_at is not None and item.temporal.observed_at>record.temporal.updated_at)
                    or any(e.observed_at is not None and e.observed_at>record.temporal.updated_at for e in item.evidence)
                    or (item.episode is not None and any(e.occurred_at>record.temporal.updated_at for e in item.episode.events)) or not item.temporal.valid_at(record.temporal.updated_at)):
                    raise NemosError(ErrorCode.INVALID_INPUT)
                if item.sensitivity is Sensitivity.LOCAL_ONLY and record.sensitivity is not Sensitivity.LOCAL_ONLY:
                    raise NemosError(ErrorCode.SCOPE_DENIED)
            if db.execute('''WITH RECURSIVE ancestors(id) AS (SELECT parent FROM revision_links WHERE child=?
                UNION SELECT revision_links.parent FROM revision_links JOIN ancestors ON revision_links.child=ancestors.id)
                SELECT 1 FROM ancestors WHERE id=?''',(str(ref.id),str(record.id))).fetchone():
                raise NemosError(ErrorCode.INVALID_INPUT)

    def _event(self, db, op, record, grant, at):
        db.execute('INSERT INTO events(id,operation,record_id,revision,actor,scope,at) VALUES(?,?,?,?,?,?,?)',
                   (str(uuid4()),op,str(record.id),record.revision,str(grant.actor),self._scope(record.scope),at.isoformat()))

    @staticmethod
    def _catalog_evidence(db, record_id, evidence):
        key=str(evidence.id)
        row=db.execute('SELECT record_id,payload FROM evidence_catalog WHERE id=?',(key,)).fetchone()
        if row:
            if row['record_id']!=record_id or Evidence.model_validate_json(row['payload'])!=evidence:
                raise NemosError(ErrorCode.ALREADY_EXISTS)
        else:
            db.execute('INSERT INTO evidence_catalog VALUES(?,?,?)',(key,record_id,evidence.model_dump_json()))

    def _save(self, db, record):
        key=str(record.id); payload=dumps(record)
        db.execute('DELETE FROM archived_sources WHERE source_id=? OR summary_id=?',(key,key))
        db.execute('UPDATE attempts SET active=0 WHERE procedure_owner=? OR episode_owner=?',(key,key))
        db.execute('DELETE FROM vectors WHERE record_id=?',(key,))
        db.execute('UPDATE graph_entities SET active=0 WHERE owner=?',(key,))
        db.execute('UPDATE graph_edges SET active=0 WHERE source_owner=? OR target_owner=? OR evidence_owner=?',(key,key,key))
        db.execute('INSERT INTO records VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,scope=excluded.scope,payload=excluded.payload',
                   (key,record.revision,self._scope(record.scope),payload))
        for evidence in record.evidence: self._catalog_evidence(db,key,evidence)
        db.execute('INSERT INTO revisions VALUES(?,?,?)',(key,record.revision,payload))
        db.execute('INSERT INTO registry.heads VALUES(?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision',(key,record.revision))
        db.execute('DELETE FROM links WHERE child=?',(key,))
        for rel in record.relations:
            db.execute('INSERT INTO links VALUES(?,?,?)',(key,str(rel.target.id),rel.kind.value))
            db.execute('INSERT OR IGNORE INTO revision_links VALUES(?,?,?)',(key,str(rel.target.id),rel.kind.value))
        db.execute('DELETE FROM search WHERE id=?',(key,))
        if record.lifecycle is Lifecycle.ACTIVE and record.assertion.state not in (EpistemicState.INVALIDATED, EpistemicState.SUPERSEDED):
            db.execute('INSERT INTO search(id,content) VALUES(?,?)',(key,record.assertion.content))

    def create(self, command: CreateCommand) -> RecordRef:
        command=CreateCommand.model_validate_json(command.model_dump_json())
        r=command.record
        with self._transaction() as db:
            self._allowed(command.grant,r.scope,Operation.CREATE)
            if r.namespace != self.namespace: raise NemosError(ErrorCode.INVALID_INPUT)
            if db.execute('SELECT 1 FROM registry.deleted WHERE id=? UNION SELECT 1 FROM records WHERE id=?',(str(r.id),str(r.id))).fetchone():
                raise NemosError(ErrorCode.ALREADY_EXISTS)
            self._refs(db,r,command.grant);self._save(db,r);self._event(db,'create',r,command.grant,r.temporal.recorded_at)
            return r.ref()

    def get(self, query: ReadQuery) -> MemoryRecord:
        query=ReadQuery.model_validate_json(query.model_dump_json())
        with self._transaction() as db:
            self._allowed(query.grant,query.scope,Operation.READ)
            return self._get(db,query.namespace,query.id,query.scope)

    def revise(self, command: RevisionCommand) -> MutationResult:
        command=RevisionCommand.model_validate_json(command.model_dump_json())
        with self._transaction() as db:
            self._allowed(command.grant,command.target.scope,Operation.REVISE)
            if command.revalidate:self._allowed(command.grant,command.target.scope,Operation.REVALIDATE)
            current=self._get(db,command.target.namespace,command.target.id,command.target.scope)
            validate_revision(current,command)
            if command.revalidate:
                primary=next(e for e in command.replacement.evidence if e.id==command.replacement.primary_evidence_id)
                if db.execute("SELECT 1 FROM evidence_catalog WHERE record_id=? AND json_extract(payload,'$.source.reference')=? LIMIT 1",
                              (str(current.id),primary.source.reference)).fetchone():
                    raise NemosError(ErrorCode.INVALID_TRANSITION)
            if command.replacement.assertion.state is EpistemicState.INVALIDATED:
                raise NemosError(ErrorCode.INVALID_TRANSITION)  # use invalidate with its distinct permission
            dependents=self._dependents(db,current)
            self._refs(db,command.replacement,command.grant)
            for item in dependents:
                if item.id == current.id or item.assertion.state is EpistemicState.INVALIDATED: continue
                self._allowed(command.grant,item.scope,Operation.INVALIDATE)
                if item.assertion.state is EpistemicState.SUPERSEDED: raise NemosError(ErrorCode.INVALID_TRANSITION)
                if command.revision.at < item.temporal.updated_at: raise NemosError(ErrorCode.INVALID_INPUT)
            for item in dependents:
                if item.id != current.id and item.assertion.state is not EpistemicState.INVALIDATED:
                    self._invalidate_one(db,item,command.grant,command.revision.at,'source_revised')
            self._save(db,command.replacement)
            db.execute('INSERT INTO revision_meta VALUES(?,?,?)',(str(current.id),command.replacement.revision,command.revision.model_dump_json()))
            self._event(db,'revalidate' if command.revalidate else 'revise',command.replacement,command.grant,command.revision.at)
            return MutationResult(ref=command.replacement.ref(),revision=command.revision)

    def history(self, query: ReadQuery) -> tuple[tuple[MemoryRecord, Revision | None], ...]:
        """Return all surviving revisions and their associated revision metadata."""
        query=ReadQuery.model_validate_json(query.model_dump_json())
        with self._transaction() as db:
            self._allowed(query.grant,query.scope,Operation.READ)
            self._get(db,query.namespace,query.id,query.scope)
            rows=db.execute('SELECT r.payload,m.data FROM revisions r LEFT JOIN revision_meta m ON r.id=m.id AND r.revision=m.revision WHERE r.id=? ORDER BY r.revision',(str(query.id),)).fetchall()
            try:
                return tuple((loads(row[0]),Revision.model_validate_json(row[1]) if row[1] else None) for row in rows)
            except (ValueError,ValidationError):
                raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None

    def _dependents(self, db, record):
        ids=[row[0] for row in db.execute("""WITH RECURSIVE children(id) AS (
            SELECT child FROM revision_links WHERE parent=? AND kind='derived_from'
            UNION SELECT l.child FROM revision_links l JOIN children c ON l.parent=c.id WHERE l.kind='derived_from')
            SELECT id FROM children""",(str(record.id),))]
        all_ids={str(record.id),*ids}
        # A non-derived link from outside this closure needs a separate resolution.
        for key in all_ids:
            if any(row[0] not in all_ids for row in db.execute('SELECT child FROM revision_links WHERE parent=?',(key,))):
                raise NemosError(ErrorCode.REFERENTIAL_CONFLICT)
        values=[]
        for key in sorted(all_ids):
            values.append(self._linked_record(db,record.namespace,UUID(key)))
        return values

    def _mutate_association(self, command, *, evidence=None, relation=None):
        with self._transaction() as db:
            self._allowed(command.grant,command.target.scope,Operation.ASSOCIATE)
            current=self._get(db,command.target.namespace,command.target.id,command.target.scope)
            if current.ref()!=command.target: raise NemosError(ErrorCode.REVISION_CONFLICT)
            if current.assertion.state in (EpistemicState.INVALIDATED,EpistemicState.SUPERSEDED):
                raise NemosError(ErrorCode.INVALID_TRANSITION)
            if db.execute('SELECT 1 FROM links WHERE parent=? LIMIT 1',(str(current.id),)).fetchone():
                raise NemosError(ErrorCode.REFERENTIAL_CONFLICT)
            when=command.at or current.temporal.updated_at
            if when < current.temporal.updated_at: raise NemosError(ErrorCode.INVALID_INPUT)
            data=current.model_dump();data['revision']+=1;data['temporal']['updated_at']=when
            if evidence is not None:
                if evidence.id in {x.id for x in current.evidence}: raise NemosError(ErrorCode.ALREADY_EXISTS)
                data['evidence']=(*current.evidence,evidence);reason='evidence_associated'
            else:
                if relation in current.relations: raise NemosError(ErrorCode.ALREADY_EXISTS)
                data['relations']=(*current.relations,relation);reason='relation_associated'
                if relation.target.scope != current.scope:data['schema_version']=max(2,current.schema_version)
            replacement=MemoryRecord.model_validate(data)
            self._refs(db,replacement,command.grant)
            self._save(db,replacement)
            revision=Revision(record=replacement.ref(),previous_revision=current.revision,actor=command.grant.actor,at=when,reason=reason)
            db.execute('INSERT INTO revision_meta VALUES(?,?,?)',(str(current.id),replacement.revision,revision.model_dump_json()))
            self._event(db,reason,replacement,command.grant,when)
            return MutationResult(ref=replacement.ref(),revision=revision)

    def associate(self, command: AssociateCommand) -> MutationResult:
        command=AssociateCommand.model_validate_json(command.model_dump_json())
        return self._mutate_association(command,evidence=command.evidence)

    def relate(self, command: RelateCommand) -> MutationResult:
        command=RelateCommand.model_validate_json(command.model_dump_json())
        return self._mutate_association(command,relation=command.relation)

    def _invalidate_one(self, db, current, grant, at, reason):
        data=current.model_dump();data['revision']+=1;data['temporal']['updated_at']=at
        data['assertion']['state']=EpistemicState.INVALIDATED;data['assertion']['justification']=reason
        replacement=MemoryRecord.model_validate(data)
        revision=Revision(record=replacement.ref(),previous_revision=current.revision,actor=grant.actor,at=at,reason=reason)
        self._save(db,replacement)
        db.execute('INSERT INTO revision_meta VALUES(?,?,?)',(str(current.id),replacement.revision,revision.model_dump_json()))
        self._event(db,'invalidate',replacement,grant,at)
        return MutationResult(ref=replacement.ref(),revision=revision)

    def invalidate(self, command: InvalidateCommand) -> MutationResult:
        command=InvalidateCommand.model_validate_json(command.model_dump_json())
        with self._transaction() as db:
            self._allowed(command.grant,command.target.scope,Operation.INVALIDATE)
            root=self._get(db,command.target.namespace,command.target.id,command.target.scope)
            if root.ref()!=command.target: raise NemosError(ErrorCode.REVISION_CONFLICT)
            records=self._dependents(db,root);result=None
            if root.assertion.state in (EpistemicState.INVALIDATED,EpistemicState.SUPERSEDED):
                raise NemosError(ErrorCode.INVALID_TRANSITION)
            for current in records:
                if current.assertion.state is EpistemicState.INVALIDATED: continue
                self._allowed(command.grant,current.scope,Operation.INVALIDATE)
                if current.assertion.state is EpistemicState.SUPERSEDED: raise NemosError(ErrorCode.INVALID_TRANSITION)
                if command.at < current.temporal.updated_at: raise NemosError(ErrorCode.INVALID_INPUT)
            for current in records:
                if current.assertion.state is EpistemicState.INVALIDATED: continue
                changed=self._invalidate_one(db,current,command.grant,command.at,command.reason)
                if current.id==root.id:result=changed
            return result

    def delete(self, command: DeleteCommand) -> DeleteResult:
        command=DeleteCommand.model_validate_json(command.model_dump_json())
        with self._transaction() as db:
            return self._delete_tx(db,command)

    def _delete_tx(self, db, command):
        self._allowed(command.grant,command.target.scope,Operation.DELETE)
        root=self._get(db,command.target.namespace,command.target.id,command.target.scope)
        if root.ref()!=command.target: raise NemosError(ErrorCode.REVISION_CONFLICT)
        records=self._dependents(db,root)
        for record in records:
            self._allowed(command.grant,record.scope,Operation.DELETE)
            if command.at < record.temporal.updated_at: raise NemosError(ErrorCode.INVALID_INPUT)
        for record in records:
            db.execute("UPDATE registry.ingestion SET fingerprint=NULL,status='deleted' WHERE record_id=?",(str(record.id),))
            db.execute('INSERT INTO registry.deleted VALUES(?,?,?,?)',(str(record.id),self._scope(record.scope),command.at.isoformat(),record.revision))
            db.execute('DELETE FROM search WHERE id=?',(str(record.id),))
            db.execute('DELETE FROM links WHERE child=?',(str(record.id),))
            db.execute('DELETE FROM revision_links WHERE child=?',(str(record.id),))
        for record in records:
            db.execute('DELETE FROM records WHERE id=?',(str(record.id),))
            db.execute('DELETE FROM registry.heads WHERE id=?',(str(record.id),))
            self._event(db,'delete',record,command.grant,command.at)
        return DeleteResult(tombstone=Tombstone(namespace=root.namespace,id=root.id,scope=root.scope,deleted_at=command.at,last_revision=root.revision))

    def _governance_event(self, db, grant, scope, op, at, subject, revision):
        db.execute('UPDATE registry.governance SET revision=revision+1')
        db.execute('INSERT INTO governance_events VALUES(?,?,?,?,?,?,?)',
                   (str(uuid4()),str(grant.actor),self._scope(scope),op,at.isoformat(),subject,revision))

    def set_consent(self, command: ConsentCommand) -> int:
        command=ConsentCommand.model_validate_json(command.model_dump_json())
        with self._transaction() as db:
            self._allowed(command.grant,command.scope,Operation.GOVERN)
            scope=self._scope(command.scope)
            row=db.execute('SELECT allowed,revision,at FROM consents WHERE scope=? AND destination=?',(scope,command.destination)).fetchone()
            previous=row['revision'] if row else 0
            if previous!=command.expected_revision: raise NemosError(ErrorCode.REVISION_CONFLICT)
            if row:
                from datetime import datetime
                if command.at < datetime.fromisoformat(row['at']): raise NemosError(ErrorCode.INVALID_INPUT)
            revision=previous+1
            db.execute('INSERT INTO consents VALUES(?,?,?,?,?) ON CONFLICT(scope,destination) DO UPDATE SET allowed=excluded.allowed,revision=excluded.revision,at=excluded.at',
                       (scope,command.destination,int(command.allowed),revision,command.at.isoformat()))
            self._governance_event(db,command.grant,command.scope,'consent_allow' if command.allowed else 'consent_deny',command.at,command.destination,revision)
            return revision

    def can_disclose(self, query: DisclosureQuery) -> bool:
        """Consent is necessary but never itself authorization for transmission."""
        query=DisclosureQuery.model_validate_json(query.model_dump_json())
        with self._transaction() as db:
            self._allowed(query.grant,query.target.scope,Operation.READ)
            record=self._get(db,query.target.namespace,query.target.id,query.target.scope)
            if record.ref()!=query.target: raise NemosError(ErrorCode.REVISION_CONFLICT)
            row=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',(self._scope(record.scope),query.destination)).fetchone()
            from datetime import datetime
            if row is None or not row['allowed'] or datetime.fromisoformat(row['at'])>query.at:return False
            ids=[str(record.id)]+[x[0] for x in db.execute("""WITH RECURSIVE ancestors(id) AS (
                SELECT parent FROM links WHERE child=? UNION SELECT l.parent FROM links l JOIN ancestors a ON l.child=a.id)
                SELECT id FROM ancestors""",(str(record.id),))]
            for key in ids:
                item=self._linked_record(db,record.namespace,UUID(key),query.grant)
                if item.scope != record.scope:
                    inherited=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',
                        (self._scope(item.scope),query.destination)).fetchone()
                    if inherited is None or not inherited['allowed'] or datetime.fromisoformat(inherited['at'])>query.at:return False
                if (item.sensitivity is not Sensitivity.EXTERNAL_ALLOWED or item.lifecycle is not Lifecycle.ACTIVE
                    or item.assertion.state in (EpistemicState.INVALIDATED,EpistemicState.SUPERSEDED)
                    or item.temporal.updated_at>query.at or (item.temporal.observed_at is not None and item.temporal.observed_at>query.at)
                    or any(e.observed_at is not None and e.observed_at>query.at for e in item.evidence)
                    or (item.episode is not None and any(e.occurred_at>query.at for e in item.episode.events)) or not item.temporal.valid_at(query.at)):
                    return False
            return True

    def set_retention(self, command: RetentionCommand) -> None:
        command=RetentionCommand.model_validate_json(command.model_dump_json())
        with self._transaction() as db:
            self._allowed(command.grant,command.target.scope,Operation.GOVERN)
            self._allowed(command.grant,command.target.scope,Operation.DELETE)
            record=self._get(db,command.target.namespace,command.target.id,command.target.scope)
            if record.ref()!=command.target: raise NemosError(ErrorCode.REVISION_CONFLICT)
            if command.at < record.temporal.updated_at: raise NemosError(ErrorCode.INVALID_INPUT)
            db.execute('INSERT INTO retention VALUES(?,?) ON CONFLICT(record_id) DO UPDATE SET purge_after=excluded.purge_after',
                       (str(record.id),command.purge_after.isoformat()))
            self._governance_event(db,command.grant,record.scope,'retention_set',command.at,str(record.id),record.revision)

    def purge_due(self, scope: Scope, grant: AccessGrant, *, at) -> int:
        """Explicit operator call; all due deletions commit or roll back together."""
        from pydantic import TypeAdapter, AwareDatetime
        at=TypeAdapter(AwareDatetime).validate_python(at)
        grant=AccessGrant.model_validate_json(grant.model_dump_json())
        scope=Scope.model_validate_json(scope.model_dump_json())
        with self._transaction() as db:
            self._allowed(grant,scope,Operation.DELETE)
            # Timezone offsets make lexical comparison unsafe; compare real instants.
            from datetime import datetime
            candidates=db.execute('SELECT r.id,r.payload,t.purge_after FROM records r JOIN retention t ON r.id=t.record_id WHERE r.scope=? ORDER BY r.id',(self._scope(scope),)).fetchall()
            due=[row['id'] for row in candidates if datetime.fromisoformat(row['purge_after'])<=at]
            count=0
            for key in due:
                row=db.execute('SELECT payload FROM records WHERE id=?',(key,)).fetchone()
                if row is None:continue
                record=loads(row['payload'])
                self._delete_tx(db,DeleteCommand(target=record.ref(),grant=grant,at=at))
                count+=1
            if count:self._governance_event(db,grant,scope,'purge_due',at,'scope',count)
            return count

    def audit(self, scope: Scope, grant: AccessGrant) -> tuple[dict, ...]:
        """Metadata-only records in one exact scope; old unattributed events stay hidden."""
        scope=Scope.model_validate_json(scope.model_dump_json())
        grant=AccessGrant.model_validate_json(grant.model_dump_json())
        with self._transaction() as db:
            self._allowed(grant,scope,Operation.GOVERN)
            value=self._scope(scope)
            records=[dict(row) for row in db.execute('SELECT operation,record_id,revision,actor,at FROM events WHERE scope=? ORDER BY rowid',(value,))]
            records += [dict(row) for row in db.execute('SELECT operation,subject,revision,actor,at FROM governance_events WHERE scope=? ORDER BY rowid',(value,))]
            return tuple(records)

    def diagnostics(self) -> StoreDiagnostics:
        """Run a full local integrity check and return administrative metadata only."""
        if not _admin_allows(self._admin,'diagnostics'):
            raise NemosError(ErrorCode.SCOPE_DENIED)
        try:
            self._verify_logical()
            with self._transaction() as db:
                if any(db.execute(f'PRAGMA {name}.quick_check').fetchone()[0] != 'ok'
                       for name in ('main','registry')):
                    raise ValueError('integrity')
                if db.execute('PRAGMA foreign_key_check').fetchone():
                    raise ValueError('foreign key')
                count=lambda sql: db.execute(sql).fetchone()[0]
                data_path=self.directory/'nemos.sqlite3'
                registry_path=self.directory/'registry.sqlite3'
                data_size=os.stat(data_path,follow_symlinks=False).st_size
                registry_size=os.stat(registry_path,follow_symlinks=False).st_size
                from datetime import datetime,timezone
                return StoreDiagnostics(
                    sqlite_version=sqlite3.sqlite_version,
                    schema_version=db.execute('PRAGMA main.user_version').fetchone()[0],
                    registry_version=db.execute('PRAGMA registry.user_version').fetchone()[0],
                    checked_at=datetime.now(timezone.utc),
                    records=count('SELECT count(*) FROM records'),
                    revisions=count('SELECT count(*) FROM revisions'),
                    evidence=count('SELECT count(*) FROM evidence_catalog'),
                    indexed_records=count('SELECT count(*) FROM search'),
                    tombstones=count('SELECT count(*) FROM registry.deleted'),
                    graph_edges=count('SELECT count(*) FROM graph_edges WHERE active=1'),
                    attempts=count('SELECT count(*) FROM attempts WHERE active=1'),
                    verifications=count('SELECT count(*) FROM attempt_verifications'),
                    strategy_evaluations=count('SELECT count(*) FROM strategy_evaluations'),
                    audit_events=(count('SELECT count(*) FROM events')+
                                  count('SELECT count(*) FROM governance_events')),
                    data_bytes=data_size,registry_bytes=registry_size)
        except (sqlite3.Error,OSError,ValueError):
            raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None

    def backup(self, destination: Path) -> None:
        """Create a consistent private snapshot pair; not a Mist backup.

        Administrative access covers the entire store. The destination must not
        exist; an interrupted backup is never treated as a completed snapshot.
        """
        if not _admin_allows(self._admin,'backup'):
            raise NemosError(ErrorCode.SCOPE_DENIED)
        dest = Path(destination).absolute()
        try:
            if any(p.is_symlink() for p in dest.parents): raise OSError('unsafe path')
            with self._lock:
                if self._db is None: raise OSError('closed')
                if self._db.in_transaction:raise NemosError(ErrorCode.INVALID_INPUT)
                dest.mkdir(mode=0o700, exist_ok=False)
                for schema, filename in (('main','nemos.sqlite3'),('registry','registry.sqlite3')):
                    path=dest/filename
                    _file(path)
                    with closing(sqlite3.connect(path)) as target:
                        self._db.backup(target,name=schema)
                    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
                    try: os.fsync(fd)
                    finally: os.close(fd)
                # Marker is written last, so a partial pair is never accepted.
                marker=dest/'complete'
                fd=os.open(marker,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                try:
                    os.write(fd,str(self.namespace).encode('ascii'))
                    os.fsync(fd)
                finally: os.close(fd)
                fd=os.open(dest,os.O_RDONLY|os.O_DIRECTORY)
                try: os.fsync(fd)
                finally: os.close(fd)
                fd=os.open(dest.parent,os.O_RDONLY|os.O_DIRECTORY)
                try: os.fsync(fd)
                finally: os.close(fd)
        except (OSError, sqlite3.Error):
            raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None

    @staticmethod
    def _registry_state(connection):
        if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok': raise ValueError('integrity')
        rv=connection.execute('PRAGMA user_version').fetchone()[0]
        if rv not in (1,2,3,4,5): raise ValueError('schema')
        if rv==1: guard=0
        else:
            rows=connection.execute('SELECT revision FROM governance').fetchall()
            if len(rows)!=1 or type(rows[0][0]) is not int or rows[0][0]<0: raise ValueError('governance')
            guard=rows[0][0]
        namespace=connection.execute('SELECT namespace FROM meta').fetchall()
        if len(namespace)!=1: raise ValueError('namespace')
        UUID(namespace[0][0])
        heads=connection.execute('SELECT id,revision FROM heads ORDER BY id').fetchall()
        deleted=connection.execute('SELECT id,scope,at,revision FROM deleted ORDER BY id').fetchall()
        ingested=connection.execute('SELECT key,scope,fingerprint,record_id,revision,status FROM ingestion ORDER BY key,scope').fetchall() if rv>=3 else []
        operational=connection.execute('SELECT revision FROM operational').fetchall() if rv>=5 else [(0,)]
        if len(operational)!=1 or type(operational[0][0]) is not int or operational[0][0]<0:raise ValueError('operational watermark')
        return (namespace[0][0], tuple(map(tuple,heads)), tuple(map(tuple,deleted)), guard, tuple(map(tuple,ingested)),operational[0][0])

    @classmethod
    def recover(cls, directory: Path, snapshot: Path, *, authorize, admin) -> None:
        """Offline recover only when the surviving registry exactly matches snapshot.

        This conservative rule rejects an older backup after any revision/delete;
        the registry is never replaced. A missing registry cannot be reconstructed.
        """
        if not _admin_allows(admin,'recover'): raise NemosError(ErrorCode.SCOPE_DENIED)
        root=Path(directory).absolute(); snap=Path(snapshot).absolute(); lockfd=None
        try:
            for path in (root,snap):
                if any(p.is_symlink() for p in (path,*path.parents)): raise OSError('symlink')
                info=path.stat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077: raise OSError('unsafe directory')
            for path in (root/'registry.sqlite3',snap/'registry.sqlite3',snap/'nemos.sqlite3',snap/'complete'):
                if not path.exists(): raise OSError('missing file')
                _file(path)
            if (root/'nemos.sqlite3').exists(): _file(root/'nemos.sqlite3')
            _file(root/'nemos.lock')
            lockfd=os.open(root/'nemos.lock',os.O_RDWR|os.O_NOFOLLOW)
            fcntl.flock(lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with closing(sqlite3.connect((root/'registry.sqlite3').as_uri()+'?mode=ro',uri=True)) as live, \
                 closing(sqlite3.connect((snap/'registry.sqlite3').as_uri()+'?mode=ro',uri=True)) as old:
                live.execute('PRAGMA trusted_schema=OFF'); old.execute('PRAGMA trusted_schema=OFF')
                live_version=live.execute('PRAGMA user_version').fetchone()[0]
                current=cls._registry_state(live); saved=cls._registry_state(old)
                if current != saved or (snap/'complete').read_text('ascii') != current[0]: raise ValueError('stale backup')
                with tempfile.TemporaryDirectory(prefix='.nemos-recover-',dir=root) as temp:
                    staging=Path(temp)
                    for origin,name in ((snap/'nemos.sqlite3','nemos.sqlite3'),(root/'registry.sqlite3','registry.sqlite3')):
                        dst=staging/name;_file(dst)
                        with closing(sqlite3.connect(origin.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(dst)) as target:
                            src.execute('PRAGMA trusted_schema=OFF');src.backup(target)
                    staged=cls(staging,authorize=authorize,admin=admin)
                    try:
                        staged._verify_logical()
                        if str(staged.namespace)!=current[0]: raise ValueError('namespace')
                        # Recovery replaces only the main database. Never install a
                        # main schema requiring a registry migration that exists
                        # solely in staging: the live pair would be unusable.
                        with staged._transaction() as db:
                            if db.execute('PRAGMA registry.user_version').fetchone()[0] != live_version:
                                raise ValueError('registry upgrade required')
                    finally: staged.close()
                    fd=os.open(staging/'nemos.sqlite3',os.O_RDONLY|os.O_NOFOLLOW)
                    try:os.fsync(fd)
                    finally:os.close(fd)
                    os.replace(staging/'nemos.sqlite3',root/'nemos.sqlite3')
                    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
                    try:os.fsync(fd)
                    finally:os.close(fd)
        except (OSError,sqlite3.Error,ValueError,NemosError,UnicodeError):
            raise StorageError(ErrorCode.BACKUP_INVALID) from None
        finally:
            if lockfd is not None: os.close(lockfd)

    def _verify_logical(self):
        """Fail closed on disagreement among records, revisions, links and FTS."""
        with self._transaction() as db:
            rows=db.execute('SELECT id,scope,payload,revision FROM records').fetchall()
            expected_links=set(); expected_search={}
            for row in rows:
                record=loads(row['payload'])
                if (str(record.id)!=row['id'] or record.namespace!=self.namespace or
                    self._scope(record.scope)!=row['scope'] or record.revision!=row['revision']): raise ValueError('record')
                current=db.execute('SELECT payload FROM revisions WHERE id=? AND revision=?',(row['id'],row['revision'])).fetchone()
                if current is None or loads(current[0])!=record: raise ValueError('revision')
                for rel in record.relations:
                    target=self._get(db,rel.target.namespace,rel.target.id,rel.target.scope)
                    from nemos.models import relation_scope_allowed
                    if not relation_scope_allowed(record.scope,target.scope,rel.kind):raise ValueError('scope')
                    if rel.target.revision is None:
                        # Explicitly unknown attribution is a dependency, not a
                        # claim about an exact historical revision. Archived heads
                        # retain their original logical lineage without becoming eligible.
                        if record.lifecycle is not Lifecycle.ACTIVE or record.assertion.state is EpistemicState.INVALIDATED:
                            expected_links.add((row['id'],str(target.id),rel.kind.value))
                            continue
                    if (record.assertion.state is EpistemicState.INVALIDATED or record.lifecycle is not Lifecycle.ACTIVE) and rel.target.revision is not None:
                        historical=db.execute('SELECT payload FROM revisions WHERE id=? AND revision=?',(str(target.id),rel.target.revision)).fetchone()
                        if historical is None or loads(historical[0]).ref()!=rel.target: raise ValueError('missing historical reference')
                    else:
                        if rel.target.revision is not None and target.revision!=rel.target.revision: raise ValueError('stale reference')
                        if target.lifecycle is not Lifecycle.ACTIVE or target.assertion.state in (EpistemicState.INVALIDATED,EpistemicState.SUPERSEDED): raise ValueError('invalid reference')
                        if target.sensitivity is Sensitivity.LOCAL_ONLY and record.sensitivity is not Sensitivity.LOCAL_ONLY: raise ValueError('sensitivity')
                        if target.temporal.updated_at>record.temporal.updated_at or not target.temporal.valid_at(record.temporal.updated_at): raise ValueError('validity')
                    expected_links.add((row['id'],str(target.id),rel.kind.value))
                if record.lifecycle is Lifecycle.ACTIVE and record.assertion.state is not EpistemicState.INVALIDATED:
                    ancestors=db.execute('''WITH RECURSIVE lineage(id) AS (SELECT parent FROM links WHERE child=?
                        UNION SELECT l.parent FROM links l JOIN lineage p ON l.child=p.id) SELECT id FROM lineage''',(row['id'],)).fetchall()
                    for ancestor in ancestors:
                        item=self._linked_record(db,record.namespace,UUID(ancestor[0]))
                        if item.temporal.updated_at>record.temporal.updated_at or not item.temporal.valid_at(record.temporal.updated_at):raise ValueError('transitive validity')
                        if item.sensitivity is Sensitivity.LOCAL_ONLY and record.sensitivity is not Sensitivity.LOCAL_ONLY:raise ValueError('transitive sensitivity')
                if record.lifecycle is Lifecycle.ACTIVE and record.assertion.state not in (EpistemicState.INVALIDATED,EpistemicState.SUPERSEDED):
                    expected_search[row['id']]=record.assertion.content
            actual_links={tuple(row) for row in db.execute('SELECT child,parent,kind FROM links')}
            search_rows=db.execute('SELECT id,content FROM search').fetchall()
            if actual_links!=expected_links or len(search_rows)!=len(expected_search) or {row[0]:row[1] for row in search_rows}!=expected_search:
                raise ValueError('index disagreement')
            expected_evidence={}; expected_revision_links=set()
            for record_row in rows:
                history=db.execute('SELECT r.id,r.revision,r.payload,m.data FROM revisions r LEFT JOIN revision_meta m ON r.id=m.id AND r.revision=m.revision WHERE r.id=? ORDER BY r.revision',(record_row['id'],)).fetchall()
                if [row['revision'] for row in history] != list(range(1,record_row['revision']+1)): raise ValueError('history gap')
                for row in history:
                    value=loads(row['payload'])
                    if str(value.id)!=row['id'] or value.revision!=row['revision'] or value.namespace!=self.namespace or self._scope(value.scope)!=record_row['scope']: raise ValueError('history')
                    for relation in value.relations:
                        if relation.target.revision is None:
                            self._get(db,relation.target.namespace,relation.target.id,relation.target.scope)
                        else:
                            target=db.execute('SELECT payload FROM revisions WHERE id=? AND revision=?',(str(relation.target.id),relation.target.revision)).fetchone()
                            if target is None or loads(target['payload']).ref()!=relation.target:raise ValueError('historical relation')
                        expected_revision_links.add((row['id'],str(relation.target.id),relation.kind.value))
                    for evidence in value.evidence:
                        key=str(evidence.id); pair=(row['id'],evidence)
                        if key in expected_evidence and expected_evidence[key]!=pair: raise ValueError('evidence collision')
                        expected_evidence[key]=pair
                    if row['revision']==1 and row['data'] is not None: raise ValueError('initial revision metadata')
                    if row['revision']>1:
                        if row['data'] is None: raise ValueError('revision metadata missing')
                        meta=Revision.model_validate_json(row['data'])
                        if meta.record!=value.ref() or meta.previous_revision!=value.revision-1: raise ValueError('revision metadata')
            if {tuple(row) for row in db.execute('SELECT child,parent,kind FROM revision_links')}!=expected_revision_links:raise ValueError('historical links')
            actual_evidence={row['id']:(row['record_id'],Evidence.model_validate_json(row['payload'])) for row in db.execute('SELECT * FROM evidence_catalog')}
            if actual_evidence!=expected_evidence: raise ValueError('evidence catalog')
            if db.execute('''WITH RECURSIVE walk(start,id) AS (SELECT child,parent FROM revision_links UNION
                SELECT walk.start,revision_links.parent FROM walk JOIN revision_links ON revision_links.child=walk.id)
                SELECT 1 FROM walk WHERE start=id LIMIT 1''').fetchone(): raise ValueError('cycle')
            from pydantic import TypeAdapter, AwareDatetime
            from datetime import datetime
            import re
            parse_time=TypeAdapter(AwareDatetime)
            guard=db.execute('SELECT revision FROM registry.governance').fetchall()
            if len(guard)!=1 or type(guard[0][0]) is not int or guard[0][0]<0: raise ValueError('governance watermark')
            if db.execute('SELECT count(*) FROM governance_events').fetchone()[0]!=guard[0][0]: raise ValueError('governance audit')
            for row in db.execute('SELECT scope,destination,allowed,revision,at FROM consents'):
                Scope.model_validate_json(row['scope']);parse_time.validate_python(datetime.fromisoformat(row['at']))
                if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}',row['destination']) or row['allowed'] not in (0,1) or row['revision']<1: raise ValueError('consent')
            for row in db.execute('SELECT purge_after FROM retention'):
                parse_time.validate_python(datetime.fromisoformat(row['purge_after']))
            for entry in db.execute('SELECT key,scope,fingerprint,record_id,revision,status FROM registry.ingestion'):
                UUID(entry['key']);UUID(entry['record_id']);Scope.model_validate_json(entry['scope'])
                if entry['status']=='deleted':
                    if entry['fingerprint'] is not None or not db.execute('SELECT 1 FROM registry.deleted WHERE id=?',(entry['record_id'],)).fetchone(): raise ValueError('deleted ingestion')
                elif entry['status'] in ('created','duplicate'):
                    if not isinstance(entry['fingerprint'],str) or len(entry['fingerprint'])!=64: raise ValueError('ingestion fingerprint')
                    row=db.execute('SELECT scope FROM records WHERE id=?',(entry['record_id'],)).fetchone()
                    if row is None or row['scope']!=entry['scope'] or not db.execute('SELECT 1 FROM revisions WHERE id=? AND revision=?',(entry['record_id'],entry['revision'])).fetchone(): raise ValueError('ingestion reference')
                else: raise ValueError('ingestion status')
            for deleted in db.execute('SELECT id,scope,at,revision FROM registry.deleted'):
                UUID(deleted['id']);parse_time.validate_python(datetime.fromisoformat(deleted['at']))
                if (deleted['scope'] is None)!=(deleted['revision'] is None):raise ValueError('incomplete tombstone')
                if deleted['scope'] is not None:
                    Scope.model_validate_json(deleted['scope'])
                    if type(deleted['revision']) is not int or deleted['revision']<1:raise ValueError('tombstone revision')
                if db.execute('SELECT 1 FROM records WHERE id=? UNION SELECT 1 FROM registry.heads WHERE id=?',(deleted['id'],deleted['id'])).fetchone():raise ValueError('resurrected tombstone')
            for event in db.execute('SELECT * FROM events'):
                UUID(event['id'])
                if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}',event['operation']):raise ValueError('audit operation')
                if (event['record_id'] is None)!=(event['revision'] is None):raise ValueError('audit record reference')
                if event['record_id'] is not None:
                    UUID(event['record_id'])
                    if type(event['revision']) is not int or event['revision']<1:raise ValueError('audit revision')
                if event['actor'] is not None:UUID(event['actor'])
                if event['scope'] is not None:Scope.model_validate_json(event['scope'])
                if event['at'] is not None:parse_time.validate_python(datetime.fromisoformat(event['at']))
            operational=db.execute('SELECT revision FROM registry.operational').fetchall()
            if len(operational)!=1 or type(operational[0][0]) is not int or operational[0][0]<0:raise ValueError('operational watermark')
            for imported in db.execute('SELECT * FROM migration_imports'):
                if not re.fullmatch(r'[a-f0-9]{64}',imported['fingerprint']):raise ValueError('migration fingerprint')
                UUID(imported['source_namespace']);UUID(imported['actor']);parse_time.validate_python(datetime.fromisoformat(imported['at']))
                if imported['records']<0 or imported['exclusions']<0:raise ValueError('migration count')
            from nemos.adapt import EvaluationSummary,Configuration
            if db.execute('SELECT 1 FROM strategy_history h LEFT JOIN strategy_configs c ON c.scope=h.scope WHERE c.scope IS NULL LIMIT 1').fetchone():raise ValueError('orphan strategy history')
            for row in db.execute('SELECT * FROM strategy_configs'):
                Scope.model_validate_json(row['scope'])
                config=Configuration.model_validate_json(row['payload'])
                if config.version!=row['version']:raise ValueError('strategy head')
                history=db.execute('SELECT version,payload,actor,at FROM strategy_history WHERE scope=? ORDER BY version',(row['scope'],)).fetchall()
                if [x['version'] for x in history]!=list(range(1,config.version+1)):raise ValueError('strategy history')
                previous=None; previous_at=None
                for entry in history:
                    item=Configuration.model_validate_json(entry['payload']);UUID(entry['actor'])
                    when=parse_time.validate_python(datetime.fromisoformat(entry['at']))
                    if (item.version!=entry['version'] or (previous is None and item.previous is not None)
                        or (previous is not None and (item.previous is not previous.profile or item.profile is previous.profile))
                        or (previous_at is not None and when<previous_at)):raise ValueError('strategy revision')
                    previous=item;previous_at=when
                if Configuration.model_validate_json(history[-1]['payload'])!=config:raise ValueError('strategy latest')
            for row in db.execute('SELECT * FROM strategy_evaluations'):
                Scope.model_validate_json(row['scope']);UUID(row['dataset_id']);UUID(row['actor'])
                parse_time.validate_python(datetime.fromisoformat(row['at']))
                summary=EvaluationSummary.model_validate_json(row['assessment'])
                if row['accepted'] not in (0,1) or summary.dataset_id!=UUID(row['dataset_id']) or summary.accepted!=bool(row['accepted']):raise ValueError('strategy evaluation')
                events=db.execute("SELECT revision,actor,at FROM governance_events WHERE scope=? AND operation='strategy_evaluate' AND subject=?",(row['scope'],row['dataset_id'])).fetchall()
                if len(events)!=1 or events[0]['actor']!=row['actor'] or events[0]['at']!=row['at']:raise ValueError('strategy evaluation audit')
                history=db.execute('SELECT payload FROM strategy_history WHERE scope=? AND version=?',(row['scope'],events[0]['revision'])).fetchone()
                if history is None:raise ValueError('strategy evaluation version')
                version=Configuration.model_validate_json(history['payload'])
                if summary.accepted and (version.profile is not summary.candidate or version.previous is not summary.baseline):raise ValueError('strategy accepted profile')
                if not summary.accepted and version.profile is not summary.baseline:raise ValueError('strategy baseline profile')
            for row in db.execute('SELECT * FROM archived_sources'):
                source=self._get(db,self.namespace,UUID(row['source_id']),Scope.model_validate_json(row['scope']))
                summary=self._get(db,self.namespace,UUID(row['summary_id']),source.scope)
                if source.lifecycle is not Lifecycle.ACTIVE or summary.lifecycle is not Lifecycle.ACTIVE:raise ValueError('archive lifecycle')
                if not any(rel.kind.value=='derived_from' and rel.target==source.ref() for rel in summary.relations):raise ValueError('archive reference')
                if '['+source.assertion.state.value+'] '+source.assertion.content not in summary.assertion.content:raise ValueError('archive content')
            from nemos.experience import Attempt
            for row in db.execute('SELECT * FROM attempts'):
                attempt=Attempt.model_validate_json(row['payload'])
                if (str(attempt.id)!=row['id'] or self._scope(attempt.procedure.scope)!=row['scope']
                    or str(attempt.procedure.id)!=row['procedure_owner'] or str(attempt.episode.id)!=row['episode_owner']
                    or row['active'] not in (0,1)): raise ValueError('attempt identity')
                for ref,kind in ((attempt.procedure,MemoryKind.PROCEDURAL),(attempt.episode,MemoryKind.EPISODIC)):
                    payload=db.execute('SELECT payload FROM revisions WHERE id=? AND revision=?',(str(ref.id),ref.revision)).fetchone()
                    if payload is None: raise ValueError('attempt history')
                    historic=loads(payload['payload'])
                    if historic.ref()!=ref or historic.kind is not kind: raise ValueError('attempt reference')
                    if kind is MemoryKind.EPISODIC and not set(attempt.evidence_ids)<={e.id for e in historic.evidence}:
                        raise ValueError('attempt evidence')
                    if row['active'] and self._get(db,ref.namespace,ref.id,ref.scope).ref()!=ref: raise ValueError('stale attempt')
            from nemos.experience import VerificationEntry
            for row in db.execute('SELECT * FROM attempt_verifications'):
                entry=VerificationEntry.model_validate_json(row['payload'])
                if str(entry.id)!=row['id'] or str(entry.attempt_id)!=row['attempt_id']:raise ValueError('verification identity')
                owner=db.execute('SELECT scope,payload FROM attempts WHERE id=?',(row['attempt_id'],)).fetchone()
                if owner is None or owner['scope']!=row['scope']:raise ValueError('verification scope')
                attempt=Attempt.model_validate_json(owner['payload'])
                if entry.evidence_id not in attempt.evidence_ids or entry.at<attempt.occurred_at:raise ValueError('verification evidence')
            import json,math
            for row in db.execute('SELECT v.*,m.dimension,r.revision AS current_revision FROM vectors v JOIN vector_models m ON v.model=m.model AND v.version=m.version JOIN records r ON r.id=v.record_id'):
                vector=json.loads(row['vector'])
                if row['revision']!=row['current_revision'] or not 1<=row['dimension']<=4096 or not isinstance(vector,list) or len(vector)!=row['dimension'] or any(type(x) not in (int,float) or not math.isfinite(x) for x in vector): raise ValueError('invalid vector')
                if not 0.999999 <= sum(x*x for x in vector) <= 1.000001: raise ValueError('unnormalized vector')
            from nemos.knowledge import Entity,Edge,NodeKind
            for row in db.execute('SELECT * FROM graph_entities'):
                entity=Entity.model_validate_json(row['payload'])
                owner=self._get(db,self.namespace,entity.anchor.id,entity.anchor.scope)
                if str(entity.id)!=row['id'] or str(entity.anchor.id)!=row['owner'] or entity.anchor.revision!=row['revision'] or self._scope(entity.anchor.scope)!=row['scope'] or row['active'] not in (0,1): raise ValueError('entity')
                if row['active'] and (owner.ref()!=entity.anchor or entity.name.casefold() not in owner.assertion.content.casefold()):raise ValueError('entity anchor')
            for row in db.execute('SELECT * FROM graph_edges'):
                edge=Edge.model_validate_json(row['payload'])
                if (str(edge.id)!=row['id'] or edge.revision!=row['revision'] or self._scope(edge.source.owner.scope)!=row['scope'] or
                    str(edge.source.owner.id)!=row['source_owner'] or str(edge.target.owner.id)!=row['target_owner'] or str(edge.evidence.owner.id)!=row['evidence_owner'] or row['active'] not in (0,1)):
                    raise ValueError('graph edge')
                versions=db.execute('SELECT revision,payload,actor,reason FROM graph_edge_versions WHERE id=? ORDER BY revision',(row['id'],)).fetchall()
                if [v['revision'] for v in versions]!=list(range(1,edge.revision+1)):raise ValueError('graph history')
                for v in versions:
                    historic=Edge.model_validate_json(v['payload']);UUID(v['actor'])
                    if historic.id!=edge.id or historic.revision!=v['revision'] or not v['reason'].strip():raise ValueError('graph version')
                    if tuple(n.owner.id for n in (historic.source,historic.target,historic.evidence))!=tuple(n.owner.id for n in (edge.source,edge.target,edge.evidence)):raise ValueError('graph history owners')
                    for node in (historic.source,historic.target,historic.evidence):
                        history=db.execute('SELECT payload FROM revisions WHERE id=? AND revision=?',(str(node.owner.id),node.owner.revision)).fetchone()
                        if history is None:raise ValueError('graph historical reference')
                        owner=loads(history['payload'])
                        if owner.ref()!=node.owner:raise ValueError('graph historical scope')
                        if node.kind is NodeKind.EVIDENCE and node.id not in {x.id for x in owner.evidence}:raise ValueError('graph historical evidence')
                        if node.kind is NodeKind.EVENT and (owner.episode is None or node.id not in {x.id for x in owner.episode.events}):raise ValueError('graph historical event')
                        if node.kind is NodeKind.ENTITY:
                            entity_row=db.execute('SELECT payload FROM graph_entities WHERE id=? AND owner=?',(str(node.id),str(owner.id))).fetchone()
                            if entity_row is None or Entity.model_validate_json(entity_row['payload']).anchor!=node.owner:raise ValueError('graph historical entity')
                if Edge.model_validate_json(versions[-1]['payload'])!=edge:raise ValueError('graph head')
                if row['active']:
                    for node in (edge.source,edge.target,edge.evidence):
                        owner=self._get(db,self.namespace,node.owner.id,node.owner.scope)
                        if owner.ref()!=node.owner:raise ValueError('graph stale')
                        if node.kind is NodeKind.EVIDENCE and node.id not in {x.id for x in owner.evidence}:raise ValueError('graph evidence')
                        if node.kind is NodeKind.EVENT and (owner.episode is None or node.id not in {x.id for x in owner.episode.events}):raise ValueError('graph event')
                        if node.kind is NodeKind.ENTITY and not db.execute('SELECT 1 FROM graph_entities WHERE id=? AND owner=? AND active=1',(str(node.id),str(owner.id))).fetchone():raise ValueError('graph entity')
            db.execute("INSERT INTO search(search) VALUES('integrity-check')")

    def close(self):
        with self._lock:
            db,self._db=self._db,None
            fd,self._fd=self._fd,None
            try:
                if db is not None:db.close()
            finally:
                if fd is not None:os.close(fd)

    def __enter__(self): return self
    def __exit__(self, *args): self.close()
