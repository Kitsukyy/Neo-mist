"""Versioned terminal contracts over Console; no UI/runtime dependencies."""
from dataclasses import asdict, dataclass, field, replace
import json
from uuid import uuid4
from mist.console import Console
from mist.terminal_context import CONTEXT_EVENTS
from mist.execution import Execution
from mist.errors import MistError, ErrorCode
from mist.files import FileReadError

# Public presentation events only. Private model deliberation and internal
# context/cognitive payloads never form part of the terminal wire protocol.
PUBLIC_EVENTS = frozenset(('delta', 'draft', 'replace', 'segment_end', 'notice',
    'tool', 'tool_result', 'tool_call', 'tool_failed', 'tool_outcome', 'process_event',
    'agent_event', 'verification_event', 'diff', 'files', 'file', 'changes',
    'agent_list', 'agent_report', 'run_details', 'transcript', 'complete', 'generation')) | CONTEXT_EVENTS

@dataclass(frozen=True)
class TerminalCommand:
    text: str
    request_id: str = field(default_factory=lambda: str(uuid4()))
    literal: bool = False

@dataclass(frozen=True)
class TerminalEvent:
    request_id: str
    session: str
    sequence: int
    kind: str
    data: object
    version: int = 1

    def to_dict(self):
        return asdict(self)

@dataclass(frozen=True)
class TerminalResult:
    request_id: str
    session: str
    status: str
    text: str
    model: str | None = None
    error: dict | None = None
    exit_code: int = 0
    version: int = 1
    data: object = None

    def to_dict(self):
        return asdict(self)

class TerminalApplication(Console):
    """The existing console service with an additive machine-facing contract.

    One owning thread, one Execution, existing permissions/session/Run Manager.
    TUI may retain dispatch's native events; CLI consumes execute's envelopes.
    """
    def execute(self, command, *, execution=None, observer=None):
        if isinstance(command, str): command = TerminalCommand(command)
        execution = execution or Execution()
        previous = execution.observer
        sequence = 0
        text = ''
        provisional=False
        agent_state=None
        segments = []
        notices = []
        model = None
        failures = []
        tool_outcomes = []
        def publish(kind, data):
            nonlocal sequence
            sequence += 1
            if observer:
                observer(TerminalEvent(command.request_id, str(self.app.session_id), sequence, kind, data))
        def observe(event):
            nonlocal text, model,provisional,agent_state
            if previous: previous(event)
            if event.kind == 'delta': text += event.text
            elif event.kind in ('replace', 'draft'):
                text = event.text
                provisional=event.kind=='draft'
            elif event.kind == 'segment_end':
                if text and not provisional: segments.append(text)
                text = '';provisional=False
            elif event.kind == 'complete': model = event.text
            elif event.kind in ('notice','files','file','changes','agent_list','agent_report','run_details','transcript'):
                notices.append(event.text)
            if event.kind=='agent_event':
                agent_state=json.loads(event.text)['state']
            if event.kind == 'tool_outcome':
                outcome=json.loads(event.text)
                tool_outcomes.append(outcome)
                if outcome.get('status') not in ('succeeded',):failures.append(outcome)
            if event.kind in PUBLIC_EVENTS: publish(event.kind, event.text)
        execution.observer = observe
        publish('started', {'command': command.text.split(' ',1)[0] if command.text.startswith('/') and not command.literal else 'ask'})
        try:
            if not command.text.strip(): raise MistError(ErrorCode.INVALID_INPUT)
            self.dispatch(command.text, execution,literal=command.literal)
            output = '\n\n'.join(segments + ([text] if text else [])) or '\n'.join(notices)
            if not command.literal and command.text.startswith('/tool ') and tool_outcomes:
                payload=tool_outcomes[-1].get('data')
                output=(payload.get('text') or json.dumps(payload,ensure_ascii=False)) if isinstance(payload,dict) else ''
            result = TerminalResult(command.request_id, str(self.app.session_id), 'completed', output, model)
            try:result=replace(result,data=json.loads(output))
            except (ValueError,TypeError):pass
            if failures and agent_state is None:
                denied=any((item.get('error') or {}).get('code')=='permission_denied' for item in failures)
                result=replace(result,status='failed',error={'code':'AUTHORIZATION_DENIED' if denied else 'TOOL_FAILURE',
                    'message':'Uma operação não foi autorizada.' if denied else 'Uma operação não foi concluída; confira os recibos.'},exit_code=3 if denied else 2)
            if agent_state and agent_state!='completed' and result.status=='completed':
                result=replace(result,status=agent_state,exit_code=(0 if agent_state=='paused' else 130 if agent_state=='cancelled' else 75 if agent_state in ('needs_input','exhausted','interrupted') else 2))
        except (MistError, FileReadError) as exc:
            code = exc.code.value if isinstance(exc, MistError) else 'FILE_ERROR'
            cancelled = code == 'CANCELLED'
            result = TerminalResult(command.request_id, str(self.app.session_id),
                'cancelled' if cancelled else 'failed', '\n\n'.join(segments + ([text] if text else [])),
                model, {'code':code,'message':str(exc)}, 130 if cancelled else 3 if code=='AUTHORIZATION_DENIED' else 2)
        except (ValueError,TypeError):
            result = TerminalResult(command.request_id,str(self.app.session_id),'failed','',model,
                {'code':'INVALID_INPUT','message':'Argumentos inválidos para este comando.'},2)
        except KeyboardInterrupt:
            execution.cancel()
            result = TerminalResult(command.request_id, str(self.app.session_id), 'cancelled', text,
                model, {'code':'CANCELLED','message':'Interação interrompida.'}, 130)
        finally:
            execution.observer = previous
        publish('result', result.to_dict())
        return result
