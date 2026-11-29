"""Additive operational contracts; historical payloads stay in their authority."""
from typing import Annotated,Literal
from uuid import UUID
from pydantic import Field,model_validator
from mist.tool_contracts import ToolModel
from nemos.models import RecordRef

class OperationalEvent(ToolModel):
 version: Literal[1]=1
 event_id: UUID
 run_id: UUID
 session_id: UUID
 sequence: Annotated[int,Field(ge=1)]
 kind: Annotated[str,Field(min_length=1,max_length=64)]
 source: Literal['run_store']='run_store'
 previous_event_id: UUID|None=None
 call_id: UUID|None=None
 model_request_ids: tuple[UUID,...]=()
 payload_sha256: Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
 memory_refs: tuple[RecordRef,...]=()
 @model_validator(mode='after')
 def causal(self):
  if (self.sequence==1)!=(self.previous_event_id is None):raise ValueError('invalid predecessor')
  return self
