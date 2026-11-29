"""Shadow ledger: verified projection of the existing durable run journal.

No second log/database, authorization authority or effect executor. Content is
hashed, not copied. Sequence links are correlation, not tamper-proof signatures.
"""
import hashlib,json
from uuid import UUID,uuid5
from mist.errors import ErrorCode,MistError
from mist.mci_contracts import OperationalEvent
from mist.run_store import encode

def project(store,run_id,*,session_id,owner):
 try:
  with store.transaction():
   run=store.get(run_id,session_id)
   if run['metadata'].get('relationship_owner')!=owner:
    raise MistError(ErrorCode.AUTHORIZATION_DENIED)
   events=store.events(run_id)
   result=[];previous=None
   for sequence,event in enumerate(events,1):
    if event['seq']!=sequence:raise ValueError('event sequence gap')
    data=event['data'];call=None;requests=();refs=()
    if isinstance(data,dict):
     call=data.get('call_id') or data.get('permission',{}).get('call_id')
     requests=tuple(UUID(v) for v in data.get('model_request_ids',()))
     from nemos.models import RecordRef
     refs=tuple(RecordRef.model_validate_json(encode(v)) for v in data.get('memory_refs',()))
    key=uuid5(UUID(str(run_id)),'mist-ledger-v1:'+str(sequence))
    result.append(OperationalEvent(event_id=key,run_id=UUID(str(run_id)),session_id=UUID(str(session_id)),
      sequence=sequence,kind=event['kind'],previous_event_id=previous,call_id=UUID(call) if call else None,
      model_request_ids=requests,memory_refs=refs,payload_sha256=hashlib.sha256(encode(data).encode()).hexdigest()))
    previous=key
   return tuple(result)
 except (ValueError,TypeError,KeyError):raise MistError(ErrorCode.MEMORY_INVALID) from None
