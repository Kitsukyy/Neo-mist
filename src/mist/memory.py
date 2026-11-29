"""Private SQLite/FTS5 memory with a separate, non-content restore registry."""
from contextlib import contextmanager
from collections import deque
from datetime import datetime
try:
    import fcntl
except ImportError:
    fcntl = None
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import RLock
from uuid import UUID, uuid4

from pydantic import Field, ValidationError, model_validator

from mist.errors import ErrorCode, MistError
from mist.memory_types import (MemoryCandidate, MemoryItem, MemoryKind, MemorySettings,
                               MemoryStatus, EpistemicState, SummaryProposal, SummaryReference, normalized, now, render_items)
from mist.safety import OutputGuard
from mist.output import strict_json
from mist.schemas import Identifier, Sensitivity, StrictModel

SCHEMA = (
    'CREATE TABLE meta(namespace TEXT NOT NULL)',
    '''CREATE TABLE items(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, status TEXT NOT NULL,
       project TEXT, kind TEXT NOT NULL, sensitivity TEXT NOT NULL, slot TEXT, digest TEXT NOT NULL,
       expires REAL, data TEXT NOT NULL)''',
    'CREATE TABLE versions(id TEXT, revision INTEGER, data TEXT NOT NULL, PRIMARY KEY(id,revision))',
    'CREATE INDEX lookup ON items(project,kind,status,slot)',
    'CREATE TABLE relations(parent TEXT,child TEXT,PRIMARY KEY(parent,child))',
    'CREATE TABLE events(id TEXT PRIMARY KEY,time TEXT NOT NULL,operation TEXT NOT NULL,item TEXT,revision INTEGER)',
    "CREATE VIRTUAL TABLE search USING fts5(id UNINDEXED,content,tokenize='unicode61 remove_diacritics 2')",
)


def _validate_provenance(items, *, allow_missing):
    """Check the whole graph without recursion or snapshot size restrictions."""
    records = {item.id: item for item in items}
    if len(records) != len(items):
        raise ValueError('Duplicate item')
    degrees = {key: 0 for key in records}
    children = {key: [] for key in records}
    for item in items:
        for parent_id in item.candidate.parents:
            if parent_id not in records:
                if not allow_missing:
                    raise ValueError('Missing source')
                continue
            parent = records[parent_id]
            if parent.candidate.project not in (None, item.candidate.project):
                raise ValueError('Cross-project provenance')
            degrees[item.id] += 1
            children[parent_id].append(item.id)
    queue = deque(key for key in records if degrees[key] == 0)
    visited = 0
    while queue:
        key = queue.popleft()
        visited += 1
        for child in children[key]:
            degrees[child] -= 1
            if degrees[child] == 0:
                queue.append(child)
    if visited != len(records):
        raise ValueError('Cyclic provenance')


class MemorySnapshot(StrictModel):
    schema_version: int = Field(ge=1, le=1)
    namespace: UUID
    items: tuple[MemoryItem, ...] = Field(max_length=10000)
    versions: tuple[MemoryItem, ...] = Field(max_length=100000)

    @model_validator(mode='after')
    def validate_graph(self):
        # A partial file may reference sources already present in the live store.
        _validate_provenance(self.items, allow_missing=True)
        parents = {item.id: frozenset(item.candidate.parents) for item in self.items}
        revisions = set()
        for version in self.versions:
            key = (version.id, version.revision)
            if key in revisions:
                raise ValueError('Duplicate historical revision')
            revisions.add(key)
            sources = frozenset(version.candidate.parents)
            if parents.setdefault(version.id, sources) != sources:
                raise ValueError('Historical provenance changed')
        return self


def private_file(path: Path, *, new=False):
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    if new:
        flags |= os.O_EXCL
    fd = os.open(path, flags, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_uid != os.getuid():
        os.close(fd)
        raise OSError('Unsafe local file')
    return fd


class MemoryStore:
    _items_table = 'items'
    _versions_table = 'versions'
    _relations_table = 'relations'

    def _execute(self, sql, parameters=()):
        return self._db.execute(sql, parameters)

    def _mark_superseded(self, item):
        old=item.model_copy(update={'status':MemoryStatus.SUPERSEDED})
        self._execute(f'UPDATE {self._versions_table} SET data=? WHERE id=? AND revision=?',
                      (old.model_dump_json(),str(item.id),item.revision))

    def _disclosure_allowed(self, item, *, external, cutoff, destination='nvidia-integrate'):
        """Additional backend disclosure policy; legacy uses its existing filters."""
        return True

    def _drop_search(self, key):
        self._execute('DELETE FROM search WHERE id=?',(str(key),))

    def __init__(self, directory: Path):
        self.directory = Path(directory).absolute()
        self._lock = RLock()
        self._db = None
        self._lock_fd = None
        try:
            if fcntl is None or sqlite3.sqlite_version_info < (3, 42, 0):
                raise OSError('SQLite FTS5 secure-delete required')
            if any(part.is_symlink() for part in (self.directory, *self.directory.parents)):
                raise OSError('Symlink directory')
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = self.directory.stat()
            if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                raise OSError('Private directory required')
            self._lock_fd = private_file(self.directory / 'memory.lock')
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            data, registry = self.directory / 'memory.sqlite3', self.directory / 'registry.sqlite3'
            if data.exists() and not registry.exists():
                raise OSError('Restore registry missing')
            for path in (data, registry):
                os.close(private_file(path))
            self._db = sqlite3.connect(data.as_uri() + '?mode=rw', uri=True, isolation_level=None, timeout=1)
            self._db.row_factory = sqlite3.Row
            self._execute('PRAGMA trusted_schema=OFF')
            self._execute('PRAGMA journal_mode=DELETE')
            self._execute('PRAGMA synchronous=FULL')
            self._execute('PRAGMA secure_delete=ON')
            self._execute('PRAGMA temp_store=MEMORY')
            self._execute('ATTACH DATABASE ? AS registry', (str(registry),))
            self._execute('PRAGMA registry.journal_mode=DELETE')
            self._execute('PRAGMA registry.synchronous=FULL')
            self._migrate()
            if self._execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise OSError('Integrity failure')
            with self.transaction():
                # A manually copied old data file cannot bypass the current registry.
                stale = list(self._execute(f'SELECT i.id FROM {self._items_table} i LEFT JOIN registry.heads h ON h.id=i.id WHERE i.id IN (SELECT id FROM registry.deleted) OR i.revision<h.revision'))
                for row in stale:
                    key = row[0]
                    self._execute('DELETE FROM search WHERE id=?', (key,))
                    self._execute(f'DELETE FROM {self._items_table} WHERE id=?', (key,))
                    self._execute(f'DELETE FROM {self._versions_table} WHERE id=?', (key,))
        except (OSError, sqlite3.Error, ValueError, MistError):
            self.close()
            raise MistError(ErrorCode.MEMORY_UNAVAILABLE) from None
        except BaseException:
            self.close()
            raise

    @contextmanager
    def transaction(self):
        with self._lock:
            if self._db is None:
                raise MistError(ErrorCode.MEMORY_UNAVAILABLE)
            try:
                self._execute('BEGIN IMMEDIATE')
                yield
                self._execute('COMMIT')
            except BaseException as exc:
                if self._db.in_transaction:
                    self._execute('ROLLBACK')
                if isinstance(exc, (sqlite3.Error, OSError, ValidationError, ValueError, TypeError)):
                    raise MistError(ErrorCode.MEMORY_UNAVAILABLE) from None
                raise

    def _migrate(self):
        with self.transaction():
            rv = self._execute('PRAGMA registry.user_version').fetchone()[0]
            version = self._execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1) or rv not in (0, 1):
                raise OSError('Unknown schema')
            if rv == 0:
                self._execute('CREATE TABLE registry.meta(namespace TEXT NOT NULL)')
                self._execute('INSERT INTO registry.meta VALUES(?)', (str(uuid4()),))
                self._execute('CREATE TABLE registry.deleted(id TEXT PRIMARY KEY,time TEXT NOT NULL)')
                self._execute('CREATE TABLE registry.heads(id TEXT PRIMARY KEY,revision INTEGER NOT NULL,status TEXT NOT NULL)')
                self._execute('PRAGMA registry.user_version=1')
            self.namespace = self._execute('SELECT namespace FROM registry.meta').fetchone()[0]
            UUID(self.namespace)
            if version == 0:
                for statement in SCHEMA:
                    self._execute(statement)
                self._execute('INSERT INTO meta VALUES(?)', (self.namespace,))
                self._execute("INSERT INTO search(search,rank) VALUES('secure-delete',1)")
                self._execute('PRAGMA user_version=1')
            if self._execute('SELECT namespace FROM meta').fetchone()[0] != self.namespace:
                raise OSError('Namespace mismatch')

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None

    def _event(self, operation, item=None):
        self._execute('INSERT INTO events VALUES(?,?,?,?,?)',
                         (str(uuid4()), now(), operation, str(item.id) if item else None, item.revision if item else None))

    @staticmethod
    def _candidate(candidate):
        try:
            candidate = MemoryCandidate.model_validate_json(candidate.model_dump_json())
            # Inspect raw text fields so JSON escaping cannot hide recognized credentials.
            # Reuse the complementary patterns from the output guard.
            values = (candidate.content, candidate.project or '', candidate.slot or '')
            if any(pattern.search(value) for pattern in OutputGuard()._secret_patterns for value in values):
                raise ValueError('Credential content')
            return candidate.model_copy(update={'content': normalized(candidate.content)})
        except (ValueError, AttributeError, ValidationError):
            raise MistError(ErrorCode.MEMORY_INVALID) from None

    @staticmethod
    def _digest(candidate):
        content = {'text': candidate.content, 'state': candidate.state.value, 'slot': candidate.slot,
                   'style': candidate.style.value if candidate.style else None,
                   'parents': sorted(str(parent) for parent in candidate.parents)}
        if candidate.relationship is not None:
            content['relationship']=candidate.relationship.model_dump(mode='json')
        if candidate.preference is not None:
            content['preference']=candidate.preference.model_dump(mode='json')
        return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()

    def _save(self, item):
        c = item.candidate
        expiry = datetime.fromisoformat(c.expires_at).timestamp() if c.expires_at else None
        self._execute(f'INSERT OR REPLACE INTO {self._items_table} VALUES(?,?,?,?,?,?,?,?,?,?)',
                         (str(item.id), item.revision, item.status.value, c.project, c.kind.value,
                          c.sensitivity.value, c.slot, self._digest(c), expiry, item.model_dump_json()))
        self._execute(f'INSERT OR REPLACE INTO {self._versions_table} VALUES(?,?,?)', (str(item.id), item.revision, item.model_dump_json()))
        self._execute('INSERT INTO registry.heads VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,status=excluded.status',
                         (str(item.id), item.revision, item.status.value))
        self._execute('DELETE FROM search WHERE id=?', (str(item.id),))
        if item.status is MemoryStatus.ACTIVE:
            self._execute('INSERT INTO search(id,content) VALUES(?,?)', (str(item.id), c.content))
        for parent in c.parents:
            self._execute(f'INSERT OR IGNORE INTO {self._relations_table} VALUES(?,?)', (str(parent), str(item.id)))

    def _item_record(self, row):
        item = MemoryItem.model_validate_json(row['data'])
        c = item.candidate
        expiry = datetime.fromisoformat(c.expires_at).timestamp() if c.expires_at else None
        expected = (str(item.id), item.revision, item.status.value, c.project, c.kind.value,
                    c.sensitivity.value, c.slot, self._digest(c), expiry)
        actual = tuple(row[name] for name in ('id', 'revision', 'status', 'project', 'kind',
                                              'sensitivity', 'slot', 'digest', 'expires'))
        if actual != expected:
            raise ValueError('Inconsistent memory indexes')
        return item

    def _get(self, item_id, project=None):
        try:
            item_id = str(UUID(str(item_id)))
        except (ValueError, TypeError):
            raise MistError(ErrorCode.MEMORY_INVALID) from None
        row = self._execute(f'SELECT * FROM {self._items_table} WHERE id=? AND (project IS NULL OR project=?)', (item_id, project)).fetchone()
        if row is None:
            raise MistError(ErrorCode.MEMORY_NOT_FOUND)
        try:
            return self._item_record(row)
        except ValidationError:
            raise MistError(ErrorCode.MEMORY_UNAVAILABLE) from None

    def get(self, item_id, project=None):
        with self.transaction():
            item = self._get(item_id, project)
            self._event('get', item)
            return item

    def remember(self, candidate, *, automatic=False):
        c = self._candidate(candidate)
        with self.transaction():
            return self._remember(c, automatic=automatic)

    def _lineage(self, item, project, cache=None):
        """Walk provenance iteratively; cache only within the current operation."""
        cache = {} if cache is None else cache
        cache[item.id] = item
        pending, seen = [item.id], set()
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            seen.add(key)
            if key not in cache:
                cache[key] = self._get(key, project)
            source = cache[key]
            yield source
            pending.extend(source.candidate.parents)

    @staticmethod
    def _current_source(item, cutoff, external=False):
        return (item.status is MemoryStatus.ACTIVE
                and (item.candidate.expires_at is None
                     or datetime.fromisoformat(item.candidate.expires_at) > cutoff)
                and (not external or item.candidate.sensitivity is Sensitivity.EXTERNAL_ALLOWED))

    def _inherit_parent_limits(self, c):
        cutoff, cache = datetime.fromisoformat(now()), {}
        for parent_id in c.parents:
            parent = self._get(parent_id, c.project)
            for source in self._lineage(parent, c.project, cache):
                if not self._current_source(source, cutoff):
                    raise MistError(ErrorCode.MEMORY_INVALID)
                if source.candidate.sensitivity is Sensitivity.LOCAL_ONLY:
                    c = c.model_copy(update={'sensitivity': Sensitivity.LOCAL_ONLY})
                expiry = source.candidate.expires_at
                if expiry and (c.expires_at is None or datetime.fromisoformat(c.expires_at) > datetime.fromisoformat(expiry)):
                    c = c.model_copy(update={'expires_at': expiry})
        return c

    def _remember(self, c, *, automatic=False):
        c = self._inherit_parent_limits(c)
        conflict = self._execute(f'SELECT * FROM {self._items_table} WHERE project IS ? AND kind=? AND slot=? AND status=? ORDER BY id LIMIT 1',
                                    (c.project, c.kind.value, c.slot, 'active')).fetchone() if c.slot else None
        if conflict and c.correction and (c.relationship is not None or self._item_record(conflict).candidate.content != c.content):
            return self._replace(self._item_record(conflict), c)
        duplicate = self._execute(f'SELECT * FROM {self._items_table} WHERE digest=? AND project IS ? AND kind=? AND sensitivity=? AND status IN (?,?) ORDER BY id LIMIT 1',
            (self._digest(c), c.project, c.kind.value, c.sensitivity.value, 'active', 'candidate')).fetchone()
        if duplicate:
            item = self._item_record(duplicate)
            if c.source not in item.sources:
                if len(item.sources) >= 100:
                    raise MistError(ErrorCode.MEMORY_INVALID)
                # Shortening a source deadline invalidates all existing derivatives,
                # just as correction does; do not silently keep their older lifetime.
                previous_expiry = item.candidate.expires_at
                if c.expires_at and (previous_expiry is None or
                        datetime.fromisoformat(c.expires_at) < datetime.fromisoformat(previous_expiry)):
                    self._archive_children(item.id)
                item = item.model_copy(update={'candidate': c, 'revision': item.revision + 1, 'sources': (*item.sources, c.source), 'updated_at': now()})
                self._save(item)
                self._event('deduplicate', item)
            return item
        conflict = self._execute(f'SELECT * FROM {self._items_table} WHERE project IS ? AND kind=? AND slot=? AND status=? ORDER BY id LIMIT 1',
                                    (c.project, c.kind.value, c.slot, 'active')).fetchone() if c.slot else None
        if conflict and c.correction:
            return self._replace(self._item_record(conflict), c)
        status = MemoryStatus.CANDIDATE if conflict or c.source.origin == 'model' else MemoryStatus.ACTIVE
        stamp = now()
        item = MemoryItem(candidate=c, sources=(c.source,), status=status, created_at=stamp, updated_at=stamp)
        self._save(item)
        self._event('automatic_candidate' if automatic else 'remember', item)
        return item

    def prepare_summary(self, item_ids, content, source, project=None):
        try:
            ids = tuple(UUID(str(key)) for key in item_ids)
            if not 2 <= len(ids) <= 8 or len(set(ids)) != len(ids) or source.origin != 'user':
                raise ValueError('Invalid summary sources')
            c = self._candidate(MemoryCandidate(content=content, source=source,
                                state=EpistemicState.INFERRED, project=project, parents=ids))
        except (ValueError, TypeError, AttributeError):
            raise MistError(ErrorCode.MEMORY_INVALID) from None
        with self.transaction():
            parents = [self._summary_parent(key, project) for key in ids]
            proposal = SummaryProposal(namespace=UUID(self.namespace), project=project, content=c.content,
                references=tuple(SummaryReference(id=item.id, revision=item.revision,
                    sha256=hashlib.sha256(item.model_dump_json().encode()).hexdigest()) for item in parents))
            self._event('summary_preview')
            return proposal

    def _summary_parent(self, key, project):
        item = self._get(key, project)
        cutoff = datetime.fromisoformat(now())
        if (item.candidate.project != project or any(
                not self._current_source(source, cutoff) or (source.candidate.relationship is not None or source.candidate.preference is not None) for source in self._lineage(item, project))):
            raise MistError(ErrorCode.MEMORY_INVALID)
        return item

    def _summary_sources(self, proposal, project):
        if str(proposal.namespace) != self.namespace or proposal.project != project:
            raise MistError(ErrorCode.MEMORY_INVALID)
        parents = tuple(self._summary_parent(ref.id, project) for ref in proposal.references)
        for ref, item in zip(proposal.references, parents):
            if ref.revision != item.revision or ref.sha256 != hashlib.sha256(item.model_dump_json().encode()).hexdigest():
                raise MistError(ErrorCode.MEMORY_INVALID)
        return parents

    def inspect_summary(self, proposal, project=None):
        try:
            proposal = SummaryProposal.model_validate_json(proposal.model_dump_json())
        except (ValueError, AttributeError):
            raise MistError(ErrorCode.MEMORY_INVALID) from None
        with self.transaction():
            parents = self._summary_sources(proposal, project)
            self._event('summary_inspect')
            return parents

    def apply_summary(self, proposal, source, project=None):
        try:
            proposal = SummaryProposal.model_validate_json(proposal.model_dump_json())
            if source.origin != 'user':
                raise ValueError('Explicit user source required')
            c = self._candidate(MemoryCandidate(content=proposal.content, source=source,
                state=EpistemicState.INFERRED, project=project,
                parents=tuple(ref.id for ref in proposal.references)))
        except (ValueError, AttributeError):
            raise MistError(ErrorCode.MEMORY_INVALID) from None
        with self.transaction():
            parents = self._summary_sources(proposal, project)
            if any(item.candidate.state is EpistemicState.HYPOTHESIS for item in parents):
                c = c.model_copy(update={'state': EpistemicState.HYPOTHESIS})
            item = self._remember(c)
            self._event('summary_apply', item)
            return item

    def _descendants(self, item_id):
        return {row[0] for row in self._execute(f'WITH RECURSIVE children(id) AS (SELECT child FROM {self._relations_table} WHERE parent=? UNION SELECT r.child FROM {self._relations_table} r JOIN children c ON r.parent=c.id) SELECT id FROM children', (str(item_id),))}

    def _archive_children(self, item_id):
        self._archive_items(self._descendants(item_id))

    def _archive_items(self, item_ids):
        for child_id in item_ids:
            row = self._execute(f'SELECT * FROM {self._items_table} WHERE id=?', (child_id,)).fetchone()
            if row:
                item = self._item_record(row)
                self._save(item.model_copy(update={'revision': item.revision + 1, 'status': MemoryStatus.ARCHIVED, 'updated_at': now()}))

    def _replace(self, item, candidate):
        # Ordinary corrections retain provenance. A relational confirmation is
        # an explicit new attribution to its selected consent, not a summary of
        # the old consent. Its typed reference and parent must change together.
        parents = (candidate.parents if candidate.relationship is not None
                   and candidate.relationship.field=='confirmation' else item.candidate.parents)
        candidate = self._inherit_parent_limits(
            self._candidate(candidate.model_copy(update={'parents': parents})))
        # Old content remains versioned until explicit deletion; never current in FTS.
        self._mark_superseded(item)
        self._archive_children(item.id)
        sensitivity = (Sensitivity.LOCAL_ONLY if Sensitivity.LOCAL_ONLY in
                       (candidate.sensitivity, item.candidate.sensitivity) else Sensitivity.EXTERNAL_ALLOWED)
        candidate = candidate.model_copy(update={'sensitivity': sensitivity, 'parents': parents})
        changed = item.model_copy(update={'candidate': candidate, 'sources': (candidate.source,), 'revision': item.revision + 1,
                                        'status': MemoryStatus.ACTIVE, 'updated_at': now()})
        self._save(changed)
        self._event('replace', changed)
        if candidate.relationship is not None:
            # An explicit correction resolves pending alternatives in this same
            # relational field, preserving their audit history and derivatives.
            pending = self._execute(f'SELECT id FROM {self._items_table} WHERE project IS ? AND slot=? AND status=?',
                (candidate.project, candidate.slot, 'candidate')).fetchall()
            for row in pending:
                self._archive_children(row['id'])
                self._archive_items((row['id'],))
            if pending:self._event('relationship_conflict_resolved', changed)
        return changed

    def replace(self, item_id, candidate, project=None):
        c = self._candidate(candidate)
        with self.transaction():
            item = self._get(item_id, project)
            if (c.kind, c.project, c.slot) != (item.candidate.kind, item.candidate.project, item.candidate.slot):
                raise MistError(ErrorCode.MEMORY_INVALID)
            if c.source.origin != 'user':
                raise MistError(ErrorCode.MEMORY_INVALID)
            return self._replace(item, c)

    def accept(self, item_id, project=None):
        with self.transaction():
            item = self._get(item_id, project)
            if item.status is not MemoryStatus.CANDIDATE or item.candidate.source.origin != 'user':
                raise MistError(ErrorCode.MEMORY_INVALID)
            c = item.candidate
            other = self._execute(f'SELECT id FROM {self._items_table} WHERE project IS ? AND slot=? AND status=?', (c.project, c.slot, 'active')).fetchone() if c.slot else None
            if other:
                replaced = self._replace(self._get(other[0], project), c)
                self._drop_search(item.id)
                self._save(item.model_copy(update={'status': MemoryStatus.ARCHIVED, 'revision': item.revision + 1, 'updated_at': now()}))
                return replaced
            changed = item.model_copy(update={'status': MemoryStatus.ACTIVE, 'revision': item.revision + 1, 'updated_at': now()})
            self._save(changed)
            self._event('accept', changed)
            return changed

    def archive(self, item_id, project=None):
        with self.transaction():
            item = self._get(item_id, project)
            self._archive_children(item.id)
            self._save(item.model_copy(update={'revision': item.revision + 1, 'status': MemoryStatus.ARCHIVED, 'updated_at': now()}))
            self._event('archive', item)

    def restrict_local(self, item_id, project=None):
        with self.transaction():
            item = self._get(item_id, project)
            for key in (str(item.id), *self._descendants(item.id)):
                row = self._execute(f'SELECT * FROM {self._items_table} WHERE id=?', (key,)).fetchone()
                if row:
                    value = self._item_record(row)
                    self._save(value.model_copy(update={'candidate': value.candidate.model_copy(update={'sensitivity': Sensitivity.LOCAL_ONLY}),
                                                       'revision': value.revision + 1, 'updated_at': now()}))
            self._event('restrict_local', item)

    def allow_external(self, item_id, project=None):
        with self.transaction():
            item = self._get(item_id, project)
            if any(self._get(parent, project).candidate.sensitivity is Sensitivity.LOCAL_ONLY for parent in item.candidate.parents):
                raise MistError(ErrorCode.MEMORY_INVALID)
            changed = item.model_copy(update={'candidate': item.candidate.model_copy(update={'sensitivity': Sensitivity.EXTERNAL_ALLOWED}),
                                            'revision': item.revision + 1, 'updated_at': now()})
            self._save(changed)
            self._event('allow_external', changed)

    def delete(self, item_id, project=None):
        with self.transaction():
            return self._delete(item_id,project)

    def _delete(self, item_id, project=None):
        item = self._get(item_id, project)
        ids = {str(item.id), *self._descendants(item.id)}
        for key in ids:
            self._execute('INSERT OR IGNORE INTO registry.deleted VALUES(?,?)', (key, now()))
            self._execute('DELETE FROM search WHERE id=?', (key,))
            self._execute(f'DELETE FROM {self._versions_table} WHERE id=?', (key,))
            self._execute(f'DELETE FROM {self._items_table} WHERE id=?', (key,))
            self._execute(f'DELETE FROM {self._relations_table} WHERE parent=? OR child=?', (key, key))
            self._execute('DELETE FROM registry.heads WHERE id=?', (key,))
        self._event('delete', item)
        return len(ids)

    @property
    def database_path(self):
        """Existing operational journal shares this owning database."""
        return self.directory / 'memory.sqlite3'

    def revision_fingerprint(self):
        """Stable legacy fingerprint, exposed without leaking SQL to consumers."""
        with self._lock:
            rows = self._execute(f'SELECT id,revision,status,digest FROM {self._items_table} ORDER BY id').fetchall()
            return hashlib.sha256(json.dumps([tuple(row) for row in rows]).encode()).hexdigest()

    def legacy_style_conflicts(self, value, project=None, *, cutoff):
        """Timestamps only: existing precedence over legacy style declarations."""
        with self.transaction():
            rows=self._execute(f"SELECT * FROM {self._items_table} WHERE kind='preference' AND slot='communication.style' AND status='active' AND (project IS NULL OR project=?) ORDER BY id LIMIT 65",(project,)).fetchall()
            items=tuple(self._item_record(row) for row in rows)
            return tuple(item.candidate.source.timestamp for item in items
                         if item.candidate.style is not None and item.candidate.style.value!=value
                         and self._current_source(item,cutoff))

    def delete_roots(self, item_ids, project=None):
        """Delete a selected set and its descendants in the same transaction."""
        with self.transaction():
            selected=tuple(self._get(key,project) for key in item_ids)
            ids={item.id for item in selected}
            return sum(self._delete(item.id,project) for item in selected
                       if not ids.intersection(item.candidate.parents))

    def list_items(self, project=None, *, limit=100):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise MistError(ErrorCode.MEMORY_INVALID)
        with self.transaction():
            rows = self._execute(f'SELECT * FROM {self._items_table} WHERE project IS NULL OR project=? ORDER BY id LIMIT ?', (project, limit))
            items = tuple(self._item_record(row) for row in rows)
            self._event('list')
            return items

    def items_by_source(self, message_id, project=None, *, limit=256):
        """Bounded owning read-model lookup, shared by native and legacy stores.

        Origin links are lookup data, not authorization. Returned records still
        pass the normal per-item scope/provenance validation. Overflow fails
        before a caller can claim a complete invalidation.
        """
        try:key=str(UUID(str(message_id)))
        except (ValueError,TypeError,AttributeError):raise MistError(ErrorCode.MEMORY_INVALID) from None
        if type(limit) is not int or not 1<=limit<=1000:raise MistError(ErrorCode.MEMORY_INVALID)
        with self.transaction():
            rows=self._execute(f"SELECT * FROM {self._items_table} WHERE (project IS NULL OR project=?) AND json_extract(data,'$.candidate.source.message_id')=? ORDER BY id LIMIT ?",(project,key,limit+1)).fetchall()
            if len(rows)>limit:raise MistError(ErrorCode.MEMORY_INVALID)
            return tuple(self._item_record(row) for row in rows)

    def retrieve(self, query, project=None, *, external=False, settings=None, destination='nvidia-integrate'):
        settings = settings or MemorySettings()
        try:
            settings = MemorySettings.model_validate_json(settings.model_dump_json())
            if not isinstance(query, str) or len(query) > 16000 or type(external) is not bool:
                raise ValueError('Invalid retrieval')
        except (ValueError, AttributeError):
            raise MistError(ErrorCode.MEMORY_INVALID) from None
        stopwords = {'a', 'o', 'as', 'os', 'e', 'é', 'de', 'do', 'da', 'dos', 'das', 'em', 'no', 'na',
                     'um', 'uma', 'eu', 'meu', 'minha', 'qual', 'quais', 'que', 'como', 'para', 'por', 'foi'}
        tokens = list(dict.fromkeys(token.casefold() for token in re.findall(r'[^\W_]+', query, re.UNICODE)
                                   if token.casefold() not in stopwords))[:16]
        expression = ' OR '.join('"' + token[:48] + '"' for token in tokens)
        with self.transaction():
            filters = "i.status='active' AND (i.project IS NULL OR i.project=?) AND (i.expires IS NULL OR i.expires>?) AND (?=0 OR i.sensitivity='external_allowed')"
            cutoff = datetime.fromisoformat(now())
            args = (project, cutoff.timestamp(), int(external))
            preferences = list(self._execute(f'SELECT i.* FROM {self._items_table} i WHERE ' + filters + " AND i.slot='communication.style' ORDER BY (i.project IS NULL),i.id", args))
            rows = list(self._execute(f'SELECT i.* FROM search JOIN {self._items_table} i ON i.id=search.id WHERE search MATCH ? AND ' + filters + ' ORDER BY bm25(search),i.id LIMIT 200', (expression, *args))) if expression else []
            selected, seen, lineage_cache = [], set(), {}
            for row in (*preferences, *rows):
                item = self._item_record(row)
                # Relational scope is resolved only by the dedicated typed view.
                if item.candidate.relationship is not None or item.candidate.preference is not None:continue
                if not self._disclosure_allowed(item,external=external,cutoff=cutoff,destination=destination):continue
                if any(not self._current_source(source, cutoff, external) or (source.candidate.relationship is not None or source.candidate.preference is not None)
                       for source in self._lineage(item, project, lineage_cache)):
                    continue
                if item.id in seen:
                    continue
                seen.add(item.id)
                candidate = (*selected, item)
                if len(render_items(candidate)) <= settings.max_chars:
                    selected.append(item)
                if len(selected) >= settings.max_items:
                    break
            self._event('retrieve')
            return tuple(selected)

    def preference_items(self, owner, session_id, project=None, *, task=None, external=False, cutoff=None, destination='nvidia-integrate'):
        """Selective typed view using the existing lookup index and lineage."""
        from mist.schemas import PreferenceRecord
        from uuid import UUID
        from typing import get_args
        from mist.schemas import TaskKind, PreferenceDimension
        cutoff=cutoff or datetime.fromisoformat(now())
        tasks=(None,*get_args(TaskKind)) if task is None else (None,task)
        slots=[PreferenceRecord.slot_for(owner,scope,category,dimension,session_id)
               for scope in ('session','profile') for category in tasks for dimension in get_args(PreferenceDimension)]
        with self.transaction():
            rows=list(self._execute(f"SELECT * FROM {self._items_table} WHERE kind='preference' AND slot IN ("+','.join('?' for _ in slots)+") AND (project IS NULL OR project=?) AND status IN ('active','candidate') ORDER BY id LIMIT 65",(*slots,project)))
            if len(rows)>64:raise MistError(ErrorCode.MEMORY_INVALID)
            result=[];cache={}
            for row in rows:
                item=self._item_record(row);c=item.candidate;r=c.preference
                if r is None or r.owner!=owner:raise MistError(ErrorCode.MEMORY_INVALID)
                if r.scope=='session' and c.source.session_id!=session_id:continue
                if external and c.sensitivity is Sensitivity.LOCAL_ONLY:continue
                if not self._disclosure_allowed(item,external=external,cutoff=cutoff,destination=destination):continue
                if any(not self._current_source(parent,cutoff,external) for parent in self._lineage(item,project,cache) if parent.id!=item.id):continue
                result.append(item)
            return tuple(result)

    def learn_preference(self, candidate, *, expected=None, cutoff=None, offer=False, supersedes_after=None):
        """Atomic evidence merge/CAS over items, versions and audit; no new tables."""
        c=self._candidate(candidate);r=c.preference
        if r is None:raise MistError(ErrorCode.MEMORY_INVALID)
        cutoff=cutoff or datetime.fromisoformat(now())
        with self.transaction():
            rows=list(self._execute(f"SELECT * FROM {self._items_table} WHERE project IS ? AND slot=? AND status IN ('active','candidate') ORDER BY id LIMIT 65",(c.project,c.slot)))
            if len(rows)>64:raise MistError(ErrorCode.MEMORY_INVALID)
            items=[self._item_record(row) for row in rows]
            declared=c.state is EpistemicState.DECLARED
            if not declared:
                existing=next((i for i in items if i.status is MemoryStatus.ACTIVE and i.candidate.state is EpistemicState.DECLARED
                    and i.candidate.preference.value==r.value and (i.candidate.expires_at is None or datetime.fromisoformat(i.candidate.expires_at)>cutoff)),None)
                if existing is not None:return existing,False
            if expected is not None:
                target=self._get(expected[0],c.project)
                if target.revision!=expected[1] or target.candidate.slot!=c.slot or target not in items:
                    raise MistError(ErrorCode.MEMORY_INVALID)
            else:
                target=next((i for i in items if i.status is MemoryStatus.ACTIVE),None) if declared else None
                target=target or next((i for i in items if i.candidate.preference.value==r.value and i.status is MemoryStatus.CANDIDATE),None)
            expired=target is not None and target.candidate.expires_at is not None and datetime.fromisoformat(target.candidate.expires_at)<=cutoff
            observations=() if target is None or expired else target.candidate.preference.observations
            merged={o.independence_key():o for o in observations}
            novel=[o for o in r.observations if o.independence_key() not in merged]
            changed_value=target is not None and (target.candidate.preference.value!=r.value or declared and target.candidate.state is not EpistemicState.DECLARED)
            forced=declared and target is not None and (c.correction or supersedes_after is not None and target.candidate.source.timestamp<supersedes_after)
            if len(merged)>=16 and novel and not declared:return target,False
            if target is not None and not expired and not novel and not changed_value and not forced and not offer:return target,False
            for o in r.observations:
                if o.independence_key() not in merged and len(merged)>=16:
                    oldest=min(merged,key=lambda k:merged[k].timestamp);merged.pop(oldest)
                merged[o.independence_key()]=o
            if not novel and not changed_value and not forced and not expired and not offer:return target,False
            supporting=[o for o in merged.values() if o.value==r.value]
            corroborated=(len({o.task for o in supporting if o.task!='unknown'})>=2
                          and any(o.kind=='feedback' for o in supporting))
            state=EpistemicState.DECLARED if declared else EpistemicState.INFERRED if corroborated else EpistemicState.HYPOTHESIS
            revision=target.revision+1 if target else 1
            review=target.candidate.preference.review_revision if target and not expired else None
            if offer and state is EpistemicState.INFERRED and review is None:review=revision
            r=r.model_copy(update={'observations':tuple(merged.values()),'review_revision':review})
            expiry=c.expires_at if declared or target is None or expired else target.candidate.expires_at
            c=self._candidate(c.model_copy(update={'preference':r,'state':state,'expires_at':expiry,
                'sensitivity':Sensitivity.LOCAL_ONLY}))
            if target:
                self._archive_children(target.id)
                self._mark_superseded(target)
                item=target.model_copy(update={'candidate':c,'sources':(c.source,),'revision':revision,'updated_at':now(),
                    'status':MemoryStatus.ACTIVE if declared else MemoryStatus.CANDIDATE})
            else:
                stamp=now();item=MemoryItem(candidate=c,sources=(c.source,),created_at=stamp,updated_at=stamp,
                    status=MemoryStatus.ACTIVE if declared else MemoryStatus.CANDIDATE)
            if declared:
                for other in items:
                    if other.id!=item.id:self._archive_children(other.id);self._archive_items((str(other.id),))
            self._save(item);self._event('preference_declare' if declared else 'preference_observe',item)
            return item,True

    def relationship_items(self, owner, session_id, project=None, *, external=False, cutoff=None, destination='nvidia-integrate'):
        """Bounded view over existing items/versions/lineage; no new storage."""
        from mist.schemas import RelationshipRecord
        from uuid import UUID
        cutoff=cutoff or datetime.fromisoformat(now())
        if cutoff.tzinfo is None or type(external) is not bool:raise MistError(ErrorCode.MEMORY_INVALID)
        fields={'familiarity':'reserved','formality':'formal','address':'neutral','objectivity':'focused','approach':'direct','confirmation':'accepted'}
        slots=[]
        for scope in ('session','profile'):
            for field,value in fields.items():
                record=RelationshipRecord(owner=owner,scope=scope,field=field,value=value,
                    reference=UUID(int=0) if field=='confirmation' else None,
                    reference_revision=1 if field=='confirmation' else None)
                slots.append(record.slot(session_id))
        with self.transaction():
            rows=list(self._execute(f"SELECT * FROM {self._items_table} WHERE kind='preference' AND slot IN ("+','.join('?' for _ in slots)+") AND (project IS NULL OR project=?) AND status IN ('active','candidate') ORDER BY id LIMIT 65",(*slots,project)))
            if len(rows)>64:raise MistError(ErrorCode.MEMORY_INVALID)
            result=[];cache={}
            for row in rows:
                item=self._item_record(row);record=item.candidate.relationship
                if record is None or record.owner!=owner:raise MistError(ErrorCode.MEMORY_INVALID)
                if record.scope=='session' and item.candidate.source.session_id!=session_id:continue
                if external and item.candidate.sensitivity is Sensitivity.LOCAL_ONLY:continue
                if not self._disclosure_allowed(item,external=external,cutoff=cutoff,destination=destination):continue
                ancestors=tuple(parent for parent in self._lineage(item,project,cache) if parent.id!=item.id)
                # A profile acknowledgement of a session consent keeps its exact
                # provenance; it cannot become effective in another session.
                if any(parent.candidate.relationship is not None
                       and parent.candidate.relationship.scope=='session'
                       and parent.candidate.source.session_id!=session_id for parent in ancestors):continue
                if any(not self._current_source(parent,cutoff,external) for parent in ancestors):continue
                result.append(item)
            return tuple(result)

    def snapshot(self, path):
        path = Path(path)
        created_identity = None
        try:
            with self.transaction():
                items = tuple(self._item_record(row) for row in self._execute(f'SELECT * FROM {self._items_table} ORDER BY id'))
                versions = tuple(MemoryItem.model_validate_json(row[0]) for row in self._execute(f'SELECT data FROM {self._versions_table} ORDER BY id,revision'))
                snapshot = MemorySnapshot(schema_version=1, namespace=UUID(self.namespace), items=items, versions=versions)
                payload = (snapshot.model_dump_json(indent=2) + '\n').encode('utf-8')
                if len(payload) > 20_000_000:
                    raise MistError(ErrorCode.MEMORY_INVALID)
                # Do not create private content if the audit insert is unavailable.
                self._event('snapshot')
                fd = private_file(path, new=True)
                with os.fdopen(fd, 'wb') as stream:
                    info = os.fstat(stream.fileno())
                    created_identity = (info.st_dev, info.st_ino)
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
        except BaseException:
            if created_identity is not None:
                try:
                    info = path.stat(follow_symlinks=False)
                    if (info.st_dev, info.st_ino) == created_identity:
                        path.unlink()
                except OSError:
                    pass  # Do not replace the original error or delete a substituted file.
            raise

    def restore(self, path):
        # JSON is validated data; never execute schemas or SQL from a backup file.
        try:
            path = Path(path)
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(path, flags), 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 20_000_000:
                    raise ValueError('Unsafe snapshot')
                payload = stream.read(20_000_001)
            if len(payload) > 20_000_000:
                raise ValueError('Snapshot grew beyond the limit')
            strict_json(payload.decode("utf-8"))
            snapshot = MemorySnapshot.model_validate_json(payload)
            if str(snapshot.namespace) != self.namespace or len({item.id for item in snapshot.items}) != len(snapshot.items):
                raise ValueError('Wrong namespace or duplicate items')
            for item in (*snapshot.items, *snapshot.versions):
                self._candidate(item.candidate)
        except (OSError, ValueError, RecursionError, MistError):
            raise MistError(ErrorCode.MEMORY_INVALID) from None
        with self.transaction():
            deleted = {row[0] for row in self._execute('SELECT id FROM registry.deleted')}
            heads = {row[0]: (row[1], row[2]) for row in self._execute('SELECT id,revision,status FROM registry.heads')}
            eligible = {str(item.id): item for item in snapshot.items if str(item.id) not in deleted
                        and item.revision >= heads.get(str(item.id), (0, 'active'))[0]}
            changed = True
            while changed:
                changed = False
                for key, item in tuple(eligible.items()):
                    if any(str(parent) not in eligible and self._execute(f'SELECT 1 FROM {self._items_table} WHERE id=?', (str(parent),)).fetchone() is None for parent in item.candidate.parents):
                        del eligible[key]
                        changed = True
            planned, replaced = {}, set()
            for key, item in eligible.items():
                current = self._execute(f'SELECT * FROM {self._items_table} WHERE id=?', (key,)).fetchone()
                if current:
                    live = self._item_record(current)
                    if frozenset(live.candidate.parents) != frozenset(item.candidate.parents):
                        raise MistError(ErrorCode.MEMORY_INVALID)
                    if live.revision >= item.revision:
                        continue
                if key in heads and item.revision == heads[key][0]:
                    item = item.model_copy(update={'status': MemoryStatus(heads[key][1])})
                # Restoring data never grants fresh permission to send it externally.
                item = item.model_copy(update={'candidate': item.candidate.model_copy(update={'sensitivity': Sensitivity.LOCAL_ONLY})})
                planned[key] = item
                if current:
                    replaced.add(key)
            # Replacing a live source invalidates surviving old derivatives.
            # Incoming newer derivatives are applied from the same snapshot;
            # decide the whole batch first so JSON order cannot archive them.
            stale = set()
            for key in replaced:
                stale.update(self._descendants(key))
            self._archive_items(stale - planned.keys())
            for key, item in planned.items():
                self._save(item)
            for item in snapshot.versions:
                if str(item.id) in planned and item.revision <= planned[str(item.id)].revision:
                    self._execute(f'INSERT OR IGNORE INTO {self._versions_table} VALUES(?,?,?)', (str(item.id), item.revision, item.model_dump_json()))
            # Validate the merged graph, not just the incoming partial file.
            # This stays inside the transaction: any rejected merge rolls back
            # records, provenance, versions and registry watermarks together.
            merged = tuple(self._item_record(row) for row in self._execute(f'SELECT * FROM {self._items_table}'))
            try:
                _validate_provenance(merged, allow_missing=False)
            except ValueError:
                raise MistError(ErrorCode.MEMORY_INVALID) from None
            self._event('restore')
            return len(planned)
