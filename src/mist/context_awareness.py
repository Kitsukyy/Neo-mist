"""Bounded situational observations, not psychological assessment or authority.

Only a user frame supplied by Application/Orchestrator is analyzed. No provider,
file, memory retrieval or tool receipt is consulted. Unknown is a valid result.
"""
import hashlib
import json
import re
import unicodedata
from uuid import uuid4

from mist.errors import ErrorCode, MistError
from mist.schemas import (ContextInput, ContextState, ContextEvidence, ContextNeed,
                          ContextSignal, ContextContinuity, ContextDiagnostics,
                          PersonalityAdjustment, PostureRequest, Style)

MAX_ANALYSIS_CHARS = 16000
HISTORY_TURNS = 3
TASK_RULES = (
    ('coding', r'\b(?:programe|implemente|depure|debug|corrija (?:o |um |este )?(?:codigo|bug)|write (?:a )?(?:function|script))\b|\b(?:crie|desenvolva|escreva).{0,70}\b(?:python|codigo|script|programa|snake|app)\b', r'\b(?:python|javascript|typescript|codigo|programacao|traceback|pytest|compilador)\b'),
    ('explanation', r'\b(?:explique|explicar|ensine|o que e|como funciona|explain)\b', r'\bexplicacao\b'),
    ('research', r'\b(?:pesquise|pesquisar|busque fontes|investigue fontes|research)\b', r'\b(?:pesquisa|referencias bibliograficas)\b'),
    ('planning', r'\b(?:planeje|planejar|monte um plano|crie um plano|organize um plano|plan)\b', r'\b(?:planejamento|cronograma|roteiro)\b'),
    ('analysis', r'\b(?:analise|analisar|compare|avalie|analyze|compare)\b', r'\b(?:analise|comparacao)\b'),
    ('problem_solving', r'\b(?:resolva|solucione|solucionar|solve|nao funciona|nao funcionou)\b', r'\b(?:problema|falha|erro)\b'),
    ('creation', r'\b(?:escreva|crie|componha|invente|redija|desenhe|write|create)\b', r'\b(?:poema|historia|conto|criacao)\b'),
    ('casual', r'^(?:oi|ola|bom dia|boa tarde|boa noite|hello|hi)\b|\b(?:vamos conversar|tudo bem)\b', r'\bconversa casual\b'),
)
TASK_RULES = tuple((kind, re.compile(explicit), re.compile(topic)) for kind, explicit, topic in TASK_RULES)
# Positive and negative forms are separate. Negation is not removed from text.
NEEDS = {
    'brevity': (r'\b(?:seja (?:breve|objetiv[oa])|resuma|sem rodeios|responda em (?:uma|1) frase|(?:prefiro|quero|use|responda com) respostas? (?:curtas?|concisas?)|be brief|be concise)\b', r'\b(?:nao (?:seja (?:breve|objetiv[oa])|resuma)|nao quero respostas? (?:curtas?|concisas?))\b'),
    'depth': (r'\b(?:passo a passo|em detalhes|detalhadamente|aprofunde|mais detalhes|step by step|in detail)\b', r'\b(?:sem detalhes|sem explicacao longa|nao (?:aprofunde|explique(?: em detalhes)?))\b'),
    'precision': (r'\b(?:com precisao|seja precis[oa]|sem inventar|com fontes|dados exatos|be accurate)\b', r'\bnao exijo precisao\b'),
    'urgency': (r'\b(?:urgente|tenho pressa|prazo (?:e |vence )?hoje|urgent)\b', r'\b(?:nao e urgente|sem pressa|not urgent)\b'),
    'creativity': (r'\b(?:seja criativ[oa]|use criatividade|ideias criativas|be creative)\b', r'\b(?:sem criatividade|nao (?:seja criativ[oa]|use criatividade))\b'),
    'clarification': (r'\b(?:peca esclarecimentos|faca perguntas|pergunte (?:se|antes)|preciso de esclarecimentos|ask for clarification)\b', r'\b(?:nao (?:faca perguntas|pergunte)|sem (?:fazer )?perguntas)\b'),
}
SIGNALS = {
    'frustration': (r'\b(?:estou frustrad[oa]|isso me frustra|i am frustrated)\b', r'\b(?:nao estou frustrad[oa]|i am not frustrated)\b'),
    'doubt': (r'\b(?:estou em duvida|tenho duvidas?|nao entendi|i am unsure)\b', r'\b(?:nao tenho duvidas?|entendi perfeitamente)\b'),
    'satisfaction': (r'\b(?:estou satisfeit[oa]|gostei|obrigad[oa].{0,20}funcionou|i am satisfied)\b', r'\b(?:nao estou satisfeit[oa]|nao gostei|i am not satisfied)\b'),
    'curiosity': (r'\b(?:estou curios[oa]|tenho curiosidade|i am curious)\b', r'\b(?:nao estou curios[oa]|nao tenho curiosidade)\b'),
}
NEEDS = {k: tuple(re.compile(p) for p in patterns) for k, patterns in NEEDS.items()}
SIGNALS = {k: tuple(re.compile(p) for p in patterns) for k, patterns in SIGNALS.items()}
# Interpretation stays here; the manager owns intensity/lifetime/transitions.
POSTURES = (
    ('cordiality', 'marked', r'\bseja (?:mais )?(?:cordial|acolhedor[ao])\b'),
    ('cordiality', 'restrained', r'\bseja menos cordial\b'),
    ('assertiveness', 'marked', r'\bseja (?:mais )?(?:firme|assertiv[ao])\b'),
    ('assertiveness', 'restrained', r'\bseja menos assertiv[ao]\b'),
    ('formality', 'marked', r'\bseja (?:mais )?formal\b'),
    ('formality', 'restrained', r'\bseja (?:menos formal|informal)\b'),
    ('expressiveness', 'marked', r'\bseja (?:mais )?(?:expressiv[ao]|vivid[ao])\b'),
    ('expressiveness', 'restrained', r'\bseja (?:menos expressiv[ao]|sobri[ao])\b'),
    ('humor', 'marked', r'\buse humor leve\b'),
    ('humor', 'balanced', r'\buse humor sutil\b'),
    ('humor', 'restrained', r'\b(?:sem humor|nao use humor)\b'),
    ('caution', 'marked', r'\bseja (?:mais )?cautelos[ao]\b'),
    ('depth', 'marked', r'\bseja (?:mais )?detalhad[ao]\b'),
    ('depth', 'restrained', r'\bseja menos detalhad[ao]\b'),
)
POSTURES = tuple((dimension, value, re.compile(pattern)) for dimension, value, pattern in POSTURES)

CONTINUATION = re.compile(r'^(?:continue|continuar|prossiga|e agora|mais|isso|faca isso|como antes|continue please)[?.! ]*$')
NEGATED_ACTION = re.compile(r'\b(?:nao|nunca|evite)\s+(?:(?:quero|que|voce|deve|precisa|agora)\s+){0,5}$')
RESET = re.compile(r'\b(?:mudando de assunto|outro assunto|nova tarefa|new topic)\b')
MASKS = (re.compile(r'```[\s\S]*?(?:```|$)'), re.compile(r'^\s*>.*$', re.M),
         re.compile(r'`[^`\n]*`'), re.compile(r'"[^"\n]*"|“[^”\n]*”|\x27[^\x27\n]*\x27'))


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold()) if not unicodedata.combining(c))


def visible(text):
    code = '```' in text
    original = text
    for pattern in MASKS:
        text = pattern.sub(lambda m: ' ' * len(m[0]), text)
    return normalize(text).strip(), text != original, code


def observations(patterns, text):
    positive, negative = patterns
    negatives = list(negative.finditer(text))
    positives = [m for m in positive.finditer(text) if not any(m.start() < n.end() and m.end() > n.start() for n in negatives)]
    return bool(positives), bool(negatives)


class ContextAwareness:
    """A single-entry session-scoped analysis cache, never a memory service."""
    def __init__(self):
        self.reset()
        self.analysis_count = 0

    def reset(self):
        self._cache_key = self._cache_state = None

    def analyze(self, frame, session_id, previous=None):
        try:
            frame = ContextInput.model_validate_json(frame.model_dump_json())
            if previous is not None:
                previous = ContextState.model_validate_json(previous.model_dump_json())
                if previous.session_id != session_id:
                    previous = None
            # The hash is private RAM-only cache material, not telemetry.
            key = (session_id, frame.interaction_id, frame.revision,
                   hashlib.sha256(json.dumps([frame.text, frame.updates], ensure_ascii=True).encode()).digest())
            if key == self._cache_key:
                return self._cache_state.model_copy(update={'analysis_reused': True, 'phase': frame.phase})
            state = self._analyze(frame, session_id, previous)
        except (ValueError, TypeError, AttributeError, UnicodeError, RecursionError):
            raise MistError(ErrorCode.INVALID_INPUT) from None
        self.analysis_count += 1
        self._cache_key, self._cache_state = key, state
        return state

    def _analyze(self, frame, session_id, previous):
        same = previous is not None and previous.interaction_id == frame.interaction_id
        turn = previous.turn if same else previous.turn + 1 if previous else 1
        flags, needs, signals, postures = set(), {}, {}, {}
        task, alternatives, selected = 'unknown', (), None
        remaining = MAX_ANALYSIS_CHARS
        pieces = (frame.text, *frame.updates)
        reset = False
        current = ''
        for index, raw in enumerate(pieces):
            if len(raw) > remaining:
                flags.add('input_truncated')
            raw, remaining = raw[:remaining], max(0, remaining-len(raw))
            text, ignored, code = visible(raw)
            current = text
            if ignored:flags.add('ignored_data')
            origin = frame.origin if index == 0 else 'accepted_user'
            if RESET.search(text):
                task, selected, alternatives, reset = 'unknown', None, (), True
                flags.add('topic_reset')
                needs.clear(); signals.clear(); postures.clear(); flags.discard('multiple_tasks')
            candidates=[]
            for priority, (kind, explicit, topic) in enumerate(TASK_RULES):
                match = next((m for m in explicit.finditer(text)
                              if not NEGATED_ACTION.search(text[max(0,m.start()-80):m.start()])), None)
                hint = topic.search(text)
                if match or hint:
                    candidates.append((0 if match else 1, (match or hint).start(), priority, kind))
            if code and not any(c[-1]=='coding' for c in candidates):
                candidates.append((1,0,0,'coding'))
            if candidates:
                candidates.sort()
                task = candidates[0][-1]
                alternatives = tuple(dict.fromkeys(c[-1] for c in candidates if c[-1] != task))
                selected = ContextEvidence(origin=origin, turn=turn, input_index=index,
                    rule='explicit_task' if candidates[0][0]==0 else 'code_block' if code and not text.strip() else 'topic_terms',
                    certainty='declared' if candidates[0][0]==0 else 'inferred',
                    confidence='high' if candidates[0][0]==0 else 'medium')
                flags.discard('multiple_tasks')
                if alternatives:flags.add('multiple_tasks')
            posture_values = {}
            for dimension, value, pattern in POSTURES:
                if any(not NEGATED_ACTION.search(text[max(0,m.start()-80):m.start()]) for m in pattern.finditer(text)):
                    posture_values.setdefault(dimension, set()).add(value)
            turns_match = re.search(r'\bpor (\d{1,6}) (?:turnos?|mensagens?|interacoes?)\b', text)
            seconds_match = re.search(r'\bpor (\d{1,6}) (segundos?|minutos?)\b', text)
            turns = int(turns_match[1]) if turns_match else 3
            seconds = int(seconds_match[1]) * (60 if seconds_match[2].startswith('minuto') else 1) if seconds_match else 300
            full = bool(re.search(r'\bintensidade (?:plena|alta)\b', text))
            for dimension, values in posture_values.items():
                evidence = ContextEvidence(origin=origin,turn=turn,input_index=index,
                    rule='explicit_posture',certainty='declared',confidence='high')
                postures[dimension] = tuple(PostureRequest(dimension=dimension,value=value,
                    intensity='full' if full else 'subtle',turns=min(4,max(1,turns)),
                    seconds=min(900,max(1,seconds)),evidence=evidence,
                    limited=not (1<=turns<=4 and 1<=seconds<=900)) for value in sorted(values))
            for collection, patterns, model in ((needs,NEEDS,ContextNeed),(signals,SIGNALS,ContextSignal)):
                for kind, regexes in patterns.items():
                    present, negated = observations(regexes,text)
                    if not present and not negated:continue
                    uncertain = model is ContextSignal and bool(re.search(r'\b(?:talvez|posso estar|acho que|maybe)\b',text))
                    evidence = ContextEvidence(origin=origin,turn=turn,input_index=index,
                        rule='explicit_need' if model is ContextNeed else 'possible_signal' if uncertain else 'explicit_signal',
                        certainty='inferred' if uncertain else 'declared',confidence='medium' if uncertain else 'high')
                    collection[kind] = tuple(model(kind=kind,polarity=polarity,evidence=evidence)
                        for polarity, found in (('present',present),('negated',negated)) if found)
        # A weak phrase is an uncertain signal, not a statement about feelings.
        if not signals.get('frustration') and re.search(r'\b(?:isso esta ruim|de novo o mesmo erro)\b',current):
            signals['frustration']=(ContextSignal(kind='frustration',evidence=ContextEvidence(
                origin=frame.origin if not frame.updates else 'accepted_user',turn=turn,input_index=len(frame.updates),
                rule='possible_signal',certainty='inferred',confidence='low')),)
        valid_until = turn + HISTORY_TURNS
        if selected is None and not reset and (CONTINUATION.fullmatch(current) or postures) and previous and previous.task!='unknown':
            if turn <= previous.valid_until_turn:
                task=previous.task;valid_until=previous.valid_until_turn
                selected=ContextEvidence(origin='recent_user',turn=previous.evidence.turn,rule='continuation',certainty='inferred',confidence='medium')
            else:flags.add('expired_history')
        if selected is None:
            task='unknown';valid_until=turn
            selected=ContextEvidence(origin=frame.origin,turn=turn,rule='no_evidence',certainty='unknown',confidence='low')
            flags.add('insufficient_information')
        if any(len(values)>1 for values in signals.values()):flags.add('contradictory_signals')
        if any(len(values)>1 for values in needs.values()):flags.add('conflicting_needs')
        active={kind:values[0] for kind,values in needs.items() if len(values)==1 and values[0].polarity=='present'}
        # Explicit current instructions outrank older accepted instructions.
        def negative(kind):
            values=needs.get(kind,())
            return values[0] if len(values)==1 and values[0].polarity=='negated' else None
        brief_votes=[n for n in (active.get('brevity'),negative('depth')) if n is not None]
        detail_votes=[n for n in (active.get('depth'),negative('brevity')) if n is not None]
        short=max(brief_votes,key=lambda n:n.evidence.input_index) if brief_votes else None
        deep=max(detail_votes,key=lambda n:n.evidence.input_index) if detail_votes else None
        style=None
        if short and deep and short.evidence.input_index==deep.evidence.input_index:
            flags.add('conflicting_needs')
        elif short and (not deep or short.evidence.input_index>deep.evidence.input_index):style=Style.CONCISE
        elif deep:style=Style.DETAILED
        elif task=='explanation' and selected.rule=='explicit_task' and not {'depth','brevity'}.intersection(needs):
            style=Style.DETAILED
        mapping={'brevity':(('objectivity','marked'),('expressiveness','restrained')),
                 'depth':(('curiosity','marked'),), 'precision':(('independent_judgment','marked'),),
                 'urgency':(('objectivity','marked'),('expressiveness','restrained')),
                 'creativity':(('objectivity','balanced'),('expressiveness','marked')),
                 'clarification':(('curiosity','balanced'),)}
        proposals={}
        for kind, need in active.items():
            for trait,value in mapping[kind]:
                score=need.evidence.input_index
                if trait not in proposals or score>proposals[trait][0]:proposals[trait]=(score,{value})
                elif score==proposals[trait][0]:proposals[trait][1].add(value)
        recommendations=tuple(PersonalityAdjustment(source='request',trait=trait,value=value)
            for trait,(_,values) in sorted(proposals.items()) for value in sorted(values))
        if 'input_truncated' in flags:
            # A suffix could contradict the parsed prefix. Do not adapt from it.
            recommendations=();style=None;postures.clear()
            selected=selected.model_copy(update={'certainty':'inferred','confidence':'low'})
        if (task=='unknown' or 'conflicting_needs' in flags) and 'clarification' not in needs:
            needs['clarification']=(ContextNeed(kind='clarification', evidence=ContextEvidence(
                origin='application',turn=turn,rule='no_evidence',certainty='inferred',confidence='low')),)
        transition=('new' if previous is None else 'switch' if reset else 'continue' if task==previous.task and task!='unknown'
                    else 'switch' if task!='unknown' else 'uncertain')
        return ContextState(session_id=session_id,interaction_id=frame.interaction_id,revision=frame.revision,
            turn=turn,task=task,alternatives=alternatives,evidence=selected,
            needs=tuple(n for key in sorted(needs) for n in needs[key]),
            signals=tuple(n for key in sorted(signals) for n in signals[key]),style=style,
            postures=tuple(p for key in sorted(postures) for p in postures[key]),
            recommendations=recommendations,transition=transition,phase=frame.phase,
            valid_until_turn=valid_until,flags=tuple(sorted(flags)))

    @staticmethod
    def diagnostics(state):
        return ContextDiagnostics(task=state.task,confidence=state.evidence.confidence,transition=state.transition,
            phase=state.phase,needs_count=len(state.needs),signals_count=len(state.signals),
            recommendations_count=len(state.recommendations),flags=state.flags,analysis_reused=state.analysis_reused)

    @staticmethod
    def continuity(state):
        if state is None or state.task=='unknown' or state.turn>state.valid_until_turn:return None
        return ContextContinuity(session_id=state.session_id,turn=state.turn,task=state.task,
            task_turn=state.evidence.turn,valid_until_turn=state.valid_until_turn)

    @staticmethod
    def restore(raw, session_id):
        if raw is None:return None
        try:
            if type(raw) is not dict or type(raw.get('version')) is not int or raw['version']!=1:
                raise ValueError('Invalid context version')
            value=ContextContinuity.model_validate_json(json.dumps(raw))
            if value.session_id!=session_id:raise ValueError('Context belongs to another session')
        except (ValueError,TypeError,UnicodeError,RecursionError):
            raise MistError(ErrorCode.INVALID_INPUT) from None
        return ContextState(session_id=session_id,interaction_id=uuid4(),revision=0,turn=value.turn,
            task=value.task,evidence=ContextEvidence(origin='recent_user',turn=value.task_turn,
                rule='session_resume',certainty='inferred',confidence='medium'),
            transition='continue',phase='conversation',valid_until_turn=value.valid_until_turn)
