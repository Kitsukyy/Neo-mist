"""Contract for explicit procedural attempts; it does not execute procedures."""
from enum import StrEnum
from typing import Protocol
from uuid import UUID
from pydantic import AwareDatetime, Field, model_validator
from nemos.contracts import ErrorCode, NemosError
from nemos.models import Evidence, MemoryKind, MemoryRecord, Model, RecordRef


class Outcome(StrEnum):
    UNKNOWN = 'unknown'
    OBSERVED_SUCCESS = 'observed_success'
    OBSERVED_FAILURE = 'observed_failure'


class Attempt(Model):
    id: UUID
    procedure: RecordRef
    episode: RecordRef
    expected: str = Field(min_length=1, max_length=1000)
    observed: str = Field(min_length=1, max_length=1000)
    outcome: Outcome
    occurred_at: AwareDatetime
    evidence_ids: tuple[UUID, ...] = ()

    @model_validator(mode='after')
    def consistent(self):
        if self.procedure.scope != self.episode.scope or self.procedure.namespace != self.episode.namespace:
            raise ValueError('scope mismatch')
        if self.procedure.id == self.episode.id or not self.expected.strip() or not self.observed.strip():
            raise ValueError('invalid attempt')
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError('duplicate evidence')
        return self


class VerificationRequest(Model):
    attempt: Attempt
    criterion: str = Field(min_length=1, max_length=1000)
    evidence_id: UUID
    @model_validator(mode='after')
    def consistent(self):
        if not self.criterion.strip() or self.evidence_id not in self.attempt.evidence_ids:
            raise ValueError('criterion and linked evidence required')
        return self


class VerificationEntry(Model):
    """Verdict of a named trusted verifier on one criterion, not universal truth."""
    id: UUID
    attempt_id: UUID
    evidence_id: UUID
    criterion: str = Field(min_length=1,max_length=1000)
    verifier_id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$')
    verdict: bool = Field(strict=True)
    at: AwareDatetime
    actor: UUID
    @model_validator(mode='after')
    def meaningful(self):
        if not self.criterion.strip():raise ValueError('criterion required')
        return self


class Verifier(Protocol):
    def __call__(self, request: VerificationRequest, evidence: Evidence) -> bool: ...


def verify_attempt(request: VerificationRequest, procedure: MemoryRecord, episode: MemoryRecord,
                   verifier: Verifier) -> bool:
    """Return a verifier's verdict, not a universal truth or persistent status.

    Callers must separately enforce access, state, validity, and revision on storage.
    A verifier is trusted application code and is never inferred from text.
    """
    request = VerificationRequest.model_validate_json(request.model_dump_json())
    if (procedure.ref() != request.attempt.procedure or episode.ref() != request.attempt.episode
            or procedure.kind is not MemoryKind.PROCEDURAL or episode.kind is not MemoryKind.EPISODIC):
        raise NemosError(ErrorCode.INVALID_INPUT)
    evidence = next((e for e in episode.evidence if e.id == request.evidence_id), None)
    if evidence is None or not callable(verifier): raise NemosError(ErrorCode.INVALID_INPUT)
    try: verdict = verifier(request, evidence)
    except Exception: raise NemosError(ErrorCode.INVALID_INPUT) from None
    if type(verdict) is not bool: raise NemosError(ErrorCode.INVALID_INPUT)
    return verdict


def validate_verifiers(verifiers):
    """Copy a trusted configured registry before opening a store."""
    import re
    if verifiers is None:verifiers={}
    if not isinstance(verifiers,dict) or any(not isinstance(key,str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}',key) or not callable(value) for key,value in verifiers.items()):
        raise NemosError(ErrorCode.INVALID_INPUT)
    return dict(verifiers)


class ExperienceStore:
    """Persist attempts beside existing records, without executing procedures."""
    def __init__(self, store, verifiers=None):
        from types import MappingProxyType
        self.store = store
        self._verifiers = MappingProxyType(validate_verifiers(verifiers))

    def create(self, attempt: Attempt, grant) -> UUID:
        from nemos.models import AccessGrant, Operation
        from nemos.recall import LexicalQuery, LexicalRecall
        attempt=Attempt.model_validate_json(attempt.model_dump_json())
        grant=AccessGrant.model_validate_json(grant.model_dump_json()); store=self.store
        with store._transaction() as db:
            store._allowed(grant,attempt.procedure.scope,Operation.ASSOCIATE)
            store._allowed(grant,attempt.procedure.scope,Operation.READ)
            if db.execute("SELECT 1 FROM governance_events WHERE operation='attempt_create' AND subject=?",(str(attempt.id),)).fetchone():
                raise NemosError(ErrorCode.ALREADY_EXISTS)
            owners=[]
            for ref,kind in ((attempt.procedure,MemoryKind.PROCEDURAL),(attempt.episode,MemoryKind.EPISODIC)):
                record=store._get(db,ref.namespace,ref.id,ref.scope)
                if record.ref()!=ref: raise NemosError(ErrorCode.REVISION_CONFLICT)
                if record.kind is not kind: raise NemosError(ErrorCode.INVALID_INPUT)
                if (kind is MemoryKind.PROCEDURAL and record.procedure is None) or (kind is MemoryKind.EPISODIC and record.episode is None):raise NemosError(ErrorCode.INVALID_INPUT)
                query=LexicalQuery(scope=ref.scope,grant=grant,text='attempt',as_of=attempt.occurred_at)
                if not LexicalRecall(store)._eligible(db,record,query,True,{}):raise NemosError(ErrorCode.INVALID_INPUT)
                owners.append(record)
            if not set(attempt.evidence_ids)<={e.id for e in owners[1].evidence}:raise NemosError(ErrorCode.INVALID_INPUT)
            db.execute('INSERT INTO attempts VALUES(?,?,?,?,?,1)',(str(attempt.id),store._scope(attempt.procedure.scope),str(attempt.procedure.id),str(attempt.episode.id),attempt.model_dump_json()))
            store._governance_event(db,grant,attempt.procedure.scope,'attempt_create',attempt.occurred_at,str(attempt.id),1)
            return attempt.id

    def get(self, attempt_id: UUID, scope, grant, *, at, include_stale: bool = False) -> Attempt:
        from pydantic import AwareDatetime, TypeAdapter
        from nemos.models import AccessGrant, Operation, Scope
        from nemos.recall import LexicalQuery, LexicalRecall
        at=TypeAdapter(AwareDatetime).validate_python(at)
        if type(include_stale) is not bool:raise NemosError(ErrorCode.INVALID_INPUT)
        grant=AccessGrant.model_validate_json(grant.model_dump_json());scope=Scope.model_validate_json(scope.model_dump_json())
        with self.store._transaction() as db:
            self.store._allowed(grant,scope,Operation.READ)
            row=db.execute('SELECT payload,active FROM attempts WHERE id=? AND scope=?',(str(attempt_id),self.store._scope(scope))).fetchone()
            if row is None or (not include_stale and not row['active']):raise NemosError(ErrorCode.NOT_FOUND)
            attempt=Attempt.model_validate_json(row['payload'])
            if attempt.occurred_at > at:raise NemosError(ErrorCode.NOT_FOUND)
            if not include_stale:
                for ref in (attempt.procedure,attempt.episode):
                    record=self.store._get(db,ref.namespace,ref.id,ref.scope)
                    query=LexicalQuery(scope=scope,grant=grant,text='attempt',as_of=at)
                    if record.ref()!=ref or not LexicalRecall(self.store)._eligible(db,record,query,True,{}):raise NemosError(ErrorCode.NOT_FOUND)
            return attempt

    def search(self, scope, grant, *, at, text: str = '', procedure_id: UUID | None = None, limit: int = 20):
        """Bounded local context search over active attempts, returning partial flag."""
        from pydantic import AwareDatetime, TypeAdapter
        from nemos.models import AccessGrant, Operation, Scope
        from nemos.recall import LexicalQuery, LexicalRecall
        at=TypeAdapter(AwareDatetime).validate_python(at)
        scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        if not isinstance(text,str) or len(text)>500 or type(limit) is not int or not 1<=limit<=100:
            raise NemosError(ErrorCode.INVALID_INPUT)
        with self.store._transaction() as db:
            self.store._allowed(grant,scope,Operation.READ)
            rows=db.execute('SELECT payload FROM attempts WHERE scope=? AND active=1 ORDER BY id LIMIT 5001',(self.store._scope(scope),)).fetchall()
            partial=len(rows)>5000;items=[]
            for row in rows[:5000]:
                attempt=Attempt.model_validate_json(row['payload'])
                if attempt.occurred_at>at or (procedure_id is not None and attempt.procedure.id!=procedure_id):continue
                if text.casefold() not in (attempt.expected+'\n'+attempt.observed).casefold():continue
                allowed=True
                for ref in (attempt.procedure,attempt.episode):
                    record=self.store._get(db,ref.namespace,ref.id,ref.scope)
                    query=LexicalQuery(scope=scope,grant=grant,text='attempt',as_of=at)
                    if record.ref()!=ref or not LexicalRecall(self.store)._eligible(db,record,query,True,{}):allowed=False;break
                if allowed:items.append(attempt)
            return tuple(items[:limit]), partial or len(items)>limit

    def find_procedures(self, scope, grant, *, at, text: str, limit: int = 20):
        """Search procedure assertions, preconditions and steps with a bounded scan."""
        from pydantic import AwareDatetime, TypeAdapter
        from nemos.models import AccessGrant, Operation, Scope
        from nemos.recall import LexicalQuery, LexicalRecall
        from nemos.serialization import loads
        at=TypeAdapter(AwareDatetime).validate_python(at)
        scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        if not isinstance(text,str) or not text.strip() or len(text)>500 or type(limit) is not int or not 1<=limit<=100:
            raise NemosError(ErrorCode.INVALID_INPUT)
        with self.store._transaction() as db:
            self.store._allowed(grant,scope,Operation.READ)
            rows=db.execute('SELECT payload FROM records WHERE scope=? ORDER BY id LIMIT 5001',(self.store._scope(scope),)).fetchall()
            partial=len(rows)>5000;items=[]
            for row in rows[:5000]:
                record=loads(row['payload'])
                if record.kind is not MemoryKind.PROCEDURAL or record.procedure is None:continue
                content='\n'.join((record.assertion.content,*record.procedure.preconditions,*record.procedure.steps))
                if text.casefold() not in content.casefold():continue
                query=LexicalQuery(scope=scope,grant=grant,text='procedure',as_of=at)
                if LexicalRecall(self.store)._eligible(db,record,query,True,{}):items.append(record)
            return tuple(items[:limit]),partial or len(items)>limit

    def verify(self, request: VerificationRequest, grant, *, verification_id: UUID,
               verifier_id: str, at) -> VerificationEntry:
        """Persist the explicit verifier verdict after rechecking source revisions."""
        from pydantic import AwareDatetime,TypeAdapter
        from nemos.contracts import ReadQuery
        from nemos.models import AccessGrant,Operation
        from nemos.recall import LexicalQuery,LexicalRecall
        request=VerificationRequest.model_validate_json(request.model_dump_json())
        grant=AccessGrant.model_validate_json(grant.model_dump_json());at=TypeAdapter(AwareDatetime).validate_python(at)
        attempt=request.attempt;scope=attempt.procedure.scope;store=self.store
        if not isinstance(verification_id,UUID) or at<attempt.occurred_at:raise NemosError(ErrorCode.INVALID_INPUT)
        # Validate label and caller before invoking the trusted verifier.
        try:
            VerificationEntry(id=verification_id,attempt_id=attempt.id,evidence_id=request.evidence_id,
                criterion=request.criterion,verifier_id=verifier_id,verdict=False,at=at,actor=grant.actor)
        except ValueError:raise NemosError(ErrorCode.INVALID_INPUT) from None
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.ASSOCIATE);store._allowed(grant,scope,Operation.READ)
            if db.execute("SELECT 1 FROM governance_events WHERE operation='attempt_verify' AND subject=?",(str(verification_id),)).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
        current=self.get(attempt.id,scope,grant,at=at)
        if current!=attempt:raise NemosError(ErrorCode.REVISION_CONFLICT)
        procedure=store.get(ReadQuery(namespace=attempt.procedure.namespace,id=attempt.procedure.id,scope=scope,grant=grant))
        episode=store.get(ReadQuery(namespace=attempt.episode.namespace,id=attempt.episode.id,scope=scope,grant=grant))
        verifier=self._verifiers.get(verifier_id)
        if verifier is None:raise NemosError(ErrorCode.SCOPE_DENIED)
        verdict=verify_attempt(request,procedure,episode,verifier)
        entry=VerificationEntry(id=verification_id,attempt_id=attempt.id,evidence_id=request.evidence_id,
            criterion=request.criterion,verifier_id=verifier_id,verdict=verdict,at=at,actor=grant.actor)
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.ASSOCIATE);store._allowed(grant,scope,Operation.READ)
            if db.execute("SELECT 1 FROM governance_events WHERE operation='attempt_verify' AND subject=?",(str(verification_id),)).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
            row=db.execute('SELECT payload,active FROM attempts WHERE id=? AND scope=?',(str(attempt.id),store._scope(scope))).fetchone()
            if row is None or not row['active'] or Attempt.model_validate_json(row['payload'])!=attempt:raise NemosError(ErrorCode.REVISION_CONFLICT)
            for ref in (attempt.procedure,attempt.episode):
                record=store._get(db,ref.namespace,ref.id,ref.scope)
                query=LexicalQuery(scope=scope,grant=grant,text='attempt',as_of=at)
                if record.ref()!=ref or not LexicalRecall(store)._eligible(db,record,query,True,{}):raise NemosError(ErrorCode.REVISION_CONFLICT)
            db.execute('INSERT INTO attempt_verifications VALUES(?,?,?,?)',(str(entry.id),str(attempt.id),store._scope(scope),entry.model_dump_json()))
            store._governance_event(db,grant,scope,'attempt_verify',at,str(entry.id),1)
            return entry

    def verifications(self, attempt_id: UUID, scope, grant) -> tuple[VerificationEntry,...]:
        """Return local authorized audit history; this is not temporal recall."""
        from nemos.models import AccessGrant,Operation,Scope
        scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        with self.store._transaction() as db:
            self.store._allowed(grant,scope,Operation.READ)
            row=db.execute('SELECT 1 FROM attempts WHERE id=? AND scope=?',(str(attempt_id),self.store._scope(scope))).fetchone()
            if row is None:raise NemosError(ErrorCode.NOT_FOUND)
            return tuple(VerificationEntry.model_validate_json(r[0]) for r in db.execute('SELECT payload FROM attempt_verifications WHERE attempt_id=? ORDER BY rowid',(str(attempt_id),)))
