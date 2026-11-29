"""Scoped projections over RunStore and explicit NEMOS preservation.

Corrections annotate evidence; they never rewrite receipts, replay operations,
change grants or convert prior choices into permanent policy.
"""
from datetime import datetime,timezone,timedelta
import hashlib,json
from uuid import UUID
from mist.decision import DecisionResult
from mist.errors import ErrorCode,MistError

def scoped_run(app,run_id,*,current_session=True):
    store=app._run_store
    if store is None:raise MistError(ErrorCode.INVALID_INPUT)
    row=store.get(run_id,app.session_id if current_session else None)
    if row['metadata'].get('relationship_owner')!=app.relationship.owner or row['metadata'].get('project')!=app.project:
        raise MistError(ErrorCode.AUTHORIZATION_DENIED)
    return store,row

def history(app,run_id,*,current_session=True):
    store,row=scoped_run(app,run_id,current_session=current_session);results={};observations={};annotations={}
    for e in store.events(run_id):
        if e['kind']=='decision':
            r=DecisionResult.model_validate_json(json.dumps(e['data']))
            if r.request.scope!=str(run_id):raise MistError(ErrorCode.MEMORY_INVALID)
            if str(r.id) in results:raise MistError(ErrorCode.MEMORY_INVALID)
            results[str(r.id)]={'decision':r.model_dump(mode='json'),'sequence':e['seq']}
        elif e['kind']=='decision_observation':observations.setdefault(e['data']['decision_id'],[]).append(e['data'])
        elif e['kind']=='decision_annotation':annotations[e['data']['decision_id']]=e['data']
    # Confirm each observation against the authoritative persisted receipt.
    operations={o['call']:o for o in store.operations(run_id)}
    from mist.tool_contracts import ToolOutcome
    for key,items in observations.items():
        if key not in results:raise MistError(ErrorCode.MEMORY_INVALID)
        for item in items:
            if item.get('kind')!='confirmed':raise MistError(ErrorCode.MEMORY_INVALID)
            for claimed in item['outcomes']:
                op=operations.get(claimed['call_id'])
                if op is None or not op['outcome']:raise MistError(ErrorCode.MEMORY_INVALID)
                receipt=ToolOutcome.model_validate_json(op['outcome'])
                if (claimed['name']!=receipt.name or claimed['status']!=receipt.status or claimed['effect_state']!=receipt.effect_state
                    or claimed['receipt_sha256']!=hashlib.sha256(receipt.model_dump_json().encode()).hexdigest()):raise MistError(ErrorCode.MEMORY_INVALID)
    return tuple({**v,'observations':observations.get(k,[]),'annotation':annotations.get(k),'run_state':row['state']} for k,v in results.items())

def annotate(app,run_id,decision_id,note,*,invalidate=False):
    if type(invalidate) is not bool:raise MistError(ErrorCode.INVALID_INPUT)
    if not isinstance(note,str) or not note.strip() or len(note)>1000:raise MistError(ErrorCode.INVALID_INPUT)
    rows=history(app,run_id)
    if not any(r['decision']['id']==str(decision_id) for r in rows):raise MistError(ErrorCode.INVALID_INPUT)
    store,_=scoped_run(app,run_id)
    data={'decision_id':str(decision_id),'note':note,'invalidated':invalidate,'origin':'user','at':datetime.now(timezone.utc).isoformat()}
    if invalidate:
        memory=app.require_memory();archived=[]
        # Archive derived episodes before acknowledging invalidation. If the
        # journal append subsequently fails, memory is conservatively disabled;
        # no stale episode remains active while a false success is reported.
        from mist.memory_controls import clear_context
        try:
            # Serialize the domain operation, retaining each store's existing
            # public archive transaction (legacy does not nest transactions).
            with memory._lock:
                for item in memory.items_by_source(decision_id,app.project):
                    if item.candidate.project!=app.project or item.candidate.source.origin!='application':continue
                    try:payload=json.loads(item.candidate.content)
                    except (ValueError,TypeError):continue
                    if (not isinstance(payload,dict) or payload.get('adc_version')!=1 or payload.get('run_id')!=str(run_id)
                        or payload.get('decision_id')!=str(decision_id)):continue
                    if item.status.value in ('active','candidate'):
                        memory.archive(item.id,app.project);archived.append(str(item.id))
        finally:
            # A partially completed archive must not leave a cached prompt
            # behind, even when the command cannot acknowledge full success.
            clear_context(app)
        data['archived_memory_ids']=archived
    store.event(run_id,'decision_annotation',data)
    return data

def preserve(app,run_id,decision_id):
    rows=history(app,run_id);row=next((r for r in rows if r['decision']['id']==str(decision_id)),None)
    if row is None or row['annotation'] and row['annotation']['invalidated']:raise MistError(ErrorCode.INVALID_INPUT)
    if row['run_state'] not in ('completed','failed','cancelled','exhausted','stalled'):raise MistError(ErrorCode.INVALID_INPUT)
    from mist.memory_types import MemoryCandidate,MemoryKind,MemorySource,EpistemicState
    from mist.schemas import Sensitivity
    d=row['decision'];at=datetime.now(timezone.utc)
    _,run=scoped_run(app,run_id)
    objective=run['metadata'].get('text','')[:400]
    from mist.safety import OutputGuard
    if any(p.search(objective) for p in OutputGuard()._secret_patterns):raise MistError(ErrorCode.MEMORY_INVALID)
    if at-datetime.fromisoformat(d['evaluated_at'])>timedelta(days=30):raise MistError(ErrorCode.MEMORY_INVALID)
    # Store bounded operational metadata and references, never draft reasoning.
    content=json.dumps({'adc_version':1,'decision_id':d['id'],'run_id':str(run_id),'selected':d['selected'],
        'objective':objective,'objective_sha256':hashlib.sha256(run['metadata'].get('text','').encode()).hexdigest(),
        'alternatives':[a['id'] for a in d['request']['alternatives']],
        'criteria':{a['id']:a['criteria'] for a in d['request']['alternatives']},
        'observations':row['observations'][:2],'limitation':'Operational evidence only; no permanent rule or permission.'},ensure_ascii=False,separators=(',',':'))
    if len(content)>2000:raise MistError(ErrorCode.MEMORY_INVALID)
    return app.require_memory().remember(MemoryCandidate(content=content,kind=MemoryKind.EPISODIC,state=EpistemicState.INFERRED,
        sensitivity=Sensitivity.LOCAL_ONLY,project=app.project,source=MemorySource(origin='application',session_id=app.session_id,
        message_id=UUID(d['id']),timestamp=at.isoformat()),expires_at=(at+timedelta(days=30)).isoformat()))

def prior_recommendations(app,objective,*,limit=3):
    # Existing memory retrieval applies consent, project, temporal and owner
    # controls. Returned records are evidence to inspect, never executable rules.
    if type(limit) is not int or not 1<=limit<=3:raise MistError(ErrorCode.INVALID_INPUT)
    memory=app.require_memory()
    found=(memory.bridge.recall(objective,project=app.project,limit=limit) if hasattr(memory,'bridge')
        else memory.retrieve(objective,app.project,external=False,settings=app.settings.memory))
    result=[]
    for item in found:
        try:data=json.loads(item.candidate.content)
        except (ValueError,TypeError):continue
        if not isinstance(data,dict) or data.get('adc_version')!=1:continue
        try:
            rows=history(app,data['run_id'],current_session=False)
            row=next(r for r in rows if r['decision']['id']==data['decision_id'])
            if row['annotation'] and row['annotation']['invalidated']:continue
            if (row['observations'][:2]!=data['observations'] or row['decision']['selected']!=data['selected']
                or {a['id']:a['criteria'] for a in row['decision']['request']['alternatives']}!=data['criteria']
                or [a['id'] for a in row['decision']['request']['alternatives']]!=data['alternatives']):continue
        except (MistError,ValueError,KeyError,StopIteration):continue
        result.append({'memory_id':str(item.id),'revision':item.revision,'evidence':data,'authority':False})
    return tuple(result)
