"""Opt-in, lossless Mist record adapter over one public NEMOS API.

No legacy database is opened or mirrored here. Original host fields are an
atomic, versioned attachment; canonical fields govern privacy and eligibility.
The legacy runtime is not selected implicitly by constructing this bridge.
"""
from datetime import datetime, timezone
from uuid import UUID, uuid5

from nemos import (AccessGrant, ApplicationData, Assertion, CreateCommand, DeleteCommand,
    EpistemicState, Evidence, Lifecycle, MemoryKind, MemoryRecord, Operation, Origin,
    ReadQuery, Relation, RelationKind, Revision, RevisionCommand, Scope, ScopeAccess, Sensitivity,
    Source, Temporal)
from nemos.api import Nemos
from nemos.governance import ConsentCommand
from nemos.recall import LexicalQuery
from mist.memory_types import MemoryItem

CONTRACT = 'mist.memory-item'
BRIDGE_VERSION = 2


class BridgeError(ValueError):
    """Safe contract error; never includes source text."""


class MemoryBridge:
    def __init__(self, api: Nemos, *, owner: UUID, actor: UUID, profile: str | None = None, projects: tuple[str, ...] = (), source_namespace: UUID | None = None):
        self.api = api
        self.owner = UUID(str(owner))
        self.actor = UUID(str(actor))
        self.profile = profile
        self.source_namespace = UUID(str(source_namespace)) if source_namespace is not None else api.storage.namespace
        self._scopes = {Scope(owner=self.owner)}
        for project in projects:self.scope(project)

    def scope(self, project: str | None = None) -> Scope:
        if project is not None:
            from mist.projects import ProjectStore
            project = ProjectStore.key(project)
        scope=Scope(owner=self.owner, project=uuid5(self.owner, 'mist.project:'+project) if project else None)
        self._scopes.add(scope)
        return scope

    def grant(self, scope: Scope) -> AccessGrant:
        if scope.owner != self.owner or scope.session is not None or scope.domain is not None:
            raise BridgeError('scope mismatch')
        # A declaration of requested operations, NOT authentication. The API's
        # trusted authorize callback is still called by every storage operation.
        delegated=[]
        for related in sorted(self._scopes,key=lambda item:item.model_dump_json()):
            if related==scope:continue
            if scope.project is None:
                operations=frozenset({Operation.READ,Operation.INVALIDATE,Operation.DELETE})
            elif related.project is None:
                operations=frozenset({Operation.READ})
            else:continue
            delegated.append(ScopeAccess(scope=related,operations=operations))
        return AccessGrant(actor=self.actor, scope=scope, operations=frozenset(Operation),delegations=tuple(delegated))

    def query(self, key: UUID, project: str | None = None) -> ReadQuery:
        scope = self.scope(project)
        return ReadQuery(namespace=self.api.storage.namespace, id=key, scope=scope, grant=self.grant(scope))

    @staticmethod
    def _validated_item(item: MemoryItem) -> MemoryItem:
        from mist.memory import MemoryStore
        from mist.errors import MistError
        item=MemoryItem.model_validate_json(item.model_dump_json())
        try:normalized=MemoryStore._candidate(item.candidate)
        except MistError:raise BridgeError('legacy memory policy rejected candidate') from None
        if normalized != item.candidate:raise BridgeError('stored legacy item must already be normalized')
        return item

    def project(self, item: MemoryItem, *, parents: tuple[MemoryRecord, ...] = ()) -> MemoryRecord:
        item = self._validated_item(item)
        scope = self.scope(item.candidate.project)
        c = item.candidate
        typed = c.preference or c.relationship
        if typed is not None and (self.profile is None or typed.owner != self.profile):
            raise BridgeError('typed profile mismatch')
        if set(c.parents) != {parent.id for parent in parents} or len(parents) != len(c.parents):
            raise BridgeError('explicit parent heads required')
        from nemos.models import relation_scope_allowed
        if any(parent.namespace != self.api.storage.namespace
               or not relation_scope_allowed(scope,parent.scope,RelationKind.DERIVED_FROM) for parent in parents):
            raise BridgeError('cross-scope legacy relation unsupported')
        if c.relationship is not None and c.relationship.field=='confirmation':
            if len(parents)!=1:raise BridgeError('exact consent parent required')
            parent=parents[0];original=self.unproject(parent);consent=original.candidate.relationship
            if (parent.id!=c.relationship.reference or parent.revision!=c.relationship.reference_revision
                    or consent is None or consent.field!='familiarity' or consent.value!='open'
                    or consent.owner!=c.relationship.owner
                    or (consent.scope=='session' and original.candidate.source.session_id!=c.source.session_id)):
                raise BridgeError('exact authorized consent parent required')
        return self._record(item,scope,parents)

    def _record(self, item, scope, parents):
        """Pure representation; called only after validation or for equality checks."""
        c=item.candidate
        from mist.memory import MemoryStore
        lookup_keys=(('legacy-digest',MemoryStore._digest(c)),
                     ('expires-epoch',str(datetime.fromisoformat(c.expires_at).timestamp()) if c.expires_at else ''))
        evidence = tuple(Evidence(id=uuid5(item.id, source.model_dump_json()), scope=scope,
            source=Source(origin=Origin(source.origin), reference=f'session:{source.session_id}/message:{source.message_id}'),
            observed_at=source.timestamp) for source in item.sources)
        return MemoryRecord(schema_version=2, namespace=self.api.storage.namespace, id=item.id, revision=item.revision,
            kind=MemoryKind.SEMANTIC if c.kind.value == 'preference' else MemoryKind(c.kind.value),
            scope=scope, sensitivity=Sensitivity(c.sensitivity.value), lifecycle=Lifecycle(item.status.value),
            assertion=Assertion(content=c.content, state=EpistemicState(c.state.value)),
            temporal=Temporal(recorded_at=item.created_at, updated_at=item.updated_at, valid_until=c.expires_at),
            evidence=evidence, primary_evidence_id=uuid5(item.id, c.source.model_dump_json()),
            relations=tuple(Relation(kind=RelationKind.DERIVED_FROM, target=parent.ref()) for parent in parents),
            application=ApplicationData(contract=CONTRACT, version=BRIDGE_VERSION,source_namespace=self.source_namespace,lookup_keys=lookup_keys,
                context_eligible=c.preference is None and c.relationship is None and c.style is None,
                payload=item.model_dump_json()))

    def unproject(self, record: MemoryRecord) -> MemoryItem:
        record = MemoryRecord.model_validate_json(record.model_dump_json())
        data = record.application
        if data is None or data.contract != CONTRACT or data.version != BRIDGE_VERSION:
            raise BridgeError('unsupported application contract')
        item = self._validated_item(MemoryItem.model_validate_json(data.payload))
        # Rebuild without consulting storage; exact parent refs are checked below.
        parent_ids = tuple(relation.target.id for relation in record.relations
                           if relation.kind is RelationKind.DERIVED_FROM)
        relationship=item.candidate.relationship
        typed=item.candidate.preference or relationship
        if typed is not None and (self.profile is None or typed.owner!=self.profile):
            raise BridgeError('typed profile mismatch')
        # No I/O: rebuild all canonical fields, then compare the exact persisted
        # refs. Confirmation's typed revision must name that same consent ref.
        expected=self._record(item,self.scope(item.candidate.project),())
        if relationship is not None and relationship.field=='confirmation':
            if not any(relation.target.id==relationship.reference
                       and relation.target.revision==relationship.reference_revision for relation in record.relations):
                raise BridgeError('consent revision mismatch')
        expected = expected.model_copy(update={'schema_version':record.schema_version,'application': expected.application.model_copy(update={'payload':data.payload}), 'relations': record.relations,
            'assertion':expected.assertion.model_copy(update={'justification':record.assertion.justification})})
        invalidated = record.assertion.state is EpistemicState.INVALIDATED and record.revision == item.revision + 1
        if invalidated:
            # NEMOS invalidates descendants atomically when a source changes.
            # Its immutable attachment remains the original attribution; the
            # legacy view is archived, never eligible or reactivated as a fact.
            expected = expected.model_copy(update={
                'revision':record.revision,
                'temporal':expected.temporal.model_copy(update={'updated_at':record.temporal.updated_at}),
                'assertion':expected.assertion.model_copy(update={'state':EpistemicState.INVALIDATED,
                                                               'justification':record.assertion.justification})})
        if expected != record or set(parent_ids) != set(item.candidate.parents) or len(parent_ids) != len(record.relations):
            raise BridgeError('canonical and application data disagree')
        from nemos.models import relation_scope_allowed
        if any(not relation_scope_allowed(record.scope,r.target.scope,r.kind) or r.target.namespace != record.namespace for r in record.relations):
            raise BridgeError('scope mismatch')
        if invalidated:
            from mist.memory_types import MemoryStatus
            return item.model_copy(update={'status':MemoryStatus.ARCHIVED,'revision':record.revision,
                                           'updated_at':record.temporal.updated_at.isoformat()})
        return item

    def create(self, item: MemoryItem) -> MemoryItem:
        item=self._validated_item(item)
        if item.revision != 1:
            raise BridgeError('historical revisions require a verified migration plan')
        parents = tuple(self._get_record(key, item.candidate.project) for key in item.candidate.parents)
        record = self.project(item, parents=parents)
        self.api.storage.create(CreateCommand(record=record, grant=self.grant(record.scope)))
        return self.unproject(record)

    def _get_record(self, key: UUID, project: str | None = None) -> MemoryRecord:
        from nemos import ErrorCode, NemosError
        try:return self.api.storage.get(self.query(key,project))
        except NemosError as error:
            if error.code is not ErrorCode.NOT_FOUND or project is None:raise
        return self.api.storage.get(self.query(key,None))

    def get(self, key: UUID, project: str | None = None) -> MemoryItem:
        return self.unproject(self._get_record(key,project))

    def revise(self, item: MemoryItem, *, expected_revision: int, reason: str, revalidate: bool = False) -> MemoryItem:
        item=self._validated_item(item)
        current = self.api.storage.get(self.query(item.id, item.candidate.project))
        if current.revision != expected_revision:
            from nemos import ErrorCode, NemosError
            raise NemosError(ErrorCode.REVISION_CONFLICT)
        previous = self.unproject(current)
        confirmation_rebind=(item.candidate.relationship is not None
            and previous.candidate.relationship is not None
            and item.candidate.relationship.field==previous.candidate.relationship.field=='confirmation'
            and item.candidate.source.origin=='user'
            and item.candidate.source.message_id!=previous.candidate.source.message_id)
        if ((item.candidate.parents != previous.candidate.parents and not confirmation_rebind)
                or item.candidate.kind != previous.candidate.kind or item.candidate.slot != previous.candidate.slot):
            raise BridgeError('identity or lineage change unsupported')
        parents = tuple(self._get_record(key, item.candidate.project) for key in item.candidate.parents)
        replacement = self.project(item, parents=parents)
        # Editing content does not fill a historical attribution gap.
        if current.schema_version==3:
            old={rel.target.id:rel for rel in current.relations if rel.target.revision is None}
            replacement=replacement.model_copy(update={'schema_version':3,'relations':tuple(old.get(rel.target.id,rel) for rel in replacement.relations)})
        if replacement.assertion.state != current.assertion.state:
            replacement = replacement.model_copy(update={'assertion':replacement.assertion.model_copy(update={'justification':reason})})
        revision = Revision(record=replacement.ref(), previous_revision=expected_revision,
                            actor=self.actor, at=replacement.temporal.updated_at, reason=reason)
        self.api.storage.revise(RevisionCommand(revalidate=revalidate,target=current.ref(), replacement=replacement,
            grant=self.grant(current.scope), revision=revision))
        return self.unproject(replacement)

    def history(self, key: UUID, project: str | None = None) -> tuple[MemoryItem, ...]:
        return tuple(self.unproject(record) for record, _ in self.api.storage.history(self.query(key, project)))

    def delete(self, key: UUID, *, expected_revision: int, project: str | None = None, at=None):
        record = self.api.storage.get(self.query(key, project))
        if record.revision != expected_revision:
            from nemos import ErrorCode, NemosError
            raise NemosError(ErrorCode.REVISION_CONFLICT)
        return self.api.storage.delete(DeleteCommand(target=record.ref(), grant=self.grant(record.scope),
            at=at if at is not None else datetime.now(timezone.utc)))

    def consent(self, destination: str, allowed: bool, *, expected_revision: int, project=None, at=None) -> int:
        scope = self.scope(project)
        return self.api.storage.set_consent(ConsentCommand(scope=scope, grant=self.grant(scope),
            destination=destination, allowed=allowed, expected_revision=expected_revision,
            at=at if at is not None else datetime.now(timezone.utc)))

    def recall(self, text: str, *, project=None, destination=None, at=None, limit=5) -> tuple[MemoryItem, ...]:
        scope = self.scope(project)
        result = self.api.lexical.recall(LexicalQuery(scope=scope, grant=self.grant(scope), text=text,
            destination=destination, as_of=at if at is not None else datetime.now(timezone.utc), limit=limit))
        selected = []
        for hit in result.hits:
            item = self.unproject(hit.record)
            # Host typed fields may only be consumed by dedicated scoped engines.
            if item.candidate.preference is None and item.candidate.relationship is None:
                selected.append(item)
        return tuple(selected)
