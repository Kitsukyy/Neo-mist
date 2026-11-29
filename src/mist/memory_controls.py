"""Shared local inspection/governance adapter; never a model-visible tool.

One canonical store. No model loading, network request or fabricated MemoryItem.
"""
from datetime import datetime,timedelta,timezone
import json,sqlite3
import re
from uuid import UUID,uuid4
from nemos import (Assertion,DeleteCommand,EpistemicState,Evidence,InvalidateCommand,
    MemoryRecord,Origin,ReadQuery,Revision,RevisionCommand,Scope,Source)
from nemos.contracts import NemosError
from nemos.governance import ConsentCommand,RetentionCommand
from mist.errors import ErrorCode,MistError
from mist.nemos_bridge import CONTRACT
from mist.safety import OutputGuard


def _store(app):
    store=app.require_memory()
    if getattr(store,'backend',None)!='nemos':raise MistError(ErrorCode.MEMORY_INCOMPATIBLE)
    return store

def disclosure_status(app,destination):
    """Read the existing NEMOS consent for the current project/profile scope."""
    store=_store(app)
    if destination not in app.settings.allowed_external_destinations:raise MistError(ErrorCode.MEMORY_INVALID)
    scope=store.bridge.scope(app.project)
    row=store._db.execute('SELECT allowed,revision FROM consents WHERE scope=? AND destination=?',
        (store.api.storage._scope(scope),destination)).fetchone()
    return {'destination':destination,'project':app.project,'allowed':bool(row and row[0]),'revision':row[1] if row else 0}

def set_disclosure_consent(app,destination,allowed,*,expected_revision):
    """Explicit owner command; models cannot invoke this governance adapter."""
    store=_store(app)
    if type(allowed) is not bool or destination not in app.settings.allowed_external_destinations:raise MistError(ErrorCode.MEMORY_INVALID)
    try:revision=store.set_consent(destination,allowed,project=app.project,expected_revision=expected_revision)
    except NemosError:raise MistError(ErrorCode.TOOL_CONFLICT) from None
    clear_context(app)
    return {'destination':destination,'allowed':allowed,'revision':revision,'project':app.project}


def _scopes(app):
    store=_store(app);projects=(app.project,None) if app.project else (None,)
    return tuple(s for p in projects for s in (store.bridge.scope(p),store.agent_scope(p)))


def _grant(store,scope):return store.agent_grant(scope) if scope.domain else store.bridge.grant(scope)


def _read(app,key):
    store=_store(app);key=UUID(str(key))
    row=store._db.execute('SELECT scope,length(payload) AS size FROM records WHERE id=?',(str(key),)).fetchone()
    if row is None:raise MistError(ErrorCode.MEMORY_NOT_FOUND)
    scope=Scope.model_validate_json(row['scope'])
    if scope not in _scopes(app):raise MistError(ErrorCode.AUTHORIZATION_DENIED)
    if row['size']>131072:raise MistError(ErrorCode.MEMORY_INVALID)
    grant=_grant(store,scope)
    record=store.api.storage.get(ReadQuery(namespace=store.api.storage.namespace,id=key,scope=scope,grant=grant))
    if record.application is not None and record.application.contract==CONTRACT:
        if not app.memory_item_visible(store._mapper(record).unproject(record)):
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
    return store,record,grant


def _safe(function):
    def call(*args,**kwargs):
        try:return function(*args,**kwargs)
        except MistError:raise
        except (ValueError,TypeError,KeyError,AttributeError,NemosError,sqlite3.Error):
            raise MistError(ErrorCode.MEMORY_INVALID) from None
    return call


def _correctable(record):
    if record.application is not None:return record.application.contract==CONTRACT
    return (record.assertion.state in (EpistemicState.INFERRED,EpistemicState.HYPOTHESIS,EpistemicState.DECLARED)
        and record.lifecycle.value=='active'
        and any(e.source.reference.startswith('mist-research-selection:') for e in record.evidence))


def _summary(store,record):
    row=store._db.execute('SELECT purge_after FROM retention WHERE record_id=?',(str(record.id),)).fetchone()
    return {'id':str(record.id),'revision':record.revision,'kind':record.kind.value,
        'scope':record.scope.model_dump(mode='json'),'content':record.assertion.content,
        'epistemic_state':record.assertion.state.value,'lifecycle':record.lifecycle.value,
        'sensitivity':record.sensitivity.value,'valid_until':record.temporal.valid_until.isoformat() if record.temporal.valid_until else None,
        'purge_after':row[0] if row else None,'retention_due':bool(row and datetime.fromisoformat(row[0])<=datetime.now(timezone.utc)),
        'can_correct':_correctable(record),
        'sources':[e.source.model_dump(mode='json') for e in record.evidence[:2]]}


def _search_expression(query):
    if query is None:return None
    if type(query) is not str or len(query)>320:raise ValueError('query')
    terms=list(dict.fromkeys(re.findall(r'[^\W_]+',query.casefold(),re.UNICODE)))[:16]
    return ' OR '.join('"'+term[:48]+'"' for term in terms)


def _listing_visibility(alias='r'):
    """Filter same-contract preference records before paging or materializing.

    Scope alone is insufficient for current-session Mist preferences stored in
    a profile scope. Applying this SQL predicate before pagination keeps list
    and search aligned and prevents a hidden row from aborting a visible page.
    """
    payload=f"json_extract({alias}.payload,'$.application.payload')"
    contract=f"COALESCE(json_extract({alias}.payload,'$.application.contract'),'')"
    preference_owner=f"json_extract({payload},'$.candidate.preference.owner')"
    preference_scope=f"json_extract({payload},'$.candidate.preference.scope')"
    relationship_owner=f"json_extract({payload},'$.candidate.relationship.owner')"
    relationship_scope=f"json_extract({payload},'$.candidate.relationship.scope')"
    source_session=f"json_extract({payload},'$.candidate.source.session_id')"
    return (f"({contract}!=? OR (({preference_owner} IS NULL AND {preference_scope} IS NULL "
        f"AND {relationship_owner} IS NULL AND {relationship_scope} IS NULL) OR "
        f"(COALESCE({preference_owner},{relationship_owner})=? AND "
        f"(COALESCE({preference_scope},{relationship_scope})='profile' OR {source_session}=?))))")


@_safe
def listing(app,*,limit=100,offset=0,query=None):
    store=_store(app)
    if type(limit) is not int or not 1<=limit<=200 or type(offset) is not int or not 0<=offset<=100000:raise ValueError('page')
    expression=_search_expression(query)
    with store.api.storage._transaction() as db:
        scopes=_scopes(app);encoded=[store.api.storage._scope(s) for s in scopes]
        visibility=_listing_visibility()
        visibility_args=(CONTRACT,str(app.relationship.owner),str(app.session_id))
        if expression is None:
            rows=db.execute("SELECT r.id FROM records r WHERE r.scope IN ("+','.join('?' for _ in encoded)+") AND "+visibility+" ORDER BY json_extract(r.payload,'$.temporal.updated_at') DESC,r.id LIMIT ? OFFSET ?",(*encoded,*visibility_args,limit+1,offset)).fetchall()
        elif not expression:
            rows=[]
        else:
            # Typed preference/style records are intentionally excluded from
            # NEMOS generic recall and its FTS index; keep them searchable in
            # the GUI using the canonical assertion while applying the same
            # authorization predicate before paging.
            db.create_function('mist_casefold',1,lambda value:value.casefold() if isinstance(value,str) else '')
            terms=list(dict.fromkeys(re.findall(r'[^\W_]+',query.casefold(),re.UNICODE)))[:16]
            application_matches=' OR '.join("(COALESCE(json_extract(r.payload,'$.application.contract'),'')=? AND mist_casefold(json_extract(r.payload,'$.assertion.content')) LIKE ?)" for _ in terms)
            fallback_args=tuple(value for term in terms for value in (CONTRACT,'%'+term[:48]+'%'))
            rows=db.execute("SELECT r.id FROM records r WHERE (r.id IN (SELECT id FROM search WHERE search MATCH ?) OR ("+application_matches+")) AND r.scope IN ("+','.join('?' for _ in encoded)+") AND "+visibility+" ORDER BY json_extract(r.payload,'$.temporal.updated_at') DESC,r.id LIMIT ? OFFSET ?",(expression,*fallback_args,*encoded,*visibility_args,limit+1,offset)).fetchall()
        items=[]
        for row in rows[:limit]:
            _,record,_=_read(app,row['id']);items.append(_summary(store,record))
        return {'items':items,'more':len(rows)>limit}


@_safe
def inspect(app,key):
    store=_store(app)
    with store.api.storage._transaction() as db:
        _,record,grant=_read(app,key)
        rows=db.execute('SELECT r.payload,m.data FROM revisions r LEFT JOIN revision_meta m ON r.id=m.id AND r.revision=m.revision WHERE r.id=? ORDER BY r.revision DESC LIMIT 21',(str(record.id),)).fetchall()
        history=[];size=0
        for row in rows[:20]:
            size+=len(row[0])
            if size>262144:break
            historical=MemoryRecord.model_validate_json(row[0]);meta=Revision.model_validate_json(row[1]) if row[1] else None
            history.append({'record':historical.model_dump(mode='json',exclude={'application'}),'revision':meta.model_dump(mode='json') if meta else None})
        scope=store.api.storage._scope(record.scope)
        consents=[dict(row) for row in db.execute('SELECT destination,allowed,revision,at FROM consents WHERE scope=? ORDER BY destination LIMIT 101',(scope,))]
        experiences=[];experience_more=False
        if record.kind.value in ('episodic','procedural'):
            from nemos.experience import VerificationEntry
            attempts=db.execute('SELECT id,active FROM attempts WHERE scope=? AND (procedure_owner=? OR episode_owner=?) ORDER BY rowid DESC LIMIT 11',(scope,str(record.id),str(record.id))).fetchall()
            experience_more=len(attempts)>10
            for row in attempts[:10]:
                attempt=store.api.experiences.get(UUID(row['id']),record.scope,grant,at=datetime.now(timezone.utc),include_stale=True)
                verdicts=db.execute('SELECT payload FROM attempt_verifications WHERE attempt_id=? AND scope=? ORDER BY rowid DESC LIMIT 11',(row['id'],scope)).fetchall()
                experiences.append({'attempt':attempt.model_dump(mode='json'),'active_in_store':bool(row['active']),
                    'verifications':[VerificationEntry.model_validate_json(v[0]).model_dump(mode='json') for v in verdicts[:10]],
                    'verifications_more':len(verdicts)>10,'authorizes_execution':False})
        return {'record':record.model_dump(mode='json',exclude={'application'}),'summary':_summary(store,record),
            'history':history,'history_more':len(rows)>len(history),'consents':consents[:100],'consents_more':len(consents)>100,
            'experiences':experiences,'experiences_more':experience_more}


def clear_context(app):
    app._history.clear();app._reset_context();app._continuity_snapshot=None
    app.last_memory_changes=()


@_safe
def mutate(app,key,expected_revision,action,*,text=None,days=None,confirm=False):
    store=_store(app)
    if type(expected_revision) is not int or expected_revision<1:raise ValueError('revision')
    with store.api.storage._transaction() as db:
        _,record,grant=_read(app,key)
        if record.revision!=expected_revision:raise MistError(ErrorCode.TOOL_CONFLICT)
        at=datetime.now(timezone.utc)
        if action=='delete':
            if confirm is not True:raise ValueError('explicit delete')
            store.api.storage.delete(DeleteCommand(target=record.ref(),grant=grant,at=at))
        elif action=='retention':
            if type(days) is not int or not 1<=days<=365:raise ValueError('days')
            after=at+timedelta(days=days)
            current=db.execute('SELECT purge_after FROM retention WHERE record_id=?',(str(record.id),)).fetchone()
            if current and after>datetime.fromisoformat(current[0]):raise ValueError('retention can only be brought forward')
            store.api.storage.set_retention(RetentionCommand(target=record.ref(),grant=grant,purge_after=after,at=at))
        elif action=='invalidate':
            if not isinstance(text,str) or not text.strip() or len(text)>1000:raise ValueError('reason')
            store.api.storage.invalidate(InvalidateCommand(target=record.ref(),grant=grant,reason=text,at=at))
        elif action=='correct':
            if not _correctable(record):raise ValueError('document/experience needs new source or invalidation')
            if not isinstance(text,str) or not text.strip() or len(text)>2000 or '\x00' in text:raise ValueError('content')
            if any(pattern.search(text) for pattern in OutputGuard()._secret_patterns):raise ValueError('recognized secret')
            if record.application is not None:
                app.replace_memory(record.id,text)
            else:
                source=app._source();evidence=Evidence(id=uuid4(),scope=record.scope,observed_at=at,
                    source=Source(origin=Origin.USER,reference='mist-research-selection:session:'+str(source.session_id)+'/message:'+str(source.message_id)+'?selected_by=user'))
                replacement=record.model_copy(update={'revision':record.revision+1,
                    'assertion':Assertion(content=text,state=record.assertion.state,evidence_ids=(evidence.id,),justification='Explicit user correction of an interpretation; not confirmed truth.'),
                    'evidence':(evidence,),'primary_evidence_id':evidence.id,
                    'temporal':record.temporal.model_copy(update={'updated_at':at})})
                store.api.storage.revise(RevisionCommand(target=record.ref(),replacement=replacement,grant=grant,
                    revision=Revision(record=replacement.ref(),previous_revision=record.revision,actor=store.actor,at=at,reason='mist.user_research_correction')))
        else:raise ValueError('action')
    clear_context(app)
    return {'action':action,'id':str(record.id),'context_cleared':True}


@_safe
def revoke(app,key,destination,expected_revision):
    store=_store(app)
    with store.api.storage._transaction() as db:
        _,record,grant=_read(app,key)
        current=db.execute('SELECT revision FROM consents WHERE scope=? AND destination=?',(store.api.storage._scope(record.scope),destination)).fetchone()
        if current is None or type(expected_revision) is not int or current[0]!=expected_revision:
            raise MistError(ErrorCode.TOOL_CONFLICT)
        store.api.storage.set_consent(ConsentCommand(scope=record.scope,grant=grant,destination=destination,
            allowed=False,expected_revision=expected_revision,at=datetime.now(timezone.utc)))
    clear_context(app);return {'revoked':True,'destination':destination}


@_safe
def enforce_retention(app):
    if app.memory is None or getattr(app.memory,'backend',None)!='nemos':return 0
    store=app.memory;at=datetime.now(timezone.utc);count=0
    with store.api.storage._transaction():
        for scope in _scopes(app):count+=store.api.storage.purge_due(scope,_grant(store,scope),at=at)
    if count:clear_context(app)
    return count


def status(app):
    memory=app.memory
    result={'available':memory is not None,'backend':getattr(memory,'backend','legacy') if memory else 'disabled',
        'paused':getattr(app,'_paused_memory',None) is not None,
        'automatic':app.settings.memory.automatic,'agent_experiences':app.settings.memory.agent_experiences,
        'agent_retention_days':app.settings.memory.agent_experience_retention_days,'network_called':False}
    if memory is not None and getattr(memory,'backend',None)=='nemos':
        result['embeddings']=memory.embedding_status.model_dump(mode='json')
        result['remote_queries_opt_in']=memory.embedding_settings.allow_remote_queries
        result['embedding_limits']={k:getattr(memory.embedding_settings,k) for k in ('request_budget','max_chars','timeout','index_batch_size','scan_limit')}
        result['recall_mode']=memory.last_recall_mode
        recall=memory.last_recall_result
        result['last_recall']={'hits':len(recall.hits),'fallback':bool(getattr(recall,'fallback',getattr(recall,'semantic_fallback',False))),'truncated':recall.truncated} if recall else None
        assembly=app.last_memory_assembly
        result['fact_context_items']=sum(len(p.items) for p in assembly.packages) if assembly is not None else None
        result['fact_context_reason']=assembly.reason if assembly is not None else None
    return result


def configure_experiences(app,enabled,retention_days):
    _store(app)
    if type(enabled) is not bool or type(retention_days) is not int or not 1<=retention_days<=365:
        raise MistError(ErrorCode.INVALID_INPUT)
    app.set_agent_experiences(enabled)
    app.settings=app.settings.model_copy(update={'memory':app.settings.memory.model_copy(update={'agent_experience_retention_days':retention_days})})
    clear_context(app)


@_safe
def selected_refs(app,selections):
    if not isinstance(selections,list) or not 1<=len(selections)<=8:raise ValueError('sources')
    store=_store(app);result=[]
    with store.api.storage._transaction():
        for selection in selections:
            if not isinstance(selection,dict) or set(selection)!={'id','revision'}:raise ValueError('reference')
            _,record,_=_read(app,selection['id'])
            if type(selection['revision']) is not int or record.revision!=selection['revision']:
                raise MistError(ErrorCode.TOOL_CONFLICT)
            result.append(record.ref())
    return tuple(result)


@_safe
def readings(app,*,limit=10):
    """Preview already acquired private receipts; never read the filesystem again."""
    from mist.agent_memory import material
    from mist.tools import ReadData
    from mist.coding_tools import ReadRangeData
    store=_store(app)
    if type(limit) is not int or not 1<=limit<=20:raise ValueError('limit')
    with store.api.storage._transaction() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_runs' AND type='table'").fetchone() is None:
            return {'items':[],'more':False}
        runs=db.execute("SELECT id FROM agent_runs WHERE report IS NOT NULL AND json_extract(metadata,'$.project') IS ? AND json_extract(metadata,'$.relationship_owner')=? ORDER BY rowid DESC LIMIT 11",(app.project,app.relationship.owner)).fetchall()
        items=[];partial=len(runs)>10
        for row in runs[:10]:
            source=material(store,UUID(row['id']));partial=partial or source.partial
            for call,result,state in source.operations:
                if call.name not in ('read_file','read_file_range') or result is None or result.status!='succeeded' or state!='completed':continue
                cls=ReadData if call.name=='read_file' else ReadRangeData
                data=cls.model_validate_json(json.dumps(result.data))
                items.append({'run_id':row['id'],'call_id':str(call.call_id),'path':data.path,'digest':data.digest,
                    'text':data.text[:2000],'full_chars':len(data.text),'start_line':getattr(data,'start_line',1),
                    'preview_truncated':len(data.text)>2000,'workspace_sha256':source.workspace})
                if len(items)>=limit:return {'items':items,'more':True}
        return {'items':items,'more':partial}
