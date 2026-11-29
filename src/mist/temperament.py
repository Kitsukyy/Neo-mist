"""Bounded expression lifetimes. Interpretation and personality policy live elsewhere.

Resolve is a proposal: Application commits it only after successful generation.
One ordinal step is one adjacent existing TraitLevel, not an emotional score.
"""
import json
from time import time

from mist.errors import ErrorCode, MistError
from mist.identity_store import digest
from mist.personality import LEVELS
from mist.schemas import (ContextState, PersonalityProfile, PersonalityAdjustment,
                          TemperamentSlot, TemperamentState, TemperamentDecision,
                          TemperamentDiagnostics, Style)


def step(current, target):
    a,b=LEVELS.index(current),LEVELS.index(target)
    return LEVELS[a+(1 if b>a else -1 if b<a else 0)]


def basal(profile, dimension):
    return 'balanced' if dimension=='depth' else getattr(profile.traits,dimension)


class TemperamentManager:
    def __init__(self, *, clock=None):
        self.clock=clock or (lambda:int(time()))

    def _now(self):
        value=self.clock()
        if type(value) is not int or value<0:
            raise MistError(ErrorCode.INVALID_INPUT)
        return value

    @staticmethod
    def _expired(slot, turn, now):
        return turn>slot.expires_turn or slot.duration_seconds>0 and now>=slot.expires_at

    def resolve(self, context, profile, identity_sha256, previous=None):
        try:
            context=ContextState.model_validate_json(context.model_dump_json())
            profile=PersonalityProfile.model_validate_json(profile.model_dump_json())
            if previous is not None:
                previous=TemperamentState.model_validate_json(previous.model_dump_json())
            return self._resolve(context,profile,identity_sha256,previous,self._now())
        except (ValueError,TypeError,AttributeError,UnicodeError,RecursionError):
            raise MistError(ErrorCode.INVALID_INPUT) from None

    def _resolve(self, context, profile, identity_sha256, previous, now):
        decisions=[]
        def record(rule,dimension=None):decisions.append(TemperamentDecision(rule=rule,dimension=dimension))
        if previous and (previous.session_id!=context.session_id or previous.personality_sha256!=digest(profile)
                         or previous.identity_sha256!=identity_sha256 or previous.baseline!=profile.traits):
            previous=None;record('binding_reset')
        if previous and any(s.duration_seconds and now<s.issued_at for s in previous.active):
            previous=None;record('clock_reset')
        same=previous is not None and previous.interaction_id==context.interaction_id
        processed=same and previous.revision==context.revision
        renewed=bool(previous and context.transition=='continue' and context.postures)
        # A standalone explicit posture has its own short, declared lifetime;
        # lack of a classified activity is not evidence cancelling that request.
        unclassified_posture=bool(previous and previous.task==context.task=='unknown' and
            any(s.origin=='explicit_posture' and not s.releasing for s in previous.active))
        related=same or context.evidence.rule in ('continuation','session_resume') or renewed or unclassified_posture
        reset=previous is not None and ('topic_reset' in context.flags or
            not related and context.evidence.rule=='explicit_task')
        if reset:
            previous=None;processed=False;record('task_reset')
        if previous and processed and previous.turn==context.turn and not any(
                self._expired(s,context.turn,now) for s in previous.active):
            return previous.model_copy(update={'analysis_reused':True})
        if not previous:record('initialized')
        elif related:record('related')
        if context.signals:record('uncertain_ignored')
        old={s.dimension:s for s in previous.active} if previous else {}
        proposals={}
        if not processed and 'input_truncated' not in context.flags:
            # Reuse existing need -> trait recommendations. No duplicate mapping.
            for adjustment in context.recommendations:
                if adjustment.source not in ('request','context'):
                    record('uncertain_ignored',adjustment.trait);continue
                proposals.setdefault(adjustment.trait,[]).append(dict(value=adjustment.value,
                    intensity='full' if adjustment.source=='request' else 'subtle',turns=1,
                    seconds=0 if adjustment.source=='request' else 300,
                    source=adjustment.source,origin='context_need' if adjustment.source=='request' else 'context_adjustment'))
            postures={}
            for request in context.postures:
                if request.evidence.rule!='explicit_posture' or request.evidence.certainty!='declared' or request.evidence.origin not in ('current_user','agent_objective','accepted_user'):
                    record('uncertain_ignored',request.dimension);continue
                dimension=request.dimension;value=request.value
                if dimension=='caution':dimension='assertiveness';value=LEVELS[2-LEVELS.index(value)]
                index=request.evidence.input_index
                if dimension not in postures or index>postures[dimension][0]:postures[dimension]=(index,[])
                if index==postures[dimension][0]:
                    postures[dimension][1].append(dict(value=value,intensity=request.intensity,
                        turns=request.turns,seconds=request.seconds,source='request',origin='explicit_posture'))
                if request.limited:record('duration_limit',dimension)
            # A named dimension is more specific than a need's expansion.
            proposals.update({dimension:values for dimension,(_,values) in postures.items()})
        if renewed and not same and context.evidence.rule=='explicit_task':
            # Reaffirmed dimensions remain justified; unrelated old ones do not.
            old={dimension:slot for dimension,slot in old.items() if dimension in proposals}
        active={}
        for dimension in sorted(set(old)|set(proposals)):
            base=basal(profile,dimension);prior=old.get(dimension);candidates=proposals.get(dimension)
            if candidates:
                # Request outranks contextual interpretation, independent of order.
                winners=[p for p in candidates if p['source']=='request'] or candidates
                if len({tuple(sorted(p.items())) for p in winners})>1:
                    record('ambiguous',dimension);continue
                proposal=winners[0];target=proposal['value'];current=prior.current if prior else base
                if proposal['intensity']=='subtle' and abs(LEVELS.index(target)-LEVELS.index(base))>1:
                    target=step(base,target);record('intensity_limit',dimension)
                if prior and proposal['source']=='context' and (LEVELS.index(target)-LEVELS.index(current))*(LEVELS.index(prior.target)-LEVELS.index(base))<0 and prior.pending!=target:
                    active[dimension]=prior.model_copy(update={'pending':target})
                    record('hysteresis',dimension);continue
                immediate=proposal['origin']=='context_need'
                value=target if immediate else step(current,target)
                if value!=target:record('step_limit',dimension)
                record('context_need' if immediate else 'explicit_request' if proposal['source']=='request' else 'related',dimension)
                slot=TemperamentSlot(dimension=dimension,target=target,current=value,
                    source=proposal['source'],origin=proposal['origin'],intensity=proposal['intensity'],
                    started_turn=context.turn,expires_turn=context.turn+proposal['turns']-1,
                    issued_at=now if proposal['seconds'] else 0,
                    expires_at=now+proposal['seconds'] if proposal['seconds'] else 0,
                    duration_seconds=proposal['seconds'])
            else:
                if prior is None:continue
                expired=self._expired(prior,context.turn,now)
                releasing=prior.releasing or expired or not related or 'input_truncated' in context.flags
                if releasing:
                    record('expired' if expired else 'decay',dimension)
                    # Hard idle deadline / lost scope cannot leak into a long tool loop.
                    idle=prior.duration_seconds and now>=prior.expires_at
                    value=base if idle else prior.current if prior.releasing and previous.turn==context.turn else step(prior.current,base)
                    if value==base:record('baseline',dimension);continue
                    slot=prior.model_copy(update={'current':value,'source':'context','releasing':True,'pending':None})
                else:
                    value=step(prior.current,prior.target) if previous.turn!=context.turn else prior.current
                    if value!=prior.target:record('step_limit',dimension)
                    slot=prior.model_copy(update={'current':value,'source':'context' if not same else prior.source})
            # An explicit target equal to basal still carries request priority.
            # Keep it until expiry instead of silently yielding to preferences.
            if not slot.releasing or slot.current!=base:active[dimension]=slot
        slots=tuple(active[k] for k in sorted(active))
        transition=('reset' if reset else 'decaying' if any(s.releasing for s in slots)
                    else 'holding' if previous and slots==previous.active else 'applying' if slots else 'baseline')
        return self._state(context,profile,identity_sha256,slots,transition,tuple(decisions))

    @staticmethod
    def _state(context,profile,identity_sha256,slots,transition,decisions):
        adjustments=tuple(PersonalityAdjustment(trait=s.dimension,value=s.current,source=s.source)
            for s in slots if s.dimension!='depth')
        depth=next((s for s in slots if s.dimension=='depth'),None)
        style=(Style.CONCISE if depth.current=='restrained' else Style.DETAILED if depth.current=='marked' else None) if depth else None
        return TemperamentState(session_id=context.session_id,interaction_id=context.interaction_id,
            revision=context.revision,turn=context.turn,task=context.task,
            personality_sha256=digest(profile),identity_sha256=identity_sha256,baseline=profile.traits,
            active=slots,adjustments=adjustments,style=style,style_source=depth.source if depth else 'context',
            transition=transition,decisions=decisions)

    @staticmethod
    def diagnostics(state):
        return TemperamentDiagnostics(transition=state.transition,active_count=len(state.active),
            adjustment_count=len(state.adjustments),rules=tuple(sorted({d.rule for d in state.decisions})),
            analysis_reused=state.analysis_reused)

    def restore(self, raw, session_id, context, profile, identity_sha256):
        if raw is None:return None
        try:
            if type(raw) is not dict or type(raw.get('version')) is not int or raw['version']!=1:
                raise ValueError('Invalid temperament version')
            state=TemperamentState.model_validate_json(json.dumps(raw))
            if state.session_id!=session_id:raise ValueError('Wrong temperament session')
            if context is None or state.turn!=context.turn:return None
            if state.personality_sha256!=digest(profile) or state.identity_sha256!=identity_sha256 or state.baseline!=profile.traits:return None
            now=self._now()
            slots=tuple(s for s in state.active if not self._expired(s,state.turn,now)
                        and (not s.duration_seconds or now>=s.issued_at))
            # Recompute projections rather than trusting saved adjustments/style.
            restored=self._state(context,profile,identity_sha256,slots,'holding' if slots else 'baseline',
                                 (TemperamentDecision(rule='related'),))
            return restored.model_copy(update={'interaction_id':state.interaction_id,'revision':state.revision})
        except (ValueError,TypeError,AttributeError,UnicodeError,RecursionError):
            raise MistError(ErrorCode.INVALID_INPUT) from None
