"""Explicit selection from existing read receipts into canonical NEMOS records.

No search engine, automatic retention, executable tool or parallel memory store.
A quote is evidence of an observed document version, not verified world truth.
"""
from datetime import datetime,timedelta,timezone
import json,re
from urllib.parse import urlencode
from uuid import UUID,uuid4,uuid5
from nemos import (Assertion,CreateCommand,EpistemicState,Evidence,MemoryKind,
    MemoryRecord,Origin,ReadQuery,Relation,RelationKind,Sensitivity,Source,Temporal)
from nemos.contracts import NemosError
from mist.agent_memory import digest,material
from mist.errors import ErrorCode,MistError
from mist.safety import OutputGuard


def _retention(days):
    if type(days) is not int or not 1<=days<=365:
        raise ValueError('retention')
    return days


def _text(text):
    if not isinstance(text,str) or not text.strip() or '\x00' in text or len(text)>2000:
        raise ValueError('selection size')
    if any(p.search(text) for p in OutputGuard()._secret_patterns):
        raise ValueError('recognized secret')
    return text


def preserve_reading(store,run_id,call_id,*,expected_digest,start,end,project=None,retention_days=30):
    """Select character offsets in one actual, journalled read result.

    The digest is the version observed by that read, not a live-file claim.
    A fresh read is necessary to select evidence from a newer version.
    """
    from mist.tools import ReadData
    from mist.coding_tools import ReadRangeData
    try:
        days=_retention(retention_days)
        if not isinstance(expected_digest,str) or not re.fullmatch(r'[a-f0-9]{64}',expected_digest):
            raise ValueError('digest')
        run_id=UUID(str(run_id));call_id=UUID(str(call_id))
        with store.api.storage._transaction() as db:
            observed=material(store,run_id)
            if observed.metadata.get('project')!=project:
                raise ValueError('project mismatch')
            choices=[(call,result,state) for call,result,state in observed.operations if call.call_id==call_id]
            if len(choices)!=1:raise ValueError('read receipt absent or outside bound')
            call,result,state=choices[0]
            if (call.name not in ('read_file','read_file_range') or result is None
                    or result.status!='succeeded' or state!='completed' or result.effect_state!='none'):
                raise ValueError('successful read required')
            cls=ReadData if call.name=='read_file' else ReadRangeData
            data=cls.model_validate_json(json.dumps(result.data))
            if data.path!=call.arguments.get('path') or data.digest!=expected_digest:
                raise ValueError('read version mismatch')
            if (type(start) is not int or type(end) is not int or not 0<=start<end<=len(data.text)):
                raise ValueError('selection range')
            excerpt=_text(data.text[start:end])
            first=getattr(data,'start_line',1)+data.text[:start].count('\n')
            last=first+excerpt.rstrip('\n').count('\n')
            scope=store.bridge.scope(project);grant=store.bridge.grant(scope)
            # Stable across repeated reads of exactly the same version/selection.
            key=digest([scope.model_dump(mode='json'),observed.workspace,data.path,data.digest,first,last,excerpt])
            identifier=uuid5(store.api.storage.namespace,'mist.research.evidence:'+key)
            if db.execute('SELECT 1 FROM registry.deleted WHERE id=?',(str(identifier),)).fetchone():
                raise ValueError('selection was deleted')
            existing=db.execute('SELECT payload FROM records WHERE id=?',(str(identifier),)).fetchone()
            if existing:
                record=MemoryRecord.model_validate_json(existing[0])
                if (record.assertion.content!=excerpt or record.scope!=scope or
                        record.lifecycle.value!='active' or record.assertion.state is not EpistemicState.OBSERVED
                        or not record.temporal.valid_at(datetime.now(timezone.utc))):
                    raise ValueError('selection is not active; explicit review required')
                return record
            at=datetime.now(timezone.utc)
            reference='mist-read:'+str(run_id)+'/'+str(call_id)+'?'+urlencode({
                'workspace_sha256':observed.workspace,'path':data.path,'sha256':data.digest,
                'lines':str(first)+'-'+str(last),'chars':str(start)+'-'+str(end)})
            evidence=Evidence(id=uuid5(identifier,'document-evidence'),scope=scope,observed_at=at,
                source=Source(origin=Origin.DOCUMENT,reference=reference))
            record=MemoryRecord(schema_version=2,namespace=store.api.storage.namespace,id=identifier,revision=1,
                kind=MemoryKind.SEMANTIC,scope=scope,sensitivity=Sensitivity.LOCAL_ONLY,
                assertion=Assertion(content=excerpt,state=EpistemicState.OBSERVED,evidence_ids=(evidence.id,),
                    criterion='selected excerpt from a successful local read receipt',
                    justification='Historical document version, unassessed content. observed_at is receipt-selection time; current file state is not verified.'),
                temporal=Temporal(recorded_at=at,updated_at=at,observed_at=at,valid_until=at+timedelta(days=days)),
                evidence=(evidence,),primary_evidence_id=evidence.id)
            store.api.storage.create(CreateCommand(record=record,grant=grant))
            return record
    except (ValueError,TypeError,KeyError,NemosError):
        raise MistError(ErrorCode.MEMORY_INVALID) from None


def preserve_conclusion(store,text,references,*,source,project=None,state='inferred',origin='user',retention_days=30):
    """Host selection only; a conclusion cannot promote itself to confirmation."""
    try:
        text=_text(text);days=_retention(retention_days)
        if state not in ('inferred','hypothesis'):raise ValueError('conclusion state')
        if origin not in ('user','model'):raise ValueError('conclusion attribution')
        references=tuple(references)
        if not 1<=len(references)<=8 or len({ref.id for ref in references})!=len(references):
            raise ValueError('source references')
        scope=store.bridge.scope(project);grant=store.bridge.grant(scope)
        at=datetime.now(timezone.utc)
        with store.api.storage._transaction():
            for ref in references:
                parent=store.api.storage.get(ReadQuery(namespace=ref.namespace,id=ref.id,scope=ref.scope,grant=grant))
                if (parent.ref()!=ref or parent.application is not None or not parent.evidence
                        or not all(e.source.reference.startswith(('mist-read:','mist-web-read:','mist-research-selection:')) for e in parent.evidence)):
                    raise ValueError('exact research sources required')
            identifier=uuid4();evidence=Evidence(id=uuid5(identifier,'selection'),scope=scope,observed_at=at,
                source=Source(origin=Origin(origin),reference='mist-research-selection:session:'+str(source.session_id)+'/message:'+str(source.message_id)+'?selected_by=user'))
            record=MemoryRecord(schema_version=2,namespace=store.api.storage.namespace,id=identifier,revision=1,
                kind=MemoryKind.SEMANTIC,scope=scope,sensitivity=Sensitivity.LOCAL_ONLY,
                assertion=Assertion(content=text,state=EpistemicState(state),evidence_ids=(evidence.id,),
                    justification='Explicitly selected conclusion; source relations preserve its basis, not proof of truth.'),
                temporal=Temporal(recorded_at=at,updated_at=at,valid_until=at+timedelta(days=days)),
                evidence=(evidence,),primary_evidence_id=evidence.id,
                relations=tuple(Relation(kind=RelationKind.DERIVED_FROM,target=ref) for ref in references))
            store.api.storage.create(CreateCommand(record=record,grant=grant))
            return record
    except (ValueError,TypeError,KeyError,AttributeError,NemosError):
        raise MistError(ErrorCode.MEMORY_INVALID) from None
