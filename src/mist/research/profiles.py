"""Depth/latency/resource/verification policies on the same capability runtime."""
from typing import Literal
from mist.tool_contracts import ToolModel
from mist.research.runtime import ResearchBudget,ResearchRequest,ResearchRuntime

class ResearchPolicy(ToolModel):
    version: Literal[1] = 1
    id: Literal['search.instant','search.direct','search.deep','research.auto','research.deep']
    budget: ResearchBudget
    min_domains: int
    adaptive: bool = False
    max_rounds: int = 1

POLICIES={
 'search.instant':ResearchPolicy(id='search.instant',budget=ResearchBudget(max_calls=2,max_documents=1,max_bytes=65536,max_seconds=15.0,max_queries=1,excerpt_chars=600),min_domains=1),
 'search.direct':ResearchPolicy(id='search.direct',budget=ResearchBudget(max_calls=6,max_documents=3,max_bytes=196608,max_seconds=45.0,max_queries=2,excerpt_chars=1200),min_domains=2,adaptive=True,max_rounds=2),
 'search.deep':ResearchPolicy(id='search.deep',budget=ResearchBudget(max_calls=16,max_documents=8,max_bytes=786432,max_seconds=120.0,max_queries=4,excerpt_chars=2000),min_domains=3,adaptive=True,max_rounds=4),
}

def select_search(objective,profile=None):
    if profile is not None:
        key='search.'+profile.lower()
        if key not in POLICIES or not key.startswith('search.'):raise ValueError('search profile')
        return POLICIES[key],'explicit_host_selection'
    lower=objective.casefold()
    if any(word in lower for word in ('compare','comparar','contradi','investig','fontes divergentes')):
        return POLICIES['search.deep'],'comparison_or_investigation_requested'
    if any(word in lower for word in ('rapido','rápido','quick','instant')):
        return POLICIES['search.instant'],'low_latency_requested'
    return POLICIES['search.direct'],'default_bounded_answer_search'

class PolicyRuntime(ResearchRuntime):
    def __init__(self,app,tools,*,objective,policy,urls=(),queries=(),caps=None):
        self.policy=ResearchPolicy.model_validate_json(policy.model_dump_json())
        budget=self.policy.budget
        if caps is not None:
            cap=ResearchBudget.model_validate_json(caps.model_dump_json())
            budget=ResearchBudget(**{key:min(value,getattr(cap,key)) for key,value in budget.model_dump().items()})
        super().__init__(app,tools,request=ResearchRequest(objective=objective,policy_id=self.policy.id,urls=tuple(urls),queries=tuple(queries),budget=budget))
    def _unanswered(self):
        return ()
    def _next_actions(self,errors):
        from urllib.parse import urlsplit
        from mist.research.adaptive import ResearchObservation,decide
        from mist.tool_contracts import ToolRequest
        domains={urlsplit(d.source.url).hostname for d in self.engine.documents}
        observation=ResearchObservation(search_available='web_search' in {d['name'] for d in self.tools.discover()},
            adaptive=self.policy.adaptive and not bool(self.request.urls),query_count=len(self._query_history),
            query_limit=min(self.request.budget.max_queries,self.policy.max_rounds),
            remaining_calls=max(0,self.request.budget.max_calls-len(self._query_history)-len(self.engine.documents)),
            document_count=len(self.engine.documents),domain_count=len(domains),required_domains=self.policy.min_domains,
            new_documents=max(0,len(self.engine.documents)-self._adapt_docs),unanswered=self._unanswered(),
            errors=tuple(errors),objective=self.request.objective,previous_queries=tuple(sorted(self._query_history)))
        decision=decide(observation);self._adapt_docs=len(self.engine.documents)
        self.adaptations.append({'observation':observation.model_dump(mode='json'),'decision':decision.model_dump(mode='json')})
        return [ToolRequest(name='web_search',arguments={'query':decision.query})] if decision.action=='search' else []
    def _verification_issues(self,domains):
        issues=[]
        if len(domains)<self.policy.min_domains:
            issues.append(f'Policy {self.policy.id} requested {self.policy.min_domains} source domains; observed {len(domains)}. Domain diversity is not proof of source independence.')
        if self.engine.conflicts and any(c.status=='unresolved' for c in self.engine.conflicts):issues.append('Unresolved source conflicts.')
        return issues
    def _excerpt(self,doc):
        # Lexical answer-oriented window, no semantic inference or fabricated quote.
        import re
        words=[w for w in re.findall(r'\w+',self.request.objective.casefold()) if len(w)>3]
        lower=doc.text.casefold();candidates=[lower.find(word) for word in words if word in lower]
        start=max(0,min(candidates)-100) if candidates else 0
        return start,min(len(doc.text),start+self.request.budget.excerpt_chars)
