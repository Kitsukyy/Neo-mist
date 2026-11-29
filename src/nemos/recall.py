"""Deterministic lexical and temporal recall over the local SQLite index."""
import re
from uuid import UUID
from pydantic import AwareDatetime, Field, model_validator
from nemos.models import (AccessGrant, EpistemicState, Lifecycle, MemoryKind, MemoryRecord,
                          Model, Operation, Scope, Sensitivity)
from nemos.serialization import loads
from nemos.contracts import ErrorCode, NemosError


class LexicalQuery(Model):
    scope: Scope
    grant: AccessGrant
    text: str = Field(min_length=1,max_length=16000)
    as_of: AwareDatetime
    limit: int = Field(default=5,ge=1,le=100,strict=True)
    offset: int = Field(default=0,ge=0,le=5000,strict=True)
    kinds: tuple[MemoryKind,...] = ()
    states: tuple[EpistemicState,...] = ()
    observed_from: AwareDatetime | None = None
    observed_until: AwareDatetime | None = None
    allow_remote_embedding: bool = Field(default=False, strict=True)
    embedding_sensitivity: Sensitivity = Sensitivity.LOCAL_ONLY
    destination: str | None = Field(default=None,pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$')

    @model_validator(mode='after')
    def validate_query(self):
        if not self.grant.allows(self.scope,Operation.READ):raise ValueError('scope or operation denied')
        if not self.text.strip():raise ValueError('empty query')
        if self.observed_from is not None and self.observed_until is not None and self.observed_until<=self.observed_from:raise ValueError('invalid time interval')
        if len(set(self.kinds))!=len(self.kinds) or len(set(self.states))!=len(self.states):raise ValueError('duplicate filter')
        return self


class LexicalHit(Model):
    record: MemoryRecord
    bm25: float = Field(allow_inf_nan=False)
    reason: str = 'lexical_match'


class LexicalResult(Model):
    hits: tuple[LexicalHit,...]
    offset: int
    eligible_count: int
    truncated: bool
    # Offset pages are not a transaction snapshot across separate calls.
    stable_across_writes: bool = False


class LexicalRecall:
    MAX_CANDIDATES=5000
    # Generic function words only; no entities, domains or benchmark answers.
    STOPWORDS=frozenset('a o as os um uma uns umas de do da dos das e é em no na nos nas para por com que qual quais como quando onde quanto quanta quantos quantas se ao aos à às foi são ser eu meu minha seu sua você voces vocês the a an of in on is are was were which what how why to for and or my your do does can could please'.split())
    def __init__(self,store,*,strip_stopwords=False):
        if type(strip_stopwords) is not bool:raise NemosError(ErrorCode.INVALID_INPUT)
        self.store=store;self.strip_stopwords=strip_stopwords

    def recall(self, query: LexicalQuery) -> LexicalResult:
        query=LexicalQuery.model_validate_json(query.model_dump_json())
        terms=list(dict.fromkeys(re.findall(r'[^\W_]+',query.text.casefold(),re.UNICODE)))
        if self.strip_stopwords:terms=[term for term in terms if term not in self.STOPWORDS]
        terms=terms[:16]
        expression=' OR '.join('"'+term[:48]+'"' for term in terms)
        store=self.store
        with store._transaction() as db:
            store._allowed(query.grant,query.scope,Operation.READ)
            if not expression:return LexicalResult(hits=(),offset=query.offset,eligible_count=0,truncated=False)
            rows=db.execute('''SELECT r.payload,bm25(search) AS score FROM search JOIN records r ON r.id=search.id
                WHERE search MATCH ? AND r.scope=? ORDER BY bm25(search),r.id LIMIT ?''',
                (expression,store._scope(query.scope),self.MAX_CANDIDATES+1)).fetchall()
            truncated=len(rows)>self.MAX_CANDIDATES;rows=rows[:self.MAX_CANDIDATES]
            if query.destination:
                from datetime import datetime
                row=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',
                               (store._scope(query.scope),query.destination)).fetchone()
                external_allowed=row is not None and bool(row['allowed']) and datetime.fromisoformat(row['at'])<=query.as_of
            else:external_allowed=True
            hits=[];cache={}
            for row in rows:
                record=loads(row['payload'])
                if self._eligible(db,record,query,external_allowed,cache):
                    hits.append(LexicalHit(record=record,bm25=row['score']))
            return LexicalResult(hits=tuple(hits[query.offset:query.offset+query.limit]),offset=query.offset,
                                 eligible_count=len(hits),truncated=truncated)

    def _eligible(self, db, record, query, external_allowed, cache, *, include_archived=False):
        # Context packaging may follow an exact DERIVED_FROM edge to disclose a
        # source assertion. Direct recall still hides archived sources by default.
        if (not include_archived
                and db.execute('SELECT 1 FROM archived_sources WHERE source_id=?',(str(record.id),)).fetchone()):return False
        if record.application is not None and not record.application.context_eligible:return False
        if query.kinds and record.kind not in query.kinds:return False
        if query.states and record.assertion.state not in query.states:return False
        observed=record.temporal.observed_at
        if query.observed_from is not None and (observed is None or observed<query.observed_from):return False
        if query.observed_until is not None and (observed is None or observed>=query.observed_until):return False
        if not external_allowed:return False
        lineage=[str(record.id)]+[r[0] for r in db.execute("""WITH RECURSIVE ancestors(id) AS (
            SELECT parent FROM links WHERE child=? UNION SELECT l.parent FROM links l JOIN ancestors a ON l.child=a.id)
            SELECT id FROM ancestors""",(str(record.id),))]
        for key in lineage:
            if key not in cache:cache[key]=self.store._linked_record(db,record.namespace,UUID(key),query.grant)
            item=cache[key]
            if query.destination is not None and item.scope != query.scope:
                consent=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',
                    (self.store._scope(item.scope),query.destination)).fetchone()
                from datetime import datetime
                if consent is None or not consent['allowed'] or datetime.fromisoformat(consent['at'])>query.as_of:return False
            if ((item.application is not None and not item.application.context_eligible)
                or item.lifecycle is not Lifecycle.ACTIVE or item.assertion.state in (EpistemicState.INVALIDATED,EpistemicState.SUPERSEDED)
                or item.temporal.updated_at>query.as_of or (item.temporal.observed_at is not None and item.temporal.observed_at>query.as_of)
                or any(e.observed_at is not None and e.observed_at>query.as_of for e in item.evidence)
                or (item.episode is not None and any(e.occurred_at>query.as_of for e in item.episode.events)) or not item.temporal.valid_at(query.as_of)
                or (query.destination is not None and item.sensitivity is not Sensitivity.EXTERNAL_ALLOWED)):
                return False
        return True
