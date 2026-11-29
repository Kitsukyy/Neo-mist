"""Recoverable journal→NEMOS delivery. Never replays tools or resurrects tombstones.

Pending markers share the final-report transaction; canonical capture and its
acknowledgement remain separate, with idempotent retry after either crash window.
"""
import hashlib,json
from datetime import datetime,timezone
from uuid import UUID
from nemos import MemoryRecord,ReadQuery,RecordRef
from mist.tool_contracts import ToolModel
from typing import Literal,Annotated
from pydantic import Field
from nemos.contracts import NemosError
from mist.agent_memory import CONTRACT,FINAL_STATES,validate_record
from mist.errors import ErrorCode,MistError
from mist.run_store import encode

class CaptureDelivery(ToolModel):
 version: Literal[1]=1
 status: Literal['pending','failed','completed','skipped']
 report_sha256: Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
 reason: str|None=None
 memory_refs: tuple[RecordRef,...]=()

def report_digest(report):return hashlib.sha256(encode(report).encode()).hexdigest()
def _authorized(app,row):
 if row['metadata'].get('relationship_owner')!=app.relationship.owner or row['metadata'].get('project')!=app.project:
  raise MistError(ErrorCode.AUTHORIZATION_DENIED)
def delivery(store,run):
 events=store.events(run,kinds=('memory_capture',))
 if not events:return None
 try:return CaptureDelivery.model_validate_json(encode(events[-1]['data'])).model_dump(mode='json')
 except (ValueError,TypeError):raise MistError(ErrorCode.MEMORY_INVALID) from None

def _refs(memory,run):
 result=[]
 with memory.api.storage._transaction() as db:
  for row in db.execute("SELECT payload FROM records WHERE json_extract(payload,'$.application.contract')=? AND json_extract(json_extract(payload,'$.application.payload'),'$.run_id')=?",(CONTRACT,str(run))):
   record=MemoryRecord.model_validate_json(row['payload']);validate_record(record,memory.owner)
   result.append(record.ref().model_dump(mode='json'))
 return result

def reconcile_run(app,store,run,*,lease_held=False):
 memory=app.memory;settings=app.settings.memory
 if memory is None or getattr(memory,'backend',None)!='nemos' or not settings.agent_experiences or not settings.automatic:
  return {'captured':False,'reason':'disabled'}
 lease=None
 try:
  if not lease_held:lease=store.lease(run)
  row=store.get(run);_authorized(app,row)
  if row['state'] not in FINAL_STATES:return {'captured':False,'reason':'resumable_run_deferred'}
  pending=delivery(store,run)
  if pending is None:return {'captured':False,'reason':'no_pending_delivery'}
  if pending['status'] in ('completed','skipped'):return {'captured':False,'reason':'already_reconciled'}
  if (row['state'] not in FINAL_STATES or row['report'] is None
      or not row['metadata'].get('agent_experiences',False)
      or pending['report_sha256']!=report_digest(row['report'])):
   raise MistError(ErrorCode.MEMORY_INVALID)
  try:
   result=memory.capture_agent_run(run,retention_days=settings.agent_experience_retention_days)
   complete=result['captured'] or result['reason']=='already_captured'
   store.event(run,'memory_capture',{'version':1,'status':'completed' if complete else 'skipped',
     'reason':result['reason'],'report_sha256':pending['report_sha256'],
     'memory_refs':_refs(memory,run) if complete else []})
   return result
  except (MistError,NemosError,ValueError,KeyError,OSError):
   try:store.event(run,'memory_capture',{'version':1,'status':'failed','reason':'unavailable','report_sha256':pending['report_sha256']})
   except (MistError,OSError):pass # Pending marker is still durable if acknowledgement fails.
   return {'captured':False,'reason':'unavailable'}
 finally:
  if lease is not None:store.release(lease)

def reconcile_pending(app,store,*,limit=20):
 if type(limit) is not int or not 1<=limit<=100:raise MistError(ErrorCode.INVALID_INPUT)
 if not app.settings.memory.agent_experiences or not app.settings.memory.automatic:return []
 # Restrict before LIMIT so another profile cannot starve this profile's queue.
 with store.lock:
  rows=store._db.execute("SELECT id FROM agent_runs AS r WHERE report IS NOT NULL AND json_extract(metadata,'$.relationship_owner')=? AND json_extract(metadata,'$.project') IS ? AND (SELECT json_extract(data,'$.status') FROM agent_run_events WHERE run=r.id AND kind='memory_capture' ORDER BY seq DESC LIMIT 1) IN ('pending','failed') ORDER BY rowid LIMIT ?",(app.relationship.owner,app.project,limit)).fetchall()
 results=[]
 for row in rows:
  status=delivery(store,row['id'])
  if status is not None and status.get('status') in ('pending','failed'):
   if len(results)>=limit:break
   try:result=reconcile_run(app,store,row['id'])
   except MistError as error:
    if error.code is not ErrorCode.AGENT_BUSY:raise
    result={'captured':False,'reason':'busy'}
   results.append({'run_id':row['id'],**result})
 return results

def inspect_links(app,store,run):
 row=store.get(run);_authorized(app,row);status=delivery(store,run)
 if status is None:return {'status':'not_tracked','links':[]}
 links=[];memory=app.require_memory()
 for raw in status.get('memory_refs',[]):
  from nemos.models import RecordRef
  ref=RecordRef.model_validate_json(encode(raw))
  grant=memory.agent_grant(ref.scope)
  try:current=memory.api.storage.get(ReadQuery(namespace=ref.namespace,id=ref.id,scope=ref.scope,grant=grant))
  except NemosError:
   with memory.api.storage._transaction() as db:
    deleted=db.execute('SELECT 1 FROM registry.deleted WHERE id=?',(str(ref.id),)).fetchone()
   state='deleted' if deleted else 'unavailable'
  else:
   state=('invalidated' if current.assertion.state.value=='invalidated' else 'expired' if not current.temporal.valid_at(datetime.now(timezone.utc)) else 'revised' if current.revision!=ref.revision else 'current')
  links.append({'ref':raw,'state':state})
 return {'status':status['status'],'links':links,'operational_history_deleted':False}
