"""Functional Decision Center commands for the shared CLI/Textual Console.

Only explicit human console commands enter this module. No model tool exposes
configuration, annotation, preservation or benchmark authorization.
"""
import json
from pathlib import Path
from mist.errors import ErrorCode,MistError
from mist.output import strict_json

HELP='''/decisions status | runs | show RUN | basic | models
/decisions compatibility {"file_bytes":N,"context_tokens":4096}
/decisions advanced MODEL confirm
/decisions apply-benchmark {"model_id":"ID","comparison_group":"GRUPO","available":true} confirm
/decisions recommend JSON_ROUTING_REQUIREMENTS
/decisions benchmark-limits [JSON] | operation-limits [JSON]
/decisions policy [JSON] | autonomy [JSON: level, grants, broad_workspace]
/decisions annotate RUN DECISION {"note":"...","invalidate":true}
/decisions preserve RUN DECISION | prior TEXTO
/agent limits [JSON] | /agent cancel RUN | /agent resume RUN | /cancel
Autorizações concretas continuam no Policy Gate; scores não são probabilidades.'''

def command(console,value):
    from mist.decision_history import history,annotate,preserve,prior_recommendations
    from mist.hardware import snapshot,compatibility,model_recommendations
    from mist.decision_benchmark import BenchmarkLimits,benchmark_model
    from mist.decision_limits import OperationLimits,OperationBudget
    app=console.app;operation,_,args=value.strip().partition(' ')
    dump=lambda v:json.dumps(v,ensure_ascii=False,indent=2)
    if operation in ('','help'):return HELP
    if operation=='status':
        return dump({'autonomy':getattr(console.tools.autonomy,'level',0) if console.tools else None,
            'last_routing':app.router.last_adc_decision.model_dump(mode='json') if app.router.last_adc_decision else None,
            'agent_limits':console.agent_limits.model_dump(mode='json'),'modes':['basic','advanced'],
            'benchmark_limits':getattr(console,'benchmark_limits',BenchmarkLimits()).model_dump(mode='json')})
    if operation=='runs':
        rows=[app._run_store.get(r['id'],app.session_id) for r in app._run_store.list(app.session_id)]
        return dump([{'id':r['id'],'state':r['state'],'updated':r['updated']} for r in rows if r['metadata'].get('project')==app.project and r['metadata'].get('relationship_owner')==app.relationship.owner])
    if operation=='show':return dump(history(app,args))
    if operation=='basic':
        hardware=snapshot(console.tools.files.root if console.tools else '.')
        return dump({**hardware,'recommendations':model_recommendations(app.router.models.values(),hardware)})
    if operation=='compatibility':return dump(compatibility(snapshot(),**strict_json(args)))
    if operation=='models':
        return dump({'models':[m.model_dump(mode='json') for m in app.router.models.values()],
            'observations':[o.model_dump(mode='json') for o in app.router.observations],
            'manual':app.selected_model,'selection_command':'/model ID or /model auto',
            'limits':'Measurements must share comparison group; hardware compatibility is an estimate.'})
    if operation=='apply-benchmark':
        from mist.decision_benchmark_evidence import apply_reviewed_report
        payload,separator,confirmation=args.rpartition(' ')
        if not separator or confirmation!='confirm' or not hasattr(console,'last_benchmark'):raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        return dump(apply_reviewed_report(app,console.last_benchmark,**strict_json(payload),confirmed=True))
    if operation=='recommend':
        from mist.decision_benchmark_evidence import recommend
        from mist.model_intelligence import RoutingRequirements
        requirements=RoutingRequirements.model_validate_json(json.dumps(strict_json(args)))
        return recommend(app,requirements,manual=app.selected_model).model_dump_json()
    if operation=='policy':
        from mist.decision import DecisionPolicy
        if args:app.decision_policy=DecisionPolicy.model_validate_json(json.dumps(strict_json(args)))
        return getattr(app,'decision_policy',DecisionPolicy()).model_dump_json()
    if operation=='benchmark-limits':
        if args:console.benchmark_limits=BenchmarkLimits.model_validate_json(json.dumps(strict_json(args)))
        return getattr(console,'benchmark_limits',BenchmarkLimits()).model_dump_json()
    if operation=='advanced':
        model,_,confirmation=args.partition(' ')
        if confirmation!='confirm':raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        report=benchmark_model(app,model,lock_directory=app.memory.directory/'adc-benchmark',authorized=True,
            limits=getattr(console,'benchmark_limits',BenchmarkLimits()),execution=console._execution)
        console.last_benchmark=report
        return dump(report)
    if operation=='operation-limits':
        if console.tools is None:raise MistError(ErrorCode.INVALID_INPUT)
        if args:console.tools.autonomy.operation_budget=OperationBudget(OperationLimits.model_validate_json(json.dumps(strict_json(args))))
        budget=console.tools.autonomy.operation_budget
        return dump({'configured':budget.limits.model_dump(mode='json') if budget else None,'calls':budget.calls if budget else 0,'reset':'Explicit operation-limits JSON starts a new budget; pending grants are not restored.'})
    if operation=='autonomy':
        if console.tools is None:raise MistError(ErrorCode.INVALID_INPUT)
        manager=console.tools.autonomy
        if args:
            # Strict Settings validation enforces integer 0/1/2 and explicit
            # grants/workspace at higher levels; no context data reaches here.
            data=strict_json(args)
            if not isinstance(data,dict) or set(data)-{'level','grants','broad_workspace'} or 'level' not in data:raise MistError(ErrorCode.INVALID_INPUT)
            settings=app.settings.model_dump(mode='json');settings.update(autonomy_level=data['level'],policy_grants=data.get('grants',[]),broad_workspace_sha256=data.get('broad_workspace'))
            from mist.schemas import Settings
            candidate=Settings.model_validate_json(json.dumps(settings))
            manager.level=candidate.autonomy_level;manager.grants=candidate.policy_grants;manager.broad_workspace=candidate.broad_workspace_sha256
            app.settings=candidate
        return dump({'level':manager.level,'grants':[g.model_dump(mode='json') for g in manager.grants],
            'broad_workspace':manager.broad_workspace,'read_only':manager.read_only,'configuration_scope':'current_console_session'})
    if operation in ('annotate','preserve'):
        parts=args.split(' ',2)
        if len(parts)<2:raise MistError(ErrorCode.INVALID_INPUT)
        run,key=parts[:2]
        if operation=='preserve':
            if len(parts)!=2:raise MistError(ErrorCode.INVALID_INPUT)
            return preserve(app,run,key).model_dump_json()
        if len(parts)!=3:raise MistError(ErrorCode.INVALID_INPUT)
        return dump(annotate(app,run,key,**strict_json(parts[2])))
    if operation=='prior':return dump(prior_recommendations(app,args))
    raise MistError(ErrorCode.INVALID_INPUT)
