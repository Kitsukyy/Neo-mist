"""Decision ports used by the existing agent and research runtimes."""
import hashlib,json
from mist.decision import Alternative,DecisionEngine,DecisionRequest,DecisionPolicy,publish_decision

def evaluate_operations(task,calls,registry,execution,*,objective,parallel=False,policy=None):
    execution.check()
    remaining=None if task.limits.continuous else task.limits.max_tool_calls-task.tool_calls
    within=(remaining is None or remaining>=len(calls)) and not task.limits.reached('max_tool_failures',task.tool_failures)
    definitions=[registry.get(c.name) for c in calls]
    safe_parallel=parallel and all(d is not None and d.spec.parallel_safe for d in definitions)
    # Unknown tools remain proposals to validate: the ToolSystem returns its
    # canonical rejection receipt. A decision cannot register tools or effects.
    alternatives=(
        Alternative(id='validate_proposal',description='Validate proposed calls with ToolSystem, then request fresh authorization.',
            available=within,criteria={'suitability':1.0},risks=tuple(sorted({d.spec.capability for d in definitions if d is not None}))),
        Alternative(id='request_intervention',description='Pause for human intervention.',criteria={'suitability':0.0}),
    )
    scope=str(task.run_id)
    result=DecisionEngine().evaluate(DecisionRequest(objective='Evaluate next operational proposal',scope=scope,
        context=json.dumps({'objective_sha256':hashlib.sha256(objective.encode()).hexdigest(),'cycle':task.cycles,
            'remaining_tool_calls':remaining,'tool_failures':task.tool_failures,'proposed_tools':[c.name for c in calls],
            'strategy':'parallel' if safe_parallel else 'serial','unknown_tools':[c.name for c,d in zip(calls,definitions) if d is None]}),alternatives=alternatives),policy)
    publish_decision(execution,result)
    return result

def observe_operations(execution,result,outcomes):
    data={'decision_id':str(result.id),'kind':'confirmed','outcomes':[
        {'call_id':str(o.call_id),'name':o.name,'status':o.status,'effect_state':o.effect_state,
         'receipt_sha256':hashlib.sha256(o.model_dump_json().encode()).hexdigest()} for o in outcomes]}
    if execution.run_store is not None and execution.run_id is not None:execution.run_store.event(execution.run_id,'decision_observation',data)
    execution.publish('decision_observation',json.dumps(data))
