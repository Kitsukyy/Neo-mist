"""Bounded decision evaluation. Scores are utilities, never probabilities.

No tools, inference, permission changes or recursive evaluation live here.
Trusted callers construct criteria; untrusted context is only descriptive data.
"""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4
from pydantic import Field, model_validator
from mist.schemas import StrictModel


class Evidence(StrictModel):
    reference: str = Field(min_length=1, max_length=256)
    kind: Literal['measurement', 'confirmed', 'inference', 'hypothesis']
    observed_at: datetime
    expires_at: datetime | None = None
    scope: str = Field(min_length=1, max_length=256)

    @model_validator(mode='after')
    def times(self):
        if self.observed_at.tzinfo is None or self.expires_at is not None and (self.expires_at.tzinfo is None or self.expires_at <= self.observed_at):
            raise ValueError('Aware ordered evidence timestamps required')
        return self


class Alternative(StrictModel):
    id: str = Field(min_length=1, max_length=100)
    description: str = Field(default='', max_length=500)
    available: bool = True
    criteria: dict[str, float] = Field(default_factory=dict, max_length=16)
    risks: tuple[str, ...] = Field(default=(), max_length=16)
    constraints: tuple[str, ...] = Field(default=(), max_length=16)
    evidence: tuple[Evidence, ...] = Field(default=(), max_length=32)

    @model_validator(mode='after')
    def finite(self):
        import math
        if any(not k or len(k)>80 or not math.isfinite(v) or not 0<=v<=1 for k,v in self.criteria.items()):
            raise ValueError('Criteria require finite normalized utility values')
        return self


class DecisionPolicy(StrictModel):
    weights: dict[str, float] = Field(default_factory=lambda: {'suitability': 1.0}, min_length=1, max_length=16)
    max_alternatives: int = Field(default=16, ge=1, le=64)
    missing: Literal['exclude', 'zero'] = 'exclude'
    forbidden_risks: tuple[str, ...] = Field(default=(), max_length=16)

    @model_validator(mode='after')
    def finite(self):
        import math
        if any(not k or len(k)>80 or not math.isfinite(v) or v<0 for k,v in self.weights.items()) or not math.isfinite(sum(self.weights.values())) or sum(self.weights.values())<=0:
            raise ValueError('Positive finite weights required')
        return self


class DecisionRequest(StrictModel):
    objective: str = Field(min_length=1, max_length=2000)
    context: str = Field(default='', max_length=4000)
    scope: str = Field(min_length=1, max_length=256)
    alternatives: tuple[Alternative, ...] = Field(min_length=1, max_length=64)
    constraints: tuple[str, ...] = Field(default=(), max_length=16)
    manual: str | None = None

    @model_validator(mode='after')
    def unique(self):
        if len({a.id for a in self.alternatives}) != len(self.alternatives):raise ValueError('Duplicate alternative')
        if self.manual is not None and self.manual not in {a.id for a in self.alternatives}:raise ValueError('Unknown manual choice')
        return self


class DecisionResult(StrictModel):
    version: Literal[1] = 1
    id: UUID = Field(default_factory=uuid4)
    request: DecisionRequest
    selected: str | None
    ranking: tuple[tuple[str, float], ...]
    excluded: tuple[tuple[str, str], ...]
    rationale: str
    uncertainty: tuple[str, ...]
    confidence: Literal['unmeasured', 'evidence_present']
    evaluated_at: datetime
    grants_permission: Literal[False] = False


class DecisionEngine:
    def evaluate(self, request: DecisionRequest, policy: DecisionPolicy | None = None, *, at=None):
        # Revalidate to reject model_copy(update=...) bypasses and mutable aliases.
        request=DecisionRequest.model_validate_json(request.model_dump_json())
        policy=DecisionPolicy.model_validate_json((policy or DecisionPolicy()).model_dump_json())
        at=at or datetime.now(timezone.utc)
        if at.tzinfo is None:raise ValueError('Aware evaluation time required')
        if len(request.alternatives)>policy.max_alternatives:raise ValueError('Evaluation bound exceeded')
        ranked=[];excluded=[];uncertainty=[];evidence_by_id={}
        for a in request.alternatives:
            reason=None
            if not a.available:reason='unavailable'
            elif a.constraints:reason='constraint:'+','.join(a.constraints)
            elif set(a.risks)&set(policy.forbidden_risks):reason='risk_policy'
            elif policy.missing=='exclude' and set(policy.weights)-set(a.criteria):reason='missing_criteria'
            if reason:excluded.append((a.id,reason));continue
            evidence_by_id[a.id]=False
            for e in a.evidence:
                if e.scope!=request.scope or e.observed_at>at or e.expires_at is not None and e.expires_at<=at:
                    uncertainty.append(a.id+':inapplicable_evidence')
                elif e.kind in ('measurement','confirmed'):evidence_by_id[a.id]=True
                else:uncertainty.append(a.id+':'+e.kind)
            if not a.evidence:uncertainty.append(a.id+':no_evidence')
            if set(policy.weights)-set(a.criteria):uncertainty.append(a.id+':missing_criteria_zero_utility')
            ranked.append((a.id,sum(a.criteria.get(k,0)*w for k,w in policy.weights.items())/sum(policy.weights.values())))
        ranked.sort(key=lambda v:(-v[1],v[0]))
        selected=ranked[0][0] if ranked else None
        if request.constraints:selected=None
        if request.manual is not None:
            # Explicit choice overrides utility, never feasibility.
            selected=request.manual if request.manual in dict(ranked) and not request.constraints else None
        return DecisionResult(request=request,selected=selected,ranking=tuple(ranked),excluded=tuple(excluded),
            rationale='manual_with_feasibility_checks' if request.manual else 'bounded_weighted_utility' if selected else 'no_feasible_choice',
            uncertainty=tuple(dict.fromkeys(uncertainty)),confidence='evidence_present' if selected and evidence_by_id.get(selected) else 'unmeasured',evaluated_at=at)


def publish_decision(execution, result):
    """Use the existing journal/Ledger; persistence errors prevent execution."""
    data=result.model_dump(mode='json')
    if execution.run_store is not None and execution.run_id is not None:
        execution.run_store.event(execution.run_id,'decision',data)
    execution.publish('decision',result.model_dump_json())
