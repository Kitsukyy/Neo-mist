"""Reviewable extractive consolidation: no generative synthesis."""
from uuid import UUID
from pydantic import AwareDatetime,Field,model_validator
from nemos.contracts import ErrorCode,NemosError
from nemos.recall import LexicalQuery,LexicalRecall
from nemos.models import (AccessGrant,Assertion,EpistemicState,Lifecycle,MemoryKind,MemoryRecord,
    Model,Operation,RecordRef,Relation,RelationKind,Scope,Sensitivity,Temporal)


class Proposal(Model):
    id: UUID
    namespace: UUID
    scope: Scope
    sources: tuple[RecordRef,...] = Field(min_length=2,max_length=8)
    at: AwareDatetime
    content: str = Field(min_length=1,max_length=2000)

    @model_validator(mode='after')
    def valid(self):
        if len({(r.namespace,r.id) for r in self.sources})!=len(self.sources):raise ValueError('duplicate source')
        if any(r.scope!=self.scope or r.namespace!=self.namespace for r in self.sources):raise ValueError('scope mismatch')
        if any(r.id==self.id for r in self.sources):raise ValueError('self reference')
        return self


class Consolidation:
    def __init__(self,store):self.store=store

    def _read(self,db,refs,grant,at):
        store=self.store;records=[]
        for ref in refs:
            store._allowed(grant,ref.scope,Operation.READ)
            item=store._get(db,ref.namespace,ref.id,ref.scope)
            if item.ref()!=ref:raise NemosError(ErrorCode.REVISION_CONFLICT)
            query=LexicalQuery(scope=ref.scope,grant=grant,text=item.assertion.content,as_of=at)
            if not LexicalRecall(store)._eligible(db,item,query,True,{}):raise NemosError(ErrorCode.INVALID_INPUT)
            records.append(item)
        return records

    @staticmethod
    def _content(records):
        # Collapse only identical complete assertions, not just matching prose.
        # Every source remains a distinct relation, so provenance is preserved.
        unique={}
        for record in records:
            key=record.assertion.model_dump_json()
            unique.setdefault(key,'['+record.assertion.state.value+'] '+record.assertion.content)
        return '\n\n'.join(unique.values())

    def prepare(self, sources: tuple[RecordRef,...],grant: AccessGrant,*,proposal_id: UUID,at) -> Proposal:
        from pydantic import AwareDatetime,TypeAdapter
        at=TypeAdapter(AwareDatetime).validate_python(at)
        grant=AccessGrant.model_validate_json(grant.model_dump_json())
        refs=tuple(RecordRef.model_validate_json(r.model_dump_json()) for r in sources)
        if not 2<=len(refs)<=8 or len({(r.namespace,r.id) for r in refs})!=len(refs):raise NemosError(ErrorCode.INVALID_INPUT)
        scope=refs[0].scope;namespace=refs[0].namespace
        if any(r.scope!=scope or r.namespace!=namespace for r in refs):raise NemosError(ErrorCode.SCOPE_DENIED)
        with self.store._transaction() as db:
            records=self._read(db,refs,grant,at)
            try:return Proposal(id=proposal_id,namespace=namespace,scope=scope,sources=refs,at=at,content=self._content(records))
            except ValueError:raise NemosError(ErrorCode.INVALID_INPUT) from None

    def apply(self, proposal: Proposal, grant: AccessGrant) -> RecordRef:
        proposal=Proposal.model_validate_json(proposal.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json());store=self.store
        with store._transaction() as db:
            store._allowed(grant,proposal.scope,Operation.CREATE)
            records=self._read(db,proposal.sources,grant,proposal.at)
            if self._content(records)!=proposal.content:raise NemosError(ErrorCode.INVALID_INPUT)
            expiry=[r.temporal.valid_until for r in records if r.temporal.valid_until is not None]
            starts=[r.temporal.valid_from for r in records if r.temporal.valid_from is not None]
            sensitivity=Sensitivity.LOCAL_ONLY if any(r.sensitivity is Sensitivity.LOCAL_ONLY for r in records) else Sensitivity.EXTERNAL_ALLOWED
            record=MemoryRecord(namespace=proposal.namespace,id=proposal.id,revision=1,scope=proposal.scope,kind=MemoryKind.SEMANTIC,
                sensitivity=sensitivity,assertion=Assertion(content=proposal.content,state=EpistemicState.HYPOTHESIS),
                temporal=Temporal(recorded_at=proposal.at,updated_at=proposal.at,valid_from=max(starts) if starts else None,valid_until=min(expiry) if expiry else None),
                relations=tuple(Relation(kind=RelationKind.DERIVED_FROM,target=r.ref()) for r in records))
            if record.namespace!=store.namespace:raise NemosError(ErrorCode.INVALID_INPUT)
            row=db.execute('SELECT payload FROM records WHERE id=?',(str(record.id),)).fetchone()
            if row:
                from nemos.serialization import loads
                if loads(row[0])==record:return record.ref()
                raise NemosError(ErrorCode.ALREADY_EXISTS)
            if db.execute('SELECT 1 FROM registry.deleted WHERE id=?',(str(record.id),)).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
            store._refs(db,record,grant);store._save(db,record);store._event(db,'consolidate',record,grant,proposal.at)
            return record.ref()

    def archive(self, summary: RecordRef, sources: tuple[RecordRef, ...], grant: AccessGrant, *, at) -> int:
        """Hide unchanged source heads from recall, retaining them and their evidence."""
        from pydantic import TypeAdapter
        at=TypeAdapter(AwareDatetime).validate_python(at)
        summary=RecordRef.model_validate_json(summary.model_dump_json())
        grant=AccessGrant.model_validate_json(grant.model_dump_json())
        sources=tuple(RecordRef.model_validate_json(x.model_dump_json()) for x in sources)
        if not 2<=len(sources)<=8 or len({r.id for r in sources})!=len(sources):raise NemosError(ErrorCode.INVALID_INPUT)
        store=self.store
        with store._transaction() as db:
            store._allowed(grant,summary.scope,Operation.GOVERN);store._allowed(grant,summary.scope,Operation.READ)
            target=store._get(db,summary.namespace,summary.id,summary.scope)
            if target.ref()!=summary:raise NemosError(ErrorCode.REVISION_CONFLICT)
            if any(r.scope!=summary.scope or r.namespace!=summary.namespace for r in sources):raise NemosError(ErrorCode.SCOPE_DENIED)
            if target.temporal.updated_at>at:raise NemosError(ErrorCode.INVALID_INPUT)
            linked=tuple(rel.target for rel in target.relations if rel.kind is RelationKind.DERIVED_FROM)
            if linked!=sources:raise NemosError(ErrorCode.INVALID_INPUT)
            existing=[db.execute('SELECT summary_id FROM archived_sources WHERE source_id=?',(str(ref.id),)).fetchone() for ref in sources]
            if all(row is not None and row[0]==str(summary.id) for row in existing):return 0
            if any(row is not None for row in existing):raise NemosError(ErrorCode.REFERENTIAL_CONFLICT)
            records=self._read(db,sources,grant,at)
            if self._content(records)!=target.assertion.content:raise NemosError(ErrorCode.INVALID_INPUT)
            # Ensure the summary itself is currently eligible and visible.
            query=LexicalQuery(scope=summary.scope,grant=grant,text=target.assertion.content,as_of=at)
            if not LexicalRecall(store)._eligible(db,target,query,True,{}):raise NemosError(ErrorCode.INVALID_INPUT)
            for record in records:
                db.execute('INSERT INTO archived_sources VALUES(?,?,?)',(str(record.id),str(summary.id),store._scope(summary.scope)))
            store._governance_event(db,grant,summary.scope,'archive_sources',at,str(summary.id),summary.revision)
            return len(records)

    def restore_sources(self, summary: RecordRef, grant: AccessGrant, *, at) -> int:
        """Re-expose archived sources without modifying their content or revisions."""
        from pydantic import TypeAdapter
        at=TypeAdapter(AwareDatetime).validate_python(at)
        summary=RecordRef.model_validate_json(summary.model_dump_json())
        grant=AccessGrant.model_validate_json(grant.model_dump_json());store=self.store
        with store._transaction() as db:
            store._allowed(grant,summary.scope,Operation.GOVERN);store._allowed(grant,summary.scope,Operation.READ)
            record=store._get(db,summary.namespace,summary.id,summary.scope)
            if record.ref()!=summary:raise NemosError(ErrorCode.REVISION_CONFLICT)
            if at<record.temporal.updated_at:raise NemosError(ErrorCode.INVALID_INPUT)
            count=db.execute('DELETE FROM archived_sources WHERE summary_id=? AND scope=?',(str(summary.id),store._scope(summary.scope))).rowcount
            if count:store._governance_event(db,grant,summary.scope,'restore_sources',at,str(summary.id),summary.revision)
            return count

    def find_duplicates(self, scope: Scope, grant: AccessGrant, *, at, limit: int = 20):
        """Suggest only exact canonical duplicates; no merge or implicit mutation."""
        from pydantic import TypeAdapter
        from nemos.ingestion import _fingerprint
        from nemos.serialization import loads
        at=TypeAdapter(AwareDatetime).validate_python(at);scope=Scope.model_validate_json(scope.model_dump_json())
        grant=AccessGrant.model_validate_json(grant.model_dump_json())
        if type(limit) is not int or not 1<=limit<=100:raise NemosError(ErrorCode.INVALID_INPUT)
        store=self.store
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.READ)
            rows=db.execute('SELECT payload FROM records WHERE scope=? ORDER BY id LIMIT 5001',(store._scope(scope),)).fetchall()
            groups={};cache={}
            for row in rows[:5000]:
                record=loads(row['payload'])
                q=LexicalQuery(scope=scope,grant=grant,text=record.assertion.content,as_of=at)
                if LexicalRecall(store)._eligible(db,record,q,True,cache):
                    groups.setdefault(_fingerprint(record,request=False),[]).append(record.ref())
            duplicates=tuple(tuple(values) for values in groups.values() if len(values)>1)
            return duplicates[:limit],len(rows)>5000 or len(duplicates)>limit
