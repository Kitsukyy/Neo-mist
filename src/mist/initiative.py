"""Deterministic conversational selection. Never schedules or executes actions."""
import json
import re
import time
from mist.context_awareness import visible, MAX_ANALYSIS_CHARS
from mist.errors import ErrorCode, MistError
from mist.safety import OutputGuard
from mist.schemas import (ContextInput, ContextState, EffectivePersonality, TemperamentState,
    RelationshipState, PreferenceState, InitiativeDecision, InitiativeEvidence,
    InitiativeContinuity, InitiativeSeen, Style)

# Distinct interaction attempts and idle seconds between optional notices.
# Conservative reserves initiative for an explicit blocking gap or concrete risk.
LIMITS = {'conservative': (5, 120), 'balanced': (3, 60), 'proactive': (2, 30)}
# No free text, memory content, tool receipts, or personal data enters a notice.
RULES = (
 ('destructive_without_backup','problem','review_risk',r'\b(?:apagar|apaga|apague|apagam|apaguem|excluir|exclui|exclua|excluem|excluam|remover|remove|remova|removem|removam)\b.{0,100}\bsem backup\b','problem_solving'),
 ('missing_destination','clarification','resolve_gap',r'\b(?:nao defini|falta definir|nao sei) (?:o )?destino\b','planning'),
 ('missing_criterion','clarification','resolve_gap',r'\b(?:nao defini|falta definir|nao sei) (?:os? )?criterios?\b','analysis'),
 ('missing_audience','contextual_question','resolve_gap',r'\b(?:nao defini|falta definir|nao sei) (?:o )?publico\b','creation'),
 ('conflicting_results','suggestion','compare_evidence',r'\bresultados (?:sao )?(?:conflitantes|contraditorios)\b','analysis'),
 ('conflicting_sources','recommendation','compare_evidence',r'\b(?:fontes discordam|fontes (?:sao )?contraditorias)\b','research'),
 ('undefined_priorities','next_action','prioritize',r'\b(?:nao defini|falta definir) (?:as )?prioridades\b','planning'),
)
RULES = tuple((*r[:3], re.compile(r[3]), r[4]) for r in RULES)
NOTICES = {
 'missing_destination': 'Qual é o destino que o plano deve considerar?',
 'missing_criterion': 'Qual critério deve orientar a comparação?',
 'missing_audience': 'Para qual público o texto será destinado?',
 'conflicting_results': 'Vale comparar as premissas e condições dos resultados conflitantes.',
 'conflicting_sources': 'Vale conferir datas, métodos e fontes primárias antes de conciliar as conclusões.',
 'destructive_without_backup': 'Antes de excluir dados sem backup, vale revisar uma cópia recuperável. Esta sugestão não autoriza a exclusão.',
 'undefined_priorities': 'Um próximo passo possível é ordenar as prioridades antes de detalhar o plano.',
}
ADDRESSED = {
 'missing_destination': r'\b(?:destino|para onde)\b', 'missing_criterion':r'\bcriterio',
 'missing_audience':r'\bpublico\b', 'conflicting_results':r'\b(?:premissas|condicoes)\b',
 'conflicting_sources':r'\b(?:fontes primarias|metodos|datas)\b',
 'destructive_without_backup':r'\bbackup\b|\bcopia recuperavel\b', 'undefined_priorities':r'\bprioridades\b',
}

class InitiativePolicy:
 def __init__(self, owner, *, clock=None):
  self.owner=owner; self.clock=clock or time.time

 def restore(self, raw, session_id, project):
  if raw is None:return None
  try:
   state=InitiativeContinuity.model_validate_json(json.dumps(raw))
   if state.owner!=self.owner or state.session_id!=session_id or state.project!=project:raise ValueError('Wrong binding')
   # A wall-clock rollback suppresses future-clock cooldown state safely.
   if state.last_presented_at>int(self.clock()):raise ValueError('Clock rollback')
   return state
  except (ValueError,TypeError,AttributeError,RecursionError,UnicodeError):
   raise MistError(ErrorCode.INVALID_INPUT) from None

 def select(self, frame, context, personality, temperament, relationship, preferences,
            session_id, project, level, previous=None, *, operational=False, protocol=False):
  try:
   frame=ContextInput.model_validate_json(frame.model_dump_json())
   context=ContextState.model_validate_json(context.model_dump_json())
   personality=EffectivePersonality.model_validate_json(personality.model_dump_json())
   temperament=TemperamentState.model_validate_json(temperament.model_dump_json())
   relationship=RelationshipState.model_validate_json(relationship.model_dump_json())
   preferences=PreferenceState.model_validate_json(preferences.model_dump_json())
   if level not in ('off',*LIMITS):raise ValueError('Invalid initiative level')
   if (context.session_id!=session_id or context.interaction_id!=frame.interaction_id
       or context.revision!=frame.revision or temperament.session_id!=session_id
       or temperament.interaction_id!=frame.interaction_id or relationship.owner!=self.owner
       or relationship.session_id!=session_id or relationship.project!=project
       or preferences.task!=context.task or temperament.task!=context.task
       or temperament.identity_sha256!=personality.identity_sha256):raise ValueError('Invalid input binding')
   state=self.restore(previous.model_dump(mode='json'),session_id,project) if previous else None
  except (ValueError,TypeError,AttributeError,RecursionError,UnicodeError):
   raise MistError(ErrorCode.INVALID_INPUT) from None
  state=state or InitiativeContinuity(session_id=session_id,owner=self.owner,project=project)
  if state.interaction_id!=frame.interaction_id:
   state=state.model_copy(update={'interaction_id':frame.interaction_id,'turn':state.turn+1})
  texts=[];current_refusal=False
  for raw in (frame.text,*frame.updates):
   text=visible(raw.split('\nReferência local ',1)[0][:MAX_ANALYSIS_CHARS])[0]
   # Only whole trusted control utterances change session consent.
   if text.rstrip('.!') in ('nao sugira mais','nao quero sugestoes','sem sugestoes','pare de sugerir'):
    state=state.model_copy(update={'refused':True})
   elif text.rstrip('.!') in ('pode voltar a sugerir','pode sugerir novamente'):
    state=state.model_copy(update={'refused':False})
   if re.search(r'\b(?:sem sugestoes|nao (?:quero sugestoes|sugira)|pare de sugerir)\b',text):current_refusal=True
   elif text.rstrip('.!') in ('pode voltar a sugerir','pode sugerir novamente'):current_refusal=False
   texts.append(text)
  def no(reason,decision=None):
   return ((decision or InitiativeDecision()).model_copy(update={'selected':False,'suppression':reason}),state)
  if operational or frame.phase!='conversation':return no('operational')
  if protocol:return no('protocol')
  if level=='off':return no('disabled')
  if state.refused or current_refusal:return no('refused')
  if relationship.approach=='no_followups':return no('relationship_boundary')
  if 'input_truncated' in context.flags or 'conflicting_needs' in context.flags:return no('uncertain')
  if preferences.confirmation_ids:
   if any(n.kind=='clarification' and n.polarity=='negated' for n in context.needs):return no('no_questions')
   return no('preference_review')
  # Only explicit opportunities tied to the current recognized task qualify.
  # Latest accepted user input wins; within it the fixed safety-first order wins.
  candidate=None
  for index,text in enumerate(texts):
   if any(p.search((frame.text,*frame.updates)[index]) for p in OutputGuard()._secret_patterns):continue
   for opportunity,kind,result,pattern,task in RULES:
    if pattern.search(text) and (context.task==task or kind=='problem'):
     candidate=(opportunity,kind,result,index);break
  if candidate is not None:
   # A later accepted correction can close a previously declared gap.
   closed={'missing_destination':r'ja defini (?:o )?destino',
           'missing_criterion':r'ja defini (?:os? )?criterios?',
           'missing_audience':r'ja defini (?:o )?publico',
           'undefined_priorities':r'ja defini (?:as )?prioridades'}
   pattern=closed.get(candidate[0])
   if pattern and any(re.search(pattern,t) for t in texts[candidate[3]:]):candidate=None
  if candidate is None:return no('no_opportunity')
  opportunity,kind,result,index=candidate
  critical=kind in ('clarification','problem')
  evidence=[InitiativeEvidence(origin='accepted_user' if index else frame.origin,
    rule='explicit_problem' if kind=='problem' else 'explicit_disagreement' if result=='compare_evidence' else 'explicit_gap',input_index=index,revision=frame.revision),
    InitiativeEvidence(origin='context',rule='task_binding'),InitiativeEvidence(origin='personality',rule='effective_traits',revision=personality.revision)]
  if temperament.active:evidence.append(InitiativeEvidence(origin='temperament',rule='temporary_posture',revision=temperament.revision))
  concise=any(s.selected and s.status=='confirmed' and s.dimension=='style' and s.value=='concise' for s in preferences.selections)
  if concise:evidence.append(InitiativeEvidence(origin='preference',rule='confirmed_style'))
  if relationship.approach=='direct':evidence.append(InitiativeEvidence(origin='relationship',rule='declared_boundary'))
  decision=InitiativeDecision(kind=kind,opportunity=opportunity,selected=True,
    relevance='critical' if critical else 'useful',priority='high' if critical else 'normal',
    confidence='high',evidence=tuple(evidence),suppression='none',expected_result=result,
    motivation='declared_risk' if kind=='problem' else 'conflicting_evidence' if result=='compare_evidence' else 'explicit_gap')
  if kind in ('clarification','contextual_question') and any(n.kind=='clarification' and n.polarity=='negated' for n in context.needs):return no('no_questions',decision)
  if not critical:
   if (concise or relationship.approach=='direct' or any(n.kind in ('brevity','urgency') and n.polarity=='present' for n in context.needs)):
    return no('brevity',decision)
   if level=='conservative':return no('level',decision)
   if personality.traits.curiosity=='restrained':return no('personality',decision)
   if level=='balanced' and kind=='next_action' and personality.traits.curiosity!='marked':return no('personality',decision)
  if any(s.task==context.task and s.opportunity==opportunity for s in state.seen):return no('repeated',decision)
  turns,seconds=LIMITS[level]
  if state.last_presented_turn and (state.turn-state.last_presented_turn<turns or int(self.clock())-state.last_presented_at<seconds):return no('cooldown',decision)
  return decision,state

 def present(self,decision,state,context,response,*,acknowledge_addressed=False):
  """A bounded notice, separate from provider output, tools and factual results."""
  decision=InitiativeDecision.model_validate_json(decision.model_dump_json())
  if not decision.selected:return decision,state,None
  text=visible(response)[0]
  addressed=bool(re.search(ADDRESSED[decision.opportunity],text))
  if '?' in response or addressed:
   if addressed and acknowledge_addressed:
    seen=(*state.seen,InitiativeSeen(task=context.task,opportunity=decision.opportunity))[-8:]
    state=state.model_copy(update={'last_presented_turn':state.turn,'last_presented_at':int(self.clock()),'seen':seen})
   return decision.model_copy(update={'selected':False,'suppression':'already_addressed'}),state,None
  seen=(*state.seen,InitiativeSeen(task=context.task,opportunity=decision.opportunity))[-8:]
  state=state.model_copy(update={'last_presented_turn':state.turn,'last_presented_at':int(self.clock()),'seen':seen})
  return decision,state,NOTICES[decision.opportunity]


def initiative_command(app,line):
 parts=line.split()
 if not parts or parts[0]!='/initiative' or len(parts)>2:raise MistError(ErrorCode.INVALID_INPUT)
 value=parts[1] if len(parts)==2 else 'show'
 if value=='show':
  return json.dumps({'level':app.initiative_level,'state':app._initiative_state.model_dump(mode='json') if app._initiative_state else None,
                     'last_decision':app.last_initiative_decision.model_dump(mode='json') if app.last_initiative_decision else None},ensure_ascii=False)
 if value=='reset':
  app._initiative_state=None;app.last_initiative_decision=None;app.last_initiative_notice=None
  app.initiative_level=app.settings.initiative_level
 elif value in ('off',*LIMITS):app.initiative_level=value
 else:raise MistError(ErrorCode.INVALID_INPUT)
 return 'Iniciativa: '+app.initiative_level+'. Controle desta sessão; não altera permissões.'
