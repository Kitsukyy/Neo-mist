"""Evidence-bound preference learning over the existing MemoryStore.

No weights training, psychological inference, authorization, or parallel memory.
"""
from datetime import datetime,timedelta,timezone
import re
import hashlib
from uuid import uuid4,uuid5

from mist.context_awareness import normalize,visible,observations
from mist.errors import ErrorCode,MistError
from mist.memory_capture import capture_declaration
from mist.memory_types import MemoryCandidate,MemoryKind,MemorySource,MemoryStatus,EpistemicState
from mist.relationship import RelationshipContext
from mist.safety import OutputGuard
from mist.schemas import (PreferenceObservation,PreferenceRecord,PreferenceSelection,PreferenceState,
    PreferenceDiagnostics,PersonalityAdjustment,Style)

RETENTION_DAYS=30
TASKS={'programacao':'coding','explicacoes':'explanation','pesquisas':'research','planejamento':'planning',
       'analise':'analysis','criacao':'creation','conversas casuais':'casual','resolucao de problemas':'problem_solving'}
CHOICES={'respostas breves':('style','concise'),'explicacoes detalhadas':('style','detailed'),
 'respostas com humor sutil':('humor','balanced'),'respostas sem humor':('humor','restrained'),
 'que voce seja formal':('formality','marked'),'que voce seja informal':('formality','restrained'),
 'que voce seja mais cordial':('cordiality','marked'),'que voce seja objetiva':('objectivity','marked'),
 'que voce seja mais explicativa':('objectivity','balanced'),'que voce seja cautelosa':('assertiveness','restrained'),
 'que voce seja mais expressiva':('expressiveness','marked'),'que voce questione minhas conclusoes':('independent_judgment','marked'),
 'que voce investigue lacunas':('curiosity','marked')}


class PreferenceLearning:
 def __init__(self,memory,owner,*,clock=None):
  self.memory=memory;self.owner=owner;self.clock=clock or (lambda:datetime.now(timezone.utc))

 @staticmethod
 def parse(text):
  if not isinstance(text,str) or len(text)>1000 or any(c in text for c in ('\n','\r','?','"',"'",'`','“','”','>','\x00')):return None
  if any(p.search(text) for p in OutputGuard()._secret_patterns):return None
  if RelationshipContext.parse(text):return None
  text=normalize(text).strip().rstrip('.!');scope='profile';task=None
  if text.startswith('correcao:'):text=text.split(':',1)[1].strip()
  if text.startswith('nesta sessao:'):scope='session';text=text.split(':',1)[1].strip()
  match=re.fullmatch(r'(?:em|para) ([^,:]+)[,:]\s*(.+)',text)
  if match:
   if match[1] not in TASKS:return None
   task=TASKS[match[1]];text=match[2]
  for prefix in ('eu prefiro ','prefiro ','gosto de '):
   if text.startswith(prefix):
    choice=CHOICES.get(text[len(prefix):])
    return (*choice,scope,task) if choice else None
  return None

 def load(self,session_id,project=None,*,task=None,external=False,destination='nvidia-integrate'):
  return self.memory.preference_items(self.owner,session_id,project,task=task,external=external,cutoff=self.clock(),destination=destination) if self.memory else ()

 def candidate(self,text,session_id,project,interaction_id=None,index=0,*,parsed=None,kind='explicit',observed_task='unknown',input_text=None):
  parsed=parsed or self.parse(text)
  if parsed is None:return None
  dimension,value,scope,task=parsed;interaction_id=interaction_id or uuid4()
  message_id=uuid5(interaction_id,f'preference:{index}:{dimension}:{value}')
  stamp=self.clock().isoformat()
  observation=PreferenceObservation(interaction_id=interaction_id,message_id=message_id,session_id=session_id,
     timestamp=stamp,task=observed_task,kind=kind,value=value,
    input_sha256=hashlib.sha256((text if input_text is None else input_text).encode()).hexdigest())
  record=PreferenceRecord(owner=self.owner,scope=scope,task=task,dimension=dimension,value=value,observations=(observation,))
  source=MemorySource(origin='user' if kind in ('explicit','confirmation') else 'application',session_id=session_id,message_id=message_id,timestamp=stamp)
  return MemoryCandidate(content=text,kind=MemoryKind.PREFERENCE,source=source,project=project,
     slot=record.slot(session_id),preference=record,state=EpistemicState.DECLARED if source.origin=='user' else EpistemicState.HYPOTHESIS,
     correction=normalize(text).strip().startswith('correcao:'),expires_at=(self.clock()+timedelta(days=RETENTION_DAYS)).isoformat())

 def capture(self,frame,session_id,project,task,relationship_items=()):
  if not self.memory:return ()
  choices={}
  for index,text in enumerate((frame.text,*frame.updates)):
   parsed=self.parse(text)
   if parsed:choices[(parsed[0],parsed[2],parsed[3])]=(index,text,parsed)
  changed=[]
  for index,text,parsed in choices.values():
   candidate=self.candidate(text,session_id,project,frame.interaction_id,index,parsed=parsed,observed_task=task)
   r=candidate.preference
   fields={'formality':'formality','objectivity':'objectivity','cordiality':'familiarity'}
   dates=[i.candidate.source.timestamp for i in relationship_items if i.candidate.relationship.field==fields.get(r.dimension)]
   if r.dimension=='style':
    dates.extend(self.memory.legacy_style_conflicts(r.value,project,cutoff=self.clock()))
   item,wrote=self.memory.learn_preference(candidate,cutoff=self.clock(),supersedes_after=max(dates) if dates else None)
   if wrote:changed.append(item)
  return tuple(changed)

 def observe(self,frame,context,session_id,project,*,operational=False):
  """Only after a successful generation; never learn from receipts/history."""
  if not self.memory or 'input_truncated' in context.flags or context.interaction_id!=frame.interaction_id or context.session_id!=session_id:return ()
  entries=(frame.text,*frame.updates);signals={}
  for need in context.needs:
   if need.evidence.origin not in ('current_user','agent_objective','accepted_user') or need.evidence.certainty!='declared' or need.polarity!='present' or need.kind not in ('brevity','depth'):continue
   signals[('style','concise' if need.kind=='brevity' else 'detailed',need.evidence.input_index)]=None
  for posture in context.postures:
   if posture.evidence.origin not in ('current_user','agent_objective','accepted_user') or posture.evidence.certainty!='declared' or posture.dimension in ('caution','depth'):continue
   signals[(posture.dimension,posture.value,posture.evidence.input_index)]=None
  changes=[]
  for dimension,value,index in signals:
   text=entries[index]
   if re.search(r'\b(?:por|durante) \d+ (?:turnos?|mensagens?|segundos?)\b|\btemporariamente\b',normalize(text)):continue
   if self.parse(text) or RelationshipContext.parse(text):continue
   # The old declared style slot remains its sole owner.
   legacy=capture_declaration(text,MemorySource(origin='user',session_id=session_id,message_id=uuid4(),timestamp=self.clock().isoformat()),project) if len(text)<=1000 else None
   if legacy is not None and legacy.style is not None:continue
   if any(p.search(text) for p in OutputGuard()._secret_patterns):continue
   # Corrective extension feedback must concern the response and support
   # the same direction. A short shirt is not evidence about explanations.
   outcome=r'(?:curt[ao]|superficial)' if value=='detailed' else r'long[ao]'
   subject=r'\b(?:resposta|explicacao|texto) '
   positive=re.compile(subject+r'(?:ficou|esta) (?:muito )?'+outcome+r'\b')
   negative=re.compile(subject+r'(?:nao|nunca) (?:ficou|esta) (?:muito )?'+outcome+r'\b')
   feedback=dimension=='style' and observations((positive,negative),visible(text)[0])[0]
   kind='feedback' if feedback else 'request'
   candidate=self.candidate(f'Sinal provisório de comunicação: {dimension}={value}',session_id,project,
      frame.interaction_id,index,parsed=(dimension,value,'profile',None),kind=kind,observed_task=context.task,input_text=text)
   item,wrote=self.memory.learn_preference(candidate,cutoff=self.clock())
   if wrote:changes.append(item)
  return tuple(changes)

 def reconcile_relationship(self,frame,session_id,project,relationship_items,preference_items):
  # Reaffirming an old relational value is normally a no-op. An explicit
  # correction must still supersede a newer learned value of that same trait.
  changed=[]
  fields={'formality':'formality','objectivity':'objectivity','familiarity':'cordiality'}
  for index,text in enumerate((frame.text,*frame.updates)):
   parsed=RelationshipContext.parse(text)
   if parsed is None or not parsed[3]:continue
   field,value,scope,_=parsed;dimension=fields.get(field)
   newer=[i for i in preference_items if i.candidate.preference.dimension==dimension and i.candidate.state is EpistemicState.DECLARED]
   for old in relationship_items:
    r=old.candidate.relationship
    if (old.status is MemoryStatus.ACTIVE and old.candidate.project==project and r.scope==scope and r.field==field and r.value==value
        and any(i.candidate.source.timestamp>old.candidate.source.timestamp for i in newer)):
     source=MemorySource(origin='user',session_id=session_id,message_id=uuid5(frame.interaction_id,f'relational-correction:{index}'),timestamp=self.clock().isoformat())
     c=old.candidate.model_copy(update={'source':source,'content':text,'correction':True})
     changed.append(self.memory.replace(old.id,c,project))
  return tuple(changed)

 def resolve(self,items,context,session_id,project=None,*,operational=False,relationship=None,relationship_items=(),baseline=None,session_style=Style.AUTO,allow_confirmation=True):
  rules=set();valid=[];cutoff=self.clock()
  for raw in items:
   item=type(raw).model_validate_json(raw.model_dump_json());c=item.candidate;r=c.preference
   if r is None or r.owner!=self.owner or c.project not in (None,project):continue
   if r.scope=='session' and c.source.session_id!=session_id or r.task not in (None,context.task):continue
   if datetime.fromisoformat(c.source.timestamp)>cutoff or c.expires_at and datetime.fromisoformat(c.expires_at)<=cutoff:
    rules.add('stale');continue
   valid.append(item)
  chosen={};selections=[];confirmations=[];adjustments=[];style=None;overrides=[]
  for dimension in sorted({i.candidate.preference.dimension for i in valid}):
   group=[i for i in valid if i.candidate.preference.dimension==dimension]
   confirmed=[i for i in group if i.status is MemoryStatus.ACTIVE and i.candidate.state is EpistemicState.DECLARED and i.candidate.source.origin=='user']
   if confirmed:
    rank=lambda i:(i.candidate.project!=project,i.candidate.preference.scope!='session',i.candidate.preference.task is None)
    best=min(map(rank,confirmed));winners=[i for i in confirmed if rank(i)==best]
    if len({i.candidate.preference.value for i in winners})!=1:rules.add('contradiction')
    else:chosen[dimension]=max(winners,key=lambda i:(i.candidate.source.timestamp,str(i.id)));rules.update(('declared','specific_scope'))
   if len({i.candidate.preference.value for i in group})>1:rules.add('contradiction')
   if dimension not in chosen and allow_confirmation and not operational and not context.needs and not context.postures and context.task!='unknown':
    default='concise' if dimension=='style' else getattr(baseline,dimension,None)
    pending=[i for i in group if i.candidate.state is EpistemicState.INFERRED and i.candidate.preference.review_revision is None
             and i.candidate.preference.value!=default and (dimension!='style' or session_style is Style.AUTO)]
    if pending and not confirmations:confirmations=[min(pending,key=lambda i:str(i.id)).id]
  for item in valid:
   c=item.candidate;r=c.preference;selected=chosen.get(r.dimension)==item
   status='confirmed' if c.state is EpistemicState.DECLARED and c.source.origin=='user' else 'inferred' if c.state is EpistemicState.INFERRED else 'hypothesis'
   values={o.value for o in r.observations};peers={i.candidate.preference.value for i in valid if i.candidate.preference.dimension==r.dimension}
   reliability='declared' if status=='confirmed' else 'contested' if len(values|peers)>1 else 'corroborated' if status=='inferred' else 'isolated'
   if status!='confirmed':rules.add('provisional')
   elif len(values)>1:rules.add('revised')
   selections.append(PreferenceSelection(id=item.id,revision=item.revision,dimension=r.dimension,value=r.value,status=status,
       reliability=reliability,selected=selected,evidence_count=len(r.observations),sensitivity=c.sensitivity))
  for dimension,item in chosen.items():
   r=item.candidate.preference
   if dimension=='style':style=Style(r.value);continue
   related=[a for a in (relationship.recommendations if relationship else ()) if a.trait==dimension]
   if related:
    fields={'formality':('formality',),'objectivity':('objectivity','approach'),'cordiality':('familiarity','confirmation')}.get(dimension,())
    selected_ids={e.id for e in relationship.evidence if e.selected and e.field in fields}
    dates=[i.candidate.source.timestamp for i in relationship_items if i.id in selected_ids]
    if dates and max(dates)>=item.candidate.source.timestamp:rules.add('relationship_precedence');continue
    overrides.append(dimension)
   adjustments.append(PersonalityAdjustment(source='preference',trait=dimension,value=r.value))
  sensitivity=next((i.candidate.sensitivity for i in chosen.values() if i.candidate.sensitivity.value=='local_only'),None)
  fields=dict(task=context.task,selections=tuple(sorted(selections,key=lambda e:str(e.id))),recommendations=tuple(adjustments),style=style,
     relationship_overrides=tuple(overrides),confirmation_ids=tuple(confirmations),rules=tuple(sorted(rules)))
  if sensitivity is not None:fields['sensitivity']=sensitivity
  return PreferenceState(**fields)

 def confirm(self,item,revision,source):
  if item.revision!=revision or item.candidate.preference is None or item.candidate.preference.owner!=self.owner:raise MistError(ErrorCode.MEMORY_INVALID)
  c=item.candidate;r=c.preference
  if c.expires_at and datetime.fromisoformat(c.expires_at)<=self.clock():raise MistError(ErrorCode.MEMORY_INVALID)
  obs=PreferenceObservation(interaction_id=uuid4(),message_id=source.message_id,session_id=source.session_id,task=r.task or 'unknown',
       timestamp=source.timestamp,kind='confirmation',value=r.value,
       input_sha256=hashlib.sha256(f'confirm:{item.id}:{revision}'.encode()).hexdigest())
  record=r.model_copy(update={'observations':(obs,)})
  candidate=c.model_copy(update={'preference':record,'source':source,'state':EpistemicState.DECLARED,
      'content':f'Preferência confirmada explicitamente: {r.dimension}={r.value}',
      'expires_at':(self.clock()+timedelta(days=RETENTION_DAYS)).isoformat()})
  return self.memory.learn_preference(candidate,expected=(item.id,revision),cutoff=self.clock())[0]

 def mark_offered(self,state,session_id,project):
  changed=[]
  for key in state.confirmation_ids:
   item=self.memory.get(key,project)
   if item.candidate.preference.review_revision is None:
    saved,wrote=self.memory.learn_preference(item.candidate,expected=(item.id,item.revision),cutoff=self.clock(),offer=True)
    if wrote:changed.append(saved)
  return tuple(changed)

 @staticmethod
 def diagnostics(state):
  return PreferenceDiagnostics(considered=len(state.selections),selected=sum(s.selected for s in state.selections),
      pending_confirmation=len(state.confirmation_ids),rules=state.rules)
