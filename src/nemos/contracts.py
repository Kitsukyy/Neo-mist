"""Small persistence, indexing, and recall ports; no implementations or IO."""
from enum import StrEnum
from typing import Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from nemos.models import (AccessGrant, Assertion, Evidence, MemoryRecord, Model,
                          Operation, RecordRef, Relation, Revision, Scope, Tombstone)


class ErrorCode(StrEnum):
    INVALID_INPUT = 'invalid_input'
    BUDGET_EXHAUSTED = 'budget_exhausted'
    RATE_LIMIT = 'rate_limited'
    UNSUPPORTED_VERSION = 'unsupported_version'
    SCOPE_DENIED = 'scope_denied'
    INVALID_TRANSITION = 'invalid_transition'
    REVISION_CONFLICT = 'revision_conflict'
    NOT_FOUND = 'not_found'
    STORAGE_UNAVAILABLE = 'storage_unavailable'
    ALREADY_EXISTS = 'already_exists'
    REFERENTIAL_CONFLICT = 'referential_conflict'
    BACKUP_INVALID = 'backup_invalid'


class StoreDiagnostics(Model):
    """Administrative, content-free integrity and capacity summary."""
    format_version: Literal[1] = 1
    sqlite_version: str = Field(min_length=1,max_length=64)
    schema_version: int = Field(ge=1,strict=True)
    registry_version: int = Field(ge=1,strict=True)
    checked_at: AwareDatetime
    records: int = Field(ge=0,strict=True)
    revisions: int = Field(ge=0,strict=True)
    evidence: int = Field(ge=0,strict=True)
    indexed_records: int = Field(ge=0,strict=True)
    tombstones: int = Field(ge=0,strict=True)
    graph_edges: int = Field(ge=0,strict=True)
    attempts: int = Field(ge=0,strict=True)
    verifications: int = Field(ge=0,strict=True)
    strategy_evaluations: int = Field(ge=0,strict=True)
    audit_events: int = Field(ge=0,strict=True)
    data_bytes: int = Field(ge=0,strict=True)
    registry_bytes: int = Field(ge=0,strict=True)
    integrity: Literal['ok'] = 'ok'


class NemosError(ValueError):
    def __init__(self, code: ErrorCode):
        self.code = code
        super().__init__(code.value)


def _grant(grant: AccessGrant, scope: Scope, operation: Operation) -> None:
    if not grant.allows(scope,operation):
        raise ValueError('scope or operation denied')


class CreateCommand(Model):
    record: MemoryRecord
    grant: AccessGrant

    @model_validator(mode='after')
    def initial(self):
        _grant(self.grant, self.record.scope, Operation.CREATE)
        if self.record.revision != 1: raise ValueError('initial revision must be one')
        return self


class ReadQuery(Model):
    namespace: UUID
    id: UUID
    scope: Scope
    grant: AccessGrant

    @model_validator(mode='after')
    def authorized_scope(self):
        _grant(self.grant, self.scope, Operation.READ)
        return self


class RevisionCommand(Model):
    revalidate: bool = Field(default=False,strict=True,exclude_if=lambda value:not value)
    target: RecordRef
    replacement: MemoryRecord
    grant: AccessGrant
    revision: Revision

    @model_validator(mode='after')
    def consistent(self):
        target, replacement = self.target, self.replacement
        if self.revision.imported_at is not None or not self.revision.source_actor_known:
            raise ValueError('import attribution requires administrative snapshot import')
        _grant(self.grant, target.scope, Operation.REVISE)
        if self.revalidate:_grant(self.grant,target.scope,Operation.REVALIDATE)
        if (target.namespace, target.id, target.scope) != (replacement.namespace, replacement.id, replacement.scope):
            raise ValueError('identity or scope changed')
        if replacement.revision != target.revision + 1 or self.revision.record != replacement.ref() or self.revision.previous_revision != target.revision:
            raise ValueError('revision mismatch')
        if self.revision.actor != self.grant.actor or self.revision.at != replacement.temporal.updated_at:
            raise ValueError('revision actor or timestamp mismatch')
        return self


class InvalidateCommand(Model):
    target: RecordRef
    grant: AccessGrant
    reason: str = Field(min_length=1, max_length=1000)
    at: AwareDatetime

    @model_validator(mode='after')
    def nonblank(self):
        _grant(self.grant, self.target.scope, Operation.INVALIDATE)
        if not self.reason.strip(): raise ValueError('reason required')
        return self


class DeleteCommand(Model):
    target: RecordRef
    grant: AccessGrant
    at: AwareDatetime

    @model_validator(mode='after')
    def authorized_scope(self):
        _grant(self.grant, self.target.scope, Operation.DELETE)
        return self


class AssociateCommand(Model):
    target: RecordRef
    evidence: Evidence
    grant: AccessGrant
    at: AwareDatetime | None = None

    @model_validator(mode='after')
    def scope(self):
        _grant(self.grant, self.target.scope, Operation.ASSOCIATE)
        if self.target.scope != self.evidence.scope: raise ValueError('incompatible evidence scope')
        return self


class RelateCommand(Model):
    target: RecordRef
    relation: Relation
    grant: AccessGrant
    at: AwareDatetime | None = None

    @model_validator(mode='after')
    def scope(self):
        _grant(self.grant, self.target.scope, Operation.ASSOCIATE)
        from nemos.models import relation_scope_allowed
        if not relation_scope_allowed(self.target.scope,self.relation.target.scope,self.relation.kind):raise ValueError('incompatible relation scope')
        if (self.target.namespace, self.target.id) == (self.relation.target.namespace, self.relation.target.id):
            raise ValueError('self reference')
        return self


class MutationResult(Model):
    ref: RecordRef
    revision: Revision


class DeleteResult(Model):
    tombstone: Tombstone
    # This result is an acknowledgement, not proof of physical erasure.


class RecallQuery(Model):
    scope: Scope
    grant: AccessGrant
    as_of: AwareDatetime
    text: str = Field(min_length=1, max_length=16000)
    limit: int = Field(default=5, ge=1, le=100, strict=True)

    @model_validator(mode='after')
    def authorized_scope(self):
        _grant(self.grant, self.scope, Operation.READ)
        if not self.text.strip(): raise ValueError('query is blank')
        return self


class MemoryRepository(Protocol):
    """All methods MUST authenticate grant, enforce scope, compare revision and commit atomically.

    Deletion must not resurrect old revisions; durability and deletion coverage
    are storage-specific obligations, not a guarantee of this protocol.
    """
    def create(self, command: CreateCommand) -> RecordRef: ...
    def get(self, query: ReadQuery) -> MemoryRecord: ...
    def revise(self, command: RevisionCommand) -> MutationResult: ...
    def invalidate(self, command: InvalidateCommand) -> MutationResult: ...
    def delete(self, command: DeleteCommand) -> DeleteResult: ...
    def associate(self, command: AssociateCommand) -> MutationResult: ...
    def relate(self, command: RelateCommand) -> MutationResult: ...


class RecallPort(Protocol):
    def recall(self, query: RecallQuery) -> tuple[RecordRef, ...]: ...


class IndexPort(Protocol):
    def index(self, record: MemoryRecord, grant: AccessGrant) -> None: ...
    def remove(self, ref: RecordRef, grant: AccessGrant) -> None: ...
