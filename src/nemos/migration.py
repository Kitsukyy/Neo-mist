"""Administrative import of an observed snapshot into a new empty authority.

No replayed assertion about historical actors or missing source revisions. The
host validates its source format and supplies explicit records and grants.
"""
from datetime import datetime
from uuid import UUID
from typing import Literal
from pydantic import AwareDatetime,Field,model_validator,field_validator
from nemos.models import Model,MemoryRecord,AccessGrant,Operation,Revision
from nemos.contracts import ErrorCode,NemosError
from nemos.storage import _admin_allows

class ImportedHistory(Model):
    records: tuple[MemoryRecord,...] = Field(min_length=1,max_length=100000)
    @model_validator(mode='after')
    def contiguous(self):
        head=self.records[-1]
        identity=lambda r:(r.namespace,r.id,r.scope,r.kind,r.temporal.recorded_at)
        if any(identity(r)!=identity(head) or r.schema_version!=3 for r in self.records):raise ValueError('incompatible imported history')
        if head.revision!=len(self.records) or any(r.revision!=i for i,r in enumerate(self.records,1)):raise ValueError('history gap')
        if any(a.temporal.updated_at>b.temporal.updated_at for a,b in zip(self.records,self.records[1:])):raise ValueError('history time reversal')
        return self

class UnscopedDeletion(Model):
    """Observed deletion whose original scope and last revision were not stored."""
    id: UUID
    deleted_at: AwareDatetime

class ImportedAuditEvent(Model):
    """Legacy metadata only. Original actor/scope were not stored."""
    id: UUID
    operation: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$')
    at: AwareDatetime
    record_id: UUID | None = None
    revision: int | None = Field(default=None,ge=1,strict=True)
    @model_validator(mode='after')
    def paired(self):
        if (self.record_id is None)!=(self.revision is None):raise ValueError('incomplete audit reference')
        return self

class SnapshotImport(Model):
    format_version: Literal[1] = 1
    namespace: UUID
    source_namespace: UUID
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
    actor: UUID
    imported_at: AwareDatetime
    histories: tuple[ImportedHistory,...] = Field(max_length=10000)
    exclusions: tuple[UnscopedDeletion,...] = Field(default=(),max_length=100000)
    audit: tuple[ImportedAuditEvent,...] = Field(default=(),max_length=1000000)
    grants: tuple[AccessGrant,...] = Field(default=(),max_length=10000)
    @field_validator('format_version',mode='before')
    @classmethod
    def strict_version(cls,value):
        if type(value) is not int or value!=1:raise ValueError('unsupported import version')
        return value
    @model_validator(mode='after')
    def disjoint(self):
        if sum(len(h.records) for h in self.histories)>100000:raise ValueError('import revision capacity')
        heads=[history.records[-1] for history in self.histories]
        ids=[r.id for r in heads];deleted=[e.id for e in self.exclusions]
        if len(set(ids))!=len(ids) or len(set(deleted))!=len(deleted) or set(ids)&set(deleted):raise ValueError('duplicate or deleted record')
        if any(r.namespace!=self.namespace or r.temporal.updated_at>self.imported_at for h in self.histories for r in h.records):raise ValueError('incompatible snapshot')
        if any(e.deleted_at>self.imported_at for e in self.exclusions):raise ValueError('deletion after import')
        if len({e.id for e in self.audit})!=len(self.audit) or any(e.at>self.imported_at for e in self.audit):raise ValueError('invalid audit history')
        if any(g.actor!=self.actor for g in self.grants) or len({g.scope for g in self.grants})!=len(self.grants):raise ValueError('incompatible grants')
        return self

class SnapshotImporter:
    def __init__(self,store):self.store=store
    def apply(self,batch: SnapshotImport):
        batch=SnapshotImport.model_validate_json(batch.model_dump_json());store=self.store
        if not _admin_allows(store._admin,'import'):raise NemosError(ErrorCode.SCOPE_DENIED)
        if batch.namespace!=store.namespace:raise NemosError(ErrorCode.INVALID_INPUT)
        grants={g.scope:g for g in batch.grants}
        with store._transaction() as db:
            for table in ('records','registry.heads','registry.deleted','migration_imports','governance_events','attempts','graph_entities'):
                if db.execute('SELECT 1 FROM '+table+' LIMIT 1').fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
            heads={h.records[-1].id:h.records[-1] for h in batch.histories}
            revisions={(r.id,r.revision):r for h in batch.histories for r in h.records}
            for history in batch.histories:
                head=history.records[-1];grant=grants.get(head.scope)
                if grant is None:raise NemosError(ErrorCode.SCOPE_DENIED)
                for operation in (Operation.CREATE,Operation.GOVERN):store._allowed(grant,head.scope,operation)
                for record in history.records:
                    for relation in record.relations:
                        ref=relation.target
                        target=heads.get(ref.id) if ref.revision is None else revisions.get((ref.id,ref.revision))
                        if target is None or target.namespace!=ref.namespace or target.scope!=ref.scope:raise NemosError(ErrorCode.REFERENTIAL_CONFLICT)
                        store._allowed(grant,ref.scope,Operation.READ)
                # Insert only canonical head placeholders, within this transaction,
                # so all IDs exist before FK-constrained dependency rows are built.
                db.execute('INSERT INTO records VALUES(?,?,?,?)',(str(head.id),head.revision,store._scope(head.scope),head.model_dump_json()))
            for history in batch.histories:
                head=history.records[-1];grant=grants[head.scope]
                for record in history.records:
                    store._save(db,record)
                    if record.revision>1:
                        metadata=Revision(record=record.ref(),previous_revision=record.revision-1,actor=batch.actor,
                            at=record.temporal.updated_at,reason='legacy_snapshot_import; source_actor_unknown',
                            imported_at=batch.imported_at,source_actor_known=False)
                        db.execute('INSERT INTO revision_meta VALUES(?,?,?)',(str(record.id),record.revision,metadata.model_dump_json()))
                store._event(db,'snapshot_import',head,grant,batch.imported_at)
            for deleted in batch.exclusions:
                db.execute('INSERT INTO registry.deleted VALUES(?,NULL,?,NULL)',(str(deleted.id),deleted.deleted_at.isoformat()))
            for event in batch.audit:
                db.execute('INSERT INTO events VALUES(?,?,?,?,NULL,NULL,?)',(str(event.id),event.operation,str(event.record_id) if event.record_id else None,event.revision,event.at.isoformat()))
            db.execute('INSERT INTO migration_imports VALUES(?,?,?,?,?,?)',(batch.fingerprint,str(batch.source_namespace),str(batch.actor),batch.imported_at.isoformat(),len(heads),len(batch.exclusions)))
            # Even an audit-only import changes recoverable state without heads.
            db.execute('UPDATE registry.operational SET revision=revision+1')
            # Logical integrity includes history, cycles, FTS, evidence catalog,
            # privacy and live-parent validity; any error rolls back the batch.
            try:store._verify_logical()
            except (ValueError,NemosError):raise NemosError(ErrorCode.INVALID_INPUT) from None
        return tuple(record.ref() for record in heads.values())
