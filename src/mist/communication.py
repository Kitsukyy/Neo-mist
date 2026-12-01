"""Compose existing resolved policies without granting authority or rewriting output."""
import re
from mist.errors import ErrorCode, MistError
from mist.schemas import (CommunicationState, CommunicationDiagnostics, IdentityDecision,
 EffectivePersonality, ContextState, TemperamentState, RelationshipState, PreferenceState, InitiativeDecision, CommunicationOutputCheck)

# Compact, bounded, task-specific hints. Existing Identity/Personality engines
# remain responsible for constitutional and trait instructions.
HINTS = {
 'technical': '\nComunicação: priorize precisão técnica e explicite incertezas relevantes.',
 'didactic': '\nComunicação: explique de forma didática e proporcional ao pedido.',
 'casual': '\nComunicação: responda naturalmente, sem presumir intimidade.',
 'none': '',
}

INITIATIVE_HINTS = {
 'missing_destination': 'Pergunte qual destino o plano deve considerar.',
 'missing_criterion': 'Pergunte qual critério deve orientar a comparação.',
 'missing_audience': 'Pergunte qual público deve receber o texto.',
 'conflicting_results': 'Quando útil, sugira comparar condições e premissas dos resultados.',
 'conflicting_sources': 'Quando útil, sugira verificar datas, métodos e fontes primárias.',
 'destructive_without_backup': 'Alerte sobre exclusão sem cópia recuperável; não execute a ação.',
 'undefined_priorities': 'Quando útil, proponha ordenar as prioridades antes de detalhar o plano.',
}

# Narrow diagnostics for the indirect information requests observed in the
# authorized no-question benchmark. These patterns only raise a possible
# conflict; they never rewrite a response or affect structured/tool output.
NO_QUESTION_INVITATION_PATTERNS = (
 re.compile(r'\bse\s+(?:voce\s+)?(?:quiser|desejar|preferir|tiver)\b.{0,180}\b(?:pode\s+(?:me\s+)?(?:dizer|contar|indicar|mandar|enviar|compartilhar)|(?:me\s+)?(?:diga|conte|indique|mande|envie|compartilhe))\b', re.IGNORECASE),
 re.compile(r'\b(?:sinta-se|fique)\s+a\s+vontade\s+para\s+(?:compartilhar|mencionar|indicar|iniciar|escolher|falar)\b.{0,120}\b(?:leitura|duvida|genero|autor|livro|tema|titulo|opiniao|assunto)\b', re.IGNORECASE),
 re.compile(r'\bse\s+(?:voce\s+)?(?:quiser|desejar|preferir|tiver)\b.{0,140}\bposso\s+(?:tentar\s+)?(?:ajudar|sugerir|indicar|falar|discutir)\b', re.IGNORECASE),
 re.compile(r'\b(?:sugiro|recomendo)\s+que\s+(?:voce\s+)?(?:pense|considere|escolha|indique|selecione|cite)\b.{0,120}\b(?:genero|livro|autor|tema|titulo)\b', re.IGNORECASE),
 re.compile(r'\b(?:e\s+so|basta)\s+(?:me\s+)?(?:dizer|contar|indicar|mandar|enviar|compartilhar)\b', re.IGNORECASE),
 re.compile(r'\b(?:me\s+diga|diga-me|me\s+conte|conte-me|me\s+indique|indique-me|me\s+envie|envie-me|me\s+mande|mande-me)\b', re.IGNORECASE),
)

class CommunicationEngine:
 def compose(self,identity,personality,context,temperament,relationship,preferences,initiative,*,protocol=False):
  try:
   identity=IdentityDecision.model_validate_json(identity.model_dump_json())
   personality=EffectivePersonality.model_validate_json(personality.model_dump_json())
   context=ContextState.model_validate_json(context.model_dump_json())
   temperament=TemperamentState.model_validate_json(temperament.model_dump_json())
   relationship=RelationshipState.model_validate_json(relationship.model_dump_json())
   preferences=PreferenceState.model_validate_json(preferences.model_dump_json())
   initiative=InitiativeDecision.model_validate_json(initiative.model_dump_json())
   if (identity.sha256!=personality.identity_sha256 or identity.sha256!=temperament.identity_sha256
       or context.session_id!=temperament.session_id or context.session_id!=relationship.session_id
       or context.interaction_id!=temperament.interaction_id or context.task!=temperament.task
       or context.task!=relationship.task or context.task!=preferences.task):raise ValueError('Inconsistent communication binding')
   guidance='none' if protocol else ('technical' if context.task in ('coding','analysis','problem_solving') else
      'didactic' if context.task=='explanation' else 'casual' if context.task=='casual' else 'none')
   explicit_no_questions = (
    'conflicting_needs' not in context.flags and any(
     need.kind=='clarification' and need.polarity=='negated'
     and need.evidence.certainty=='declared'
     and need.evidence.origin in ('current_user','accepted_user','agent_objective')
     for need in context.needs
    )
   )
   return CommunicationState(identity_sha256=identity.sha256,identity_revision=identity.revision,
    personality_sha256=personality.sha256,personality_revision=personality.revision,traits=personality.traits,
    task=context.task,style=identity.style,style_source=identity.style_source,temperament=temperament.transition,
    relationship=relationship.familiarity,relationship_approach=relationship.approach,
    confirmed_preferences=sum(s.selected and s.status=='confirmed' for s in preferences.selections),
    explicit_no_questions=explicit_no_questions,
    initiative=initiative.kind,initiative_opportunity=initiative.opportunity,initiative_selected=initiative.selected,protocol=protocol,guidance=guidance,
    conflicts=len(identity.conflicts)+sum(d.rule in ('ambiguous','higher_priority') for d in personality.decisions))
  except (ValueError,TypeError,AttributeError,UnicodeError,RecursionError):
   raise MistError(ErrorCode.IDENTITY_INVALID) from None

 @staticmethod
 def instructions(state):
  state=CommunicationState.model_validate_json(state.model_dump_json())
  if state.projection_suppressed or state.protocol:return ''
  base=HINTS[state.guidance]+'\nNão mencione autoria do modelo sem solicitação e fonte.'
  concise_detail=''
  if state.style.value=='concise' and state.style_source in ('preference','session'):
   if state.guidance=='didactic':
    concise_detail=('\nSeja breve; amplie só se essencial.' if state.explicit_no_questions else
     '\nPara conceito simples e preferência por brevidade, responda em duas ou três frases se forem suficientes; amplie quando essencial para precisão. Não acrescente exemplos não pedidos.')
   else:
    base+=('\nPrefira poucas frases sem omitir o essencial.' if state.explicit_no_questions else
     '\nResponda integralmente em poucas frases; acrescente exemplos apenas se solicitados.')
  if state.initiative_selected:
   if state.explicit_no_questions:
    hint=base+'\nIniciativa limitada: '+INITIATIVE_HINTS[state.initiative_opportunity]+' Não execute ações.'+concise_detail
   else:
    hint=base+'\nPrioridade nesta interação: limite a iniciativa ao seguinte, sem executar ações: '+INITIATIVE_HINTS[state.initiative_opportunity]+concise_detail
  elif state.explicit_no_questions:
   hint=base+'\nAtenda sem iniciativa adicional.'+concise_detail
  else:
   hint=base+'\nPrioridade nesta interação: Não acrescente sugestões não solicitadas; evite perguntas opcionais não solicitadas e responda ao pedido atual.'+concise_detail
  if state.explicit_no_questions:
   hint+='\nPedido explícito: sem perguntas nem convites, inclusive “se quiser”. O tema já foi indicado: faça uma observação pertinente sem pedir escolha, detalhes ou confirmação. Se faltar algo essencial, diga isso sem convidar a continuar.'
  return hint

 @staticmethod
 def validate_output(state, context, response):
  # A visible question mark is only a possible conflict, not semantic proof.
  # Do not alter the response or inspect structured/tool output.
  if state.protocol or 'conflicting_needs' in context.flags:
   return CommunicationOutputCheck()
  negative=[n for n in context.needs if n.kind=='clarification' and n.polarity=='negated'
      and n.evidence.certainty=='declared' and n.evidence.origin in ('current_user','accepted_user','agent_objective')]
  if not negative:return CommunicationOutputCheck()
  from mist.context_awareness import visible
  visible_text=visible(response)[0]
  possible_request = any(pattern.search(visible_text) for pattern in NO_QUESTION_INVITATION_PATTERNS)
  possible_conflict = '?' in visible_text or possible_request
  return CommunicationOutputCheck(rule='explicit_no_questions',result='possible_conflict' if possible_conflict else 'pass')

 @staticmethod
 def notice(check):
  # A question mark is only an indicator, so do not claim a proven violation.
  if check is not None and check.rule=='explicit_no_questions' and check.result=='possible_conflict':
   return 'Aviso: a resposta pode conter uma pergunta ou solicitação indireta apesar do pedido para não perguntar.'
  return None

 @staticmethod
 def diagnostics(state):
  return CommunicationDiagnostics(task=state.task,guidance=state.guidance,protocol=state.protocol,
     conflicts=state.conflicts,instruction_chars=len(CommunicationEngine.instructions(state)),budget_fallback=state.projection_suppressed)
