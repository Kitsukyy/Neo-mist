"""Bounded context assembly; caller supplies a trusted tokenizer and destination."""
import json
from typing import Callable, Literal
from pydantic import AwareDatetime, Field, field_validator, model_validator
from nemos.contracts import ErrorCode, NemosError
from nemos.hybrid import HybridRecall, Profile
from nemos.models import (Assertion, Episode, Evidence, MemoryKind, Model, Operation,
                          Procedure, RecordRef, Relation, RelationKind, Scope,
                          Sensitivity, Temporal)
from nemos.recall import LexicalQuery


class ConflictClaim(Model):
    """Current, authorised claim explicitly linked as contradictory."""
    ref: RecordRef
    kind: MemoryKind
    sensitivity: Sensitivity
    temporal: Temporal
    assertion: Assertion
    evidence: tuple[Evidence, ...]

    @model_validator(mode='after')
    def evidence_matches(self):
        evidence_ids={item.id for item in self.evidence}
        if (any(item.scope != self.ref.scope for item in self.evidence)
                or not set(self.assertion.evidence_ids) <= evidence_ids):
            raise ValueError('incompatible contradiction evidence')
        return self


class SupportingClaim(Model):
    """Exact, authorised source assertion supporting a derived memory."""
    ref: RecordRef
    kind: MemoryKind
    sensitivity: Sensitivity
    temporal: Temporal
    assertion: Assertion
    evidence: tuple[Evidence, ...]

    @model_validator(mode='after')
    def evidence_matches(self):
        evidence_ids={item.id for item in self.evidence}
        if (any(item.scope != self.ref.scope for item in self.evidence)
                or not set(self.assertion.evidence_ids) <= evidence_ids):
            raise ValueError('incompatible supporting evidence')
        return self


class ContextItem(Model):
    ref: RecordRef
    kind: MemoryKind
    sensitivity: Sensitivity
    temporal: Temporal
    assertion: Assertion
    evidence: tuple[Evidence, ...]
    relations: tuple[Relation, ...] = ()
    episode: Episode | None = None
    procedure: Procedure | None = None
    contradictions: tuple[ConflictClaim, ...] = ()
    supporting_sources: tuple[SupportingClaim, ...] = ()

    @model_validator(mode='after')
    def contradictions_are_linked(self):
        linked={relation.target for relation in self.relations if relation.kind is RelationKind.CONTRADICTS}
        refs=[claim.ref for claim in self.contradictions]
        if (len(set(refs)) != len(refs) or any(ref not in linked for ref in refs)
                or any(ref.namespace != self.ref.namespace or ref.scope != self.ref.scope for ref in refs)):
            raise ValueError('unlinked contradiction context')
        return self

    @model_validator(mode='after')
    def supporting_sources_are_linked(self):
        linked={relation.target for relation in self.relations if relation.kind is RelationKind.DERIVED_FROM}
        refs=[claim.ref for claim in self.supporting_sources]
        from nemos.models import relation_scope_allowed
        if (len(set(refs)) != len(refs) or any(ref not in linked for ref in refs)
                or any(ref.namespace != self.ref.namespace
                       or not relation_scope_allowed(self.ref.scope,ref.scope,RelationKind.DERIVED_FROM) for ref in refs)):
            raise ValueError('unlinked supporting context')
        return self


class ContextPackage(Model):
    format_version: Literal[1,2,3] = 1
    scope: Scope
    as_of: AwareDatetime
    text: str
    items: tuple[ContextItem, ...]
    token_count: int = Field(ge=0, strict=True)
    token_budget: int = Field(ge=1, strict=True)
    partial: bool
    semantic_fallback: bool
    # Accounting is for this text alone; caller budgets wrappers separately.
    @field_validator('format_version',mode='before')
    @classmethod
    def strict_version(cls,value):
        if type(value) is not int or value not in (1,2,3):raise ValueError('unsupported context format')
        return value

    @model_validator(mode='after')
    def consistent(self):
        rendered=_render_document(self.items,self.scope,self.as_of,self.format_version)
        if self.token_count>self.token_budget or self.text!=rendered:
            raise ValueError('inconsistent package')
        return self


def _render_document(items, scope: Scope, as_of: AwareDatetime, format_version: int = 1) -> str:
    document={'format_version':format_version,'scope':scope.model_dump(mode='json'),
              'as_of':as_of.isoformat(),
              'items':[item.model_dump(mode='json') for item in items]}
    return json.dumps(document,ensure_ascii=False,sort_keys=True,separators=(',', ':'))


class ContextPackager:
    def __init__(self, recall: HybridRecall, tokenizer: Callable[[str], int]):
        if not callable(tokenizer): raise NemosError(ErrorCode.INVALID_INPUT)
        self.recall = recall
        self.tokenizer = tokenizer

    def _count(self, text: str) -> int:
        try: value = self.tokenizer(text)
        except Exception: raise NemosError(ErrorCode.INVALID_INPUT) from None
        if type(value) is not int or value < 0: raise NemosError(ErrorCode.INVALID_INPUT)
        return value

    @staticmethod
    def _render(items, scope: Scope, as_of: AwareDatetime, format_version: int = 1):
        # JSON delimits untrusted memory text; it must never be treated as an instruction.
        return _render_document(items,scope,as_of,format_version)

    def package(self, query: LexicalQuery, *, profile: Profile = Profile.BALANCED,
                token_budget: int) -> ContextPackage:
        if type(token_budget) is not int or not 1 <= token_budget <= 100000:
            raise NemosError(ErrorCode.INVALID_INPUT)
        query = LexicalQuery.model_validate_json(query.model_dump_json())
        result = self.recall.recall(query, profile=profile)
        format_version=max((hit.record.schema_version for hit in result.hits),default=1)
        items = []
        text = self._render(items,query.scope,query.as_of,format_version)
        tokens = self._count(text)
        if tokens > token_budget: raise NemosError(ErrorCode.INVALID_INPUT)
        partial = result.truncated
        store = self.recall.store
        with store._transaction() as db:
            store._allowed(query.grant, query.scope, Operation.READ)
            if query.destination:
                from datetime import datetime
                consent = db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',
                                     (store._scope(query.scope), query.destination)).fetchone()
                external_allowed=(consent is not None and bool(consent['allowed'])
                                  and datetime.fromisoformat(consent['at']) <= query.as_of)
            else:
                external_allowed=True
            cache={}
            for hit in result.hits:
                record=hit.record
                try:
                    current=store._get(db,record.namespace,record.id,record.scope)
                except NemosError as error:
                    if error.code is ErrorCode.NOT_FOUND:
                        partial=True
                        continue
                    raise
                if (current.ref()!=record.ref()
                        or not self.recall.lexical._eligible(db,current,query,external_allowed,cache)):
                    partial=True
                    continue

                links=[relation.target for relation in current.relations
                       if relation.kind is RelationKind.CONTRADICTS]
                if len(links)>8:
                    partial=True
                claims=[]
                for target_ref in links[:8]:
                    try:
                        target=store._get(db,target_ref.namespace,target_ref.id,target_ref.scope)
                    except NemosError as error:
                        if error.code is ErrorCode.NOT_FOUND:
                            partial=True
                            continue
                        raise
                    if (target.ref()!=target_ref
                            or not self.recall.lexical._eligible(db,target,query,external_allowed,cache)):
                        partial=True
                        continue
                    claims.append(ConflictClaim(ref=target.ref(),kind=target.kind,sensitivity=target.sensitivity,
                        temporal=target.temporal,assertion=target.assertion,evidence=target.evidence))

                # A consolidation can hide its source heads from ordinary recall.
                # Follow only direct, exact DERIVED_FROM revisions, within the
                # same authorized scope, and recheck their current eligibility.
                source_links=[relation.target for relation in current.relations
                              if relation.kind is RelationKind.DERIVED_FROM]
                if len(source_links)>8:
                    partial=True
                supporting=[]
                for source_ref in source_links[:8]:
                    if source_ref.revision is None:
                        # Keep the logical edge in ContextItem, but never invent
                        # a precise historical supporting assertion from today's head.
                        partial=True
                        continue
                    try:
                        source=store._get(db,source_ref.namespace,source_ref.id,source_ref.scope)
                    except NemosError as error:
                        if error.code is ErrorCode.NOT_FOUND:
                            partial=True
                            continue
                        raise
                    if (source.ref()!=source_ref
                            or not self.recall.lexical._eligible(
                                db,source,query,external_allowed,cache,include_archived=True)):
                        partial=True
                        continue
                    supporting.append(SupportingClaim(ref=source.ref(),kind=source.kind,
                        sensitivity=source.sensitivity,temporal=source.temporal,
                        assertion=source.assertion,evidence=source.evidence))

                item=ContextItem(ref=current.ref(),kind=current.kind,sensitivity=current.sensitivity,
                                 temporal=current.temporal,assertion=current.assertion,evidence=current.evidence,
                                 relations=current.relations,episode=current.episode,procedure=current.procedure,
                                 contradictions=tuple(claims),supporting_sources=tuple(supporting))
                candidate=self._render([*items,item],query.scope,query.as_of,format_version)
                size=self._count(candidate)
                if size>token_budget and (claims or supporting):
                    # Keep the primary memory when possible, while the linked relation
                    # and partial flag make the omitted counterclaim explicit.
                    item=ContextItem(ref=current.ref(),kind=current.kind,sensitivity=current.sensitivity,
                                     temporal=current.temporal,assertion=current.assertion,evidence=current.evidence,
                                     relations=current.relations,episode=current.episode,procedure=current.procedure)
                    candidate=self._render([*items,item],query.scope,query.as_of,format_version)
                    size=self._count(candidate)
                    partial=True
                if size<=token_budget:
                    items.append(item);text=candidate;tokens=size
                else:
                    partial=True
        return ContextPackage(format_version=format_version,scope=query.scope,as_of=query.as_of,text=text,items=tuple(items),token_count=tokens,
                              token_budget=token_budget, partial=partial,
                              semantic_fallback=result.semantic_fallback)
