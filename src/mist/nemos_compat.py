"""Explicit, read-only projection of the supported subset of legacy memory.

Not a migration, repository, or integration with the running application.
Items requiring semantic decisions are rejected instead of silently losing data.
"""
from uuid import UUID, uuid5
from mist.memory_types import MemoryItem, MemoryKind as LegacyKind
from nemos import (Assertion, EpistemicState, Evidence, Lifecycle, MemoryKind,
                   MemoryRecord, Origin, Scope, Sensitivity, Source, Temporal)


class UnsupportedLegacyMemory(ValueError):
    pass


def project_legacy_item(item: MemoryItem, *, namespace: UUID, owner: UUID,
                        project: UUID | None = None) -> MemoryRecord:
    # Revalidate even if the caller constructed a model with unchecked methods.
    item = MemoryItem.model_validate_json(item.model_dump_json())
    c = item.candidate
    if (c.kind is LegacyKind.PREFERENCE or c.slot is not None or c.style is not None
            or c.preference is not None or c.relationship is not None or c.parents or c.correction):
        raise UnsupportedLegacyMemory('legacy semantics require an explicit migration policy')
    if (c.project is None) != (project is None):
        raise UnsupportedLegacyMemory('explicit project mapping required')
    scope = Scope(owner=owner, project=project)
    evidence = tuple(Evidence(id=uuid5(item.id, source.model_dump_json()), scope=scope,
        source=Source(origin=Origin(source.origin), reference=f'session:{source.session_id}/message:{source.message_id}'),
        observed_at=source.timestamp) for source in item.sources)
    return MemoryRecord(namespace=namespace, id=item.id, revision=item.revision,
        kind=MemoryKind(c.kind.value), scope=scope, sensitivity=Sensitivity(c.sensitivity.value),
        lifecycle=Lifecycle(item.status.value), assertion=Assertion(content=c.content, state=EpistemicState(c.state.value)),
        temporal=Temporal(recorded_at=item.created_at, updated_at=item.updated_at, valid_until=c.expires_at),
        evidence=evidence, primary_evidence_id=uuid5(item.id, c.source.model_dump_json()))
