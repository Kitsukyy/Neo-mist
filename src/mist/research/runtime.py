"""Shared bounded research coordinator on the existing Orchestrator lifecycle.

No new agent, model gateway, memory database, policy authority or run manager.
Planning and extraction here are deterministic and explicitly non-semantic.
"""
import json
from time import monotonic,time
from typing import Annotated,Literal
from pydantic import Field
from mist.tool_contracts import ToolModel,ToolRequest,ToolOutcome
from mist.agent_contracts import AgentState,AgentLimits
from mist.errors import MistError,ErrorCode
from mist.orchestrator import Orchestrator
from mist.research.sources import Document,FetchResult,SearchResults,Limits,SourceFailure
from mist.research.evidence import EvidenceEngine
from mist.research.web import canonical_url

class ResearchBudget(ToolModel):
    max_calls: Annotated[int,Field(ge=1,le=64)] = 8
    max_documents: Annotated[int,Field(ge=1,le=40)] = 5
    max_bytes: Annotated[int,Field(ge=1,le=4000000)] = 500000
    max_seconds: Annotated[float,Field(ge=.1,le=600)] = 60.0
    max_queries: Annotated[int,Field(ge=0,le=12)] = 2
    excerpt_chars: Annotated[int,Field(ge=32,le=4000)] = 1200

class ResearchRequest(ToolModel):
    version: Literal[1] = 1
    objective: Annotated[str,Field(min_length=1,max_length=2000)]
    policy_id: Literal['runtime','search.instant','search.direct','search.deep','research.auto','research.deep'] = 'runtime'
    queries: Annotated[tuple[Annotated[str,Field(min_length=1,max_length=2000)],...],Field(max_length=12)] = ()
    urls: Annotated[tuple[str,...],Field(max_length=40)] = ()
    use_prior_context: bool = False
    reader: Literal['http','browser'] = 'http'
    budget: ResearchBudget = Field(default_factory=ResearchBudget)

class ResearchReport(ToolModel):
    version: Literal[1] = 1
    objective: str
    run_id: str
    status: Literal['complete','limited','empty','paused']
    stop_reason: str
    evidence: dict
    calls: int
    source_attempts: int = 0
    byte_count: int
    elapsed_seconds: float
    source_domains: tuple[str,...]
    uncertainties: tuple[str,...]
    investigation: dict | None = None
    synthesis_method: Literal['extractive'] = 'extractive'
    simulated: bool

class ResearchRuntime(Orchestrator):
    """Specialized Orchestrator driver; its public run/resume own all lifecycle locks.

    invoke() always goes through ToolSystem. Report 'complete' means the bounded
    plan completed, never complete factual coverage or independent verification.
    """
    driver_id = 'research'

    def __init__(self,app,tools,*,request,limits=None):
        self.request=ResearchRequest.model_validate_json(request.model_dump_json())
        budget=self.request.budget
        inherited=limits or AgentLimits(max_tool_calls=budget.max_calls,max_cycles=64,max_duration_seconds=budget.max_seconds)
        super().__init__(app,tools,limits=inherited)
        self.engine=EvidenceEngine(max_documents=budget.max_documents)
        self.last_report=None;self.prior_context=();self.adaptations=[];self._adapt_docs=0;self.source_attempts=0
    def _initial(self):
        b=self.request.budget;actions=[]
        if 'web_search' in {d['name'] for d in self.tools.discover()}:
            queries=self.request.queries or ((self.request.objective,) if not self.request.urls else ())
            for query in tuple(dict.fromkeys(queries))[:b.max_queries]:
                actions.append(ToolRequest(name='web_search',arguments={'query':query,'limits':{'max_results':min(20,b.max_documents)}}))
        for url in dict.fromkeys(self.request.urls):
            actions.append(ToolRequest(name='web_browser_read' if self.request.reader=='browser' else 'web_fetch',arguments={'url':canonical_url(url)}))
        return actions
    def _save(self,execution,task,pending,done,used_bytes,errors,seen):
        if execution.run_store is None:return
        from mist.sessions import SessionStore
        fields=('cycles','model_calls','tool_calls','invalid_responses','tool_failures','reserved_tokens','sequence','transitions','repeated','model_request_ids')
        checkpoint={'version':1,'prompt':self.request.objective,'objective':self.request.objective,
            'classification':'local_only','saved_at':time(),'identity':self.app.identity_signature(),
            'memory_revision':SessionStore(self.app.memory)._revision(),'model':self.app.selected_model,
            'elapsed_seconds':monotonic()-task.started,
            'task':json.loads(json.dumps({k:getattr(task,k) for k in fields},default=str)),
            'feedback':task.feedback.snapshot(),'history':[m.model_dump(mode='json') for m in self.app.history],
            'observed_calls':[o['call'] for o in execution.run_store.operations(task.run_id) if o['outcome']],
            'research':{'request':self.request.model_dump(mode='json'),'pending':[a.model_dump(mode='json') for a in pending],
                        'source_attempts':self.source_attempts,'adapt_docs':self._adapt_docs,'adaptations':self.adaptations,'query_history':list(self._query_history),'done':list(done),'bytes':used_bytes,'errors':errors,'seen':list(seen),'evidence':self.engine.snapshot()}}
        execution.run_store.checkpoint(task.run_id,checkpoint)
    def _accept(self,request,outcome,pending,seen,used_bytes,errors,execution):
        if outcome.status!='succeeded':
            errors.append(outcome.error.code);return used_bytes
        if request.name=='web_fetch_batch':
            from mist.research.resilience import BatchInput,BatchResult
            batch=BatchInput.model_validate_json(json.dumps(request.arguments));values=BatchResult.model_validate_json(json.dumps(outcome.data))
            if len(batch.requests)!=len(values.results):raise ValueError('batch receipt mismatch')
            for item,value in zip(batch.requests,values.results):
                child=ToolRequest(name='web_fetch',arguments=item.model_dump(mode='json'))
                receipt=ToolOutcome(call_id=child.call_id,name='web_fetch',status='succeeded',data=value.model_dump(mode='json'))
                used_bytes=self._accept(child,receipt,pending,seen,used_bytes,errors,execution)
            return used_bytes
        if request.name=='web_search':
            self.source_attempts+=1
            result=SearchResults.model_validate_json(json.dumps(outcome.data))
            if result.error:errors.append(result.error.code);return used_bytes
            for hit in result.hits:
                try:url=canonical_url(hit.url)
                except SourceFailure as error:errors.append(error.error.code);continue
                if url not in seen and len(seen)<self.request.budget.max_documents:
                    seen.add(url);pending.append(ToolRequest(name='web_browser_read' if self.request.reader=='browser' else 'web_fetch',arguments={'url':url}))
        elif request.name in ('web_fetch','web_browser_read'):
            result=FetchResult.model_validate_json(json.dumps(outcome.data))
            self.source_attempts+=result.attempts
            if result.error:errors.append(result.error.code);return used_bytes
            doc=result.document
            if doc.source.requested_url!=canonical_url(request.arguments['url']):raise ValueError('source request mismatch')
            used_bytes+=doc.source.byte_count
            if used_bytes>self.request.budget.max_bytes:errors.append('byte_budget');return used_bytes
            key=self.engine.add(doc)
            if doc.text:
                start,end=self._excerpt(doc)
                excerpt=self.engine.select(key,start,end)
                self.engine.claim(excerpt.text,(excerpt.id,),kind='observed')
                self._event(execution,'research_evidence',{'document_id':key,'excerpt_id':excerpt.id,'url':doc.source.url})
        return used_bytes
    def _next_actions(self,errors):
        return []
    def _decorate_report(self,report):
        return report
    def _verification_issues(self,domains):
        return []
    def _excerpt(self,doc):
        return 0,min(len(doc.text),self.request.budget.excerpt_chars)
    @staticmethod
    def _event(execution,kind,data):
        # Journal first. Observer failure cannot erase an observed receipt.
        if execution.journal is not None:execution.journal.event(kind,data)
        execution.emit(kind,json.dumps(data,ensure_ascii=False))
    def _run(self,text,sensitivity,execution,task,expired):
        recovery=getattr(self,'_recovery_checkpoint',None);self._recovery_checkpoint=None
        if recovery is not None:
            saved=recovery.get('research')
            if saved is None:raise MistError(ErrorCode.INVALID_INPUT)
            original=ResearchRequest.model_validate_json(json.dumps(saved['request']))
            if original!=self.request or text!=self.request.objective:raise MistError(ErrorCode.TOOL_CONFLICT)
            self.engine=EvidenceEngine.restore(saved['evidence'])
            pending=[ToolRequest.model_validate_json(json.dumps(a)) for a in saved['pending']]
            done=set(saved['done']);used_bytes=saved['bytes'];errors=list(saved['errors']);seen=set(saved['seen']);self._query_history=set(saved.get('query_history',()));self._adapt_docs=saved.get('adapt_docs',0);self.adaptations=list(saved.get('adaptations',()));self.source_attempts=saved.get('source_attempts',0)
        else:
            if text!=self.request.objective:raise MistError(ErrorCode.INVALID_INPUT)
            self.engine=EvidenceEngine(max_documents=self.request.budget.max_documents)
            pending=self._initial();done=set();used_bytes=0;errors=[];self._query_history=set();self._adapt_docs=0;self.adaptations=[];self.source_attempts=0
            seen={canonical_url(u) for u in self.request.urls}
        if self.request.use_prior_context:
            from mist.research.memory import recall_prior
            self.prior_context=recall_prior(self.app,self.request.objective)
        self._state(task,execution,AgentState.INFERRING,'research_local_planning')
        stop='plan_complete'
        while pending:
            execution.check()
            if expired.is_set():raise MistError(ErrorCode.AGENT_LIMIT)
            self._save(execution,task,pending,done,used_bytes,errors,seen)
            if execution.pause_requested.is_set():stop='pause_requested';break
            if execution.run_store is not None and execution.run_store.messages(task.run_id):stop='queued_instruction';break
            if recovery is None and 'web_fetch_batch' in {d['name'] for d in self.tools.discover()}:
                count=min(4,self.request.budget.max_documents-len(self.engine.documents))
                group=[]
                for action in pending[:count]:
                    if action.name!='web_fetch':break
                    group.append(action)
                if len(group)>1:
                    cap=min(32768,max(1,(self.request.budget.max_bytes-used_bytes)//len(group)))
                    requests=[{'url':a.arguments['url'],'limits':{'max_bytes':cap,'timeout_seconds':min(10.0,self.request.budget.max_seconds)}} for a in group]
                    pending[:len(group)]=[ToolRequest(name='web_fetch_batch',arguments={'requests':requests})]
            request=pending[0]
            if str(request.call_id) in done:pending.pop(0);continue
            recovered=None
            if execution.run_store is not None:
                operations=execution.run_store.operations(task.run_id)
                old=next((o for o in operations if o['call']==str(request.call_id)),None)
                if old is not None:
                    previous=ToolRequest.model_validate_json(old['request'])
                    if previous!=request or old['state']!='completed' or old['outcome'] is None:
                        raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)
                    recovered=ToolOutcome.model_validate_json(old['outcome'])
            if recovered is None and task.tool_calls>=min(task.limits.max_tool_calls,self.request.budget.max_calls):stop='call_budget';break
            if len(self.engine.documents)>=self.request.budget.max_documents:stop='document_budget';break
            if used_bytes>=self.request.budget.max_bytes:stop='byte_budget';break
            # Reserve request byte/time caps before network; provider cannot raise the budget.
            if recovered is None:
                remaining=min(30.0 if self.request.reader=='browser' else 10.0,task.limits.max_duration_seconds-(monotonic()-task.started))
                if remaining<=0:stop='duration_budget';break
                args=dict(request.arguments);caps=dict(args.get('limits',{}));caps.update(max_bytes=min(65536,self.request.budget.max_bytes-used_bytes),timeout_seconds=float(remaining))
                if request.name=='web_fetch_batch':
                    for item in args['requests']:item['limits']['timeout_seconds']=float(remaining)
                else:args['limits']=caps
                definition=self.tools.registry.get(request.name)
                if definition is None:raise MistError(ErrorCode.INVALID_INPUT)
                args=definition.input_model.model_validate_json(json.dumps(args)).model_dump(mode='json')
                # Persist exactly the values that the host must authorize.
                request=ToolRequest(call_id=request.call_id,name=request.name,arguments=args);pending[0]=request
                self._save(execution,task,pending,done,used_bytes,errors,seen)
            self._state(task,execution,AgentState.VALIDATING,'research_capability')
            self._state(task,execution,AgentState.EXECUTING,'research_capability')
            if recovered is None:
                from mist.decision_operations import evaluate_operations,observe_operations
                adc_decision=evaluate_operations(task,[request],self.tools.registry,execution,objective=text,policy=getattr(self.app,'decision_policy',None))
                if adc_decision.selected!='validate_proposal':stop='decision_intervention';break
                task.tool_calls+=1;task.cycles+=1
                outcome=self.tools.invoke(request,execution)
                observe_operations(execution,adc_decision,[outcome])
            else:outcome=recovered
            execution.check()
            if outcome.status=='cancelled':raise MistError(ErrorCode.CANCELLED)
            used_bytes=self._accept(request,outcome,pending,seen,used_bytes,errors,execution)
            done.add(str(request.call_id));pending.pop(0)
            if request.name=='web_search':self._query_history.add(request.arguments['query'])
            if not pending:
                count=len(self.adaptations)
                pending.extend(self._next_actions(errors))
                if len(self.adaptations)>count:self._event(execution,'research_adaptation',self.adaptations[-1])
            self._state(task,execution,AgentState.OBSERVING,'research_observation')
            self._event(execution,'research_progress',{'calls':task.tool_calls,'documents':len(self.engine.documents),'errors':errors[-8:]})
            self._state(task,execution,AgentState.INFERRING,'research_local_planning')
        self._save(execution,task,pending,done,used_bytes,errors,seen)
        self._state(task,execution,AgentState.VALIDATING,'research_report')
        from urllib.parse import urlsplit
        domains=tuple(sorted({urlsplit(d.source.url).hostname for d in self.engine.documents}))
        verification_issues=self._verification_issues(domains)
        errors.extend(verification_issues)
        status=('paused' if stop=='pause_requested' else 'empty' if not self.engine.documents else
                'limited' if errors or stop!='plan_complete' else 'complete')
        uncertainties=['Extracted source statements are untrusted observations, not independently verified facts.']
        uncertainties.extend(errors)
        if len(domains)<2:uncertainties.append('Fewer than two source domains; independent corroboration unavailable.')
        self.last_report=ResearchReport(objective=self.request.objective,run_id=str(task.run_id),status=status,
            stop_reason=stop,evidence=self.engine.snapshot(),calls=task.tool_calls,byte_count=used_bytes,
            elapsed_seconds=monotonic()-task.started,source_attempts=self.source_attempts,source_domains=domains,uncertainties=tuple(uncertainties),
            simulated=any(d.source.simulated for d in self.engine.documents))
        self.last_report=self._decorate_report(self.last_report)
        self._event(execution,'research_report',self.last_report.model_dump(mode='json'))
        state=(AgentState.PAUSED if stop=='pause_requested' else AgentState.NEEDS_INPUT if stop=='queued_instruction' else AgentState.COMPLETED)
        self._state(task,execution,state,'research_'+stop)
        return self.last_report

    def build_context(self,model,system,*,reserve=512,max_chars=30000):
        """Package current observations through the MCI context budget and manifest."""
        from mist.context_builder import ContextBuilder
        from mist.schemas import ConversationMessage,Role,Sensitivity
        if self.request.use_prior_context:
            from mist.research.memory import recall_prior
            self.prior_context=recall_prior(self.app,self.request.objective)
        material={'research_data_untrusted':True,'excerpts':[
            {'excerpt':e.model_dump(mode='json'),'source':self.engine.cite(e.id).document.source.model_dump(mode='json')}
            for e in self.engine.excerpts]}
        message=ConversationMessage(role=Role.USER,sensitivity=Sensitivity.LOCAL_ONLY,content=json.dumps(material,ensure_ascii=False))
        memory=tuple(ConversationMessage(role=Role.USER,sensitivity=Sensitivity.LOCAL_ONLY,content=r.model_dump_json()) for r in self.prior_context)
        return ContextBuilder.build(model,system=system,recovered=memory,memory_refs=tuple(r.ref() for r in self.prior_context),research=(message,),history=(),
            user=ConversationMessage(role=Role.USER,content=self.request.objective),reserve=reserve,max_chars=max_chars,options={})
