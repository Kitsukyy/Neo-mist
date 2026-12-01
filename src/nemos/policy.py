"""Pure policy checks, independent of storage and identity providers."""
from uuid import UUID
from pydantic import AwareDatetime, Field, model_validator
from nemos.contracts import ErrorCode, NemosError, RevisionCommand
from nemos.models import AccessGrant, Assertion, EpistemicState, MemoryRecord, Model, Operation, Revision, Scope


def require_access(grant: AccessGrant, scope: Scope, operation: Operation) -> None:
    """Check a pre-authenticated grant; this function does not authenticate it."""
    if not grant.allows(scope,operation):
        raise NemosError(ErrorCode.SCOPE_DENIED)


class Transition(Model):
    expected_revision: int = Field(ge=1, strict=True)
    target: EpistemicState
    evidence_ids: tuple[UUID, ...] = ()
    reason: str = Field(min_length=1, max_length=1000)
    criterion: str | None = Field(default=None, min_length=1, max_length=1000)
    at: AwareDatetime
    grant: AccessGrant

    @model_validator(mode='after')
    def valid(self):
        if not self.reason.strip() or len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError('invalid transition evidence or reason')
        return self


def transition(record: MemoryRecord, command: Transition) -> tuple[MemoryRecord, Revision]:
    record = MemoryRecord.model_validate_json(record.model_dump_json())
    command = Transition.model_validate_json(command.model_dump_json())
    require_access(command.grant, record.scope, Operation.REVISE)
    if record.revision != command.expected_revision:
        raise NemosError(ErrorCode.REVISION_CONFLICT)
    if record.assertion.state in (EpistemicState.INVALIDATED, EpistemicState.SUPERSEDED) or record.assertion.state == command.target:
        raise NemosError(ErrorCode.INVALID_TRANSITION)
    if command.at < record.temporal.updated_at:
        raise NemosError(ErrorCode.INVALID_INPUT)
    available = {x.id for x in record.evidence}
    if not set(command.evidence_ids) <= available:
        raise NemosError(ErrorCode.INVALID_INPUT)
    if command.target in (EpistemicState.CONFIRMED, EpistemicState.CONTRADICTED) and not command.evidence_ids:
        raise NemosError(ErrorCode.INVALID_TRANSITION)
    if command.target is EpistemicState.CONFIRMED and (not command.criterion or not command.criterion.strip()):
        raise NemosError(ErrorCode.INVALID_TRANSITION)
    assertion = Assertion(content=record.assertion.content, state=command.target,
                          criterion=command.criterion, justification=command.reason, evidence_ids=command.evidence_ids)
    data = record.model_dump()
    data['revision'] = record.revision + 1
    data['assertion'] = assertion
    data['temporal']['updated_at'] = command.at
    updated = MemoryRecord.model_validate(data)
    revision = Revision(record=updated.ref(), previous_revision=record.revision,
                        actor=command.grant.actor, at=command.at, reason=command.reason)
    return updated, revision


def validate_revision(current: MemoryRecord, command: RevisionCommand) -> None:
    """Validate a proposed revision against the current version before atomic commit.

    A repository must call this inside the same transaction as its compare-and-swap.
    It cannot establish whether the caller-supplied grant is authentic.
    """
    current = MemoryRecord.model_validate_json(current.model_dump_json())
    command = RevisionCommand.model_validate_json(command.model_dump_json())
    require_access(command.grant, current.scope, Operation.REVISE)
    if command.target != current.ref():
        raise NemosError(ErrorCode.REVISION_CONFLICT)
    new = command.replacement
    if new.kind != current.kind or new.temporal.recorded_at != current.temporal.recorded_at or new.temporal.updated_at < current.temporal.updated_at:
        raise NemosError(ErrorCode.INVALID_INPUT)
    if current.assertion.state is EpistemicState.INVALIDATED:
        from nemos.models import Lifecycle,Origin
        require_access(command.grant,current.scope,Operation.REVALIDATE)
        primary=next((e for e in new.evidence if e.id==new.primary_evidence_id),None)
        if (not command.revalidate or new.schema_version<2 or new.lifecycle is not Lifecycle.ACTIVE
                or new.assertion.state is not EpistemicState.DECLARED or primary is None
                or primary.source.origin is not Origin.USER or primary.observed_at is None
                or not current.temporal.updated_at<=primary.observed_at<=new.temporal.updated_at
                or primary.id in {e.id for e in current.evidence}):
            raise NemosError(ErrorCode.INVALID_TRANSITION)
    elif command.revalidate or current.assertion.state is EpistemicState.SUPERSEDED:
        raise NemosError(ErrorCode.INVALID_TRANSITION)
    if new.assertion.state != current.assertion.state and not new.assertion.justification:
        raise NemosError(ErrorCode.INVALID_TRANSITION)
