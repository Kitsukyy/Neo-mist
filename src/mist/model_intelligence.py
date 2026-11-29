"""Evidence-backed selection inside the existing Router; no provider invocation."""
from __future__ import annotations
from typing import Literal
from pydantic import Field
from mist.schemas import StrictModel

DOMAINS = ('general', 'reasoning', 'instructions', 'coding', 'grounding', 'tools', 'memory', 'consistency')

class ModelObservation(StrictModel):
    model_id: str = Field(min_length=1, max_length=80)
    domain: Literal['general','reasoning','instructions','coding','grounding','tools','memory','consistency']
    available: bool
    quality: float | None = Field(default=None,ge=0,le=1,allow_inf_nan=False)
    latency_ms: float | None = Field(default=None,ge=0,allow_inf_nan=False)
    ram_mb: int | None = Field(default=None,ge=0)
    cost_per_request_usd: float | None = Field(default=None,ge=0,allow_inf_nan=False)
    samples: int = Field(default=0,ge=0)
    evidence_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    configuration: str = Field(min_length=1,max_length=200)
    # Only measurements in the same comparison group may rank models.
    comparison_group: str = Field(min_length=1,max_length=100)

class RoutingRequirements(StrictModel):
    domain: Literal['general','reasoning','instructions','coding','grounding','tools','memory','consistency']='general'
    local_only: bool = False
    required_context: int = Field(default=1024,ge=1,le=1048576)
    available_ram_mb: int | None = Field(default=None,ge=0)
    max_latency_ms: float | None = Field(default=None,ge=0,allow_inf_nan=False)
    max_cost_usd: float | None = Field(default=None,ge=0,allow_inf_nan=False)
    comparison_group: str | None = None

class RoutingDecision(StrictModel):
    selected: str
    reason: Literal['manual','legacy','eligible_fallback','comparable_evidence']
    excluded: tuple[tuple[str,str],...]=()
    evidence_sha256: tuple[str,...]=()


def select(models, preferred, requirements, observations=(), *, manual=None):
    """Preserve manual selection; actual privacy/authorization remains Gateway-owned.

    Unknown hardware/cost cannot satisfy an explicit hard constraint. Unknown
    quality never becomes an invented score. No cross-provider retry happens.
    """
    if manual is not None:
        if manual not in models:raise ValueError('Unknown manual model')
        return RoutingDecision(selected=manual,reason='manual')
    rows = tuple(observations)
    if len({(row.model_id,row.domain) for row in rows})!=len(rows):raise ValueError('Ambiguous observations')
    applicable = {row.model_id:row for row in rows if row.domain==requirements.domain}
    eligible=[];excluded=[]
    for key,model in models.items():
        row=applicable.get(key);reason=None
        if requirements.local_only and model.external:reason='local_only'
        elif model.context_tokens < requirements.required_context:reason='context_limit'
        elif row is not None and not row.available:reason='observed_unavailable'
        elif requirements.available_ram_mb is not None and (row is None or row.ram_mb is None or row.ram_mb>requirements.available_ram_mb):reason='ram_constraint'
        elif requirements.max_cost_usd is not None and (row is None or row.cost_per_request_usd is None or row.cost_per_request_usd>requirements.max_cost_usd):reason='cost_constraint'
        elif requirements.max_latency_ms is not None and (row is None or row.latency_ms is None or row.latency_ms>requirements.max_latency_ms):reason='latency_constraint'
        if reason:excluded.append((key,reason))
        else:eligible.append(key)
    if not eligible:raise ValueError('No eligible configured model')
    # A caller must name a comparable, measured configuration group.
    scored=[(key,applicable[key]) for key in eligible if key in applicable and
            applicable[key].samples>0 and applicable[key].quality is not None and
            applicable[key].comparison_group==requirements.comparison_group and requirements.comparison_group is not None]
    if scored:
        scored.sort(key=lambda item:(-item[1].quality,item[1].latency_ms if item[1].latency_ms is not None else float('inf'),item[0]!=preferred,item[0]))
        key,row=scored[0]
        return RoutingDecision(selected=key,reason='comparable_evidence',excluded=tuple(excluded),evidence_sha256=(row.evidence_sha256,))
    key=preferred if preferred in eligible else eligible[0]
    return RoutingDecision(selected=key,reason='legacy' if key==preferred else 'eligible_fallback',excluded=tuple(excluded))


def observations_from_evaluation(model_id, report, *, comparison_group, available=False):
    """Import measured development evidence; residency is never inferred.

    A completed evaluation process does not mean its model server is currently
    available. The host must explicitly supply current availability. Held-out
    results cannot train routing settings through this port.
    """
    import hashlib,json,re
    if report.get('split')!='dev' or not isinstance(report.get('cases'),list) or not report['cases']:
        raise ValueError('Development evidence required')
    if not re.fullmatch(r'[a-f0-9]{64}',report.get('dataset_sha256','')):
        raise ValueError('Dataset identity required')
    digest=hashlib.sha256(json.dumps(report,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    resources=report.get('resources') or {}
    status=report.get('server_peak_status','')
    peak=re.search(r'(?m)^VmHWM:\s*(\d+)\s*kB',status)
    ram_mb=(int(peak.group(1))+1023)//1024 if peak else None
    result=[]
    for domain in DOMAINS:
        rows=[row for row in report['cases'] if row.get('domain')==domain]
        if not rows:continue
        if any(type(row.get('passed')) is not bool or type(row.get('latency_ms')) not in (int,float) or row['latency_ms']<0 for row in rows):
            raise ValueError('Invalid measured result')
        costs=[row.get('cost_usd') for row in rows]
        cost=sum(costs)/len(costs) if all(type(value) in (int,float) and value>=0 for value in costs) else None
        result.append(ModelObservation(model_id=model_id,domain=domain,available=available,
            quality=sum(row['passed'] for row in rows)/len(rows),samples=len(rows),
            latency_ms=max(row['latency_ms'] for row in rows),ram_mb=ram_mb,cost_per_request_usd=cost,
            evidence_sha256=digest,configuration=report['configuration'],comparison_group=comparison_group))
    return tuple(result)


def native_tool_contract(models, selected=None):
    """Declared adapter support, distinct from measured model task quality.

    llama.cpp's existing adapter sends native JSON schema contracts. Unknown or
    mixed configurations keep the established format choice; explicit choices
    are owned by the caller and never overridden here.
    """
    candidates=[models[selected]] if selected in models else list(models.values()) if selected is None else []
    return bool(candidates) and all(model.provider=='llamacpp' and not model.external for model in candidates)
