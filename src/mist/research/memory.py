"""Selective NEMOS integration using actual finalized web tool receipts.

Temporary evidence is never imported automatically. The caller is a trusted host
selection flow; page/model text cannot call this function or grant consent.
"""
from datetime import datetime,timedelta,timezone
import json,re
from urllib.parse import urlencode
from uuid import UUID,uuid5
from nemos import (Assertion,CreateCommand,EpistemicState,Evidence,MemoryKind,
    MemoryRecord,Origin,Sensitivity,Source,Temporal)
from nemos.contracts import NemosError
from mist.agent_memory import material,digest
from mist.research_memory import _retention,_text
from mist.research.sources import FetchResult
from mist.errors import MistError,ErrorCode


def preserve_web_reading(app,run_id,call_id,*,expected_digest,start,end,retention_days=30,document_index=None):
    store=app.require_memory()
    if getattr(store,'backend',None)!='nemos':raise MistError(ErrorCode.MEMORY_INCOMPATIBLE)
    try:
        days=_retention(retention_days)
        if not isinstance(expected_digest,str) or not re.fullmatch('[a-f0-9]{64}',expected_digest):raise ValueError('digest')
        run_id=UUID(str(run_id));call_id=UUID(str(call_id))
        with store.api.storage._transaction() as db:
            observed=material(store,run_id)
            if observed.metadata.get('project')!=app.project:raise ValueError('project')
            rows=[(call,result,state) for call,result,state in observed.operations if call.call_id==call_id]
            if len(rows)!=1:raise ValueError('receipt')
            call,result,state=rows[0]
            if call.name not in ('web_fetch','web_fetch_batch','web_browser_read') or result is None or result.status!='succeeded' or state!='completed':raise ValueError('read required')
            if result.effect_state!=('applied' if call.name=='web_browser_read' else 'none'):raise ValueError('read effect receipt')
            if call.name=='web_fetch_batch':
                from mist.research.resilience import BatchResult,BatchInput
                batch=BatchResult.model_validate_json(json.dumps(result.data));inputs=BatchInput.model_validate_json(json.dumps(call.arguments))
                if type(document_index) is not int or not 0<=document_index<len(batch.results) or len(inputs.requests)!=len(batch.results):raise ValueError('batch selection')
                data=batch.results[document_index];requested_url=inputs.requests[document_index].url
            else:
                if document_index is not None:raise ValueError('single source selection')
                data=FetchResult.model_validate_json(json.dumps(result.data));requested_url=call.arguments['url']
            if data.error is not None or data.document is None:raise ValueError('source failed')
            doc=data.document
            from mist.research.web import canonical_url
            if doc.source.requested_url!=canonical_url(requested_url) or doc.source.text_sha256!=expected_digest:raise ValueError('version')
            if type(start) is not int or type(end) is not int or not 0<=start<end<=len(doc.text):raise ValueError('range')
            text=_text(doc.text[start:end]);scope=store.bridge.scope(app.project);grant=store.bridge.grant(scope)
            key=digest([scope.model_dump(mode='json'),doc.source.url,doc.source.raw_sha256,expected_digest,start,end,text])
            identifier=uuid5(store.api.storage.namespace,'mist.web.evidence:'+key)
            if db.execute('SELECT 1 FROM registry.deleted WHERE id=?',(str(identifier),)).fetchone():raise ValueError('deleted')
            now=datetime.now(timezone.utc)
            existing=db.execute('SELECT payload FROM records WHERE id=?',(str(identifier),)).fetchone()
            if existing:
                record=MemoryRecord.model_validate_json(existing[0])
                if record.scope!=scope or record.assertion.content!=text or record.lifecycle.value!='active' or not record.temporal.valid_at(now) or record.assertion.state is not EpistemicState.OBSERVED:raise ValueError('explicit review required')
                return record
            reference='mist-web-read:'+str(run_id)+'/'+str(call_id)+'?'+urlencode({'url_sha256':digest(doc.source.url),
                'raw_sha256':doc.source.raw_sha256,'text_sha256':expected_digest,'chars':f'{start}-{end}',
                'simulated':str(doc.source.simulated).lower(),'document_index':str(document_index)})
            evidence=Evidence(id=uuid5(identifier,'source'),scope=scope,observed_at=doc.source.fetched_at,
                source=Source(origin=Origin.DOCUMENT,reference=reference))
            record=MemoryRecord(schema_version=2,namespace=store.api.storage.namespace,id=identifier,revision=1,
                kind=MemoryKind.SEMANTIC,scope=scope,sensitivity=Sensitivity.LOCAL_ONLY,
                assertion=Assertion(content=text,state=EpistemicState.OBSERVED,evidence_ids=(evidence.id,),
                    criterion='explicit selection from successful journalled web receipt',
                    justification='Observed source version, unassessed content; receipt retains original/final URLs and digests. No truth or authorization promotion.'),
                temporal=Temporal(recorded_at=now,updated_at=now,observed_at=doc.source.fetched_at,valid_until=now+timedelta(days=days)),
                evidence=(evidence,),primary_evidence_id=evidence.id)
            store.api.storage.create(CreateCommand(record=record,grant=grant))
        app._history.clear();app._reset_context()
        return record
    except (ValueError,TypeError,KeyError,NemosError):raise MistError(ErrorCode.MEMORY_INVALID) from None


def recall_prior(app,objective,*,limit=5):
    """Local lexical recall only; no remote query embedding or durable import."""
    store=app.require_memory()
    if getattr(store,'backend',None)!='nemos':raise MistError(ErrorCode.MEMORY_INCOMPATIBLE)
    result=store.recall_scope(objective,app.project,mode='lexical',refresh=False,allow_remote_embedding=False,destination=None,limit=limit)
    return tuple(hit.record for hit in result.hits)
