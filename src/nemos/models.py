"""Canonical, provider-independent NEMOS v1 data contracts.

Validation checks structure, not the truth of evidence or authorization.
"""
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, validate_default=True)


class MemoryKind(StrEnum):
    FACTUAL = 'factual'
    SEMANTIC = 'semantic'
    EPISODIC = 'episodic'
    PROCEDURAL = 'procedural'


class EpistemicState(StrEnum):
    DECLARED = 'declared'
    OBSERVED = 'observed'
    CONFIRMED = 'confirmed'
    INFERRED = 'inferred'
    HYPOTHESIS = 'hypothesis'
    CONTRADICTED = 'contradicted'
    INVALIDATED = 'invalidated'
    SUPERSEDED = 'superseded'


class Lifecycle(StrEnum):
    CANDIDATE = 'candidate'
    ACTIVE = 'active'
    ARCHIVED = 'archived'
    SUPERSEDED = 'superseded'


class Sensitivity(StrEnum):
    LOCAL_ONLY = 'local_only'
    EXTERNAL_ALLOWED = 'external_allowed'


class Origin(StrEnum):
    USER = 'user'
    APPLICATION = 'application'
    MODEL = 'model'
    TOOL = 'tool'
    DOCUMENT = 'document'


class Reliability(StrEnum):
    UNKNOWN = 'unknown'
    UNASSESSED = 'unassessed'
    ASSESSED = 'assessed'


class RelationKind(StrEnum):
    DERIVED_FROM = 'derived_from'
    SUPPORTS = 'supports'
    CONTRADICTS = 'contradicts'
    SUPERSEDES = 'supersedes'


class Operation(StrEnum):
    CREATE = 'create'
    READ = 'read'
    REVISE = 'revise'
    REVALIDATE = 'revalidate'
    INVALIDATE = 'invalidate'
    DELETE = 'delete'
    ASSOCIATE = 'associate'
    INDEX = 'index'
    GOVERN = 'govern'


Text = str


class Scope(Model):
    owner: UUID
    project: UUID | None = None
    session: UUID | None = None
    domain: UUID | None = None


def relation_scope_allowed(source: Scope, target: Scope, kind: RelationKind) -> bool:
    """Only an explicit project derivation may cite its owner's global source."""
    return source == target or (
        kind is RelationKind.DERIVED_FROM and source.owner == target.owner
        and source.project is not None and source.session is None and source.domain is None
        and target.project is None and target.session is None and target.domain is None)


class ScopeAccess(Model):
    scope: Scope
    operations: frozenset[Operation] = Field(min_length=1)


class AccessGrant(Model):
    """Must be supplied by a trusted authorization boundary, not user data."""
    actor: UUID
    scope: Scope
    operations: frozenset[Operation] = Field(min_length=1)
    delegations: tuple[ScopeAccess, ...] = Field(default=(), max_length=1000, exclude_if=lambda value: not value)

    @model_validator(mode='after')
    def valid_delegations(self):
        scopes=[item.scope for item in self.delegations]
        if len(set(scopes)) != len(scopes) or self.scope in scopes:
            raise ValueError('duplicate grant scope')
        if any(item.scope.owner != self.scope.owner or not item.operations <= self.operations for item in self.delegations):
            raise ValueError('invalid scope delegation')
        return self

    def allows(self, scope: Scope, operation: Operation) -> bool:
        return (scope == self.scope and operation in self.operations) or any(
            item.scope == scope and operation in item.operations for item in self.delegations)


class Temporal(Model):
    recorded_at: AwareDatetime
    updated_at: AwareDatetime
    observed_at: AwareDatetime | None = None
    valid_from: AwareDatetime | None = None
    valid_until: AwareDatetime | None = None

    @model_validator(mode='after')
    def bounds(self):
        if self.updated_at < self.recorded_at:
            raise ValueError('updated_at precedes recorded_at')
        if self.valid_from is not None and self.valid_until is not None and self.valid_until <= self.valid_from:
            raise ValueError('valid_until must follow valid_from')
        return self

    def valid_at(self, at: datetime) -> bool:
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError('instant must have timezone')
        return (self.valid_from is None or self.valid_from <= at) and (self.valid_until is None or at < self.valid_until)


class Source(Model):
    origin: Origin
    reference: str = Field(min_length=1, max_length=1024)
    reliability: Reliability = Reliability.UNASSESSED
    assessment_method: str | None = Field(default=None, min_length=1, max_length=1000)

    @model_validator(mode='after')
    def valid_method(self):
        if not self.reference.strip() or '\x00' in self.reference:
            raise ValueError('invalid source reference')
        if self.reliability is Reliability.ASSESSED and (not self.assessment_method or not self.assessment_method.strip()):
            raise ValueError('assessed source requires a method')
        if self.reliability is not Reliability.ASSESSED and self.assessment_method is not None:
            raise ValueError('assessment method requires assessed reliability')
        return self


class Evidence(Model):
    id: UUID
    scope: Scope
    source: Source
    observed_at: AwareDatetime | None = None


class Assertion(Model):
    content: str = Field(min_length=1, max_length=2000)
    state: EpistemicState
    criterion: str | None = Field(default=None, min_length=1, max_length=1000)
    justification: str | None = Field(default=None, min_length=1, max_length=1000)
    evidence_ids: tuple[UUID, ...] = ()

    @model_validator(mode='after')
    def meaningful(self):
        if not self.content.strip() or '\x00' in self.content:
            raise ValueError('invalid assertion')
        if len(set(self.evidence_ids)) != len(self.evidence_ids): raise ValueError('duplicate assertion evidence')
        if self.state in (EpistemicState.CONFIRMED, EpistemicState.CONTRADICTED) and not self.evidence_ids: raise ValueError('state requires evidence references')
        if self.state is EpistemicState.CONFIRMED and (not self.criterion or not self.criterion.strip()):
            raise ValueError('confirmation requires criterion')
        if self.state in (EpistemicState.CONTRADICTED, EpistemicState.INVALIDATED, EpistemicState.SUPERSEDED) and (not self.justification or not self.justification.strip()):
            raise ValueError('state requires justification')
        return self


class RecordRef(Model):
    namespace: UUID
    id: UUID
    revision: int = Field(ge=1, strict=True)
    scope: Scope


class LogicalRef(Model):
    """An ID-only source attribution: its historical revision was not recorded.

    Not accepted by mutation/CAS commands. A null revision must be explicit.
    """
    namespace: UUID
    id: UUID
    revision: None
    scope: Scope


class Relation(Model):
    kind: RelationKind
    target: RecordRef | LogicalRef

    @model_validator(mode='after')
    def logical_sources_only(self):
        if isinstance(self.target,LogicalRef) and self.kind is not RelationKind.DERIVED_FROM:
            raise ValueError('unknown revision is only valid for source attribution')
        return self


class Event(Model):
    id: UUID
    description: str = Field(min_length=1, max_length=2000)
    occurred_at: AwareDatetime

    @model_validator(mode='after')
    def nonblank(self):
        if not self.description.strip(): raise ValueError('empty event')
        return self


class Episode(Model):
    events: tuple[Event, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def unique(self):
        if len({x.id for x in self.events}) != len(self.events): raise ValueError('duplicate event')
        return self


class Procedure(Model):
    preconditions: tuple[str, ...] = ()
    steps: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode='after')
    def nonblank(self):
        if any(not x.strip() for x in (*self.preconditions, *self.steps)): raise ValueError('empty procedure step')
        return self


class ApplicationData(Model):
    """Versioned host data, stored atomically with its canonical record.

    This opaque attachment is never included by ContextPackager. A host must
    validate its contract and agreement with canonical fields before using it.
    It grants neither evidentiary status nor execution/disclosure permission.
    """
    context_eligible: bool = Field(default=False, strict=True)
    source_namespace: UUID | None = Field(default=None,exclude_if=lambda value:value is None)
    lookup_keys: tuple[tuple[str,str], ...] = Field(default=(),max_length=16,exclude_if=lambda value:not value)
    contract: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$')
    version: int = Field(ge=1, strict=True)
    payload: str = Field(min_length=2, max_length=131072)

    @model_validator(mode='after')
    def valid_json(self):
        import json,re
        if len({key for key,_ in self.lookup_keys})!=len(self.lookup_keys):raise ValueError('duplicate lookup key')
        if any(not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}',key) or len(value)>512 or '\x00' in value for key,value in self.lookup_keys):
            raise ValueError('invalid lookup key')
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result: raise ValueError('duplicate application key')
                result[key] = value
            return result
        def invalid_constant(value):
            raise ValueError('invalid application constant')
        try:
            value = json.loads(self.payload, object_pairs_hook=unique, parse_constant=invalid_constant)
        except (ValueError, RecursionError):
            raise ValueError('invalid application payload') from None
        if not isinstance(value, dict): raise ValueError('application object required')
        pending=[(value,0)];nodes=0
        while pending:
            item,depth=pending.pop();nodes+=1
            if depth>32 or nodes>8192:raise ValueError('application payload complexity exceeded')
            if isinstance(item,dict):pending.extend((child,depth+1) for child in item.values())
            elif isinstance(item,list):pending.extend((child,depth+1) for child in item)
            elif isinstance(item,float):
                import math
                if not math.isfinite(item):raise ValueError('application number must be finite')
        return self


class MemoryRecord(Model):
    schema_version: Literal[1, 2, 3] = 1
    namespace: UUID
    id: UUID
    revision: int = Field(ge=1, strict=True)
    kind: MemoryKind
    scope: Scope
    sensitivity: Sensitivity = Sensitivity.LOCAL_ONLY
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    assertion: Assertion
    temporal: Temporal
    evidence: tuple[Evidence, ...] = ()
    primary_evidence_id: UUID | None = None
    relations: tuple[Relation, ...] = ()
    episode: Episode | None = None
    procedure: Procedure | None = None
    application: ApplicationData | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator('schema_version', mode='before')
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int or value not in (1,2,3): raise ValueError('unsupported schema version')
        return value

    @model_validator(mode='after')
    def invariant(self):
        if self.application is not None and self.schema_version < 2:raise ValueError('application data requires record v2')
        if len({x.id for x in self.evidence}) != len(self.evidence): raise ValueError('duplicate evidence')
        if any(x.scope != self.scope for x in self.evidence): raise ValueError('incompatible evidence scope')
        if not set(self.assertion.evidence_ids) <= {x.id for x in self.evidence}: raise ValueError('missing assertion evidence')
        if self.primary_evidence_id is not None and self.primary_evidence_id not in {x.id for x in self.evidence}: raise ValueError('missing primary evidence')
        if self.assertion.state in (EpistemicState.CONFIRMED, EpistemicState.CONTRADICTED) and not self.evidence:
            raise ValueError('state requires evidence')
        keys = [(r.kind, r.target.namespace, r.target.id, r.target.revision) for r in self.relations]
        if len(set(keys)) != len(keys): raise ValueError('duplicate relation')
        for relation in self.relations:
            target = relation.target
            if isinstance(target,LogicalRef) and self.schema_version<3:raise ValueError('unknown source revision requires record v3')
            if not relation_scope_allowed(self.scope,target.scope,relation.kind):raise ValueError('incompatible relation scope')
            if target.scope != self.scope and self.schema_version < 2:raise ValueError('cross-scope derivation requires record v2')
            if target.namespace == self.namespace and target.id == self.id: raise ValueError('self reference')
        if self.episode is not None and self.kind is not MemoryKind.EPISODIC: raise ValueError('episode requires episodic kind')
        if self.procedure is not None and self.kind is not MemoryKind.PROCEDURAL: raise ValueError('procedure requires procedural kind')
        return self

    def ref(self) -> RecordRef:
        return RecordRef(namespace=self.namespace, id=self.id, revision=self.revision, scope=self.scope)


class Revision(Model):
    imported_at: AwareDatetime | None = Field(default=None,exclude_if=lambda value:value is None)
    source_actor_known: bool = Field(default=True,strict=True,exclude_if=lambda value:value is True)
    record: RecordRef
    previous_revision: int = Field(ge=1, strict=True)
    actor: UUID
    at: AwareDatetime
    reason: str = Field(min_length=1, max_length=1000)

    @model_validator(mode='after')
    def adjacent(self):
        if self.record.revision != self.previous_revision + 1 or not self.reason.strip(): raise ValueError('invalid revision')
        if (self.imported_at is None)!=self.source_actor_known:raise ValueError('import attribution must be explicit')
        if self.imported_at is not None and self.imported_at<self.at:raise ValueError('import before source revision')
        return self


class Tombstone(Model):
    namespace: UUID
    id: UUID
    scope: Scope
    deleted_at: AwareDatetime
    last_revision: int = Field(ge=1, strict=True)
