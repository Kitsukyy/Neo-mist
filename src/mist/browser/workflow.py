"""Explicit browser plans on Orchestrator, RunStore and RunManager, no second scheduler."""
import json
from time import time,monotonic
from typing import Annotated
from pydantic import Field
from mist.agent_contracts import AgentState,AgentLimits
from mist.orchestrator import Orchestrator
from mist.tool_contracts import ToolModel,ToolRequest,ToolOutcome
from mist.errors import ErrorCode,MistError

class WebPlan(ToolModel):
    objective: Annotated[str,Field(min_length=1,max_length=2000)]
    steps: Annotated[tuple[ToolRequest,...],Field(min_length=1,max_length=64)]

class WebWorkflow(Orchestrator):
    driver_id = 'browser'
    def __init__(self,app,tools,plan,*,limits=None):
        self.plan=WebPlan.model_validate_json(plan.model_dump_json())
        allowed={'browser_open','browser_new_tab','browser_navigate','browser_observe',
                 'browser_tabs','browser_action','browser_close_tab','browser_close'}
        if any(s.name not in allowed for s in self.plan.steps):raise ValueError('Non-browser step')
        if len({s.call_id for s in self.plan.steps})!=len(self.plan.steps):raise ValueError('Duplicate step IDs')
        normalized=[]
        for step in self.plan.steps:
            definition=tools.registry.get(step.name)
            if definition is None:raise ValueError('Browser tool not enabled')
            arguments=definition.input_model.model_validate_json(json.dumps(step.arguments)).model_dump(mode='json')
            normalized.append(step.model_copy(update={'arguments':arguments}))
        self.plan=self.plan.model_copy(update={'steps':tuple(normalized)})
        super().__init__(app,tools,limits=limits or AgentLimits(max_tool_calls=64,max_cycles=64,max_duration_seconds=120.0))

    def _save(self,execution,task,index,receipts):
        if execution.run_store is None:return
        from mist.sessions import SessionStore
        fields=('cycles','model_calls','tool_calls','invalid_responses','tool_failures','reserved_tokens',
                'sequence','transitions','repeated','model_request_ids')
        execution.run_store.checkpoint(task.run_id,{
            'version':1,'prompt':self.plan.objective,'objective':self.plan.objective,
            'classification':'local_only','saved_at':time(),'identity':self.app.identity_signature(),
            'memory_revision':SessionStore(self.app.memory)._revision(),'model':self.app.selected_model,
            'elapsed_seconds':monotonic()-task.started,
            'task':json.loads(json.dumps({k:getattr(task,k) for k in fields},default=str)),
            'feedback':task.feedback.snapshot(),'history':[m.model_dump(mode='json') for m in self.app.history],
            'observed_calls':[o['call'] for o in execution.run_store.operations(task.run_id) if o['outcome']],
            'browser_workflow':{'plan':self.plan.model_dump(mode='json'),'index':index,'receipts':receipts}})

    def _run(self,text,sensitivity,execution,task,expired):
        if text!=self.plan.objective:raise MistError(ErrorCode.INVALID_INPUT)
        recovery=getattr(self,'_recovery_checkpoint',None);self._recovery_checkpoint=None
        index=0;receipts=[]
        if recovery:
            saved=recovery.get('browser_workflow')
            if saved is None or saved['plan']!=self.plan.model_dump(mode='json'):raise MistError(ErrorCode.TOOL_CONFLICT)
            index=saved['index'];receipts=list(saved['receipts'])
        self._state(task,execution,AgentState.INFERRING,'web_plan')
        status='completed'
        while index<len(self.plan.steps):
            execution.check()
            self._save(execution,task,index,receipts)
            if expired.is_set():raise MistError(ErrorCode.AGENT_LIMIT)
            if execution.pause_requested.is_set():status='paused';break
            if task.tool_calls>=task.limits.max_tool_calls or task.cycles>=task.limits.max_cycles:
                status='exhausted';break
            request=self.plan.steps[index]
            self._state(task,execution,AgentState.VALIDATING,'web_step')
            old=next((op for op in execution.run_store.operations(task.run_id) if op['call']==str(request.call_id)),None) if execution.run_store else None
            self._state(task,execution,AgentState.EXECUTING,'web_step')
            if old:
                if old['state']!='completed' or old['outcome'] is None or ToolRequest.model_validate_json(old['request'])!=request:
                    raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)
                outcome=ToolOutcome.model_validate_json(old['outcome'])
            else:
                task.tool_calls+=1;task.cycles+=1
                outcome=self.tools.invoke(request,execution,agent_only=True)
            receipts.append(outcome.model_dump(mode='json'))
            if outcome.status=='succeeded':index+=1
            self._state(task,execution,AgentState.OBSERVING,'web_receipt')
            self._save(execution,task,index,receipts)
            if outcome.status!='succeeded':status='needs_input';break
            self._state(task,execution,AgentState.INFERRING,'web_next')
        if task.state is AgentState.OBSERVING:
            self._state(task,execution,AgentState.INFERRING,'web_failure_observed')
        self._state(task,execution,AgentState.VALIDATING,'web_checkpoint')
        self._state(task,execution,AgentState(status),'web_'+status)
        return {'status':status,'steps_completed':index,'receipts':receipts,'run_id':str(task.run_id)}


def runtime_from_checkpoint(app,tools,row):
    saved=row['checkpoint']['browser_workflow']
    return WebWorkflow(app,tools,WebPlan.model_validate_json(json.dumps(saved['plan'])))
