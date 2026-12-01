"""Evidence-bound communication continuity over MemoryStore, not trust or affection."""
from datetime import datetime, timedelta, timezone
import hashlib
import re
from uuid import UUID, uuid4, uuid5

from mist.context_awareness import normalize
from mist.errors import ErrorCode, MistError
from mist.memory_types import MemoryCandidate, MemoryKind, MemorySource, EpistemicState, MemoryStatus
from mist.safety import OutputGuard
from mist.schemas import (RelationshipRecord, RelationshipState, RelationshipEvidence,
                          RelationshipDiagnostics, PersonalityAdjustment, Sensitivity)

# A bounded product retention policy, never a psychological time constant.
RETENTION_DAYS=30
DECLARATIONS={
    'prefiro tratamento formal':('formality','formal'),
    'prefiro tratamento profissional':('formality','professional'),
    'prefiro tratamento informal':('formality','informal'),
    'pode usar um tratamento mais proximo':('familiarity','open'),
    'prefiro manter distancia':('familiarity','reserved'),
    'nao quero tratamento proximo':('familiarity','reserved'),
    'nao use apelidos':('address','no_nicknames'),
    'prefiro tratamento neutro':('address','neutral'),
    'prefiro objetividade':('objectivity','focused'),
    'prefiro uma abordagem explicativa':('objectivity','explanatory'),
    'prefiro uma abordagem direta':('approach','direct'),
    'prefiro uma abordagem colaborativa':('approach','collaborative'),
    'nao insista em retomar assuntos':('approach','no_followups'),
    'esse tratamento esta adequado':('confirmation','accepted'),
}


def profile_owner(identity):
    key=str(identity.store.directory) if identity.store is not None else str(uuid4())
    return hashlib.sha256(key.encode()).hexdigest()


class RelationshipContext:
    def __init__(self, memory, identity, *, clock=None):
        self.memory=memory
        # An existing profile directory is the user boundary; no identity by name.
        self.owner=profile_owner(identity)
        self.clock=clock or (lambda:datetime.now(timezone.utc))

    def load(self,session_id,project=None,*,external=False,destination='nvidia-integrate'):
        return self.memory.relationship_items(self.owner,session_id,project,external=external,cutoff=self.clock(),destination=destination) if self.memory is not None else ()

    @staticmethod
    def parse(text):
        if not isinstance(text,str) or len(text)>1000 or any(c in text for c in ('\n','\r','?','"',"'",'`','“','”','>','\x00')):return None
        if any(p.search(text) for p in OutputGuard()._secret_patterns):return None
        text=normalize(text).strip().rstrip('.!');correction=False;scope='session'
        if text.startswith('correcao:'):
            correction=True;text=text.split(':',1)[1].strip()
        prefix='lembre para as proximas conversas:'
        if text.startswith(prefix):scope='profile';text=text[len(prefix):].strip()
        if text.startswith('correcao:'):
            correction=True;text=text.split(':',1)[1].strip()
        if text not in DECLARATIONS:return None
        field,value=DECLARATIONS[text]
        correction=correction or value in ('reserved','no_nicknames','no_followups')
        return field,value,scope,correction

    def candidate(self,text,source,project,items,previous=None,*,scope_override=None):
        parsed=self.parse(text)
        if parsed is None:return None
        field,value,scope,correction=parsed;scope=scope_override or scope
        reference=revision=None;parents=()
        if field=='confirmation':
            if previous is None or not previous.projection_applied or previous.owner!=self.owner or previous.namespace!=(UUID(self.memory.namespace) if self.memory else None) or previous.session_id!=source.session_id or previous.project!=project or previous.familiarity not in ('permitted','reaffirmed'):return None
            refs={(e.id,e.revision) for e in previous.evidence if e.field=='familiarity' and e.certainty=='declared' and e.selected}
            consent=next((i for i in items if (i.id,i.revision) in refs and i.status is MemoryStatus.ACTIVE and i.candidate.relationship.value=='open' and (i.candidate.expires_at is None or datetime.fromisoformat(i.candidate.expires_at)>self.clock())),None)
            if consent is None:return None
            reference,revision=consent.id,consent.revision;parents=(reference,)
        record=RelationshipRecord(owner=self.owner,scope=scope,field=field,value=value,
                                  reference=reference,reference_revision=revision)
        return MemoryCandidate(content=text.strip(),kind=MemoryKind.PREFERENCE,source=source,
            project=project,slot=record.slot(source.session_id),relationship=record,correction=correction,
            expires_at=(self.clock()+timedelta(days=RETENTION_DAYS)).isoformat(),parents=parents)

    def capture(self,frame,session_id,project,previous,items):
        if self.memory is None:return ()
        # Latest recognized declaration per field; never parse a composite tool prompt.
        selected={}
        for index,text in enumerate((frame.text,*frame.updates)):
            parsed=self.parse(text)
            if parsed:selected[parsed[0]]=(index,text)
        saved=[]
        for field,(index,text) in sorted(selected.items()):
            source=MemorySource(origin='user',session_id=session_id,
                message_id=uuid5(frame.interaction_id,f'{index}:{text}'),timestamp=self.clock().isoformat())
            candidate=self.candidate(text,source,project,items,previous)
            if candidate is None:continue
            # Repetition neither advances familiarity nor renews retention.
            pending=any(i.candidate.slot==candidate.slot and i.candidate.project==project
                        and i.status is MemoryStatus.CANDIDATE for i in items)
            if any(i.candidate.relationship==candidate.relationship and i.candidate.project==project
                   and i.candidate.slot==candidate.slot and not (candidate.correction and pending) and (not candidate.correction or i.status is MemoryStatus.ACTIVE) and (i.candidate.expires_at is None or datetime.fromisoformat(i.candidate.expires_at)>self.clock()) for i in items):continue
            if any(i.candidate.slot==candidate.slot and i.candidate.project==project and i.candidate.expires_at
                   and datetime.fromisoformat(i.candidate.expires_at)<=self.clock() for i in items):
                candidate=candidate.model_copy(update={'correction':True})
            value=self.memory.remember(candidate,automatic=True);saved.append(value)
        return tuple(saved)

    def resolve(self,items,session_id,project=None):
        rules=set();evidence=[];groups={}
        cutoff=self.clock()
        try:
            for raw in items:
                item=type(raw).model_validate_json(raw.model_dump_json())
                c=item.candidate;r=c.relationship
                if r is None or r.owner!=self.owner or c.project not in (None,project):continue
                if r.scope=='session' and c.source.session_id!=session_id:continue
                if datetime.fromisoformat(c.source.timestamp)>cutoff:continue
                if c.expires_at and datetime.fromisoformat(c.expires_at)<=cutoff:continue
                certain=(c.state is EpistemicState.DECLARED and c.source.origin=='user'
                         and (not c.parents or r.field=='confirmation'))
                evidence.append(RelationshipEvidence(id=item.id,revision=item.revision,field=r.field,
                    certainty='declared' if certain else 'uncertain',scope=r.scope,
                    sensitivity=c.sensitivity,expires_at=c.expires_at))
                if not certain:rules.add('uncertain_ignored');continue
                if item.status not in (MemoryStatus.ACTIVE,MemoryStatus.CANDIDATE):continue
                groups.setdefault(r.field,[]).append(item)
        except (ValueError,TypeError,AttributeError,UnicodeError):
            raise MistError(ErrorCode.MEMORY_INVALID) from None
        chosen={}
        for field,values in groups.items():
            # A refusal is a boundary across the eligible scopes, not a weaker
            # preference that stale session consent can silently override.
            boundary={'familiarity':'reserved','address':'no_nicknames','approach':'no_followups'}.get(field)
            restricted=[i for i in values if i.status is MemoryStatus.ACTIVE and i.candidate.relationship.value==boundary]
            if restricted:
                chosen[field]=min(restricted,key=lambda i:str(i.id));rules.add('boundary');continue
            rank=lambda i:(i.candidate.project!=project,i.candidate.relationship.scope!='session')
            best=min(map(rank,values));winners=[i for i in values if rank(i)==best]
            if any(i.status is MemoryStatus.CANDIDATE for i in winners) or len({i.candidate.relationship.value for i in winners})>1:
                rules.add('conflict');continue
            chosen[field]=winners[0];rules.add('scope_selected')
        familiarity='reserved';consent=chosen.get('familiarity');ack=chosen.get('confirmation')
        if consent and consent.candidate.relationship.value=='open':
            familiarity='permitted';rules.add('consent_required')
            if ack and (ack.candidate.relationship.reference,ack.candidate.relationship.reference_revision)==(consent.id,consent.revision):
                familiarity='reaffirmed';rules.add('reaffirmed')
        if ack and (consent is None or (ack.candidate.relationship.reference,
                ack.candidate.relationship.reference_revision)!=(consent.id,consent.revision)):
            chosen.pop('confirmation',None)
        selected_ids={(i.id,i.revision) for i in chosen.values()}
        evidence=[e.model_copy(update={'selected':(e.id,e.revision) in selected_ids}) for e in evidence]
        recommendations={}
        for field,item in chosen.items():
            value=item.candidate.relationship.value
            if field=='formality':recommendations['formality']={'formal':'marked','professional':'balanced','informal':'restrained'}[value]
            if field=='objectivity':recommendations['objectivity']='marked' if value=='focused' else 'balanced'
            if field=='approach' and value=='direct' and 'objectivity' not in chosen:recommendations['objectivity']='marked'
        if consent:recommendations['cordiality']='marked' if familiarity=='reaffirmed' else 'balanced'
        if chosen:rules.add('declared_only')
        address=chosen['address'].candidate.relationship.value if 'address' in chosen else 'neutral'
        approach=chosen['approach'].candidate.relationship.value if 'approach' in chosen else 'neutral'
        if address=='no_nicknames' or approach=='no_followups' or consent and familiarity=='reserved':rules.add('boundary')
        used=tuple(i for field,i in chosen.items())
        sensitivity=Sensitivity.LOCAL_ONLY if any(i.candidate.sensitivity is Sensitivity.LOCAL_ONLY for i in used) else Sensitivity.EXTERNAL_ALLOWED
        return RelationshipState(owner=self.owner,namespace=UUID(self.memory.namespace) if self.memory else None,
            session_id=session_id,project=project,familiarity=familiarity,address=address,approach=approach,
            evidence=tuple(sorted(evidence,key=lambda e:str(e.id))),recommendations=tuple(
                PersonalityAdjustment(source='preference',trait=k,value=v) for k,v in sorted(recommendations.items())),
            rules=tuple(sorted(rules or {'no_evidence'})),sensitivity=sensitivity)

    def reset(self,session_id,project=None,*,scope='session'):
        if scope not in ('session','profile') or self.memory is None:raise MistError(ErrorCode.MEMORY_INVALID)
        items=self.load(session_id,project)
        selected=tuple(i.id for i in items if i.candidate.project==project and i.candidate.relationship.scope==scope)
        return self.memory.delete_roots(selected,project)

    @staticmethod
    def instructions(state):
        text=' Não invente intimidade ou experiências compartilhadas; familiaridade não concede permissões.'
        if state is None:return text
        if state.address=='no_nicknames':text+=' Não use apelidos.'
        if state.approach=='no_followups':text+=' Não insista em retomadas sociais; preserve perguntas operacionais necessárias.'
        return text

    @staticmethod
    def diagnostics(state):
        return RelationshipDiagnostics(evidence_count=len(state.evidence),recommendation_count=len(state.recommendations),rules=state.rules)
