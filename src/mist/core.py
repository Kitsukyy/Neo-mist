import json
import re
from time import perf_counter
from threading import Lock
from uuid import uuid4

from mist.errors import ErrorCode, MistError
from mist.effort import response_policy, resolve_effort
from mist.gateway import Gateway
from mist.identity import Identity
from mist.output import OutputContract
from mist.operations import generation_facts, privacy_report
from mist.memory import MemoryStore
from mist.memory_capture import capture_declaration
from mist.memory_types import MemoryCandidate, MemorySource, EpistemicState, now, render_items
from mist.projects import ProjectStore
from mist.router import Router
from mist.safety import OutputGuard
from mist.schemas import (PersonalityAdjustment,
    ConversationMessage, Effort, Envelope, GenerationRequest, GenerationResponse,
    Role, RouterMode, Sensitivity, Settings, Speed, Style, InstructionDirective, ContextInput, LegacyStylePreferenceReference,
)


class Application:
    def __init__(self, settings: Settings, identity: Identity, gateway: Gateway,
                 memory: MemoryStore | None = None, project: str | None = None,
                 projects: ProjectStore | None = None):
        self.settings = settings
        self._configured_learn_preferences = settings.memory.learn_preferences
        self._agent_task_lock = Lock()
        self.identity = identity
        from mist.personality import PersonalityEngine
        self.personality = PersonalityEngine(identity)
        self._identity_signature = self.identity_signature()
        self.last_identity_decision = None
        self.last_personality_decision = None
        from mist.context_awareness import ContextAwareness
        self.context_awareness = ContextAwareness()
        from mist.temperament import TemperamentManager
        self.temperament = TemperamentManager()
        self._temperament_state = self.last_temperament_state = None
        self._context_state = None
        self.last_context_state = None
        self.gateway = gateway
        self.router = Router(settings)
        from mist.cognitive import CognitiveSettings
        self.cognitive_settings = CognitiveSettings()
        self.last_cognitive_plan = None
        self.mode = settings.default_mode
        self.style = Style.AUTO
        self.effort: Effort | None = None
        self.speed = Speed.NORMAL
        self.last_timings = {}
        self._history: list[ConversationMessage] = []
        self.memory = memory
        self._paused_memory = None
        self._context_memory_signature = None
        self._continuity_snapshot = None
        self._agent_memory_mode = settings.memory.agent_experiences
        self.last_memory_assembly = None
        self.last_token_budget = None
        self.last_context_manifest = None
        from mist.relationship import RelationshipContext
        self.relationship = RelationshipContext(memory,identity)
        from mist.preferences import PreferenceLearning
        self.preferences = PreferenceLearning(memory,self.relationship.owner)
        self.last_preference_state = None
        from mist.initiative import InitiativePolicy
        self.initiative = InitiativePolicy(self.relationship.owner)
        self.initiative_level = settings.initiative_level
        self._initiative_state = None
        self.last_initiative_decision = self.last_initiative_notice = None
        from mist.communication import CommunicationEngine
        self.communication = CommunicationEngine()
        self.last_communication_state = None
        self.last_communication_output = None
        self._relationship_state = self.last_relationship_state = None
        self.projects = projects
        self.session_id = uuid4()
        self.project = None
        self.last_memory_changes = ()
        self.selected_model = None
        self.set_project(project)
        # Every configured model/style must leave room for at least one input character.
        for model in settings.models:
            for style in (Style.CONCISE, Style.DETAILED):
                if len(self._instructions('', style, model)) + 1 > settings.max_context_chars:
                    raise MistError(ErrorCode.CONFIGURATION)

    def configure_cognition(self, settings, *, observations=()):
        from mist.cognitive import CognitiveSettings
        from mist.model_intelligence import ModelObservation
        try:observations=tuple(observations)
        except TypeError:raise MistError(ErrorCode.INVALID_INPUT) from None
        if not isinstance(settings,CognitiveSettings) or any(not isinstance(row,ModelObservation) for row in observations):
            raise MistError(ErrorCode.INVALID_INPUT)
        if len({(row.model_id,row.domain) for row in observations})!=len(observations):
            raise MistError(ErrorCode.INVALID_INPUT)
        if any(row.model_id not in self.router.models for row in observations):
            raise MistError(ErrorCode.UNKNOWN_MODEL)
        self.cognitive_settings = settings
        self.router.observations = tuple(observations)

    def _reset_context(self):
        self.last_communication_output = None
        self.last_communication_state = None
        self.last_initiative_decision = self.last_initiative_notice = None
        self.last_preference_state = None
        self.context_awareness.reset()
        self._context_state = self.last_context_state = None
        self._temperament_state = self.last_temperament_state = None
        self._relationship_state = self.last_relationship_state = None

    def set_project(self, project):
        if project is not None and (not isinstance(project, str) or not re.fullmatch(r'[a-zA-Z0-9._-]{1,80}', project)):
            raise MistError(ErrorCode.MEMORY_INVALID)
        if project is not None and any(pattern.search(project) for pattern in OutputGuard()._secret_patterns):
            raise MistError(ErrorCode.MEMORY_INVALID)
        self.project = project
        self._continuity_snapshot = None
        self._initiative_state = None
        self.last_initiative_decision = self.last_initiative_notice = None
        self._history.clear()
        self._reset_context()
        self.last_memory_changes = ()
        self.last_timings = {}

    def _source(self):
        return MemorySource(origin='user', session_id=self.session_id, message_id=uuid4(), timestamp=now())

    def set_agent_experiences(self,value):
        if type(value) is not bool:raise MistError(ErrorCode.INVALID_INPUT)
        if value and (self.memory is None or not hasattr(self.memory,'agent_context')):
            raise MistError(ErrorCode.MEMORY_UNAVAILABLE)
        if value!=self.settings.memory.agent_experiences:
            self.settings=self.settings.model_copy(update={'memory':self.settings.memory.model_copy(update={'agent_experiences':value})})
            self._history.clear();self._reset_context()
            self._agent_memory_mode=value

    def require_memory(self):
        if self.memory is None:
            raise MistError(ErrorCode.MEMORY_UNAVAILABLE)
        return self.memory

    def set_memory_enabled(self,enabled):
        """Pause retrieval/capture for this running host; operational stores stay owned."""
        if type(enabled) is not bool:raise MistError(ErrorCode.INVALID_INPUT)
        if not self._agent_task_lock.acquire(blocking=False):raise MistError(ErrorCode.AGENT_BUSY)
        try:
            if enabled and self.memory is None:
                if self._paused_memory is None:raise MistError(ErrorCode.MEMORY_UNAVAILABLE)
                self.memory,self._paused_memory=self._paused_memory,None
            elif not enabled and self.memory is not None:
                self._paused_memory,self.memory=self.memory,None
                self.settings=self.settings.model_copy(update={'memory':self.settings.memory.model_copy(update={'agent_experiences':False})})
            self.preferences.memory=self.memory;self.relationship.memory=self.memory
            self._history.clear();self._reset_context();self._continuity_snapshot=None
            self._context_memory_signature=None
        finally:self._agent_task_lock.release()

    def require_projects(self):
        if self.projects is None:
            raise MistError(ErrorCode.PROJECT_UNAVAILABLE)
        return self.projects

    def use_project(self,key):
        item=self.require_projects().get(key,active=True)
        self.set_project(item.key)
        return item

    def remember(self, text):
        try:
            source = self._source()
            candidate = (capture_declaration(text, source, self.project) if isinstance(text, str) else None)
            candidate = candidate or MemoryCandidate(content=text, project=self.project, source=source)
        except ValueError:
            raise MistError(ErrorCode.MEMORY_INVALID) from None
        learned=self.preferences.candidate(text,self.session_id,self.project)
        if learned is not None:
            item=self.require_memory().learn_preference(learned,cutoff=self.preferences.clock())[0]
            self._history.clear();self._reset_context()
            return item
        relational=self.relationship.candidate(text,self._source(),self.project,self.relationship.load(self.session_id,self.project),self._relationship_state)
        return self.require_memory().remember(relational or candidate)

    def reconcile_agent_memory(self,*,limit=20):
        """Explicit bounded repair of opted-in pending captures, never tool replay."""
        from mist.memory_consistency import reconcile_pending
        from mist.run_store import RunStore
        memory=self.require_memory()
        if getattr(memory,'backend',None)!='nemos':raise MistError(ErrorCode.MEMORY_INCOMPATIBLE)
        if not self.settings.memory.agent_experiences or not self.settings.memory.automatic:return []
        if getattr(self,'_run_store',None) is None:self._run_store=RunStore(memory)
        return reconcile_pending(self,self._run_store,limit=limit)

    def handle_research(self,tools,objective,**options):
        """Explicit Search/Research entrypoint; network stays opt-in in tools."""
        from mist.research.service import research_response
        return research_response(self,tools,objective,**options)

    def preserve_reading(self,run_id,call_id,**selection):
        memory=self.require_memory()
        if not hasattr(memory,'preserve_reading'):raise MistError(ErrorCode.MEMORY_INCOMPATIBLE)
        record=memory.preserve_reading(run_id,call_id,project=self.project,**selection)
        self._history.clear();self._reset_context()
        return record

    def preserve_research_conclusion(self,text,references,**selection):
        memory=self.require_memory()
        if not hasattr(memory,'preserve_research_conclusion'):raise MistError(ErrorCode.MEMORY_INCOMPATIBLE)
        record=memory.preserve_research_conclusion(text,references,project=self.project,source=self._source(),**selection)
        self._history.clear();self._reset_context()
        return record

    def record_project_decision(self,text,**options):
        from mist.continuity import record_decision
        return record_decision(self,text,**options)

    def project_continuity(self,**options):
        from mist.continuity import snapshot
        return snapshot(self,**options)

    def memory_item_visible(self, item):
        record=item.candidate.relationship or item.candidate.preference
        return record is None or (record.owner==self.relationship.owner
            and (record.scope=='profile' or item.candidate.source.session_id==self.session_id))

    def checked_memory_item(self, item_id):
        item=self.require_memory().get(item_id,self.project)
        if not self.memory_item_visible(item):raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        return item

    def forget(self, item_id):
        self.checked_memory_item(item_id)
        count = self.require_memory().delete(item_id, self.project)
        # Remove replies derived from deleted memory as well as retrieved context.
        self._history.clear()
        self._reset_context()
        self.last_memory_changes = ()
        return count

    def replace_memory(self, item_id, text):
        store = self.require_memory()
        item = self.checked_memory_item(item_id)
        if item.candidate.preference is not None:
            old=item.candidate.preference
            candidate=self.preferences.candidate(text,self.session_id,item.candidate.project)
            if candidate is None or candidate.preference.dimension!=old.dimension:raise MistError(ErrorCode.MEMORY_INVALID)
            record=candidate.preference.model_copy(update={'scope':old.scope,'task':old.task})
            candidate=candidate.model_copy(update={'preference':record,'slot':old.slot(self.session_id)})
            changed=store.learn_preference(candidate,expected=(item.id,item.revision),cutoff=self.preferences.clock())[0]
            self._history.clear();self._reset_context()
            return changed
        if item.candidate.relationship is not None:
            candidate=self.relationship.candidate(text,self._source(),self.project,self.relationship.load(self.session_id,self.project),self._relationship_state,scope_override=item.candidate.relationship.scope)
            if candidate is None or candidate.relationship.field!=item.candidate.relationship.field:
                raise MistError(ErrorCode.MEMORY_INVALID)
            changed=store.replace(item_id,candidate,self.project)
            self._history.clear();self._reset_context()
            return changed
        candidate = item.candidate.model_copy(update={'content': text, 'source': self._source(), 'correction': True,
                                                      'sensitivity': Sensitivity.LOCAL_ONLY})
        changed = store.replace(item_id, candidate, self.project)
        self._history.clear()
        self._reset_context()
        return changed

    def close(self):
        try:
            for provider in self.gateway.providers.values():
                close = getattr(provider, 'close', None)
                if close is not None:
                    close()
        finally:
            try:
                if getattr(self,'_run_store',None) is not None:
                    self._run_store.close()
                    self._run_store=None
                if self.memory is not None:
                    self.memory.close()
                if self._paused_memory is not None:
                    self._paused_memory.close();self._paused_memory=None
            finally:
                self.identity.close()

    @property
    def history(self) -> tuple[ConversationMessage, ...]:
        return tuple(self._history)

    def reset(self) -> None:
        from mist.cognitive import CognitiveSettings
        self.cognitive_settings=CognitiveSettings()
        self.last_cognitive_plan=None
        self.router.last_decision=None
        self.router.last_adc_decision=None
        self._continuity_snapshot = None
        self.reset_learning_consent()
        self._initiative_state = None
        self.initiative_level = self.settings.initiative_level
        self.last_initiative_decision = self.last_initiative_notice = None
        self._history.clear()
        self._reset_context()
        self.mode = self.settings.default_mode
        self.selected_model = None
        self.style = Style.AUTO
        self.effort = None
        self.set_speed('normal')
        self.last_memory_changes = ()
        self.last_timings = {}

    def reset_learning_consent(self) -> None:
        """Use the configured consent default for a newly created session."""
        self.settings = self.settings.model_copy(update={'memory': self.settings.memory.model_copy(
            update={'learn_preferences': self._configured_learn_preferences})})

    def set_mode(self, value: str) -> None:
        try:
            self.mode = RouterMode(value.upper())
            self.selected_model = None
        except (ValueError, AttributeError):
            raise MistError(ErrorCode.INVALID_INPUT) from None

    def set_style(self, value: str) -> None:
        try:
            self.style = Style(value.lower())
        except (ValueError, AttributeError):
            raise MistError(ErrorCode.INVALID_INPUT) from None

    def set_effort(self, value: str) -> None:
        try:
            normalized = value.lower()
            if normalized == 'equilibrado':
                normalized = 'direto'
            selected = None if normalized == 'padrao' else Effort(normalized)
        except (ValueError, AttributeError):
            raise MistError(ErrorCode.INVALID_INPUT) from None
        model = self.router.select('', self.mode)
        resolve_effort(model, selected, self.settings.max_output_tokens)
        self.effort = selected

    def set_speed(self, value: str) -> None:
        try:
            selected = Speed(value.lower())
        except (ValueError, AttributeError):
            raise MistError(ErrorCode.INVALID_INPUT) from None
        if selected is Speed.NORMAL:
            for provider in self.gateway.providers.values():
                close = getattr(provider, 'close', None)
                if close is not None:
                    close()
        self.speed = selected

    def privacy_report(self):
        return privacy_report(self.settings, memory_enabled=self.memory is not None,
                              memory_paused=self._paused_memory is not None,
                              last_attempt=self.gateway.last_attempt)

    def identity_signature(self):
        self.identity.refresh()
        identity = self.identity.resolve().sha256
        profile = self.personality.refresh()
        from mist.schemas import PersonalityTraits
        if profile.revision == 1 and profile.traits == PersonalityTraits():
            return identity  # Preserve established 0.6.48 baseline bindings.
        import hashlib
        from mist.identity_store import digest
        return hashlib.sha256((identity + digest(profile)).encode('ascii')).hexdigest()

    def _refresh_identity(self):
        signature = self.identity_signature()
        if signature != self._identity_signature:
            self._history.clear()
            self._reset_context()
            self._identity_signature = signature

    def _resolve_identity(self, text, items, context=None, temperament=None, preferences=None, preference_items=()):
        directives = []
        if self.style is not Style.AUTO:
            directives.append(InstructionDirective(source='session', field='style', value=self.style.value))
        current_length = context is not None and any(n.evidence.certainty == 'declared' and n.kind in ('brevity','depth') for n in context.needs)
        posture_style = temperament is not None and temperament.style is not None and not current_length
        if posture_style:
            directives.append(InstructionDirective(source=temperament.style_source,field='style',value=temperament.style.value))
        direct_length = context is not None and any(
            n.evidence.certainty == 'declared' and (n.kind == 'brevity' or n.kind == 'depth' and n.polarity == 'negated')
            for n in context.needs)
        if not posture_style and context is not None and context.style is not None and (self.style is Style.AUTO or direct_length):
            directives.append(InstructionDirective(source='request' if current_length else 'context', field='style', value=context.style.value))
        elif context is None and self.style is Style.AUTO and any(term in text.casefold() for term in ('explique', 'passo a passo', 'detalhe')):
            directives.append(InstructionDirective(source='request', field='style', value='detailed'))
        preference = next((item for item in items if item.candidate.style is not None
                           and item.candidate.state is EpistemicState.DECLARED
                           and item.candidate.source.origin == 'user'), None)
        learned_style=next((i for i in preference_items if preferences is not None and any(
            e.id==i.id and e.selected and e.dimension=='style' for e in preferences.selections)),None)
        new_rank=((learned_style.candidate.project!=self.project,learned_style.candidate.preference.scope!='session',learned_style.candidate.preference.task is None)
                  if learned_style is not None else None)
        old_rank=(preference.candidate.project!=self.project,True,True) if preference is not None else None
        use_learned=learned_style is not None and (preference is None or new_rank<old_rank
            or new_rank==old_rank and learned_style.candidate.source.timestamp>=preference.candidate.source.timestamp)
        if preference is not None and not use_learned:
            directives.append(InstructionDirective(source='preference', field='style', value=preference.candidate.style.value))
        if preferences is not None and preferences.style is not None and use_learned:
            directives.append(InstructionDirective(source='preference',field='style',value=preferences.style.value))
        protected = {'identity.' + name: name for name in ('name', 'purpose', 'role', 'principles', 'characteristics', 'authorization', 'consciousness')}
        for item in items:
            field = protected.get(item.candidate.slot)
            if field:
                directives.append(InstructionDirective(source='preference', field=field, value=item.candidate.content[:240]))
        decision = self.identity.resolve(tuple(directives))
        local_style = (decision.style_source == 'preference' and preference is not None
                       and preference.candidate.sensitivity is Sensitivity.LOCAL_ONLY)
        if preferences is not None and preferences.style is not None and decision.style_source=='preference' and preferences.sensitivity is Sensitivity.LOCAL_ONLY:local_style=True
        legacy_reference = (LegacyStylePreferenceReference(id=preference.id, revision=preference.revision)
                            if decision.style_source == 'preference' and preference is not None and not use_learned else None)
        return decision, local_style, legacy_reference

    def output_limit(self,model):
        return min(self.settings.max_output_tokens,model.max_output_tokens or self.settings.max_output_tokens)

    def _instructions(self, text, style, model, output_contract=None,
                      sensitivity=Sensitivity.EXTERNAL_ALLOWED, tools_enabled=False, personality_adjustments=(), relationship=None, autonomy_level=None,native_tools_enabled=False):
        self.last_personality_decision = self.personality.resolve(personality_adjustments,
            output_protocol=output_contract is not None or tools_enabled)
        instructions = self.identity.instructions(text, style, memory_enabled=self.memory is not None,
            memory_paused=self._paused_memory is not None,
            tools_enabled=tools_enabled, local_model=model.provider in ('ollama','llamacpp'),
            behavior=self.last_personality_decision,
            dynamic_communication=self.settings.communication_enabled and output_contract is None and not tools_enabled)
        instructions += self.relationship.instructions(relationship)
        policy = response_policy(self.effort)
        if policy is not None:
            instructions += "\nPolítica de resposta da aplicação: " + policy.instructions + "\n"
        instructions += f" Modelo configurado para esta geração: {model.model_id}; provedor: {model.provider}."
        # Application facts only. Never echo text, project IDs, paths, credentials
        # or memory content into this operational description.
        instructions += '\nEstado operacional desta geração: ' + json.dumps(generation_facts(
            model, memory_enabled=self.memory is not None, sensitivity=sensitivity, tools_enabled=tools_enabled, autonomy_level=self.settings.autonomy_level if autonomy_level is None else autonomy_level), ensure_ascii=True) + '\n'
        if model.external and sensitivity is Sensitivity.EXTERNAL_ALLOWED:
            provider_receipt = ('O modelo está produzindo esta resposta na NVIDIA; ' if model.provider == 'nvidia'
                                else f'O provedor configurado para esta resposta é {model.provider}; ')
            instructions += (
                "Recibo desta geração: a aplicação enviou esta mensagem à API externa. "
                + provider_receipt + "nenhum controle de "
                "privacidade foi acionado por você. Em pedidos para impedir esse envio, "
                "informe primeiro que o envio atual já ocorreu. Para a próxima mensagem, "
                "o usuário pode marcar Somente local antes do envio na interface OU usar "
                "/local TEXTO no terminal; isso impede a chamada, sem resposta do modelo. "
                + ("Em perguntas sobre capacidades, explique que o modelo remoto atua pelas ferramentas locais mediadas pela aplicação e sujeitas a autorização. " if tools_enabled else "Em perguntas sobre capacidades, explique que esta geração usa API sem dar acesso ao dispositivo. ")
                + "Em outros assuntos não repita o recibo.\n"
            )
        if output_contract is not None:
            instructions += ('\nUse as funções nativas fornecidas para realizar operações. Responda em Markdown para conversar ou concluir. Para pedir esclarecimento ou registrar impedimento use mist_finish. Não escreva chamadas de ferramentas como texto JSON.\n'
                if tools_enabled and native_tools_enabled else output_contract.instructions())
        return instructions

    def set_model(self, model_id: str) -> None:
        if not isinstance(model_id, str):
            raise MistError(ErrorCode.UNKNOWN_MODEL)
        if model_id.casefold() == 'auto':
            self.selected_model = None
            self.mode = RouterMode.AUTO
        elif model_id in self.router.models:
            self.selected_model = model_id
        else:
            raise MistError(ErrorCode.UNKNOWN_MODEL)

    def handle(self, text: str, sensitivity: Sensitivity = Sensitivity.EXTERNAL_ALLOWED,
               *, output_contract: OutputContract | None = None, execution=None, task_instructions=None,
               personality_adjustments=(), context_input: ContextInput | None = None, allow_remote_embedding: bool = False,
               continuity=None) -> GenerationResponse:
        if execution is not None:
            execution.emit('context')
        self.last_memory_changes = ()
        self.last_context_manifest = None
        self.last_initiative_decision = self.last_initiative_notice = None
        self.last_communication_state = None
        self.last_communication_output = None
        self.last_timings = {}
        started = perf_counter()
        # Operational prompts are assembled by the Orchestrator from a
        # checkpoint, tool receipts and user updates. Their useful upper bound
        # is the configured context window; conversational input still keeps
        # the smaller, user-facing input limit.
        input_limit=(min(self.settings.max_context_chars,128000)
                     if task_instructions is not None else self.settings.max_input_chars)
        if (not isinstance(text, str) or not text.strip() or '\x00' in text
                or len(text) > input_limit):
            raise MistError(ErrorCode.INVALID_INPUT)
        try:
            text.encode('utf-8')
        except UnicodeEncodeError:
            raise MistError(ErrorCode.INVALID_INPUT) from None
        if type(allow_remote_embedding) is not bool:raise MistError(ErrorCode.INVALID_INPUT)
        if not isinstance(sensitivity, Sensitivity):
            raise MistError(ErrorCode.INVALID_INPUT)
        if output_contract is not None and not isinstance(output_contract, OutputContract):
            raise MistError(ErrorCode.INVALID_INPUT)
        from mist.memory_controls import enforce_retention
        enforce_retention(self)
        from mist.continuity import validate as validate_continuity
        if self._continuity_snapshot is not None:
            try:validate_continuity(self,self._continuity_snapshot)
            except MistError:
                self._history.clear();self._reset_context();self._continuity_snapshot=None
        if continuity is not None:validate_continuity(self,continuity)
        self._refresh_identity()
        if self._agent_memory_mode!=self.settings.memory.agent_experiences:
            self._history.clear();self._reset_context()
            self._agent_memory_mode=self.settings.memory.agent_experiences
        frame = context_input if context_input is not None else ContextInput(
            text=text if task_instructions is None else '',
            origin='current_user' if task_instructions is None else 'agent_objective',
            phase='conversation' if task_instructions is None else 'working')
        model = (self.router.models[self.selected_model] if self.selected_model
                 else self.router.select(text, self.mode))
        from mist.cognitive import plan_for
        cognitive_plan = plan_for(text,self.cognitive_settings,operational=task_instructions is not None)
        self.last_cognitive_plan = cognitive_plan
        if cognitive_plan is not None and task_instructions is None:
            from mist.cognitive import routing_requirements
            try:
                model = self.router.select_contextual(text,self.mode,routing_requirements(text,self.cognitive_settings,
                    local_only=sensitivity is Sensitivity.LOCAL_ONLY),manual=self.selected_model)
            except ValueError:
                raise MistError(ErrorCode.UNKNOWN_MODEL) from None
            if execution is not None:execution.publish('decision',self.router.last_adc_decision.model_dump_json())
        resolve_effort(model, self.effort, self.settings.max_output_tokens)
        generation_reserve=self.output_limit(model)
        if task_instructions is not None and execution is not None:
            generation_reserve=getattr(execution.generation_budget,'output_cap',generation_reserve)
        from mist.context_budget import GenerationCounter
        counter=GenerationCounter(model)
        signature=(id(self.memory),self.memory.context_fingerprint()) if self.memory is not None and hasattr(self.memory,'context_fingerprint') else (id(self.memory),None)
        if self._context_memory_signature is not None and signature!=self._context_memory_signature:
            self._history.clear();self._reset_context()
        self.last_memory_assembly=None
        if self.memory is not None and self.settings.memory.automatic:
            candidate = None if self.relationship.parse(text) or self.preferences.parse(text) else capture_declaration(text, self._source(), self.project)
            if candidate is not None:
                saved = self.memory.remember(candidate, automatic=True)
                self.last_memory_changes = (saved,)
                if candidate.correction:
                    self._history.clear()
                    self._reset_context()
        relationship_start=perf_counter()
        relationship_items=self.relationship.load(self.session_id,self.project)
        if self.memory is not None and self.settings.memory.automatic:
            saved=self.relationship.capture(frame,self.session_id,self.project,self._relationship_state,relationship_items)
            if saved:
                self.last_memory_changes=(*self.last_memory_changes,*saved)
                if any(i.candidate.correction for i in saved):
                    self._history.clear();self._reset_context()
                relationship_items=self.relationship.load(self.session_id,self.project)
        if model.external:relationship_items=self.relationship.load(self.session_id,self.project,external=True,destination=model.destination)
        relationship_state=self.relationship.resolve(relationship_items,self.session_id,self.project)
        self.last_relationship_state=relationship_state
        self.last_timings['relationship_ms']=(perf_counter()-relationship_start)*1000
        self.last_timings['validation_capture_ms'] = (perf_counter() - started) * 1000
        awareness_start = perf_counter()
        context_state = self.context_awareness.analyze(frame, self.session_id, self._context_state)
        if type(personality_adjustments) is not tuple:
            raise MistError(ErrorCode.IDENTITY_INVALID)
        available = max(0, 64-len(personality_adjustments))
        if len(context_state.recommendations) > available:
            context_state = context_state.model_copy(update={
                'recommendations': context_state.recommendations[:available],
                'flags': tuple(sorted(set(context_state.flags) | {'adaptation_budget'}))})
        relationship_state=relationship_state.model_copy(update={'task':context_state.task})
        self.last_relationship_state=relationship_state
        self.last_context_state = context_state
        self.last_timings['context_awareness_ms'] = (perf_counter()-awareness_start)*1000
        preference_start=perf_counter()
        if self.memory is not None and self.settings.memory.automatic:
            writes=self.preferences.capture(frame,self.session_id,self.project,context_state.task,relationship_items)
            if writes:
                self.last_memory_changes=(*self.last_memory_changes,*writes)
                self._history.clear()
        preference_items=self.preferences.load(self.session_id,self.project,task=context_state.task,external=model.external,destination=model.destination)
        if self.memory is not None and self.settings.memory.automatic:
            corrections=self.preferences.reconcile_relationship(frame,self.session_id,self.project,relationship_items,preference_items)
            if corrections:
                self.last_memory_changes=(*self.last_memory_changes,*corrections)
                relationship_items=self.relationship.load(self.session_id,self.project,external=model.external,destination=model.destination)
                relationship_state=self.relationship.resolve(relationship_items,self.session_id,self.project).model_copy(update={'task':context_state.task})
                self.last_relationship_state=relationship_state
                self._history.clear()
        preference_state=self.preferences.resolve(preference_items,context_state,self.session_id,self.project,
            operational=task_instructions is not None,relationship=relationship_state,relationship_items=relationship_items,
            baseline=self.personality.profile.traits,session_style=self.style,allow_confirmation=self.settings.memory.learn_preferences)
        self.last_preference_state=preference_state
        self.last_timings['preference_ms']=(perf_counter()-preference_start)*1000

        temperament_start=perf_counter()
        temperament_state=self.temperament.resolve(context_state,self.personality.profile,
            self.identity.resolve().sha256,self._temperament_state)
        if len(temperament_state.adjustments)>available:
            from mist.schemas import TemperamentDecision
            temperament_state=temperament_state.model_copy(update={
                'adjustments':temperament_state.adjustments[:available],
                'decisions':temperament_state.decisions+(TemperamentDecision(rule='adjustment_budget'),)})
        self.last_temperament_state=temperament_state
        self.last_timings['temperament_ms']=(perf_counter()-temperament_start)*1000
        room=max(0,64-len(personality_adjustments)-len(temperament_state.adjustments))
        if len(relationship_state.recommendations)>room:
            relationship_state=relationship_state.model_copy(update={
                'recommendations':relationship_state.recommendations[:room],
                'rules':tuple(sorted(set(relationship_state.rules)|{'budget'}))})
            self.last_relationship_state=relationship_state
        relational_adjustments=tuple(a for a in relationship_state.recommendations if a.trait not in preference_state.relationship_overrides)
        preference_room=max(0,64-len(personality_adjustments)-len(temperament_state.adjustments)-len(relational_adjustments))
        if len(preference_state.recommendations)>preference_room:
            preference_state=preference_state.model_copy(update={'recommendations':preference_state.recommendations[:preference_room],
                'rules':tuple(sorted(set(preference_state.rules)|{'budget'}))})
            self.last_preference_state=preference_state
        user = ConversationMessage(role=Role.USER, content=text, sensitivity=sensitivity)
        items = ()
        retrieval_start = perf_counter()
        expected_context=self.memory.context_fingerprint() if self.memory is not None and hasattr(self.memory,'context_fingerprint') else None
        if self._context_memory_signature is not None and (id(self.memory),expected_context)!=signature:
            self._history.clear()
        assembly=None
        if self.memory is not None:
            # Retrieval consumes the user's objective, never a serialized tool
            # transcript. Its query budget is independent of model context.
            memory_query='\n'.join((frame.text,*frame.updates)).strip()
            query_chars=len(memory_query)
            if query_chars>16000:memory_query=memory_query[:7500]+'\n'+memory_query[-7500:]
            self.last_memory_query_info={'source':frame.origin,'input_chars':query_chars,
                'query_chars':len(memory_query),'projected':query_chars>16000}
            if hasattr(self.memory,'assemble_context'):
                assembly=self.memory.assemble_context(memory_query,self.project,destination=model.destination if model.external else None,
                    settings=self.settings.memory,counter=counter,token_budget=self.settings.memory.max_chars,
                    allow_remote_embedding=allow_remote_embedding,embedding_sensitivity=sensitivity.value)
                self.last_memory_assembly=assembly
                items=(*self.memory.style_context_items(self.project,destination=model.destination if model.external else None),*assembly.items)
            else:
                items = self.memory.retrieve(memory_query, self.project, external=model.external, settings=self.settings.memory,destination=model.destination)
        decision, local_style, legacy_reference = self._resolve_identity(text, items, context_state, temperament_state, preference_state, preference_items)
        self.last_identity_decision = decision
        self.last_timings['memory_retrieval_ms'] = (perf_counter() - retrieval_start) * 1000
        context_start = perf_counter()
        instructions = self._instructions(text, decision.style, model, output_contract, sensitivity,
            tools_enabled=task_instructions is not None,
            native_tools_enabled=bool(getattr(execution,'native_tools',())),
            personality_adjustments=personality_adjustments + temperament_state.adjustments + relational_adjustments + preference_state.recommendations, relationship=relationship_state, autonomy_level=getattr(execution,'autonomy_level',self.settings.autonomy_level))
        if preference_state.confirmation_ids:
            meaningful=[]
            composition=personality_adjustments+temperament_state.adjustments+relational_adjustments+preference_state.recommendations
            for key in preference_state.confirmation_ids:
                item=next(i for i in preference_items if i.id==key);record=item.candidate.preference
                if record.dimension=='style':
                    impact=record.value!=decision.style.value
                elif len(composition)<64:
                    proposed=self.personality.resolve(composition+(PersonalityAdjustment(source='preference',trait=record.dimension,value=record.value),),
                        output_protocol=output_contract is not None or task_instructions is not None)
                    impact=getattr(proposed.traits,record.dimension)!=getattr(self.last_personality_decision.traits,record.dimension)
                else:impact=False
                if impact:meaningful.append(key)
            preference_state=preference_state.model_copy(update={'confirmation_ids':tuple(meaningful)})
            self.last_preference_state=preference_state
        initiative_start=perf_counter()
        initiative_decision,initiative_state=self.initiative.select(frame,context_state,self.last_personality_decision,
            temperament_state,relationship_state,preference_state,self.session_id,self.project,self.initiative_level,
            self._initiative_state,operational=task_instructions is not None,protocol=output_contract is not None)
        if preference_state.confirmation_ids and initiative_decision.suppression in ('disabled','refused','no_questions','relationship_boundary','operational','protocol','uncertain'):
            preference_state=preference_state.model_copy(update={'confirmation_ids':()})
            self.last_preference_state=preference_state
        self._initiative_state=initiative_state
        self.last_initiative_decision=initiative_decision
        self.last_timings['initiative_ms']=(perf_counter()-initiative_start)*1000
        communication_state = None
        if self.settings.communication_enabled:
            communication_start = perf_counter()
            communication_state = self.communication.compose(decision,self.last_personality_decision,context_state,
                temperament_state,relationship_state,preference_state,initiative_decision,
                protocol=output_contract is not None or task_instructions is not None)
            communication_text = self.communication.instructions(communication_state)
            if len(instructions) + len(communication_text) + len(text) > self.settings.max_context_chars:
                communication_state = communication_state.model_copy(update={'projection_suppressed':True})
            else:
                instructions += communication_text
            self.last_communication_state = communication_state
            self.last_timings['communication_ms'] = (perf_counter()-communication_start)*1000
        if task_instructions:
            # The trusted Orchestrator guide now carries the operational
            # recovery rules and exact schemas for common file tools. Bound it
            # by the configured context; the complete prompt is checked below.
            if not isinstance(task_instructions, str) or len(task_instructions) > self.settings.max_context_chars:
                raise MistError(ErrorCode.INVALID_INPUT)
            instructions += '\n' + task_instructions
        system = ConversationMessage(role=Role.SYSTEM, content=instructions,
                                     sensitivity=(Sensitivity.LOCAL_ONLY if local_style or
                                         self.identity.snapshot.sensitivity is Sensitivity.LOCAL_ONLY or relationship_state.sensitivity is Sensitivity.LOCAL_ONLY or preference_state.sensitivity is Sensitivity.LOCAL_ONLY else Sensitivity.EXTERNAL_ALLOWED))
        recovered = ()
        if assembly is not None:
            from mist.context_assembly import Assembly
            packages=assembly.packages
            while packages:
                bounded=Assembly(packages,assembly.items,assembly.rejected,assembly.fallback,assembly.reason)
                content=bounded.text
                message=ConversationMessage(role=Role.USER,content=content,sensitivity=(Sensitivity.LOCAL_ONLY
                    if any(p.sensitivity.value=='local_only' for pack in packages for p in pack.items) else Sensitivity.EXTERNAL_ALLOWED))
                if (len(content)<=self.settings.memory.max_chars and len(content)+len(instructions)+len(text)<=self.settings.max_context_chars
                        and counter.fits((system,message,user),generation_reserve,output_contract,native_tools=tuple(getattr(execution,'native_tools',())) if execution is not None else ())):
                    recovered=(message,);break
                packages=packages[:-1]
            self.last_memory_assembly=Assembly(packages,assembly.items,assembly.rejected,assembly.fallback,
                assembly.reason if packages or not assembly.packages else 'budget')
        else:
            while items and len(render_items(items)) + len(instructions) + len(text) > self.settings.max_context_chars:
                items = items[:-1]
            if items:
                recovered = (ConversationMessage(role=Role.USER, content=render_items(items), sensitivity=(
                    Sensitivity.LOCAL_ONLY if any(item.candidate.sensitivity is Sensitivity.LOCAL_ONLY for item in items)
                    else Sensitivity.EXTERNAL_ALLOWED)),)
        history = list(self._history)
        if continuity is not None:
            recovered=(*recovered,ConversationMessage(role=Role.USER,content=continuity.text,sensitivity=Sensitivity.LOCAL_ONLY))
        if self.speed is Speed.OPTIMIZED:
            history = self._fit_history(history, len(system.content) + len(user.content)
                                        + sum(len(m.content) for m in recovered))
        else:
            history = self._fit_history_normal(
                history, len(system.content) + len(user.content)
                + sum(len(m.content) for m in recovered))
        from mist.context_builder import ContextBuilder
        history_projection=self.identity.project_history
        if task_instructions is not None:
            from mist.native_protocol import project_history
            history_projection=lambda values:project_history(self.identity.project_history(values,tools_enabled=True),native=False,
                human_requests=getattr(execution,'human_requests',()) if execution is not None else ())
        refs=tuple(item.ref for package in self.last_memory_assembly.packages for item in package.items) if self.last_memory_assembly is not None else ()
        built=ContextBuilder.build(model,system=system,recovered=recovered,history=history,user=user,
            reserve=generation_reserve,max_chars=self.settings.max_context_chars,
            memory_refs=refs,has_continuity=continuity is not None,project_history=history_projection,
            options=dict(mode=self.mode,effort=self.effort,speed=self.speed,output_contract=output_contract,
                native_tools=tuple(getattr(execution,'native_tools',())) if execution is not None else (),identity=decision,
                legacy_style_preference=legacy_reference,personality=self.last_personality_decision,context=context_state,
                temperament=temperament_state,relationship=relationship_state if relationship_state.evidence else None,
                preferences=preference_state if preference_state.selections else None,initiative=initiative_decision,communication=communication_state))
        envelope=built.envelope;history=list(built.history)
        self.last_context_manifest=built.manifest
        self.last_token_budget={'method':built.manifest.token_method,'input_estimate':built.manifest.input_estimate,
            'reserved_output':built.manifest.reserved_output,'context_limit':built.manifest.context_limit,'exact_chat_template':False}
        self.last_timings['context_ms'] = (perf_counter() - context_start) * 1000
        if execution is not None:
            execution.publish('context_decision', json.dumps({'request_id':str(envelope.request.request_id),
                **self.context_awareness.diagnostics(context_state).model_dump(mode='json')}))
        if execution is not None:
            execution.publish('temperament_decision',json.dumps({'request_id':str(envelope.request.request_id),
                **self.temperament.diagnostics(temperament_state).model_dump(mode='json')}))
        if execution is not None:
            execution.publish('relationship_decision',json.dumps({'request_id':str(envelope.request.request_id),
                **self.relationship.diagnostics(relationship_state).model_dump(mode='json')}))
        if execution is not None:
            execution.publish('preference_decision',json.dumps(self.preferences.diagnostics(preference_state).model_dump(mode='json')))
        if execution is not None:
            execution.publish('initiative_decision',initiative_decision.model_dump_json())
        if execution is not None and communication_state is not None:
            execution.publish('communication_decision', self.communication.diagnostics(communication_state).model_dump_json())
        dispatch_start = perf_counter()
        try:
            def context_preflight():
                ContextBuilder.validate(built)
                enforce_retention(self)
                if continuity is not None:
                    try:validate_continuity(self,continuity)
                    except MistError:
                        self._history.clear();self._reset_context();self._continuity_snapshot=None;raise
                guard=getattr(execution,'context_guard',None) if execution is not None else None
                if guard is not None:
                    try:guard()
                    except MistError:
                        self._history.clear();self._reset_context();raise
                if self.memory is not None and hasattr(self.memory,'validate_context_items'):
                    try:self.memory.validate_context_items((*items,*preference_items,*relationship_items),destination=model.destination if model.external else None)
                    except MistError:
                        self._history.clear();self._reset_context();raise
                if expected_context is not None and (self.memory is None or self.memory.context_fingerprint()!=expected_context):
                    self._history.clear();self._reset_context()
                    raise MistError(ErrorCode.MEMORY_INVALID)
            response = (self.gateway.generate(envelope,execution=execution,preflight=context_preflight,cognitive=cognitive_plan,cognitive_context=built)
                        if cognitive_plan is not None and task_instructions is None
                        else self.gateway.generate(envelope,execution=execution,preflight=context_preflight))
        finally:
            self.last_timings['gateway_ms'] = (perf_counter() - dispatch_start) * 1000
            self.last_timings['total_ms'] = (perf_counter() - started) * 1000
        identity_text=response.text
        if output_contract is not None:
            value=output_contract.validate_output(response.text)
            if task_instructions is not None and isinstance(value.get('message'),str):identity_text=value['message']
        if model.provider!='fake':self.identity.validate_response(text,identity_text)
        if communication_state is not None:
            self.last_communication_output = self.communication.validate_output(communication_state,context_state,response.text)
            if execution is not None:
                execution.publish('communication_validation', self.last_communication_output.model_dump_json())
                communication_notice=self.communication.notice(self.last_communication_output)
                if communication_notice:execution.emit('notice',communication_notice)
        # A reply derived from local-only context remains local-only.
        reply_sensitivity = (
            Sensitivity.LOCAL_ONLY if any(m.sensitivity is Sensitivity.LOCAL_ONLY
                                         for m in envelope.request.messages)
            else Sensitivity.EXTERNAL_ALLOWED
        )
        assistant = ConversationMessage(role=Role.ASSISTANT, content=response.text, sensitivity=reply_sensitivity)
        history.extend((user, assistant))
        if self.speed is Speed.OPTIMIZED:
            history = self._fit_history(history, len(system.content))
        else:
            history = self._fit_history_normal(history, len(system.content))
        # Failed requests never update successful conversation state.
        self._history = history
        if continuity is not None:self._continuity_snapshot=continuity
        self._context_state = context_state
        self._temperament_state = temperament_state
        self._relationship_state = relationship_state.model_copy(update={'projection_applied':True})
        if self.memory is not None and self.settings.memory.automatic:
            try:
                learned=(self.preferences.observe(frame,context_state,self.session_id,self.project,operational=task_instructions is not None)
                    if self.settings.memory.learn_preferences else ())
                offered=self.preferences.mark_offered(preference_state,self.session_id,self.project)
                self.last_memory_changes=(*self.last_memory_changes,*learned,*offered)
            except MistError:
                if execution is not None:execution.publish('notice','Resposta concluída; aprendizado provisório não foi salvo. Confira a memória.')

        initiative_decision,initiative_state,notice=self.initiative.present(initiative_decision,initiative_state,context_state,response.text,acknowledge_addressed=communication_state is not None)
        self._initiative_state=initiative_state
        self.last_initiative_decision=initiative_decision
        self.last_initiative_notice=notice
        if execution is not None:
            execution.publish('initiative_presented' if notice else 'initiative_suppressed',initiative_decision.model_dump_json())
            if notice:execution.emit('notice',notice)
        if execution is not None:
            execution.publish('turn', json.dumps([user.model_dump(mode='json'),
                                                  assistant.model_dump(mode='json')], ensure_ascii=False))
        self.last_timings['total_ms'] = (perf_counter() - started) * 1000
        self._context_memory_signature=(id(self.memory),expected_context)
        return response

    def _fit_history(self, history, fixed_chars):
        # Same oldest-whole-turn eviction as normal mode, with one length pass.
        size = fixed_chars + sum(len(message.content) for message in history)
        offset = 0
        while offset < len(history) and size > self.settings.max_context_chars:
            size -= sum(len(message.content) for message in history[offset:offset + 2])
            offset += 2
        return history[offset:]

    def _fit_history_normal(self, history, fixed_chars):
        # Reference path retained as production code for equivalent profiling.
        history = list(history)
        while history and fixed_chars + sum(len(message.content) for message in history) > self.settings.max_context_chars:
            # Keep only complete successful turns; do not orphan assistant messages.
            history = history[2:]
        return history
