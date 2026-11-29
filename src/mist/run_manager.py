"""Resume validation over the existing Orchestrator/RunStore and Continuum ports.

This service never runs a tool, restores permissions or schedules background work.
Inspection is eligibility information, not proof that a subsequent resume succeeds.
"""
from typing import Literal
from uuid import UUID
from mist.agent_contracts import AgentState
from mist.errors import ErrorCode,MistError
from mist.tool_contracts import ToolModel

RESUMABLE=frozenset(('paused','interrupted','needs_input','exhausted','stalled','failed','preparing','inferring','validating','executing','observing'))
class ResumeInspection(ToolModel):
 run_id: UUID
 state: AgentState
 status: Literal['busy','ready','review_required','stopped','invalid_checkpoint']
 automatic_replay: Literal[False]=False
 restores_permissions: Literal[False]=False

class RunManager:
 def __init__(self,app,store,files):self.app,self.store,self.files=app,store,files
 def validate_binding(self,row):
  app=self.app;meta=row['metadata']
  if meta.get('relationship_owner',app.relationship.owner)!=app.relationship.owner or meta['project']!=app.project:
   raise MistError(ErrorCode.AUTHORIZATION_DENIED)
  from mist.continuity import run_project_binding
  if (app.project is not None and 'project_binding' not in meta or meta.get('project_binding')!=run_project_binding(app)):
   raise MistError(ErrorCode.TOOL_CONFLICT)
  if meta['workspace']!=[self.files.root,list(self.files._root_identity)]:
   raise MistError(ErrorCode.AUTHORIZATION_DENIED)
 def validate_checkpoint(self,row):
  app=self.app;checkpoint=row['checkpoint']
  if checkpoint is None or checkpoint.get('version')!=1:raise MistError(ErrorCode.INVALID_INPUT)
  from mist.sessions import SessionStore
  if checkpoint['memory_revision']!=SessionStore(app.memory)._revision():raise MistError(ErrorCode.TOOL_CONFLICT)
  binding=checkpoint.get('identity');current=app.identity_signature()
  if (binding is not None and binding!=current or binding is None and (app.identity.snapshot.revision!=1 or current!=app.identity.resolve().sha256)):
   raise MistError(ErrorCode.IDENTITY_CONFLICT)
 def inspect(self,run_id):
  row=self.store.get(run_id,self.app.session_id);self.validate_binding(row)
  state=AgentState(row['state']);status='stopped';lease=None;session_lease=None
  if row['state'] in RESUMABLE:
   try:
    session_lease=self.store.lease(self.app.session_id);lease=self.store.lease(run_id)
   except MistError as error:
    if error.code is not ErrorCode.AGENT_BUSY:raise
    status='busy'
   else:
    if any(op['state'] in ('executing','unknown') for op in self.store.operations(run_id)):status='review_required'
    else:
     try:self.validate_checkpoint(row)
     except MistError:status='invalid_checkpoint'
     else:status='ready'
   finally:
    if lease is not None:self.store.release(lease)
    if session_lease is not None:self.store.release(session_lease)
  return ResumeInspection(run_id=UUID(str(run_id)),state=state,status=status)
 def continuity(self,**options):
  from mist.continuity import snapshot
  return snapshot(self.app,**options)
