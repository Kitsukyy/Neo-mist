"""Final context composition using existing NEMOS assembly and generation budget.

Provenance is structural; a USER block remains untrusted regardless of its text.
No retrieval, model invocation or instruction extraction happens here.
"""
from dataclasses import dataclass
import hashlib
from typing import Literal
from uuid import UUID
from nemos.models import RecordRef
from mist.context_budget import GenerationCounter
from mist.errors import ErrorCode,MistError
from mist.schemas import Envelope,GenerationRequest,Role,Sensitivity
from mist.tool_contracts import ToolModel

class ContextBlock(ToolModel):
 index: int
 role: Role
 sensitivity: Sensitivity
 origin: Literal['trusted_engines','memory','continuity','history','history_projection','current_request','research','revision']
 instruction_authority: bool
 content_sha256: str
 source_sha256: str | None = None
 record_refs: tuple[RecordRef,...]=()
class ContextManifest(ToolModel):
 version: Literal[1]=1
 request_id: UUID
 model_sha256: str
 messages_sha256: str
 protocol_sha256: str | None = None
 input_estimate: int
 reserved_output: int
 context_limit: int
 token_method: str
 exact_chat_template: Literal[False]=False
 blocks: tuple[ContextBlock,...]
 engine_sha256: dict[str,str]
@dataclass(frozen=True)
class BuiltContext:
 envelope: Envelope
 manifest: ContextManifest
 history: tuple
 max_chars: int = 128000

def digest(text):return hashlib.sha256(text.encode()).hexdigest()
def message_digest(messages):return digest('['+','.join(m.model_dump_json() for m in messages)+']')
def protocol_digest(request):return digest((request.output_contract.model_dump_json() if request.output_contract else 'null')+'['+','.join(t.model_dump_json() for t in request.native_tools)+']')

class ContextBuilder:
 @staticmethod
 def build(model,*,system,recovered,history,user,reserve,max_chars,options,memory_refs=(),has_continuity=False,research=(),project_history=None):
  if system.role is not Role.SYSTEM or user.role is not Role.USER or any(m.role is not Role.USER for m in (*recovered,*research)):
   raise MistError(ErrorCode.INVALID_INPUT)
  counter=GenerationCounter(model);history=tuple(history)
  visible=lambda values:tuple(project_history(values)) if project_history is not None else values
  if sum(len(m.content) for m in (system,*recovered,*research,*visible(history),user))>max_chars:raise MistError(ErrorCode.INVALID_INPUT)
  contract=options.get('output_contract');native_tools=options.get('native_tools',())
  while history and not counter.fits((system,*recovered,*research,*visible(history),user),reserve,contract,native_tools=native_tools):history=history[2:]
  messages=(system,*recovered,*research,*visible(history),user);counter.require(messages,reserve,contract,native_tools=native_tools)
  request=GenerationRequest(messages=messages,max_output_tokens=reserve,**options)
  blocks=[]
  for i,message in enumerate(messages):
   if i==0:origin='trusted_engines'
   elif i<=len(recovered):origin='continuity' if has_continuity and i==len(recovered) else 'memory'
   elif i<=len(recovered)+len(research):origin='research'
   elif i==len(messages)-1:origin='current_request'
   else:origin='history'
   original=(history[i-1-len(recovered)-len(research)] if origin=='history' else None)
   if original is not None and original.content!=message.content:origin='history_projection'
   blocks.append(ContextBlock(index=i,role=message.role,sensitivity=message.sensitivity,origin=origin,
     instruction_authority=i==0,content_sha256=digest(message.content),source_sha256=digest(original.content) if origin=='history_projection' else None,record_refs=tuple(memory_refs) if origin=='memory' else ()))
  engines={name:digest(value.model_dump_json()) for name,value in options.items() if hasattr(value,'model_dump_json') and name in ('identity','personality','context','temperament','relationship','preferences','initiative','communication')}
  manifest=ContextManifest(request_id=request.request_id,model_sha256=digest(model.model_dump_json()),messages_sha256=message_digest(messages),protocol_sha256=protocol_digest(request),input_estimate=counter.messages(messages,contract,native_tools=native_tools),reserved_output=reserve,context_limit=model.context_tokens,token_method=counter.method,blocks=tuple(blocks),engine_sha256=engines)
  return BuiltContext(Envelope(request=request,model=model),manifest,history,max_chars)
 @staticmethod
 def validate(built):
  envelope,manifest=built.envelope,built.manifest
  if (envelope.request.request_id!=manifest.request_id or digest(envelope.model.model_dump_json())!=manifest.model_sha256
      or message_digest(envelope.request.messages)!=manifest.messages_sha256
      or envelope.request.max_output_tokens!=manifest.reserved_output
      or len(manifest.blocks)!=len(envelope.request.messages)):raise MistError(ErrorCode.MEMORY_INVALID)
  if (manifest.protocol_sha256 is not None and protocol_digest(envelope.request)!=manifest.protocol_sha256
      or envelope.request.native_tools and manifest.protocol_sha256 is None):raise MistError(ErrorCode.MEMORY_INVALID)
  for i,(block,message) in enumerate(zip(manifest.blocks,envelope.request.messages)):
   if (block.index!=i or block.role is not message.role or block.sensitivity is not message.sensitivity
       or block.content_sha256!=digest(message.content) or block.instruction_authority!=(i==0)):
    raise MistError(ErrorCode.MEMORY_INVALID)
  for name,sha in manifest.engine_sha256.items():
   value=getattr(envelope.request,name,None)
   if value is None or digest(value.model_dump_json())!=sha:raise MistError(ErrorCode.MEMORY_INVALID)
  if sum(len(m.content) for m in envelope.request.messages)>built.max_chars:raise MistError(ErrorCode.INVALID_INPUT)
  GenerationCounter(envelope.model).require(envelope.request.messages,manifest.reserved_output,envelope.request.output_contract,native_tools=envelope.request.native_tools)

 @staticmethod
 def append_revision(built,message):
  from dataclasses import replace
  from uuid import uuid4
  ContextBuilder.validate(built)
  if message.role is not Role.USER:raise MistError(ErrorCode.INVALID_INPUT)
  old=built.envelope
  messages=(*old.request.messages,message)
  if sum(len(m.content) for m in messages)>built.max_chars:raise MistError(ErrorCode.INVALID_INPUT)
  request=GenerationRequest.model_validate_json(old.request.model_copy(update={'request_id':uuid4(),'messages':messages}).model_dump_json())
  counter=GenerationCounter(old.model)
  manifest=built.manifest.model_copy(update={'request_id':request.request_id,'messages_sha256':message_digest(messages),
   'input_estimate':counter.messages(messages,request.output_contract,native_tools=request.native_tools),
   'blocks':(*built.manifest.blocks,ContextBlock(index=len(messages)-1,role=Role.USER,sensitivity=message.sensitivity,
    origin='revision',instruction_authority=False,content_sha256=digest(message.content)))})
  result=replace(built,envelope=Envelope(request=request,model=old.model),manifest=manifest)
  ContextBuilder.validate(result)
  return result
