"""Observable adaptive decisions, subordinate to existing autonomy and budgets."""
from typing import Annotated,Literal
from pydantic import Field
from mist.tool_contracts import ToolModel

class ResearchObservation(ToolModel):
    version: Literal[1] = 1
    search_available: bool
    adaptive: bool
    query_count: Annotated[int,Field(ge=0)]
    query_limit: Annotated[int,Field(ge=0,le=12)]
    remaining_calls: Annotated[int,Field(ge=0)]
    document_count: Annotated[int,Field(ge=0)]
    domain_count: Annotated[int,Field(ge=0)]
    required_domains: Annotated[int,Field(ge=0)]
    new_documents: Annotated[int,Field(ge=0)]
    unanswered: tuple[str,...] = ()
    errors: tuple[str,...] = ()
    objective: str
    previous_queries: tuple[str,...] = ()

class Adaptation(ToolModel):
    version: Literal[1] = 1
    action: Literal['stop','search']
    reason: Literal['policy_fixed','capability_unavailable','budget_exhausted','permission_or_source_failure',
                    'coverage_sufficient','no_marginal_evidence','unanswered_question','insufficient_diversity','query_exhausted']
    query: str | None = None


def decide(observation):
    o=ResearchObservation.model_validate_json(observation.model_dump_json())
    if not o.adaptive:return Adaptation(action='stop',reason='policy_fixed')
    if not o.search_available:return Adaptation(action='stop',reason='capability_unavailable')
    if o.errors:return Adaptation(action='stop',reason='permission_or_source_failure')
    if not o.remaining_calls or o.query_count>=o.query_limit:return Adaptation(action='stop',reason='budget_exhausted')
    if o.domain_count>=o.required_domains and not o.unanswered:return Adaptation(action='stop',reason='coverage_sufficient')
    if o.query_count and not o.new_documents:return Adaptation(action='stop',reason='no_marginal_evidence')
    candidates=[(q+' primary source','unanswered_question') for q in o.unanswered]
    candidates.append((o.objective+' primary source','insufficient_diversity'))
    for query,reason in candidates:
        if len(query)<=2000 and query not in o.previous_queries:
            return Adaptation(action='search',reason=reason,query=query)
    return Adaptation(action='stop',reason='query_exhausted')
