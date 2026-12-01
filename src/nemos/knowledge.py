"""SQLite-backed typed knowledge relations anchored in memory evidence."""
from enum import StrEnum
from uuid import UUID
from pydantic import AwareDatetime,Field,model_validator
from nemos.contracts import ErrorCode,NemosError
from nemos.storage import StorageError
from nemos.models import (AccessGrant,Assertion,EpistemicState,Model,Operation,RecordRef,Scope,Sensitivity,Temporal)
from nemos.recall import LexicalQuery,LexicalRecall


class NodeKind(StrEnum):
    RECORD='record'
    ENTITY='entity'
    EVIDENCE='evidence'
    EVENT='event'


class EdgeKind(StrEnum):
    RELATES_TO='relates_to'
    IS_A='is_a'
    MEMBER_OF='member_of'
    OCCURRED_BEFORE='occurred_before'
    SUPPORTS='supports'
    CONTRADICTS='contradicts'
    PROCEDURE_FOR='procedure_for'


class Node(Model):
    kind: NodeKind
    id: UUID
    owner: RecordRef

    @model_validator(mode='after')
    def valid(self):
        if self.kind is NodeKind.RECORD and self.id!=self.owner.id:raise ValueError('record node id mismatch')
        return self


class Entity(Model):
    id: UUID
    name: str = Field(min_length=1,max_length=256)
    category: str = Field(pattern=r'^(person|place|organization|concept|other)$')
    anchor: RecordRef
    created_at: AwareDatetime

    @model_validator(mode='after')
    def nonblank(self):
        if not self.name.strip():raise ValueError('empty entity')
        return self


class Edge(Model):
    id: UUID
    revision: int = Field(ge=1,strict=True)
    kind: EdgeKind
    source: Node
    target: Node
    evidence: Node
    assertion: Assertion
    temporal: Temporal
    # Relationship text can be more sensitive than any of its anchored records.
    # Missing values in older persisted payloads default to the restrictive class.
    sensitivity: Sensitivity = Sensitivity.LOCAL_ONLY

    @model_validator(mode='after')
    def consistent(self):
        refs=(self.source.owner,self.target.owner,self.evidence.owner)
        if any(r.namespace!=refs[0].namespace or r.scope!=refs[0].scope for r in refs):raise ValueError('incompatible scope')
        if self.evidence.kind is not NodeKind.EVIDENCE:raise ValueError('evidence node required')
        if self.source==self.target:raise ValueError('self edge')
        if self.assertion.state in (EpistemicState.CONFIRMED,EpistemicState.CONTRADICTED) and self.assertion.evidence_ids!=(self.evidence.id,):
            raise ValueError('explicit evidence reference required')
        return self


class GraphResult(Model):
    edges: tuple[Edge,...]
    truncated: bool


class KnowledgeGraph:
    def __init__(self,store):self.store=store;self.lexical=LexicalRecall(store)

    def _node(self,db,node,grant,at,*,destination=None):
        store=self.store;ref=node.owner
        store._allowed(grant,ref.scope,Operation.READ)
        owner=store._get(db,ref.namespace,ref.id,ref.scope)
        if owner.ref()!=ref:raise NemosError(ErrorCode.REVISION_CONFLICT)
        query=LexicalQuery(scope=ref.scope,grant=grant,text='node',as_of=at,destination=destination)
        if not self.lexical._eligible(db,owner,query,True,{}):raise NemosError(ErrorCode.INVALID_INPUT)
        if node.kind is NodeKind.EVIDENCE and node.id not in {x.id for x in owner.evidence}:raise NemosError(ErrorCode.NOT_FOUND)
        if node.kind is NodeKind.EVENT and (owner.episode is None or node.id not in {x.id for x in owner.episode.events}):raise NemosError(ErrorCode.NOT_FOUND)
        if node.kind is NodeKind.ENTITY:
            row=db.execute('SELECT payload,active FROM graph_entities WHERE id=? AND owner=?',(str(node.id),str(owner.id))).fetchone()
            if row is None or not row['active']:raise NemosError(ErrorCode.NOT_FOUND)
            entity=Entity.model_validate_json(row['payload'])
            if entity.anchor!=owner.ref() or entity.created_at>at:raise NemosError(ErrorCode.INVALID_INPUT)
        return owner

    def add_entity(self,entity: Entity,grant: AccessGrant) -> UUID:
        entity=Entity.model_validate_json(entity.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        store=self.store
        with store._transaction() as db:
            store._allowed(grant,entity.anchor.scope,Operation.ASSOCIATE)
            node=Node(kind=NodeKind.RECORD,id=entity.anchor.id,owner=entity.anchor)
            owner=self._node(db,node,grant,entity.created_at)
            if entity.name.casefold() not in owner.assertion.content.casefold():raise NemosError(ErrorCode.INVALID_INPUT)
            if db.execute("SELECT 1 FROM graph_entities WHERE id=? UNION SELECT 1 FROM governance_events WHERE operation='entity_create' AND subject=?",(str(entity.id),str(entity.id))).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
            db.execute('INSERT INTO graph_entities VALUES(?,?,?,?,?,1)',(str(entity.id),str(owner.id),owner.revision,store._scope(owner.scope),entity.model_dump_json()))
            store._governance_event(db,grant,owner.scope,'entity_create',entity.created_at,str(entity.id),1)
            return entity.id

    def _validate_edge(self,db,edge,grant):
        for node in (edge.source,edge.target,edge.evidence):self._node(db,node,grant,edge.temporal.updated_at)
        if edge.assertion.evidence_ids and edge.assertion.evidence_ids!=(edge.evidence.id,):raise NemosError(ErrorCode.INVALID_INPUT)

    def add_edge(self,edge: Edge,grant: AccessGrant) -> UUID:
        edge=Edge.model_validate_json(edge.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json());store=self.store
        with store._transaction() as db:
            store._allowed(grant,edge.source.owner.scope,Operation.ASSOCIATE)
            if edge.revision!=1:raise NemosError(ErrorCode.INVALID_INPUT)
            self._validate_edge(db,edge,grant)
            if db.execute("SELECT 1 FROM graph_edges WHERE id=? UNION SELECT 1 FROM governance_events WHERE operation='edge_create' AND subject=?",(str(edge.id),str(edge.id))).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
            db.execute('INSERT INTO graph_edges VALUES(?,?,?,?,?,?,?,1)',(str(edge.id),store._scope(edge.source.owner.scope),
                str(edge.source.owner.id),str(edge.target.owner.id),str(edge.evidence.owner.id),1,edge.model_dump_json()))
            db.execute('INSERT INTO graph_edge_versions VALUES(?,?,?,?,?)',(str(edge.id),1,edge.model_dump_json(),str(grant.actor),'create'))
            store._governance_event(db,grant,edge.source.owner.scope,'edge_create',edge.temporal.updated_at,str(edge.id),1)
            return edge.id

    def revise_edge(self,edge: Edge,grant: AccessGrant,*,expected_revision: int,reason: str) -> int:
        edge=Edge.model_validate_json(edge.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json());store=self.store
        if not reason.strip() or len(reason)>1000:raise NemosError(ErrorCode.INVALID_INPUT)
        with store._transaction() as db:
            store._allowed(grant,edge.source.owner.scope,Operation.ASSOCIATE)
            row=db.execute('SELECT payload,revision FROM graph_edges WHERE id=? AND scope=?',(str(edge.id),store._scope(edge.source.owner.scope))).fetchone()
            if row is None:raise NemosError(ErrorCode.NOT_FOUND)
            old=Edge.model_validate_json(row['payload'])
            if row['revision']!=expected_revision or edge.revision!=expected_revision+1:raise NemosError(ErrorCode.REVISION_CONFLICT)
            if tuple(n.owner.id for n in (edge.source,edge.target,edge.evidence))!=tuple(n.owner.id for n in (old.source,old.target,old.evidence)):raise NemosError(ErrorCode.INVALID_INPUT)
            if edge.temporal.recorded_at!=old.temporal.recorded_at or edge.temporal.updated_at<old.temporal.updated_at:raise NemosError(ErrorCode.INVALID_INPUT)
            if old.assertion.state in (EpistemicState.INVALIDATED,EpistemicState.SUPERSEDED):raise NemosError(ErrorCode.INVALID_TRANSITION)
            if edge.assertion.state != old.assertion.state and not edge.assertion.justification:raise NemosError(ErrorCode.INVALID_TRANSITION)
            self._validate_edge(db,edge,grant)
            db.execute('UPDATE graph_edges SET source_owner=?,target_owner=?,evidence_owner=?,revision=?,payload=?,active=1 WHERE id=?',
                (str(edge.source.owner.id),str(edge.target.owner.id),str(edge.evidence.owner.id),edge.revision,edge.model_dump_json(),str(edge.id)))
            db.execute('INSERT INTO graph_edge_versions VALUES(?,?,?,?,?)',(str(edge.id),edge.revision,edge.model_dump_json(),str(grant.actor),reason))
            store._governance_event(db,grant,edge.source.owner.scope,'edge_revise',edge.temporal.updated_at,str(edge.id),edge.revision)
            return edge.revision

    def history(self,edge_id: UUID,scope: Scope,grant: AccessGrant) -> tuple[Edge, ...]:
        """Local authorized audit history while referenced records still exist."""
        store=self.store;scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.READ)
            row=db.execute('SELECT id FROM graph_edges WHERE id=? AND scope=?',(str(edge_id),store._scope(scope))).fetchone()
            if row is None:raise NemosError(ErrorCode.NOT_FOUND)
            try:
                return tuple(Edge.model_validate_json(r[0]) for r in db.execute('SELECT payload FROM graph_edge_versions WHERE id=? ORDER BY revision',(str(edge_id),)))
            except ValueError:raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None

    def edges(self,scope: Scope,grant: AccessGrant,*,at,node: UUID|None=None,limit: int=100,destination: str|None=None) -> GraphResult:
        from pydantic import AwareDatetime,TypeAdapter
        at=TypeAdapter(AwareDatetime).validate_python(at);scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        if type(limit) is not int or not 1<=limit<=100:raise NemosError(ErrorCode.INVALID_INPUT)
        # External graph disclosure remains disabled until a dedicated export
        # contract can revalidate every node, relation and evidence atomically.
        if destination is not None:raise NemosError(ErrorCode.SCOPE_DENIED)
        store=self.store
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.READ)
            if destination:
                from datetime import datetime
                c=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',(store._scope(scope),destination)).fetchone()
                if c is None or not c['allowed'] or datetime.fromisoformat(c['at'])>at:return GraphResult(edges=(),truncated=False)
            rows=db.execute('SELECT payload FROM graph_edges WHERE scope=? AND active=1 ORDER BY id LIMIT 5001',(store._scope(scope),)).fetchall()
            truncated=len(rows)>5000;result=[]
            for row in rows[:5000]:
                try: edge=Edge.model_validate_json(row['payload'])
                except ValueError: raise StorageError(ErrorCode.STORAGE_UNAVAILABLE) from None
                if node is not None and node not in (edge.source.id,edge.target.id):continue
                if (edge.temporal.updated_at>at or (edge.temporal.observed_at is not None and edge.temporal.observed_at>at)
                    or not edge.temporal.valid_at(at) or edge.assertion.state in (EpistemicState.INVALIDATED,EpistemicState.SUPERSEDED)):continue
                if destination and edge.sensitivity is not Sensitivity.EXTERNAL_ALLOWED:continue
                try:
                    owners=[self._node(db,n,grant,at,destination=destination) for n in (edge.source,edge.target,edge.evidence)]
                except NemosError as exc:
                    if exc.code in (ErrorCode.NOT_FOUND,ErrorCode.REVISION_CONFLICT,ErrorCode.INVALID_INPUT):continue
                    raise
                if destination and any(owner.sensitivity.value!='external_allowed' for owner in owners):continue
                result.append(edge)
            return GraphResult(edges=tuple(result[:limit]),truncated=truncated or len(result)>limit)
