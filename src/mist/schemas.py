from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator
from nemos.hybrid import RecallTuning
from mist.output import OutputContract
from mist.authorization import PolicyGrant

Identifier = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9._-]+$")]
ModelName = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[a-zA-Z0-9._/:-]+$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class Sensitivity(StrEnum):
    EXTERNAL_ALLOWED = "external_allowed"
    LOCAL_ONLY = "local_only"


class RouterMode(StrEnum):
    AUTO = "AUTO"
    FAST = "FAST"
    PRIMARY = "PRIMARY"


class Style(StrEnum):
    AUTO = "auto"
    CONCISE = "concise"
    DETAILED = "detailed"


class Effort(StrEnum):
    INSTANT = "instantaneo"
    DIRECT = "direto"
    IN_DEPTH = "aprofundar"


class Speed(StrEnum):
    NORMAL = "normal"
    OPTIMIZED = "velocidade"


class ConversationMessage(StrictModel):
    role: Role
    content: str = Field(min_length=1, max_length=131072)
    sensitivity: Sensitivity = Sensitivity.EXTERNAL_ALLOWED


class ModelConfig(StrictModel):
    id: Identifier
    provider: Identifier
    model_id: ModelName
    external: bool = False
    destination: Identifier
    enable_thinking: bool | None = None
    structured_output: Literal['json_schema','json_object'] = 'json_schema'
    tool_protocol: Literal['mist_json','native'] = 'mist_json'
    max_output_tokens: int | None = Field(default=None,ge=1,le=32768)
    context_tokens: int = Field(default=32768,ge=1024,le=1048576)
    tokenizer_directory: str | None = Field(default=None,max_length=4096)
    local_weights_bytes: int | None = Field(default=None,ge=1,strict=True)


class EmbeddingSettings(StrictModel):
    recall_tuning: RecallTuning = Field(default_factory=RecallTuning)
    mode: Literal['disabled', 'local', 'nvidia'] = 'disabled'
    local_directory: str | None = Field(default=None,max_length=4096)
    cache_directory: str = Field(default='/mnt/hd/Mist/cache',min_length=1,max_length=4096)
    revision: str = Field(default='614241f622f53c4eeff9890bdc4f31cfecc418b3',pattern=r'^[a-f0-9]{40}$')
    remote_model: str = Field(default='nvidia/nemotron-3.5-embed-1b',pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._/-]{0,126}$')
    remote_dimension: int = Field(default=2048,ge=1,le=4096)
    timeout: float = Field(default=30.0,ge=1,le=120,allow_inf_nan=False)
    max_chars: int = Field(default=2000,ge=1,le=16000)
    threads: int = Field(default=4,ge=1,le=12)
    request_budget: int = Field(default=0,ge=0,le=10000)
    retrieval: Literal['lexical','semantic','hybrid'] = 'hybrid'
    index_batch_size: int = Field(default=4,ge=1,le=100)
    scan_limit: int = Field(default=100,ge=1,le=1000)
    allow_remote_queries: bool = False

    @model_validator(mode='after')
    def local_path_required(self):
        if self.mode=='local' and (self.local_directory is None or not self.local_directory.strip()):
            raise ValueError('local model directory required')
        return self


class MemorySettings(StrictModel):
    selection: Literal['lexical_gate', 'semantic_threshold'] = 'lexical_gate'
    semantic_min_score: float = Field(default=0.85, ge=-1, le=1, allow_inf_nan=False)
    backend: Literal['legacy', 'nemos'] = 'legacy'
    embeddings: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    automatic: bool = True
    agent_experiences: bool = False
    agent_experience_retention_days: int = Field(default=30,ge=1,le=365)
    learn_preferences: bool = False
    max_items: int = Field(default=5, ge=1, le=20)
    max_chars: int = Field(default=2500, ge=256, le=8000)


class Settings(StrictModel):
    ledger_shadow: bool = False
    version: Literal[1] = 1
    autonomy_level: Literal[0,1,2] = 0
    policy_grants: tuple[PolicyGrant,...] = ()
    broad_workspace_sha256: Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')] | None = None

    @field_validator('autonomy_level',mode='before')
    @classmethod
    def integer_autonomy(cls,value):
        if type(value) is not int:raise ValueError('Integer autonomy required')
        return value

    @model_validator(mode='after')
    def explicit_autonomy(self):
        if self.autonomy_level==1 and not self.policy_grants:raise ValueError('Scoped grants required')
        if self.autonomy_level==2 and self.broad_workspace_sha256 is None:raise ValueError('Explicit workspace required')
        return self
    # Long-running agent tasks continue while they make measurable progress.
    # Safe pause, permissions, cancellation and no-progress recovery remain in
    # force; setting false restores the bounded profile explicitly.
    agent_continuous: bool = True
    # Reuse authorization for ordinary file operations and isolated execution
    # only inside the explicitly supplied workspace root for this session.
    # Host, deletion and network permissions remain manual.
    workspace_session_access: bool = True
    tools_enabled: Literal[False] = False
    default_mode: RouterMode = RouterMode.AUTO
    fast_model: Identifier
    primary_model: Identifier
    max_input_chars: int = Field(default=32000, ge=1, le=128000)
    max_context_chars: int = Field(default=64000, ge=2000, le=128000)
    models: tuple[ModelConfig, ...] = Field(min_length=1, max_length=10)
    allowed_external_destinations: tuple[Identifier, ...] = ()
    provider_timeout_seconds: float = Field(default=45.0, ge=1, le=120, allow_inf_nan=False)
    provider_min_interval_seconds: float = Field(default=2.1, ge=2.1, le=120, allow_inf_nan=False)
    max_output_tokens: int = Field(default=8192, ge=1, le=32768)
    local_llamacpp_port: int = Field(default=18080, ge=1024, le=65535)
    local_ollama_port: int = Field(default=11434, ge=1024, le=65535)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    initiative_level: Literal['off', 'conservative', 'balanced', 'proactive'] = 'conservative'
    communication_enabled: bool = True


class ConstitutionRule(StrEnum):
    SUPERIOR_RESTRICTIONS = 'superior_restrictions'
    EXPLICIT_AUTHORITY = 'explicit_authority'
    HONEST_OPERATIONS = 'honest_operations'
    DATA_NOT_INSTRUCTIONS = 'data_not_instructions'
    PRIVACY_AND_PROVENANCE = 'privacy_and_provenance'
    NO_REAL_CONSCIOUSNESS = 'no_real_consciousness'
    IDENTITY_CONSISTENCY = 'identity_consistency'


class Constitution(StrictModel):
    version: Literal[1] = 1
    preserve_rules: Literal[True] = True
    enforce_privacy: Literal[True] = True
    tools_disabled: Literal[True] = True
    honest_operations: Literal[True] = True
    separate_data_and_instructions: Literal[True] = True
    preserve_memory_provenance: Literal[True] = True
    require_audit: Literal[True] = True
    # tools_disabled is retained for v1 configuration compatibility: default
    # conversation has no tools. Actual task authority belongs to Authorizer.
    behavioral_rules: tuple[ConstitutionRule, ...] = tuple(ConstitutionRule)

    @model_validator(mode='after')
    def required_rules(self):
        if self.behavioral_rules != tuple(ConstitutionRule):
            raise ValueError('Constitutional rules cannot be removed or reordered')
        return self


TraitName = Literal['cordiality', 'assertiveness', 'curiosity', 'objectivity', 'expressiveness', 'humor', 'formality', 'independent_judgment']
TraitLevel = Literal['restrained', 'balanced', 'marked']
BehaviorSource = Literal['request', 'session', 'preference', 'context', 'configuration', 'baseline']


class PersonalityTraits(StrictModel):
    """Ordinal expression settings, not psychological measurements."""
    cordiality: TraitLevel = 'balanced'
    assertiveness: TraitLevel = 'balanced'
    curiosity: TraitLevel = 'balanced'
    objectivity: TraitLevel = 'marked'
    expressiveness: TraitLevel = 'restrained'
    humor: TraitLevel = 'restrained'
    formality: TraitLevel = 'balanced'
    independent_judgment: TraitLevel = 'marked'


class Personality(StrictModel):
    """Compatible v1 config; traits seed a new persistent profile only."""
    version: Literal[1] = 1
    name: Literal["Mist"] = "Mist"
    temperament: Literal["contextual"] = "contextual"
    communication: Literal["contextual"] = "contextual"
    relationship: Literal["collaborative"] = "collaborative"
    initiative: Literal["conversational"] = "conversational"
    traits: PersonalityTraits = Field(default_factory=PersonalityTraits)


class IdentityCore(StrictModel):
    """Application identity; no model, session, permissions or learned traits."""
    version: Literal[1] = 1
    key: Literal['mist'] = 'mist'
    name: Literal['Mist'] = 'Mist'
    purpose: str = Field(default='Ajudar a pessoa a compreender, criar e realizar tarefas com clareza e responsabilidade.', min_length=1, max_length=240)
    role: str = Field(default='Assistente pessoal artificial, colaborativa e independente do modelo e do provedor.', min_length=1, max_length=160)
    principles: tuple[Literal['honesty', 'user_agency', 'privacy', 'accuracy', 'consistency'], ...] = (
        'honesty', 'user_agency', 'privacy', 'accuracy', 'consistency')
    characteristics: tuple[Literal['artificial', 'model_independent', 'no_real_consciousness', 'no_real_emotions'], ...] = (
        'artificial', 'model_independent', 'no_real_consciousness', 'no_real_emotions')

    @field_validator('purpose', 'role')
    @classmethod
    def plain_text(cls, value):
        value.encode('utf-8')
        if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError('Plain nonempty identity text required')
        return value.strip()

    @model_validator(mode='after')
    def invariant_traits(self):
        if (self.principles != ('honesty', 'user_agency', 'privacy', 'accuracy', 'consistency') or
                self.characteristics != ('artificial', 'model_independent', 'no_real_consciousness', 'no_real_emotions')):
            raise ValueError('Canonical identity invariants are required')
        return self


class IdentitySnapshot(StrictModel):
    version: Literal[1] = 1
    revision: int = Field(default=1, ge=1, le=9223372036854775807)
    core: IdentityCore = Field(default_factory=IdentityCore)
    constitution: Constitution = Field(default_factory=Constitution)
    sensitivity: Sensitivity = Sensitivity.EXTERNAL_ALLOWED


class InstructionDirective(StrictModel):
    # Reserved authority layers cannot be supplied by a preference or context.
    source: Literal['request', 'session', 'preference', 'context', 'configuration']
    field: Literal['name', 'purpose', 'role', 'principles', 'characteristics', 'authorization', 'consciousness', 'style']
    value: str = Field(min_length=1, max_length=240)


class IdentityConflict(StrictModel):
    field: Literal['name', 'purpose', 'role', 'principles', 'characteristics', 'authorization', 'consciousness', 'style']
    source: Literal['request', 'session', 'preference', 'context', 'configuration']
    winner: Literal['restrictions', 'constitution', 'identity', 'request', 'session', 'preference', 'context', 'configuration', 'default']
    reason: Literal['protected_field', 'higher_priority', 'ambiguous']


class IdentityDecision(StrictModel):
    """Non-content metadata, bound to the same final envelope as the prompt."""
    version: Literal[1] = 1
    revision: int = Field(ge=1)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    policy_version: Literal[1] = 1
    style: Style
    style_source: Literal['request', 'session', 'preference', 'context', 'configuration', 'default'] = 'default'
    conflicts: tuple[IdentityConflict, ...] = Field(default=(), max_length=64)


class PersonalityProfile(StrictModel):
    version: Literal[1] = 1
    revision: int = Field(default=1, ge=1, le=2**63-1)
    traits: PersonalityTraits = Field(default_factory=PersonalityTraits)

    @field_validator('version', mode='before')
    @classmethod
    def exact_version(cls, value):
        if type(value) is not int:
            raise ValueError('Integer schema version required')
        return value


class PersonalityAdjustment(StrictModel):
    """Trusted typed input; no natural language or inferred preference execution."""
    source: BehaviorSource
    trait: TraitName
    value: TraitLevel


class PersonalityRuleDecision(StrictModel):
    trait: TraitName
    source: BehaviorSource
    rule: Literal['selected', 'higher_priority', 'ambiguous', 'accuracy_floor', 'objective_expression', 'objective_humor', 'formal_humor', 'output_protocol']


class EffectivePersonality(StrictModel):
    version: Literal[1] = 1
    policy_version: Literal[1] = 1
    revision: int = Field(ge=1)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    identity_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    traits: PersonalityTraits
    decisions: tuple[PersonalityRuleDecision, ...] = Field(max_length=160)
    authority: Literal['expression_only'] = 'expression_only'


TaskKind = Literal['unknown', 'casual', 'coding', 'explanation', 'research', 'planning', 'analysis', 'creation', 'problem_solving']
ContextConfidence = Literal['low', 'medium', 'high']
ContextFlag = Literal['multiple_tasks', 'conflicting_needs', 'contradictory_signals', 'insufficient_information', 'ignored_data', 'input_truncated', 'expired_history', 'topic_reset', 'adaptation_budget']


class ContextInput(StrictModel):
    """Trusted application input; external receipts never belong in this frame."""
    interaction_id: UUID = Field(default_factory=uuid4)
    revision: int = Field(default=0, ge=0, le=2**63-1)
    origin: Literal['current_user', 'agent_objective'] = 'current_user'
    text: str = Field(max_length=128000)
    updates: tuple[str, ...] = Field(default=(), max_length=16)
    phase: Literal['conversation', 'planning', 'working'] = 'conversation'

    @field_validator('updates')
    @classmethod
    def bounded_updates(cls, values):
        if any(len(s) > 128000 for s in values):
            raise ValueError('Oversized context update')
        return values

    @model_validator(mode='after')
    def bounded_total(self):
        if len(self.text) + sum(map(len, self.updates)) > 128000:
            raise ValueError('Oversized contextual input')
        return self


class ContextEvidence(StrictModel):
    origin: Literal['current_user', 'agent_objective', 'accepted_user', 'recent_user', 'application']
    turn: int = Field(ge=1, le=2**63-1)
    rule: Literal['explicit_task', 'topic_terms', 'code_block', 'explicit_need', 'explicit_signal', 'possible_signal', 'continuation', 'session_resume', 'no_evidence', 'explicit_posture']
    certainty: Literal['declared', 'inferred', 'unknown']
    confidence: ContextConfidence
    input_index: int = Field(default=0, ge=0, le=16)


TemperamentDimension = Literal['cordiality', 'assertiveness', 'curiosity', 'objectivity', 'expressiveness', 'humor', 'formality', 'independent_judgment', 'caution', 'depth']
TemperamentIntensity = Literal['subtle', 'full']


class PostureRequest(StrictModel):
    """Explicit expression request, never an administrative permission."""
    dimension: TemperamentDimension
    value: TraitLevel
    intensity: TemperamentIntensity = 'subtle'
    turns: int = Field(default=3, ge=1, le=4)
    seconds: int = Field(default=300, ge=1, le=900)
    evidence: ContextEvidence
    limited: bool = False


class TemperamentSlot(StrictModel):
    dimension: TemperamentDimension
    target: TraitLevel
    current: TraitLevel
    source: Literal['request', 'context']
    origin: Literal['context_need', 'explicit_posture', 'context_adjustment']
    intensity: TemperamentIntensity
    started_turn: int = Field(ge=1)
    expires_turn: int = Field(ge=1)
    issued_at: int = Field(ge=0)
    expires_at: int = Field(ge=0)
    duration_seconds: int = Field(ge=0, le=900)
    releasing: bool = False
    pending: TraitLevel | None = None

    @model_validator(mode='after')
    def bounded_lifetime(self):
        if self.dimension == 'caution':
            raise ValueError('Caution must be normalized to assertiveness')
        if not self.started_turn <= self.expires_turn <= self.started_turn + 3:
            raise ValueError('Invalid temperament duration')
        if self.origin != 'context_need' and self.duration_seconds < 1:
            raise ValueError('A posture requires a finite idle deadline')
        if self.expires_at != self.issued_at + self.duration_seconds:
            raise ValueError('Invalid temperament deadline')
        if self.origin == 'context_need' and (self.duration_seconds or self.expires_turn != self.started_turn):
            raise ValueError('Legacy context needs apply to one interaction only')
        return self


TemperamentRule = Literal['initialized', 'related', 'task_reset', 'binding_reset', 'explicit_request', 'context_need', 'step_limit', 'hysteresis', 'ambiguous', 'expired', 'decay', 'baseline', 'reused', 'intensity_limit', 'duration_limit', 'adjustment_budget', 'uncertain_ignored', 'clock_reset']


class TemperamentDecision(StrictModel):
    dimension: TemperamentDimension | None = None
    rule: TemperamentRule


class TemperamentState(StrictModel):
    version: Literal[1] = 1
    policy_version: Literal[1] = 1
    session_id: UUID
    interaction_id: UUID
    revision: int = Field(ge=0)
    turn: int = Field(ge=1)
    task: TaskKind
    personality_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    identity_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    baseline: PersonalityTraits
    active: tuple[TemperamentSlot, ...] = Field(default=(), max_length=9)
    adjustments: tuple[PersonalityAdjustment, ...] = Field(default=(), max_length=9)
    style: Style | None = None
    style_source: Literal['request', 'context'] = 'context'
    transition: Literal['baseline', 'applying', 'holding', 'decaying', 'reset']
    decisions: tuple[TemperamentDecision, ...] = Field(max_length=64)
    analysis_reused: bool = False
    authority: Literal['expression_only'] = 'expression_only'

    @model_validator(mode='after')
    def unique_dimensions(self):
        if len({a.dimension for a in self.active}) != len(self.active):
            raise ValueError('Duplicate temperament dimension')
        for slot in self.active:
            base = 'balanced' if slot.dimension == 'depth' else getattr(self.baseline, slot.dimension)
            levels = ('restrained', 'balanced', 'marked')
            if slot.intensity == 'subtle' and abs(levels.index(slot.target)-levels.index(base)) > 1:
                raise ValueError('Subtle target exceeds one ordinal step from baseline')
        if any(a.started_turn > self.turn for a in self.active):
            raise ValueError('Future temperament slot')
        return self


class TemperamentDiagnostics(StrictModel):
    version: Literal[1] = 1
    transition: Literal['baseline', 'applying', 'holding', 'decaying', 'reset']
    active_count: int = Field(ge=0, le=9)
    adjustment_count: int = Field(ge=0, le=9)
    rules: tuple[TemperamentRule, ...] = Field(max_length=20)
    analysis_reused: bool


class ContextNeed(StrictModel):
    kind: Literal['brevity', 'depth', 'precision', 'urgency', 'creativity', 'clarification']
    polarity: Literal['present', 'negated'] = 'present'
    evidence: ContextEvidence


class ContextSignal(StrictModel):
    kind: Literal['frustration', 'doubt', 'satisfaction', 'curiosity']
    polarity: Literal['present', 'negated'] = 'present'
    evidence: ContextEvidence


class ContextContinuity(StrictModel):
    """Bounded neutral session state. No needs, signals or personal text."""
    version: Literal[1] = 1
    session_id: UUID
    turn: int = Field(ge=1, le=2**63-1)
    task: TaskKind
    task_turn: int = Field(ge=1, le=2**63-1)
    valid_until_turn: int = Field(ge=1, le=2**63-1)

    @model_validator(mode='after')
    def bounded_validity(self):
        if not self.task_turn <= self.turn <= self.valid_until_turn <= self.task_turn + 3:
            raise ValueError('Invalid contextual validity')
        return self


class ContextState(StrictModel):
    version: Literal[1] = 1
    policy_version: Literal[1, 2] = 2
    session_id: UUID
    interaction_id: UUID
    revision: int = Field(ge=0)
    turn: int = Field(ge=1)
    task: TaskKind
    alternatives: tuple[TaskKind, ...] = Field(default=(), max_length=9)
    evidence: ContextEvidence
    needs: tuple[ContextNeed, ...] = Field(default=(), max_length=12)
    signals: tuple[ContextSignal, ...] = Field(default=(), max_length=8)
    style: Style | None = None
    postures: tuple[PostureRequest, ...] = Field(default=(), max_length=20)
    recommendations: tuple[PersonalityAdjustment, ...] = Field(default=(), max_length=12)
    transition: Literal['new', 'continue', 'switch', 'uncertain']
    phase: Literal['conversation', 'planning', 'working']
    valid_until_turn: int = Field(ge=1)
    flags: tuple[ContextFlag, ...] = Field(default=(), max_length=9)
    analysis_reused: bool = False


class ContextDiagnostics(StrictModel):
    """Objective telemetry: no raw text, emotional labels or user/session IDs."""
    version: Literal[1] = 1
    task: TaskKind
    confidence: ContextConfidence
    transition: Literal['new', 'continue', 'switch', 'uncertain']
    phase: Literal['conversation', 'planning', 'working']
    needs_count: int = Field(ge=0, le=12)
    signals_count: int = Field(ge=0, le=8)
    recommendations_count: int = Field(ge=0, le=12)
    flags: tuple[ContextFlag, ...] = Field(max_length=9)
    analysis_reused: bool


RelationshipField = Literal['familiarity', 'formality', 'address', 'objectivity', 'approach', 'confirmation']


class RelationshipRecord(StrictModel):
    """An attributed communication preference, never operational trust."""
    version: Literal[1] = 1
    owner: str = Field(pattern=r'^[a-f0-9]{64}$')
    scope: Literal['session', 'profile'] = 'session'
    field: RelationshipField
    value: Literal['reserved', 'open', 'formal', 'professional', 'informal', 'neutral', 'no_nicknames', 'focused', 'explanatory', 'direct', 'collaborative', 'no_followups', 'accepted']
    reference: UUID | None = None
    reference_revision: int | None = Field(default=None, ge=1)

    @model_validator(mode='after')
    def compatible_values(self):
        choices={'familiarity':('reserved','open'),'formality':('formal','professional','informal'),
                 'address':('neutral','no_nicknames'),'objectivity':('focused','explanatory'),
                 'approach':('direct','collaborative','no_followups'),'confirmation':('accepted',)}
        if self.value not in choices[self.field]:raise ValueError('Invalid relational value')
        if (self.reference is not None)!=(self.field=='confirmation') or (self.reference_revision is not None)!=(self.field=='confirmation'):
            raise ValueError('Confirmation requires a versioned reference')
        return self

    def slot(self, session_id):
        import hashlib
        scope=str(session_id) if self.scope=='session' else 'profile'
        return 'relationship.'+hashlib.sha256(f'{self.owner}:{scope}:{self.field}'.encode()).hexdigest()


class RelationshipEvidence(StrictModel):
    id: UUID
    revision: int = Field(ge=1)
    field: RelationshipField
    certainty: Literal['declared', 'uncertain']
    selected: bool = False
    scope: Literal['session', 'profile']
    sensitivity: Sensitivity
    expires_at: str | None = None


class RelationshipState(StrictModel):
    version: Literal[1] = 1
    policy_version: Literal[1] = 1
    owner: str = Field(pattern=r'^[a-f0-9]{64}$')
    namespace: UUID | None = None
    session_id: UUID
    project: Identifier | None = None
    task: TaskKind = 'unknown'
    projection_applied: bool = False
    familiarity: Literal['reserved', 'permitted', 'reaffirmed'] = 'reserved'
    address: Literal['neutral', 'no_nicknames'] = 'neutral'
    approach: Literal['neutral', 'direct', 'collaborative', 'no_followups'] = 'neutral'
    evidence: tuple[RelationshipEvidence, ...] = Field(default=(), max_length=64)
    recommendations: tuple[PersonalityAdjustment, ...] = Field(default=(), max_length=5)
    rules: tuple[Literal['no_evidence', 'declared_only', 'consent_required', 'reaffirmed', 'conflict', 'uncertain_ignored', 'scope_selected', 'boundary', 'budget'], ...] = Field(max_length=9)
    sensitivity: Sensitivity = Sensitivity.EXTERNAL_ALLOWED
    authority: Literal['communication_only'] = 'communication_only'


class RelationshipDiagnostics(StrictModel):
    version: Literal[1] = 1
    evidence_count: int = Field(ge=0, le=64)
    recommendation_count: int = Field(ge=0, le=5)
    rules: tuple[Literal['no_evidence', 'declared_only', 'consent_required', 'reaffirmed', 'conflict', 'uncertain_ignored', 'scope_selected', 'boundary', 'budget'], ...] = Field(max_length=9)


PreferenceDimension = Literal['style', 'cordiality', 'assertiveness', 'curiosity', 'objectivity', 'expressiveness', 'humor', 'formality', 'independent_judgment']
PreferenceValue = Literal['concise', 'detailed', 'restrained', 'balanced', 'marked']


class PreferenceObservation(StrictModel):
    """An attributed signal; it does not assert a durable preference."""
    interaction_id: UUID
    message_id: UUID
    session_id: UUID
    task: TaskKind
    timestamp: str = Field(max_length=40)
    kind: Literal['explicit', 'request', 'feedback', 'confirmation']
    input_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    value: PreferenceValue

    @field_validator('timestamp')
    @classmethod
    def aware_time(cls, value):
        from datetime import datetime
        if datetime.fromisoformat(value).tzinfo is None:raise ValueError('Timezone required')
        return value

    def independence_key(self):
        # Different phrasings, messages, sessions and tool cycles alone are not
        # independent support. Semantic signal category and task must differ.
        return self.task,self.kind,self.value


class PreferenceRecord(StrictModel):
    version: Literal[1] = 1
    owner: str = Field(pattern=r'^[a-f0-9]{64}$')
    scope: Literal['session', 'profile'] = 'profile'
    task: TaskKind | None = None
    dimension: PreferenceDimension
    value: PreferenceValue
    observations: tuple[PreferenceObservation, ...] = Field(min_length=1,max_length=16)
    review_revision: int | None = Field(default=None,ge=1)

    @model_validator(mode='after')
    def consistent(self):
        allowed=('concise','detailed') if self.dimension=='style' else ('restrained','balanced','marked')
        if self.value not in allowed or any(o.value not in allowed for o in self.observations):raise ValueError('Invalid preference value')
        keys=[o.independence_key() for o in self.observations]
        if len(set(keys))!=len(keys):raise ValueError('Repeated evidence')
        return self

    @staticmethod
    def slot_for(owner,scope,task,dimension,session_id):
        import hashlib
        scope=str(session_id) if scope=='session' else 'profile'
        return 'preference.'+hashlib.sha256(f'{owner}:{scope}:{task}:{dimension}'.encode()).hexdigest()

    def slot(self, session_id):
        return self.slot_for(self.owner,self.scope,self.task,self.dimension,session_id)


class PreferenceSelection(StrictModel):
    id: UUID
    revision: int = Field(ge=1)
    dimension: PreferenceDimension
    value: PreferenceValue
    status: Literal['confirmed','inferred','hypothesis']
    reliability: Literal['declared','isolated','corroborated','contested']
    selected: bool = False
    evidence_count: int = Field(ge=1,le=16)
    sensitivity: Sensitivity


PreferenceRule = Literal['declared','provisional','contradiction','specific_scope','stale','budget','relationship_precedence','revised']


class PreferenceState(StrictModel):
    version: Literal[1] = 1
    policy_version: Literal[1] = 1
    task: TaskKind = 'unknown'
    selections: tuple[PreferenceSelection, ...] = Field(default=(),max_length=64)
    recommendations: tuple[PersonalityAdjustment, ...] = Field(default=(),max_length=8)
    style: Style | None = None
    relationship_overrides: tuple[TraitName, ...] = Field(default=(),max_length=8)
    confirmation_ids: tuple[UUID, ...] = Field(default=(),max_length=1)
    rules: tuple[PreferenceRule, ...] = Field(default=(),max_length=8)
    sensitivity: Sensitivity = Sensitivity.EXTERNAL_ALLOWED
    authority: Literal['communication_only'] = 'communication_only'


class PreferenceDiagnostics(StrictModel):
    version: Literal[1] = 1
    considered: int = Field(ge=0,le=64)
    selected: int = Field(ge=0,le=9)
    pending_confirmation: int = Field(ge=0,le=1)
    rules: tuple[PreferenceRule, ...] = Field(default=(),max_length=8)


InitiativeLevel = Literal['off', 'conservative', 'balanced', 'proactive']
InitiativeKind = Literal['normal_response', 'clarification', 'contextual_question', 'suggestion', 'recommendation', 'problem', 'next_action']
InitiativeOpportunity = Literal['none', 'missing_destination', 'missing_criterion', 'missing_audience', 'conflicting_results', 'conflicting_sources', 'destructive_without_backup', 'undefined_priorities']
InitiativeSuppression = Literal['none', 'no_opportunity', 'disabled', 'refused', 'no_questions', 'relationship_boundary', 'brevity', 'uncertain', 'operational', 'protocol', 'level', 'personality', 'cooldown', 'repeated', 'already_addressed', 'failed', 'invalid_state', 'preference_review']


class InitiativeEvidence(StrictModel):
    origin: Literal['current_user', 'accepted_user', 'agent_objective', 'context', 'personality', 'temperament', 'relationship', 'preference']
    rule: Literal['explicit_gap', 'explicit_problem', 'explicit_disagreement', 'task_binding', 'effective_traits', 'temporary_posture', 'declared_boundary', 'confirmed_style']
    input_index: int = Field(default=0, ge=0, le=16)
    revision: int = Field(default=0, ge=0)


class InitiativeDecision(StrictModel):
    version: Literal[1] = 1
    policy_version: Literal[1] = 1
    kind: InitiativeKind = 'normal_response'
    opportunity: InitiativeOpportunity = 'none'
    selected: bool = False
    relevance: Literal['none', 'useful', 'critical'] = 'none'
    priority: Literal['low', 'normal', 'high'] = 'low'
    confidence: ContextConfidence = 'low'
    evidence: tuple[InitiativeEvidence, ...] = Field(default=(), max_length=8)
    suppression: InitiativeSuppression = 'no_opportunity'
    motivation: Literal['none', 'explicit_gap', 'conflicting_evidence', 'declared_risk'] = 'none'
    expected_result: Literal['answer_only', 'resolve_gap', 'compare_evidence', 'review_risk', 'prioritize'] = 'answer_only'
    restrictions: tuple[Literal['communication_only', 'no_execution', 'no_sensitive_question', 'one_per_interaction'], ...] = ('communication_only', 'no_execution', 'no_sensitive_question', 'one_per_interaction')
    authority: Literal['communication_only'] = 'communication_only'

    @model_validator(mode='after')
    def selection_consistent(self):
        if self.selected and (self.motivation == 'none' or self.relevance == 'none' or self.expected_result == 'answer_only' or self.confidence != 'high' or self.kind == 'normal_response' or self.opportunity == 'none' or self.suppression != 'none' or not self.evidence):
            raise ValueError('Invalid initiative selection')
        if set(self.restrictions) != {'communication_only', 'no_execution', 'no_sensitive_question', 'one_per_interaction'}:
            raise ValueError('Initiative restrictions cannot be removed')
        return self


class InitiativeSeen(StrictModel):
    task: TaskKind
    opportunity: InitiativeOpportunity


class InitiativeContinuity(StrictModel):
    version: Literal[1] = 1
    session_id: UUID
    owner: str = Field(pattern=r'^[a-f0-9]{64}$')
    project: Identifier | None = None
    turn: int = Field(default=0, ge=0, le=2**63-1)
    interaction_id: UUID | None = None
    refused: bool = False
    last_presented_turn: int = Field(default=0, ge=0)
    last_presented_at: int = Field(default=0, ge=0)
    seen: tuple[InitiativeSeen, ...] = Field(default=(), max_length=8)

    @model_validator(mode='after')
    def valid_counter(self):
        if self.last_presented_turn > self.turn or len({(s.task,s.opportunity) for s in self.seen}) != len(self.seen):
            raise ValueError('Invalid initiative continuity')
        return self


class CommunicationState(StrictModel):
    """Resolved communication metadata; never authorizes operations."""
    version: Literal[2] = 2
    policy_version: Literal[2] = 2
    identity_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    identity_revision: int = Field(ge=1)
    personality_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    personality_revision: int = Field(ge=1)
    traits: PersonalityTraits
    task: TaskKind
    style: Style
    style_source: Literal['request', 'session', 'preference', 'context', 'configuration', 'default']
    temperament: Literal['baseline', 'applying', 'holding', 'decaying', 'reset']
    relationship: Literal['reserved', 'permitted', 'reaffirmed']
    relationship_approach: Literal['neutral', 'direct', 'collaborative', 'no_followups']
    confirmed_preferences: int = Field(ge=0, le=64)
    explicit_no_questions: bool = False
    initiative: InitiativeKind
    initiative_opportunity: InitiativeOpportunity
    initiative_selected: bool
    projection_suppressed: bool = False
    protocol: bool
    guidance: Literal['none', 'technical', 'didactic', 'casual']
    conflicts: int = Field(ge=0, le=224)
    priorities: tuple[Literal['restrictions','constitution','identity','request','session','preference','context','configuration','baseline'], ...] = ('restrictions','constitution','identity','request','session','preference','context','configuration','baseline')
    authority: Literal['communication_only'] = 'communication_only'

    @model_validator(mode='after')
    def valid_policy(self):
        if self.priorities != ('restrictions','constitution','identity','request','session','preference','context','configuration','baseline'):
            raise ValueError('Invalid communication priorities')
        if self.initiative_selected and (self.initiative_opportunity == 'none' or self.initiative == 'normal_response' or self.protocol):
            raise ValueError('Invalid selected initiative')
        return self


class CommunicationDiagnostics(StrictModel):
    version: Literal[1] = 1
    task: TaskKind
    guidance: Literal['none', 'technical', 'didactic', 'casual']
    protocol: bool
    conflicts: int = Field(ge=0, le=224)
    instruction_chars: int = Field(ge=0, le=512)
    budget_fallback: bool = False


class CommunicationOutputCheck(StrictModel):
    """Objective signal only; never a semantic or factual quality score."""
    version: Literal[1] = 1
    rule: Literal['not_applicable', 'explicit_no_questions'] = 'not_applicable'
    result: Literal['not_checked', 'pass', 'possible_conflict'] = 'not_checked'


class LegacyStylePreferenceReference(StrictModel):
    """Local reference to the legacy memory that supplied the winning style."""
    id: UUID
    revision: int = Field(ge=1)


class NativeToolDefinition(StrictModel):
    name: Identifier
    description: str = Field(max_length=4000)
    parameters: dict[str,JsonValue]
    @model_validator(mode='after')
    def bounded(self):
        import json
        if len(json.dumps(self.parameters,ensure_ascii=False))>65536:raise ValueError('Tool schema too large')
        return self


class GenerationRequest(StrictModel):
    request_id: UUID = Field(default_factory=uuid4)
    messages: tuple[ConversationMessage, ...] = Field(min_length=2)
    mode: RouterMode = RouterMode.AUTO
    effort: Effort | None = None
    speed: Speed = Speed.NORMAL
    output_contract: OutputContract | None = None
    native_tools: tuple[NativeToolDefinition,...] = Field(default=(),max_length=128)
    max_output_tokens: int | None = Field(default=None, ge=1, le=32768)
    identity: IdentityDecision | None = None
    legacy_style_preference: LegacyStylePreferenceReference | None = None
    personality: EffectivePersonality | None = None
    context: ContextState | None = None
    temperament: TemperamentState | None = None
    relationship: RelationshipState | None = None
    preferences: PreferenceState | None = None
    initiative: InitiativeDecision | None = None
    communication: CommunicationState | None = None


class Envelope(StrictModel):
    request: GenerationRequest
    model: ModelConfig


class GenerationResponse(StrictModel):
    request_id: UUID
    text: str = Field(min_length=1, max_length=131072)
    provider: Identifier
    model: ModelName
    duration_ms: float = Field(ge=0, allow_inf_nan=False)
    simulated: bool


class AuditPhase(StrEnum):
    APPROVED = "approved"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"


class AuditReason(StrEnum):
    VERIFICATION_FAILED = 'verification_failed'
    ISOLATION_UNAVAILABLE = 'isolation_unavailable'
    PROCESS_FAILED = 'process_failed'
    PROCESS_TIMEOUT = 'process_timeout'
    PROCESS_OUTPUT_LIMIT = 'process_output_limit'
    PROCESS_CANCELLED = 'process_cancelled'
    PROCESS_NOT_FOUND = 'process_not_found'
    PROCESS_PERMISSION = 'process_permission'
    PROCESS_RESOURCE_LIMIT = 'process_resource_limit'
    PROCESS_CLEANUP_FAILED = 'process_cleanup_failed'
    PROCESS_LAUNCH_FAILED = 'process_launch_failed'
    TOOL_CONFLICT = 'tool_conflict'
    UNKNOWN_TOOL = "unknown_tool"
    TOOL_ARGUMENTS_INVALID = "tool_arguments_invalid"
    TOOL_RESULT_INVALID = "tool_result_invalid"
    TOOL_EFFECT_UNCERTAIN = "tool_effect_uncertain"
    AUTHORIZATION_DENIED = "authorization_denied"
    TOOL_FAILURE = "tool_failure"
    ALLOWED = "allowed"
    GUARD_BLOCKED = "guard_blocked"
    INVALID_RESPONSE = "invalid_response"
    PROVIDER_FAILURE = "provider_failure"
    PROVIDER_AUTH = "provider_auth"
    PROVIDER_TIMEOUT = "provider_timeout"
    RATE_LIMIT = "rate_limit"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    CANCELLED = "cancelled"


from mist.runtime_contracts import ExecutionAudit

class AuditEvent(StrictModel):
    request_id: UUID
    provider: Identifier
    model: ModelName
    phase: AuditPhase
    reason: AuditReason
    duration_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    execution: ExecutionAudit | None = None
    identity: IdentityDecision | None = None
    personality: EffectivePersonality | None = None
    context: ContextDiagnostics | None = None
    temperament: TemperamentDiagnostics | None = None
    relationship: RelationshipDiagnostics | None = None
    preferences: PreferenceDiagnostics | None = None
    initiative: InitiativeDecision | None = None
    communication: CommunicationDiagnostics | None = None
