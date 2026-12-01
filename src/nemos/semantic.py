"""Optional local embedding interface and rebuildable SQLite vector index."""
from datetime import datetime
import json, math
from typing import Protocol
from pydantic import Field
from nemos.contracts import ErrorCode, NemosError, ReadQuery
from nemos.models import AccessGrant, EpistemicState, Lifecycle, MemoryRecord, Model, Operation, RecordRef
from nemos.recall import LexicalQuery, LexicalRecall
from nemos.serialization import loads


class EmbeddingModel(Model):
    id: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$')
    version: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$')
    dimension: int = Field(ge=1,le=4096,strict=True)
    local: bool = Field(strict=True)


class EmbeddingProvider(Protocol):
    model: EmbeddingModel
    def embed(self,text: str) -> list[float]: ...


class SemanticHit(Model):
    record: MemoryRecord
    score: float = Field(allow_inf_nan=False)


class SemanticResult(Model):
    hits: tuple[SemanticHit,...]
    fallback: bool
    reason: str
    truncated: bool
    model: EmbeddingModel | None = None
    provider_calls: int = 0


def _normal(vector,dimension):
    if not isinstance(vector,(tuple,list)) or len(vector)!=dimension or any(type(x) not in (float,int) or not math.isfinite(x) for x in vector):
        raise ValueError('invalid vector')
    norm=math.sqrt(sum(float(x)*float(x) for x in vector))
    if not math.isfinite(norm) or norm <= 0:raise ValueError('invalid norm')
    return [float(x)/norm for x in vector]


class SemanticRecall:
    MAX_CANDIDATES=5000
    def __init__(self,store,provider: EmbeddingProvider | None=None):
        self.store=store;self.provider=provider;self.lexical=LexicalRecall(store)

    def _model(self):
        model=EmbeddingModel.model_validate_json(self.provider.model.model_dump_json())
        if not model.local and not (callable(getattr(self.provider,'embed_record',None)) and callable(getattr(self.provider,'embed_recall',None))):
            raise NemosError(ErrorCode.SCOPE_DENIED)
        return model

    def index_record(self,ref: RecordRef,grant: AccessGrant,*,at) -> None:
        if self.provider is None:raise NemosError(ErrorCode.INVALID_INPUT)
        model=self._model();ref=RecordRef.model_validate_json(ref.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        from pydantic import AwareDatetime,TypeAdapter
        at=TypeAdapter(AwareDatetime).validate_python(at)
        store=self.store
        with store._transaction() as db:
            store._allowed(grant,ref.scope,Operation.INDEX);store._allowed(grant,ref.scope,Operation.READ)
            record=store._get(db,ref.namespace,ref.id,ref.scope)
            if record.ref()!=ref:raise NemosError(ErrorCode.REVISION_CONFLICT)
            check=LexicalQuery(scope=ref.scope,grant=grant,text=record.assertion.content,as_of=at)
            if not self.lexical._eligible(db,record,check,True,{}):raise NemosError(ErrorCode.INVALID_INPUT)
        try:
            if not model.local:
                raw=self.provider.embed_record(record,grant,at,store)
            else:
                raw=getattr(self.provider,'embed_document',self.provider.embed)(record.assertion.content)
            vector=_normal(raw,model.dimension)
        except NemosError:raise
        except Exception:raise NemosError(ErrorCode.INVALID_INPUT) from None
        with store._transaction() as db:
            store._allowed(grant,ref.scope,Operation.INDEX);store._allowed(grant,ref.scope,Operation.READ)
            current=store._get(db,ref.namespace,ref.id,ref.scope)
            if current.ref()!=ref or current!=record:raise NemosError(ErrorCode.REVISION_CONFLICT)
            if not self.lexical._eligible(db,current,check,True,{}):raise NemosError(ErrorCode.INVALID_INPUT)
            row=db.execute('SELECT dimension FROM vector_models WHERE model=? AND version=?',(model.id,model.version)).fetchone()
            if row and row[0]!=model.dimension:raise NemosError(ErrorCode.INVALID_INPUT)
            db.execute('INSERT OR IGNORE INTO vector_models VALUES(?,?,?)',(model.id,model.version,model.dimension))
            db.execute('INSERT INTO vectors VALUES(?,?,?,?,?) ON CONFLICT(record_id,model,version) DO UPDATE SET revision=excluded.revision,vector=excluded.vector',
                       (str(ref.id),ref.revision,model.id,model.version,json.dumps(vector,allow_nan=False,separators=(',',':'))))
            store._governance_event(db,grant,ref.scope,'vector_index',at,str(ref.id),ref.revision)

    def reindex(self, refs: tuple[RecordRef, ...], grant: AccessGrant, *, at) -> tuple[tuple[RecordRef, ErrorCode | None], ...]:
        """Explicit bounded reindex; each item is independent and errors are sanitized."""
        if not isinstance(refs,(tuple,list)) or len(refs)>100:raise NemosError(ErrorCode.INVALID_INPUT)
        results=[]
        for ref in refs:
            try:
                self.index_record(ref,grant,at=at);results.append((ref,None))
            except NemosError as error:results.append((ref,error.code))
        return tuple(results)

    def _fallback(self,query,reason,provider_calls=0):
        result=self.lexical.recall(query)
        return SemanticResult(hits=tuple(SemanticHit(record=x.record,score=-x.bm25) for x in result.hits),
                              fallback=True,reason=reason,truncated=result.truncated,provider_calls=provider_calls)

    def recall(self, query: LexicalQuery, *, allow_fallback: bool = True) -> SemanticResult:
        query=LexicalQuery.model_validate_json(query.model_dump_json());store=self.store
        with store._transaction() as db:store._allowed(query.grant,query.scope,Operation.READ)
        if self.provider is None:
            return self._fallback(query,'provider_unavailable') if allow_fallback else SemanticResult(hits=(),fallback=True,reason='provider_unavailable',truncated=False)
        try: model=self._model()
        except Exception:
            return self._fallback(query,'provider_unavailable') if allow_fallback else SemanticResult(hits=(),fallback=True,reason='provider_unavailable',truncated=False)
        # Probe the existing eligible index before loading an optional model or
        # spending a remote query. Eligibility is rechecked again after inference.
        with store._transaction() as db:
            store._allowed(query.grant,query.scope,Operation.READ)
            if query.destination:
                consent=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',(store._scope(query.scope),query.destination)).fetchone()
                disclose=consent is not None and bool(consent['allowed']) and datetime.fromisoformat(consent['at'])<=query.as_of
            else:disclose=True
            rows=db.execute('''SELECT r.payload,v.revision,m.dimension FROM vectors v JOIN records r ON r.id=v.record_id
                JOIN vector_models m ON v.model=m.model AND v.version=m.version
                WHERE r.scope=? AND v.model=? AND v.version=? ORDER BY r.id LIMIT ?''',
                (store._scope(query.scope),model.id,model.version,self.MAX_CANDIDATES)).fetchall()
            cache={};eligible=False
            for row in rows:
                record=loads(row['payload'])
                if (row['revision']==record.revision and row['dimension']==model.dimension
                        and self.lexical._eligible(db,record,query,disclose,cache)):
                    eligible=True;break
        if not eligible:
            return self._fallback(query,'index_unavailable') if allow_fallback else SemanticResult(hits=(),fallback=True,reason='index_unavailable',truncated=False)
        try:
            if not model.local:
                raw=self.provider.embed_recall(query,store)
            else:
                raw=getattr(self.provider,'embed_query',self.provider.embed)(query.text)
            needle=_normal(raw,model.dimension)
        except Exception as error:
            denied=isinstance(error,NemosError) and error.code is ErrorCode.SCOPE_DENIED
            budget=isinstance(error,NemosError) and error.code is ErrorCode.BUDGET_EXHAUSTED
            calls=0 if denied or budget else 1
            limited=isinstance(error,NemosError) and error.code is ErrorCode.RATE_LIMIT
            reason='budget_exhausted' if budget else 'rate_limited' if limited else 'remote_disclosure_denied' if denied else 'provider_unavailable'
            return self._fallback(query,reason,calls) if allow_fallback else SemanticResult(hits=(),fallback=True,reason=reason,truncated=False,provider_calls=calls)
        with store._transaction() as db:
            store._allowed(query.grant,query.scope,Operation.READ)
            rows=db.execute('''SELECT r.payload,v.vector,v.revision,m.dimension FROM vectors v JOIN records r ON r.id=v.record_id
                JOIN vector_models m ON v.model=m.model AND v.version=m.version
                WHERE r.scope=? AND v.model=? AND v.version=? ORDER BY r.id LIMIT ?''',
                (store._scope(query.scope),model.id,model.version,self.MAX_CANDIDATES+1)).fetchall()
            truncated=len(rows)>self.MAX_CANDIDATES;rows=rows[:self.MAX_CANDIDATES]
            if query.destination:
                c=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',(store._scope(query.scope),query.destination)).fetchone()
                allowed=c is not None and bool(c['allowed']) and datetime.fromisoformat(c['at'])<=query.as_of
            else:allowed=True
            hits=[];cache={}
            for row in rows:
                record=loads(row['payload'])
                if row['revision']!=record.revision or row['dimension']!=model.dimension:continue
                if not self.lexical._eligible(db,record,query,allowed,cache):continue
                try:vector=_normal(json.loads(row['vector']),model.dimension)
                except (ValueError,TypeError,OverflowError):raise NemosError(ErrorCode.STORAGE_UNAVAILABLE) from None
                score=sum(a*b for a,b in zip(needle,vector))
                hits.append(SemanticHit(record=record,score=score))
            hits.sort(key=lambda h:(-h.score,str(h.record.id)))
            if hits:
                return SemanticResult(hits=tuple(hits[query.offset:query.offset+query.limit]),fallback=False,reason='semantic',truncated=truncated or len(hits)>query.offset+query.limit,model=model,provider_calls=1)
        return self._fallback(query,'index_unavailable',1) if allow_fallback else SemanticResult(hits=(),fallback=True,reason='index_unavailable',truncated=False,provider_calls=1)
