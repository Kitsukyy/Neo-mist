"""Agent lifecycle and conservative, provider-independent task budgets.

These are contracts for Orchestrator, not another execution/planning service.
Token reservations use UTF-8 bytes plus framing as a conservative estimate;
provider output token caps are also enforced. They are not billing telemetry.
"""
from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import json
from threading import RLock
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field
from mist.errors import ErrorCode, MistError
from mist.tool_contracts import ToolModel
from mist.verification_contracts import VerificationSummary


class AgentState(StrEnum):
    PREPARING='preparing'
    INFERRING='inferring'
    VALIDATING='validating'
    EXECUTING='executing'
    OBSERVING='observing'
    COMPLETED='completed'
    FAILED='failed'
    NEEDS_INPUT='needs_input'
    EXHAUSTED='exhausted'
    STALLED='stalled'
    CANCELLED='cancelled'
    PAUSED='paused'
    INTERRUPTED='interrupted'


TERMINAL=frozenset((AgentState.COMPLETED,AgentState.FAILED,AgentState.NEEDS_INPUT,
                    AgentState.EXHAUSTED,AgentState.STALLED,AgentState.CANCELLED,
                    AgentState.PAUSED,AgentState.INTERRUPTED))
TRANSITIONS={
    AgentState.PREPARING:{AgentState.INFERRING,AgentState.VALIDATING},
    AgentState.INFERRING:{AgentState.VALIDATING,AgentState.INFERRING},
    AgentState.VALIDATING:{AgentState.EXECUTING,AgentState.INFERRING},
    AgentState.EXECUTING:{AgentState.OBSERVING},
    AgentState.OBSERVING:{AgentState.INFERRING,AgentState.VALIDATING},
}


class AgentLimits(ToolModel):
    continuous: bool = Field(default=False,description='Continue while making progress; total cycles, calls, time, token reservations, tool failures and corrections do not stop the task. Explicit cancellation, permissions and no-progress checks still apply.')

    def reached(self,name,used):
        if self.continuous and name in ('max_cycles','max_model_calls','max_tool_calls','max_duration_seconds','max_tokens','max_tool_failures','max_corrections'):
            return False
        return used>=getattr(self,name)

    max_cycles: Annotated[int,Field(ge=1,le=64)] = 16
    max_model_calls: Annotated[int,Field(ge=1,le=64)] = 18
    max_tool_calls: Annotated[int,Field(ge=0,le=128)] = 32
    max_duration_seconds: Annotated[float,Field(ge=.1,le=1800)] = 300.0
    max_tokens: Annotated[int,Field(ge=1,le=2000000)] = 256000
    max_invalid_responses: Annotated[int,Field(ge=0,le=3)] = 1
    max_tool_failures: Annotated[int,Field(ge=1,le=16)] = 3
    max_repeated_outcomes: Annotated[int,Field(ge=2,le=8)] = 2
    max_parallel: Annotated[int,Field(ge=1,le=4)] = 4
    max_corrections: Annotated[int,Field(ge=0,le=8)] = 3
    max_unverified_completions: Annotated[int,Field(ge=0,le=3)] = 1


class AgentEvent(ToolModel):
    version: Literal[1] = 1
    run_id: UUID
    sequence: int
    state: AgentState
    kind: Literal['state','budget','observation'] = 'state'
    reason: str = ''
    cycles: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    reserved_tokens: int = 0
    elapsed_ms: float = 0
    call_ids: tuple[UUID,...] = ()
    model_request_ids: tuple[UUID,...] = ()


class AgentRun(ToolModel):
    version: Literal[1] = 1
    run_id: UUID
    session_id: UUID | None = None
    state: AgentState
    reason: str
    cycles: int
    model_calls: int
    tool_calls: int
    invalid_responses: int
    tool_failures: int
    reserved_tokens: int
    token_accounting: Literal['conservative_utf8_reservation'] = 'conservative_utf8_reservation'
    elapsed_ms: float
    transitions: tuple[AgentState,...]
    model_request_ids: tuple[UUID,...] = ()
    verification: VerificationSummary = Field(default_factory=VerificationSummary)

class AgentReceiptResponse(ToolModel):
    """Application completion from an existing receipt, without model inference."""
    text: str
    model: None = None
    source: Literal['ledger'] = 'ledger'


@dataclass
class AgentTask:
    limits: AgentLimits
    output_cap: int
    run_id: UUID = field(default_factory=uuid4)
    state: AgentState = AgentState.PREPARING
    reason: str = ''
    started: float = field(default_factory=monotonic)
    cycles: int = 0
    model_calls: int = 0
    tool_calls: int = 0
    invalid_responses: int = 0
    tool_failures: int = 0
    observed_network: bool = False
    observed_browser: bool = False
    observed_desktop: bool = False
    desktop_path: str | None = None
    desktop_source_manifest_sha256: str | None = None
    application_result_cursor: int = 0
    # Derived again from the owned journal; never restored as a checkpoint grant.
    completed_desktop_receipt: dict | None = None
    # Fresh read-only facts, deliberately not restored as a permission or proof.
    workspace_context: dict | None = None
    human_requests: tuple = ()
    reversible_defaults: str | None = None
    reserved_tokens: int = 0
    sequence: int = 0
    transitions: list = field(default_factory=lambda:[AgentState.PREPARING])
    repeated: dict = field(default_factory=dict)
    model_request_ids: list = field(default_factory=list)
    lock: RLock = field(default_factory=RLock)
    feedback: object = None
    session_id: UUID | None = None
    journal: object = None

    def transition(self,state,reason=''):
        with self.lock:
            if (self.state in TERMINAL or
                    state is AgentState.COMPLETED and self.state is not AgentState.VALIDATING or
                    state is AgentState.STALLED and self.state not in (AgentState.OBSERVING,AgentState.VALIDATING) or
                    state not in TERMINAL and state not in TRANSITIONS[self.state]):
                raise ValueError('Invalid agent transition')
            self.state=state;self.reason=reason;self.transitions.append(state)

    def reserve(self,envelope):
        """Called at the actual Gateway boundary, with the final complete context."""
        estimate=sum(len(m.content.encode('utf-8'))+16 for m in envelope.request.messages)+32
        estimate+=sum(len(tool.model_dump_json().encode('utf-8'))+128 for tool in envelope.request.native_tools)
        amount=estimate+self.output_cap
        with self.lock:
            if self.limits.reached('max_tokens',self.reserved_tokens+amount-1):
                self.reason='token_limit'
                raise MistError(ErrorCode.AGENT_LIMIT)
            self.reserved_tokens+=amount
            self.model_request_ids.append(envelope.request.request_id)
            if self.journal is not None:
                self.journal.event('budget',{'cycles':self.cycles,'model_calls':self.model_calls,
                    'tool_calls':self.tool_calls,'reserved_tokens':self.reserved_tokens,
                    'model_request_ids':[str(value) for value in self.model_request_ids]})
        request=envelope.request.model_copy(update={'max_output_tokens':self.output_cap})
        return envelope.model_copy(update={'request':request})

    def event(self,kind='state',call_ids=()):
        self.sequence+=1
        return AgentEvent(run_id=self.run_id,sequence=self.sequence,state=self.state,kind=kind,
            reason=self.reason,cycles=self.cycles,model_calls=self.model_calls,tool_calls=self.tool_calls,
            reserved_tokens=self.reserved_tokens,elapsed_ms=(monotonic()-self.started)*1000,call_ids=call_ids,
            model_request_ids=tuple(self.model_request_ids))

    def report(self):
        return AgentRun(run_id=self.run_id,session_id=self.session_id,state=self.state,reason=self.reason,cycles=self.cycles,
            model_calls=self.model_calls,tool_calls=self.tool_calls,invalid_responses=self.invalid_responses,
            tool_failures=self.tool_failures,reserved_tokens=self.reserved_tokens,
            elapsed_ms=(monotonic()-self.started)*1000,transitions=tuple(self.transitions),
            model_request_ids=tuple(self.model_request_ids),
            verification=self.feedback.summary() if self.feedback else VerificationSummary())

    def repeated_outcome(self,call,outcome,progress=None):
        # UUIDs, timings and process IDs convey no task progress.
        volatile={'run_id','call_id','duration_ms','cpu_usage_usec','pid','supervisor_pid','descendants_reaped'}
        def stable(value):
            if isinstance(value,dict):return {k:stable(v) for k,v in value.items() if k not in volatile}
            if isinstance(value,list):return [stable(v) for v in value]
            return value
        # Different malformed values can trigger the same schema rejection
        # forever (for example, repeatedly passing cwd to a tool that has no
        # cwd argument). Count that failure class against the unchanged
        # workspace, while allowing a corrected schema or real file change.
        error=getattr(outcome,'error',None)
        if error is not None and error.code=='invalid_arguments':
            signature=['schema_failure',progress,call.name,sorted(error.fields)]
            key='schema:'+hashlib.sha256(json.dumps(signature,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            self.repeated[key]=self.repeated.get(key,0)+1
            if self.repeated[key]>=self.limits.max_repeated_outcomes:return True
        material=[progress,call.name,call.arguments,outcome.status,
                  error.code if error else None,stable(outcome.data)]
        key=hashlib.sha256(json.dumps(material,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        self.repeated[key]=self.repeated.get(key,0)+1
        return self.repeated[key]>=(8 if self.limits.continuous else self.limits.max_repeated_outcomes)
