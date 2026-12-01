"""Private identity revisions, separate from conversations and learned memory.

The SQLite transaction commits the revision and its structural audit together.
No model tool is registered here. Filesystem ownership is the local trust
boundary, as for MemoryStore; hashes detect damage, not a hostile account owner.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
from threading import RLock

from mist.errors import ErrorCode, MistError
from mist.memory import private_file
from mist.output import strict_json
from mist.safety import OutputGuard
from mist.schemas import Constitution, IdentitySnapshot, Sensitivity

MAX_REVISIONS = 10000


def digest(snapshot):
    return hashlib.sha256(snapshot.model_dump_json().encode('utf-8')).hexdigest()


def validated(snapshot):
    try:
        result = IdentitySnapshot.model_validate_json(snapshot.model_dump_json())
        if any(pattern.search(value) for pattern in OutputGuard()._secret_patterns
               for value in (result.core.purpose, result.core.role)):
            raise ValueError('Recognized credential in identity')
        return result
    except (ValueError, TypeError, AttributeError, RecursionError, UnicodeError):
        raise MistError(ErrorCode.IDENTITY_INVALID) from None


class IdentityStore:
    def __init__(self, directory, constitution=None, *, _recovery=False):
        self.directory = Path(directory).absolute()
        self.path = self.directory / 'identity.sqlite3'
        self.marker = self.directory / 'profile'
        self._db = None
        self._lock = RLock()
        try:
            if any(p.is_symlink() for p in (self.directory, *self.directory.parents)):
                raise OSError('Symlink identity directory')
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = self.directory.stat()
            if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                raise OSError('Private identity directory required')
            existed = self.path.exists()
            if self.marker.exists() and not existed:
                raise OSError('Established identity database is missing')
            if self.marker.exists():
                self._profile()
            fd = private_file(self.path)
            try:
                info = os.fstat(fd)
                self._file_identity = (info.st_dev, info.st_ino)
            finally:
                os.close(fd)
            self._db = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True,
                                       isolation_level=None, timeout=2, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA trusted_schema=OFF')
            self._db.execute('PRAGMA journal_mode=DELETE')
            self._db.execute('PRAGMA synchronous=FULL')
            self._db.execute('PRAGMA secure_delete=ON')
            with self.transaction():
                version = self._db.execute('PRAGMA user_version').fetchone()[0]
                if version not in (0, 1):
                    raise MistError(ErrorCode.IDENTITY_INCOMPATIBLE)
                if version == 0:
                    if existed:
                        raise ValueError('Existing identity has no schema; do not reset it')
                    if self._db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                        raise ValueError('Unrecognized identity schema')
                    if _recovery:
                        raise ValueError('No identity to recover')
                    self._db.execute('CREATE TABLE revisions(revision INTEGER PRIMARY KEY,data TEXT NOT NULL,digest TEXT NOT NULL,previous TEXT NOT NULL)')
                    self._db.execute('CREATE TABLE head(id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,digest TEXT NOT NULL)')
                    self._db.execute('CREATE TABLE events(seq INTEGER PRIMARY KEY,operation TEXT NOT NULL,revision INTEGER NOT NULL,digest TEXT NOT NULL,reason TEXT NOT NULL,time TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
                    self._db.execute('CREATE TABLE quarantined(revision INTEGER PRIMARY KEY,data TEXT NOT NULL,digest TEXT NOT NULL,previous TEXT NOT NULL)')
                    self._db.execute('PRAGMA user_version=1')
                    self._append(IdentitySnapshot(constitution=constitution or Constitution()), '', 'initialize')
            self._profile()
            if self._db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('Corrupt identity database')
            if not _recovery:
                self.current()
        except BaseException as exc:
            self.close()
            if isinstance(exc, MistError):
                raise
            if isinstance(exc, (OSError, sqlite3.Error, ValueError, TypeError, UnicodeError)):
                raise MistError(ErrorCode.IDENTITY_UNAVAILABLE) from None
            raise

    def _profile(self):
        """A lost established database must not look like first initialization."""
        exists = self.marker.exists()
        fd = private_file(self.marker, new=not exists)
        try:
            if exists:
                if os.read(fd, 64) != b'MIST-IDENTITY-1\n':
                    raise OSError('Invalid identity profile marker')
            else:
                data = b'MIST-IDENTITY-1\n'
                if os.write(fd, data) != len(data):
                    raise OSError('Incomplete identity marker')
                os.fsync(fd)
                directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
                try:os.fsync(directory_fd)
                finally:os.close(directory_fd)
        finally:
            os.close(fd)

    def _check_file(self):
        info = self.path.stat(follow_symlinks=False)
        directory = self.directory.stat(follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1
                or info.st_uid != os.getuid() or (info.st_dev, info.st_ino) != self._file_identity
                or not stat.S_ISDIR(directory.st_mode) or directory.st_mode & 0o077
                or directory.st_uid != os.getuid()):
            raise OSError('Identity file replaced or no longer private')

    @contextmanager
    def transaction(self):
        with self._lock:
            try:
                self._check_file()
                if self._db is None:
                    raise OSError('Identity store closed')
                self._db.execute('BEGIN IMMEDIATE')
                yield
                self._check_file()
                self._db.execute('COMMIT')
            except BaseException as exc:
                if self._db is not None and self._db.in_transaction:
                    self._db.execute('ROLLBACK')
                if isinstance(exc, (OSError, sqlite3.Error, ValueError, TypeError, UnicodeError, RecursionError)):
                    raise MistError(ErrorCode.IDENTITY_UNAVAILABLE) from None
                raise

    def _rows(self, until=None):
        return self._db.execute('SELECT * FROM revisions WHERE (? IS NULL OR revision<=?) ORDER BY revision LIMIT ?',
                                (until, until, MAX_REVISIONS + 1)).fetchall()

    def _chain(self, until=None):
        rows = self._rows(until)
        if not rows or len(rows) > MAX_REVISIONS:
            raise ValueError('Empty or oversized identity history')
        previous = ''
        snapshots = []
        for row in rows:
            raw = row['data']
            if type(raw) is not str:
                raise ValueError('Non-text revision document')
            if len(raw.encode('utf-8')) > 65536:
                raise ValueError('Oversized identity document')
            doc = strict_json(raw)
            if type(doc) is not dict or doc.get('version') != 1:
                raise MistError(ErrorCode.IDENTITY_INCOMPATIBLE)
            snapshot = validated(IdentitySnapshot.model_validate_json(raw))
            if (row['revision'] != snapshot.revision or row['previous'] != previous
                    or row['digest'] != hashlib.sha256(raw.encode('utf-8')).hexdigest()):
                raise ValueError('Identity history damaged')
            if self._db.execute("SELECT 1 FROM events WHERE revision=? AND digest=? AND operation IN ('initialize','update','rollback','recover') LIMIT 1",
                                (snapshot.revision, digest(snapshot))).fetchone() is None:
                raise ValueError('Identity revision has no committed audit record')
            previous = row['digest']
            snapshots.append(snapshot)
        return snapshots, previous

    def _current(self):
        snapshots, checksum = self._chain()
        head = self._db.execute('SELECT revision,digest FROM head WHERE id=1').fetchone()
        if head is None or tuple(head) != (snapshots[-1].revision, checksum):
            raise ValueError('Invalid identity head')
        return snapshots[-1]

    def current(self):
        with self.transaction():
            return self._current()

    def history(self):
        with self.transaction():
            self._current()
            return tuple(self._chain()[0])

    def events(self):
        with self.transaction():
            return tuple(dict(row) for row in self._db.execute("SELECT * FROM events WHERE operation NOT LIKE 'personality_%' ORDER BY seq"))

    def _event(self, operation, snapshot, reason='authorized'):
        if operation not in ('initialize', 'update', 'rollback', 'recover', 'denied') or reason not in ('authorized', 'built_in', 'authorization_denied'):
            raise ValueError('Unrecognized identity audit metadata')
        self._db.execute('INSERT INTO events(operation,revision,digest,reason) VALUES(?,?,?,?)',
                         (operation, snapshot.revision, digest(snapshot), 'built_in' if operation == 'initialize' else reason))

    def denied(self):
        with self.transaction():
            self._event('denied', self._current(), 'authorization_denied')

    def _append(self, snapshot, previous, operation):
        snapshot = validated(snapshot)
        raw = snapshot.model_dump_json()
        checksum = hashlib.sha256(raw.encode('utf-8')).hexdigest()
        self._db.execute('INSERT INTO revisions VALUES(?,?,?,?)', (snapshot.revision, raw, checksum, previous))
        self._db.execute('INSERT INTO head VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,digest=excluded.digest',
                         (snapshot.revision, checksum))
        self._event(operation, snapshot)
        return snapshot

    def _commit(self, snapshot, expected, *, operation='update'):
        snapshot = validated(snapshot)
        with self.transaction():
            current = self._current()
            if current != expected:
                raise MistError(ErrorCode.IDENTITY_CONFLICT)
            if len(self._rows()) >= MAX_REVISIONS:
                raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
            snapshot = validated(snapshot.model_copy(update={'revision': current.revision + 1}))
            return self._append(snapshot, self._chain()[1], operation)

    @classmethod
    def recover(cls, directory, revision, authorizer, execution):
        """Explicit operator recovery of a damaged tail; never a silent reset.

        Incompatible schemas and physical SQLite corruption fail closed. The
        damaged rows remain private in quarantined; previous actions stay in events.
        """
        if type(revision) is not int or revision < 1:
            raise MistError(ErrorCode.IDENTITY_INVALID)
        store = cls(directory, _recovery=True)
        try:
            with store.transaction():
                snapshots, target_digest = store._chain(revision)
                if len(snapshots) >= MAX_REVISIONS:
                    raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
                target = snapshots[-1]
                if target.revision != revision:
                    raise MistError(ErrorCode.IDENTITY_INVALID)
                observed = [tuple(row) for row in store._rows()]
                if len(observed) > MAX_REVISIONS:
                    raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
                for row in observed:
                    try:
                        document = strict_json(row[1])
                    except (ValueError, TypeError, RecursionError):
                        continue
                    if isinstance(document, dict) and type(document.get('version')) is int and document['version'] > 1:
                        raise MistError(ErrorCode.IDENTITY_INCOMPATIBLE)
            from mist.identity import identity_permission
            from mist.authorization import Authorizer
            authorizer = authorizer or Authorizer()
            try:
                authorizer.require_tool(identity_permission('identity_recover', target, target), execution)
            except MistError as exc:
                if exc.code is ErrorCode.AUTHORIZATION_DENIED:
                    with store.transaction():store._event('denied', target, 'authorization_denied')
                raise
            with store.transaction():
                # Revalidate after the human callback; concurrent changes must
                # not replace the exact revision which was shown for approval.
                fresh, _ = store._chain(revision)
                if fresh[-1] != target or observed != [tuple(row) for row in store._rows()]:
                    raise MistError(ErrorCode.IDENTITY_CONFLICT)
                maximum = max(store._db.execute('SELECT COALESCE(MAX(revision),0) FROM revisions').fetchone()[0],
                              store._db.execute('SELECT COALESCE(MAX(revision),0) FROM quarantined').fetchone()[0])
                store._db.execute('INSERT OR REPLACE INTO quarantined SELECT * FROM revisions WHERE revision>?', (revision,))
                store._db.execute('DELETE FROM revisions WHERE revision>?', (revision,))
                recovered = validated(target.model_copy(update={'revision': maximum + 1, 'sensitivity': Sensitivity.LOCAL_ONLY}))
                store._append(recovered, target_digest, 'recover')
                return recovered
        finally:
            store.close()

    def close(self):
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None
