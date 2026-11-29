"""Explicit scoped export of record history; not an all-system backup."""
from datetime import datetime,timezone
from typing import Literal
from uuid import UUID
from pydantic import AwareDatetime, Field, field_validator, model_validator
from nemos.contracts import ErrorCode,NemosError
from nemos.models import AccessGrant,MemoryRecord,Model,Operation,Revision,Scope,Tombstone
from nemos.serialization import loads


class ExportRevision(Model):
    record: MemoryRecord
    metadata: Revision | None = None
    @model_validator(mode='after')
    def matches(self):
        if (self.record.revision==1)!=(self.metadata is None):raise ValueError('missing revision metadata')
        if self.metadata is not None and self.metadata.record!=self.record.ref():raise ValueError('revision mismatch')
        return self


class ScopeExport(Model):
    schema_version: Literal[1,2,3] = 1
    namespace: UUID
    scope: Scope
    generated_at: AwareDatetime
    revisions: tuple[ExportRevision,...]
    tombstones: tuple[Tombstone,...]
    complete_for_records: bool
    # This format explicitly does not include graph, attempts, verifications, indices, consent,
    # strategy ledger, or Mist sessions, projects and identity.
    omitted: tuple[str,...] = ('graph','attempts','verifications','archive_markers','indices','consent','retention','audit','strategy','mist')
    @field_validator('schema_version',mode='before')
    @classmethod
    def strict_version(cls,value):
        if type(value) is not int or value not in (1,2,3):raise ValueError('unsupported export version')
        return value

    @model_validator(mode='after')
    def coverage(self):
        if max((x.record.schema_version for x in self.revisions),default=1)>self.schema_version:
            raise ValueError('record requires matching export version')
        if self.omitted!=('graph','attempts','verifications','archive_markers','indices','consent','retention','audit','strategy','mist'):
            raise ValueError('unsupported export coverage')
        if any(x.record.namespace!=self.namespace or x.record.scope!=self.scope for x in self.revisions):
            raise ValueError('incompatible record scope')
        if any(x.namespace!=self.namespace or x.scope!=self.scope for x in self.tombstones):
            raise ValueError('incompatible tombstone scope')
        return self


class ScopedExporter:
    LIMIT=5000
    def __init__(self,store):self.store=store
    def export(self,scope: Scope,grant: AccessGrant) -> ScopeExport:
        scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json());store=self.store
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.READ);store._allowed(grant,scope,Operation.GOVERN)
            key=store._scope(scope)
            rows=db.execute('''SELECT r.payload,m.data FROM revisions r JOIN records c ON c.id=r.id
                LEFT JOIN revision_meta m ON m.id=r.id AND m.revision=r.revision
                WHERE c.scope=? ORDER BY r.id,r.revision LIMIT ?''',(key,self.LIMIT+1)).fetchall()
            deleted=db.execute('SELECT id,at,revision FROM registry.deleted WHERE scope=? ORDER BY id LIMIT ?',
                               (key,self.LIMIT+1)).fetchall()
            complete=(len(rows)<=self.LIMIT and len(deleted)<=self.LIMIT
                      and db.execute('SELECT 1 FROM registry.deleted WHERE scope IS NULL LIMIT 1').fetchone() is None)
            try:
                revisions=tuple(ExportRevision(record=loads(row['payload']),metadata=Revision.model_validate_json(row['data']) if row['data'] else None) for row in rows[:self.LIMIT])
                tombstones=tuple(Tombstone(namespace=store.namespace,id=UUID(row['id']),scope=scope,deleted_at=datetime.fromisoformat(row['at']),last_revision=row['revision']) for row in deleted[:self.LIMIT])
            except ValueError:raise NemosError(ErrorCode.STORAGE_UNAVAILABLE) from None
            generated_at=datetime.now(timezone.utc)
            store._governance_event(db,grant,scope,'scope_export',generated_at,'records',0)
            return ScopeExport(schema_version=max((x.record.schema_version for x in revisions),default=1),namespace=store.namespace,scope=scope,generated_at=generated_at,
                               revisions=revisions,tombstones=tombstones,complete_for_records=complete)
