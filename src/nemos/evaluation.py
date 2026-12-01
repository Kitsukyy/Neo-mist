"""Bounded, real retrieval/package evaluation against explicit labelled cases."""
import time
import unicodedata
from uuid import UUID
from pydantic import Field, model_validator
from nemos.adapt import Assessment, EvaluationDataset, Trial, evaluate
from nemos.contracts import ErrorCode, NemosError
from nemos.hybrid import HybridRecall, Profile
from nemos.models import Model
from nemos.packaging import ContextPackager
from nemos.recall import LexicalQuery


class EvaluationCase(Model):
    id: UUID
    query: LexicalQuery
    relevant: frozenset[UUID] = Field(min_length=1,max_length=1000)


class EvaluationRun(Model):
    dataset: EvaluationDataset
    assessment: Assessment
    strategy_calls: int = Field(ge=0, strict=True)
    partial_results: int = Field(ge=0, strict=True)
    semantic_fallbacks: int = Field(ge=0, strict=True)
    elapsed_seconds: float = Field(ge=0, allow_inf_nan=False)


def evaluate_retrieval(engine: HybridRecall, cases: tuple[EvaluationCase,...], *, dataset_id: UUID,
                       baseline: Profile, candidate: Profile, k: int,
                       packager: ContextPackager | None = None, token_budget: int | None = None) -> EvaluationRun:
    """Run both actual strategies on the same authorised, externally labelled cases.

    If packager is supplied, score only records that fit in the actual package.
    Judgement provenance and separation from training must be enforced by the caller.
    """
    if not isinstance(dataset_id,UUID) or not isinstance(cases,(tuple,list)) or not 1<=len(cases)<=500 or type(k) is not int or not 1<=k<=100:
        raise NemosError(ErrorCode.INVALID_INPUT)
    if any(not isinstance(x,EvaluationCase) for x in cases):raise NemosError(ErrorCode.INVALID_INPUT)
    try:baseline=Profile(baseline);candidate=Profile(candidate)
    except (TypeError,ValueError):raise NemosError(ErrorCode.INVALID_INPUT) from None
    cases=tuple(EvaluationCase.model_validate_json(x.model_dump_json()) for x in cases)
    if len({x.id for x in cases})!=len(cases):raise NemosError(ErrorCode.INVALID_INPUT)
    normalized={unicodedata.normalize('NFC',x.query.text).strip().casefold() for x in cases}
    if len(normalized)!=len(cases):raise NemosError(ErrorCode.INVALID_INPUT)
    if baseline==candidate:raise NemosError(ErrorCode.INVALID_INPUT)
    if any(x.query.scope!=cases[0].query.scope or x.query.grant.actor!=cases[0].query.grant.actor for x in cases):
        raise NemosError(ErrorCode.SCOPE_DENIED)
    if packager is not None and (packager.recall is not engine or type(token_budget) is not int or token_budget<1):raise NemosError(ErrorCode.INVALID_INPUT)
    if packager is None and token_budget is not None:raise NemosError(ErrorCode.INVALID_INPUT)
    trials=[];partial=0;fallback=0;start=time.perf_counter()
    for case in cases:
        data=case.query.model_dump();data['offset']=0;data['limit']=k
        query=LexicalQuery.model_validate(data);rankings=[]
        for profile in (baseline,candidate):
            if packager is None:
                result=engine.recall(query,profile=profile)
                rankings.append(tuple(hit.record.id for hit in result.hits))
                partial+=int(result.truncated);fallback+=int(result.semantic_fallback)
            else:
                result=packager.package(query,profile=profile,token_budget=token_budget)
                rankings.append(tuple(item.ref.id for item in result.items))
                partial+=int(result.partial);fallback+=int(result.semantic_fallback)
        trials.append(Trial(query_id=case.id,relevant=case.relevant,baseline=rankings[0],candidate=rankings[1]))
    dataset=EvaluationDataset(id=dataset_id,scope=cases[0].query.scope,baseline=baseline,candidate=candidate,k=k,trials=tuple(trials))
    return EvaluationRun(dataset=dataset,assessment=evaluate(dataset.trials,k),strategy_calls=2*len(cases),
                         partial_results=partial,semantic_fallbacks=fallback,elapsed_seconds=time.perf_counter()-start)
