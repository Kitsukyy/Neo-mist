"""Bounded hybrid recall using explainable reciprocal-rank fusion."""
from datetime import datetime
from enum import StrEnum
import re
from pydantic import Field
from nemos.models import MemoryRecord, Model, Operation
from nemos.contracts import NemosError, ErrorCode
from nemos.recall import LexicalQuery, LexicalRecall
from nemos.semantic import SemanticRecall


class Profile(StrEnum):
    FAST='fast'
    BALANCED='balanced'
    DEEP='deep'


class RecallTuning(Model):
    """Trusted, bounded retrieval options; defaults preserve the original RRF."""
    lexical_weight: float = Field(default=1.0,ge=0.01,le=8,allow_inf_nan=False,strict=True)
    semantic_weight: float = Field(default=1.0,ge=0.01,le=8,allow_inf_nan=False,strict=True)
    rrf_constant: int = Field(default=60,ge=0,le=1000,strict=True)
    candidate_limit: int | None = Field(default=None,ge=1,le=100,strict=True)
    lexical_stopwords: bool = Field(default=False,strict=True)
    normalize_present: bool = Field(default=False,strict=True)


class ChannelRank(Model):
    channel: str
    rank: int = Field(ge=1,strict=True)


class HybridHit(Model):
    record: MemoryRecord
    score: float = Field(allow_inf_nan=False)
    ranks: tuple[ChannelRank,...]


class HybridResult(Model):
    hits: tuple[HybridHit,...]
    profile: Profile
    lexical_calls: int
    semantic_calls: int
    embedding_calls: int
    semantic_fallback: bool
    truncated: bool
    # No guarantee of stable paging across independent calls.
    stable_across_writes: bool = False


class HybridRecall:
    CANDIDATES={Profile.FAST:20,Profile.BALANCED:50,Profile.DEEP:100}
    def __init__(self,store,provider=None,*,tuning: RecallTuning | None=None):
        self.store=store;self.lexical=LexicalRecall(store);self.semantic=SemanticRecall(store,provider)
        self.tuning=RecallTuning() if tuning is None else RecallTuning.model_validate_json(tuning.model_dump_json())

    def recall(self, query: LexicalQuery, *, profile: Profile=Profile.BALANCED) -> HybridResult:
        profile=Profile(profile);query=LexicalQuery.model_validate_json(query.model_dump_json())
        tuning=RecallTuning.model_validate_json(self.tuning.model_dump_json())
        lexical_engine=LexicalRecall(self.store,strip_stopwords=True) if tuning.lexical_stopwords else self.lexical
        base=query.model_dump();base['offset']=0;base['limit']=tuning.candidate_limit or self.CANDIDATES[profile]
        first=LexicalQuery.model_validate(base)
        lexical=lexical_engine.recall(first);channels=[('lexical',tuple(x.record for x in lexical.hits))]
        calls=1;semantic_calls=0;embedding_calls=0;fallback=False;truncated=lexical.truncated or lexical.eligible_count>len(lexical.hits)
        if profile is Profile.DEEP:
            terms=list(dict.fromkeys(re.findall(r'[^\W_]+',query.text.casefold(),re.UNICODE)))
            if len(terms)>1:
                second_data=dict(base);second_data['text']=terms[0]
                second=lexical_engine.recall(LexicalQuery.model_validate(second_data));calls+=1
                channels.append(('lexical_expansion',tuple(x.record for x in second.hits)))
                truncated=truncated or second.truncated or second.eligible_count>len(second.hits)
        if profile is not Profile.FAST:
            semantic_calls=1
            sem=self.semantic.recall(first,allow_fallback=False);fallback=sem.fallback;embedding_calls=sem.provider_calls
            truncated=truncated or sem.truncated
            if not sem.fallback:channels.append(('semantic',tuple(x.record for x in sem.hits)))
        scores={}
        for name,records in channels:
            for index,record in enumerate(records,1):
                key=(record.namespace,record.id)
                if key not in scores:scores[key]=[record,0.0,[]]
                weight=tuning.semantic_weight if name=='semantic' else tuning.lexical_weight
                scores[key][1]+=weight/(tuning.rrf_constant+index);scores[key][2].append(ChannelRank(channel=name,rank=index))
        # Candidates may have changed between calls. Recheck under one transaction.
        hits=[];store=self.store
        with store._transaction() as db:
            store._allowed(query.grant,query.scope,Operation.READ)
            if query.destination:
                row=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',(store._scope(query.scope),query.destination)).fetchone()
                allowed=row is not None and bool(row['allowed']) and datetime.fromisoformat(row['at'])<=query.as_of
            else:allowed=True
            cache={}
            for record,score,ranks in scores.values():
                if tuning.normalize_present:
                    total=sum(tuning.semantic_weight if rank.channel=='semantic' else tuning.lexical_weight for rank in ranks)
                    score/=total
                try:current=store._get(db,record.namespace,record.id,query.scope)
                except NemosError as error:
                    if error.code is ErrorCode.NOT_FOUND:continue
                    raise
                if current.ref()!=record.ref() or not self.lexical._eligible(db,current,query,allowed,cache):continue
                hits.append(HybridHit(record=current,score=score,ranks=tuple(ranks)))
        hits.sort(key=lambda h:(-h.score,str(h.record.id)))
        return HybridResult(hits=tuple(hits[query.offset:query.offset+query.limit]),profile=profile,
                            lexical_calls=calls,semantic_calls=semantic_calls,embedding_calls=embedding_calls,semantic_fallback=fallback,truncated=truncated or len(hits)>query.offset+query.limit)
