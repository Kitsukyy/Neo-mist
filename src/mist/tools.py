"""Workspace tools: capability scope, per-call authorization and atomic text edits."""
from dataclasses import dataclass
import json
from threading import RLock
from typing import Annotated
from pydantic import Field, ValidationError, field_validator
import os
from uuid import uuid4

from mist.errors import ErrorCode, MistError, ToolReceiptError
from mist.runtime_contracts import HostApproval
from mist.runtime_linux import IsolationUnavailable
from mist.execution import Execution
from mist.tool_contracts import (ToolModel, ToolRequest, ToolSpec, ToolRegistry,
                                 ToolPermission, ToolOutcome, ToolError)
from mist.files import LocalFiles, FileReadError, WorkspacePathMissing, MAX_BYTES, _parts, terminal_text

from mist.workspace import (CODE_EXTENSIONS, WorkspaceManager, WorkspaceConflict, AppliedChangeError)

WorkspaceFiles = WorkspaceManager  # Public compatibility name; one implementation.
AppliedEditError = AppliedChangeError


@dataclass(frozen=True)
class ToolCall:
    name: str
    path: str
    old: str = ''
    new: str = ''


class PathArguments(ToolModel):
    path: Annotated[str, Field(min_length=1, max_length=4096)]

    @field_validator('path')
    @classmethod
    def relative(cls, value):
        _parts(value)
        return value


class ListArguments(PathArguments):
    @field_validator('path')
    @classmethod
    def relative(cls, value):
        _parts(value, directory=True)
        return value


class EditArguments(PathArguments):
    old: Annotated[str, Field(min_length=1, max_length=MAX_BYTES)]
    new: Annotated[str, Field(max_length=MAX_BYTES)]
    expected_digest: Annotated[str, Field(pattern='^[0-9a-f]{64}$')] | None = None

    @field_validator('old', 'new')
    @classmethod
    def valid_text(cls, value):
        value.encode('utf-8')
        if '\x00' in value:
            raise ValueError('NUL is forbidden')
        return value


class ShareArguments(ToolModel):
    path: Annotated[str, Field(max_length=4096)]
    content: Annotated[str, Field(max_length=128000)]


class ReadData(ToolModel):
    text: str
    path: str
    encoding: str = 'utf-8'
    bytes: Annotated[int, Field(ge=0, le=MAX_BYTES)]
    truncated: bool = False
    digest: str = ''


class FileEntry(ToolModel):
    name: str
    kind: str


class ListData(ToolModel):
    text: str
    entries: list[FileEntry]
    truncated: bool


class EditData(ToolModel):
    text: str
    path: str
    diff: str
    durable: bool
    digest: str | None = None
    recovery_path: str | None = None


class ShareData(ToolModel):
    text: str
    approved: bool


@dataclass
class ToolContext:
    files: WorkspaceFiles
    execution: Execution
    request: ToolRequest
    spec: ToolSpec
    effect_state: str = 'none'
    data: dict | None = None
    effect_known: bool = False
    prepared: object = None
    result_recorded: bool = False
    failure_code: str | None = None
    terminal_status: str = 'failed'
    execution_audit: object = None
    registry: object = None
    system: object = None

    def applied(self, data=None):
        if self.spec.effects == 'none':
            raise ValueError('An effect-free tool cannot report an applied effect')
        self.effect_state = 'applied'
        self.effect_known = True
        self.data = data


def _read(arguments, context):
    snapshot = context.files.snapshot(arguments.path)
    return ReadData(text=snapshot.text, path=arguments.path, bytes=len(snapshot.content), digest=snapshot.digest,
                    encoding='utf-8-sig' if snapshot.content.startswith(b'\xef\xbb\xbf') else 'utf-8')


def _list(arguments, context):
    listing = context.files.list(arguments.path)
    return ListData(text='\n'.join(f'{kind}: {name}' for name, kind in listing.entries)
                    + ('\nLista limitada.' if listing.truncated else ''),
                    entries=[FileEntry(name=name, kind=kind) for name, kind in listing.entries],
                    truncated=listing.truncated)


def _edit(arguments, context):
    try:
        prepared = context.prepared or context.files.prepare('edit_file',arguments.path,old=arguments.old,new=arguments.new,
                                                              expected_digest=arguments.expected_digest)
        receipt = context.files.commit(prepared, context.execution)
    except AppliedEditError as exc:
        data = EditData(text=exc.data['text'], path=arguments.path, diff=exc.diff, durable=False,
                        digest=exc.data.get('digest'), recovery_path=exc.data.get('recovery_path'))
        context.applied(data.model_dump(mode='json'))
        raise
    except (FileReadError, MistError):
        context.effect_known = True  # These failures occur before replacement.
        raise
    data = EditData(text=receipt['text'], path=arguments.path, diff=receipt['diff'], durable=True,
                    digest=receipt['digest'])
    context.applied(data.model_dump(mode='json'))
    return data


def _share(arguments, context):
    # Authorization receipt only. The next generation still goes through Guard.
    return ShareData(text='Envio autorizado uma vez; nenhum envio foi feito por esta ferramenta.', approved=True)


def workspace_registry(*, browser=False):
    registry = ToolRegistry()
    registry.register(ToolSpec(name='read_file', description='Ler texto UTF-8 dentro da pasta autorizada.',
                               capability='read', parallel_safe=True), PathArguments, ReadData, _read)
    registry.register(ToolSpec(name='list_files', description='Listar arquivos e pastas com limites explícitos.',
                               capability='read', parallel_safe=True), ListArguments, ListData, _list)
    registry.register(ToolSpec(name='edit_file', description='Substituir um trecho único em um arquivo existente.',
                               capability='write', effects='workspace'), EditArguments, EditData, _edit,
                      prepare=lambda a,w: w.prepare('edit_file',a.path,old=a.old,new=a.new,expected_digest=a.expected_digest))
    registry.register(ToolSpec(name='share_context', description='Autorizar envio de um resultado local, sem transmitir dados.',
                               capability='share', agent_visible=False), ShareArguments, ShareData, _share)
    from mist.coding_tools import register_coding_tools
    register_coding_tools(registry)
    from mist.runtime_tools import register_runtime_tools
    register_runtime_tools(registry)
    from mist.verification import register_verification_tools
    register_verification_tools(registry)
    from mist.development_tools import register_development_tools
    register_development_tools(registry)
    from mist.package_tools import register_package_tools
    register_package_tools(registry)
    if browser:
        from mist.browser.tools import register_browser_tools
        register_browser_tools(registry)
    return registry


class AutonomyManager:
    """Default deny; read-only preauthorization applies only to explicit reads."""
    def __init__(self, approve, *, read_only=False, level=0, grants=(), broad_workspace=None, operation_budget=None):
        if type(level) is not int or level not in (0,1,2):raise ValueError('Invalid autonomy level')
        from mist.authorization import PolicyGrant
        self.approve = approve
        self.read_only = read_only
        self.level=level
        self.grants=tuple(PolicyGrant.model_validate_json(g.model_dump_json()) for g in grants)
        self.broad_workspace=broad_workspace
        self.last_decision=None
        self.operation_budget=operation_budget

    def require(self, call, execution):
        self.last_decision=None
        execution.check()
        if isinstance(call, ToolPermission):
            capability, effects = call.capability, call.effects
        elif isinstance(call, ToolCall):
            capabilities = {'read_file': 'read', 'list_files': 'read', 'edit_file': 'write', 'share_context': 'share'}
            capability = capabilities.get(call.name)
            if capability is None:
                raise MistError(ErrorCode.AUTHORIZATION_DENIED)
            effects = 'workspace' if capability == 'write' else 'none'
        else:
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        force_confirmation=self.operation_budget.reserve(call,capability) if self.operation_budget is not None else False
        if self.read_only:
            if capability == 'read' and effects == 'none' and not force_confirmation:
                if self.operation_budget is not None:self.operation_budget.check_deadline()
                return
            if capability != 'share':
                raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        from mist.authorization import PolicyGate
        policy=PolicyGate.evaluate(call,level=self.level,grants=self.grants,broad_workspace=self.broad_workspace)
        if force_confirmation:
            from mist.authorization import PolicyDecision
            policy=PolicyDecision(decision='ask',source='manual',reason='sensitive_operation_budget')
        self.last_decision=policy
        decision=True if policy.decision=='allow' and not force_confirmation else (self.approve(call,execution) if self.approve is not None else False)
        if isinstance(call,ToolPermission) and call.execution_mode=='host':
            if not isinstance(decision,HostApproval) or decision.call_id!=call.call_id:
                raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        elif decision is not True:
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        execution.check()
        if self.operation_budget is not None:self.operation_budget.check_deadline()


_MESSAGES = {
    'replay_blocked': 'Repetição bloqueada: há uma tentativa ou efeito confirmado nesta execução. Confira o histórico antes de iniciar outra tarefa.',
    'verification_failed': 'A verificação não comprovou os critérios registrados. Confira os resultados observados.',
    'isolation_unavailable': 'Isolamento indisponível; nenhum fallback para host foi realizado.',
    'process_failed': 'Processo encerrado com código diferente de zero; consulte o recibo.',
    'process_timeout': 'Prazo do processo atingido; consulte a confirmação de encerramento.',
    'process_output_limit': 'Limite de saída atingido; processo interrompido.',
    'process_cancelled': 'Processo cancelado; saída parcial e confirmação de encerramento preservadas.',
    'process_not_found': 'Executável não encontrado.', 'process_permission': 'Permissão de execução recusada.',
    'process_resource_limit': 'Limite de recursos atingido; consulte o recibo.',
    'process_cleanup_failed': 'Não foi possível confirmar o encerramento de todos os processos; novas execuções suspensas.',
    'process_launch_failed': 'O processo não pôde ser iniciado ou supervisionado com segurança.',
    'unknown_tool': 'Ferramenta não registrada.', 'invalid_arguments': 'Argumentos da ferramenta inválidos.',
    'invalid_result': 'A ferramenta retornou um resultado incompatível com seu schema.',
    'permission_denied': 'Operação não autorizada pela política ou pela permissão desta tarefa.',
    'cancelled': 'Operação cancelada.', 'file_error': 'Operação de arquivo inválida ou fora do escopo. Use caminhos relativos à raiz, sem .. ou itens ocultos; confira existência e nomes com list_files.',
    'file_not_found': 'Caminho não encontrado na raiz autorizada. Confira list_files e use path relativo à raiz, mesmo com outro cwd. Nenhum programa foi iniciado.',
    'environment_not_found': 'Ambiente virtual solicitado não existe. Crie-o com python_create_environment ou remova environment para usar a seleção automática; nenhum programa foi iniciado.',
    'dependency_cache_missing': 'Não encontrei wheels locais compatíveis em .mist-wheels; nada foi instalado. Continue com python_install_dependencies_online para buscar wheels do PyPI oficial e instalar na .venv após aprovação humana. Para dependências do sistema, use install_system_packages; a senha nunca é solicitada na conversa.',
    'conflict': 'Arquivo ou pasta mudou; confira a versão atual e solicite uma nova prévia.',
    'execution_failed': 'A ferramenta não concluiu a operação.', 'audit_failed': 'Auditoria indisponível; ferramentas suspensas.',
    'effect_uncertain': 'Alteração aplicada; não foi possível confirmar sua durabilidade. Revise o arquivo antes de repetir.',
}


class ToolSystem:
    def __init__(self, root, autonomy, *, audit, registry=None):
        self.files = WorkspaceFiles(str(root))
        self.autonomy, self.audit = autonomy, audit
        self.registry = registry if registry is not None else workspace_registry()
        self.registry.freeze()
        self.suspended = False
        self.closed = False
        self.changes = []
        self._lock = RLock()
        self._permission_lock = RLock()
        self._audit_lock = RLock()
        from queue import Queue
        self.application_events=Queue(maxsize=64)

    def discover(self, *, agent_only=False):
        return self.registry.discover(agent_only=agent_only)

    def extend_registry(self,registry):
        """Trusted capability opt-in without replacing the owner of live jobs."""
        with self._lock:
            if self.closed or self.suspended:raise MistError(ErrorCode.TOOL_FAILURE)
            for row in self.discover():
                if registry.get(row['name'])!=self.registry.get(row['name']):
                    raise ValueError('An extension must preserve existing tool contracts')
            registry.freeze();self.registry=registry

    def _record(self, request_id, name, phase, reason, execution_audit=None):
        from mist.schemas import AuditEvent
        try:
            with self._audit_lock:
                self.audit.record(AuditEvent(request_id=request_id, provider='workspace-tools',
                                             model=name, phase=phase, reason=reason, execution=execution_audit))
        except Exception:
            self.suspended = True
            raise MistError(ErrorCode.AUDIT_FAILURE) from None

    @staticmethod
    def _notify(execution, kind, text):
        try:
            execution.publish(kind, text)
        except Exception:
            # A display/observer failure must not erase applied effects or skip audit.
            pass

    def invoke(self, request, execution=None, *, agent_only=False):
        """Single pipeline for every registered tool; returns a safe structured outcome."""
        with self._lock:
            return self._invoke(request, execution or Execution(), agent_only=agent_only)

    def validate_parallel(self, requests, *, max_workers=4):
        """Trusted opt-in reads only; reject the whole batch before any handler."""
        if not 2 <= len(requests) <= max_workers <= 4:
            raise ValueError('Invalid parallel batch size')
        calls=[]
        for request in requests:
            call=ToolRequest.model_validate_json(request.model_dump_json())
            definition=self.registry.get(call.name)
            if (definition is None or not definition.spec.agent_visible or not definition.spec.parallel_safe
                    or definition.spec.capability!='read' or definition.spec.effects!='none' or definition.prepare):
                raise ValueError('Tool is not an independent parallel read')
            if call.tool_version is not None and call.tool_version!=definition.spec.version:
                raise ValueError('Tool version mismatch')
            definition.input_model.model_validate_json(json.dumps(call.arguments,ensure_ascii=False))
            calls.append(call)
        if len({c.call_id for c in calls})!=len(calls):raise ValueError('Duplicate call ID')
        return calls

    def invoke_parallel(self, requests, execution, *, max_workers=4):
        from concurrent.futures import ThreadPoolExecutor
        with self._lock:
            calls=self.validate_parallel(requests,max_workers=max_workers)
            # Keep writes/close/other batches out until every reader has joined.
            # Permissions and audit records are separately serialized; handlers
            # are trusted opt-in reads sharing the existing workspace service.
            with ThreadPoolExecutor(max_workers=len(calls),thread_name_prefix='mist-read') as pool:
                futures=[pool.submit(self._invoke,c,execution,agent_only=True) for c in calls]
                return [future.result() for future in futures]

    def _invoke(self, raw, execution, *, agent_only=False):
        from mist.schemas import AuditPhase, AuditReason
        call_id, name = uuid4(), 'invalid_tool'
        context = None
        definition = None
        reason, phase = AuditReason.TOOL_FAILURE, AuditPhase.FAILED
        code = None
        conflict_detail = None
        input_detail = None
        data = None
        stage = 'request'
        started = False
        tool_version = None
        error_fields = ()
        execution_audit = None
        result_validated = False
        try:
            # Copy nested data, revalidate even preconstructed model instances.
            if isinstance(raw, ToolRequest):
                raw = ToolRequest.model_validate(raw.model_dump(mode='python'), strict=True).model_dump(mode='json')
            request = ToolRequest.model_validate_json(json.dumps(raw, ensure_ascii=False, allow_nan=False))
            call_id, name = request.call_id, request.name
            if self.suspended:
                raise MistError(ErrorCode.AUDIT_FAILURE)
            if self.closed:
                raise RuntimeError('Tool system closed')
            definition = self.registry.get(name)
            if name.startswith('browser_'):
                from mist.browser.privacy import validate_arguments
                validate_arguments(request.arguments)
            if execution.journal is not None:execution.journal.plan(request, definition)
            if definition is None:
                code, phase, reason = 'unknown_tool', AuditPhase.BLOCKED, AuditReason.UNKNOWN_TOOL
            elif agent_only and not definition.spec.agent_visible:
                code, phase, reason = 'permission_denied', AuditPhase.BLOCKED, AuditReason.AUTHORIZATION_DENIED
            else:
                stage = 'arguments'
                tool_version = definition.spec.version
                if request.tool_version is not None and request.tool_version != tool_version:
                    raise ValueError('Tool version mismatch')
                arguments = definition.input_model.model_validate_json(
                    json.dumps(request.arguments, ensure_ascii=False, allow_nan=False))
                serialized = arguments.model_dump_json()
                request = ToolRequest.model_validate_json(request.model_copy(
                    update={'arguments': json.loads(serialized)}).model_dump_json())
                prepared = definition.prepare(arguments, self.files) if definition.prepare else None
                execution_audit=getattr(prepared,'audit',None)
                from mist.authorization import Authorizer, workspace_binding_sha256
                permission = ToolPermission(preview=prepared.preview if prepared else '', call_id=call_id, name=name, capability=definition.spec.capability,
                                            effects=definition.spec.effects, arguments_json=serialized, tool_version=tool_version,
                                            browser_mode=getattr(prepared,'browser_mode',None),
                                            execution_mode=getattr(prepared,'mode',None),
                                            workspace_sha256=workspace_binding_sha256(self.files))
                stage = 'permission'
                execution.check()
                with self._permission_lock:
                    if self.suspended:raise MistError(ErrorCode.AUDIT_FAILURE)
                    Authorizer(self.autonomy).require_tool(permission, execution)
                    if execution.journal is not None:
                        execution.journal.event('authorization',{'decision':'allowed','permission':permission.model_dump(mode='json'),
                            'policy':self.autonomy.last_decision.model_dump(mode='json') if getattr(self.autonomy,'last_decision',None) is not None else None})
                    self._record(call_id, name, AuditPhase.APPROVED, AuditReason.ALLOWED,execution_audit)
                # Execute the exact validated values that the permission described.
                arguments = definition.input_model.model_validate_json(serialized)
                context = ToolContext(self.files, execution, request, definition.spec, prepared=prepared,registry=self.registry,system=self)
                context.effect_known = True  # Handler has not been entered yet.
                execution.check()
                if execution.journal is not None:execution.journal.starting(request)
                stage, started = 'handler', True
                self._notify(execution, 'tool_call', json.dumps({'call_id':str(call_id),'name':name,
                    'arguments':json.loads(serialized),'tool_version':tool_version,
                    'verification':definition.spec.verification},ensure_ascii=False))
                self._notify(execution, 'tool', name + (' · ' + permission.path if permission.path else ''))
                execution.check()
                context.effect_known = definition.spec.effects == 'none'
                result = definition.handler(arguments, context)
                stage = 'output'
                try:
                    candidate = result.model_dump(mode='python') if isinstance(result, ToolModel) else result
                    validated = definition.output_model.model_validate(candidate, strict=True)
                    encoded = json.dumps(validated.model_dump(mode='json'), ensure_ascii=False, allow_nan=False)
                    if len(encoded.encode('utf-8')) > definition.spec.max_output_bytes:
                        raise ValueError('Tool output exceeds bound')
                    data = json.loads(encoded)
                    result_validated=True
                except (ValueError, TypeError, ValidationError):
                    code = 'invalid_result'
                    reason = AuditReason.TOOL_RESULT_INVALID
                if code is None:
                    if definition.spec.effects == 'none':
                        execution.check()
                    elif not context.result_recorded:
                        context.applied(data)
                    if context.failure_code:
                        code=context.failure_code
                        phase,reason=AuditPhase.FAILED,AuditReason(code)
                    else:
                        phase, reason = AuditPhase.COMPLETED, AuditReason.ALLOWED
        except IsolationUnavailable:
            code,phase,reason='isolation_unavailable',AuditPhase.BLOCKED,AuditReason.ISOLATION_UNAVAILABLE
        except (ValidationError, ValueError, TypeError, RecursionError) as exc:
            if stage in ('request', 'arguments'):
                code, phase, reason = 'invalid_arguments', AuditPhase.BLOCKED, AuditReason.TOOL_ARGUMENTS_INVALID
                if isinstance(exc, ValidationError):
                    declared = (set(ToolRequest.model_fields) if stage == 'request'
                                else set(definition.input_model.model_fields))
                    error_fields = tuple('.'.join(str(part) if isinstance(part, int) or part in declared
                                                  else '<field>' for part in item['loc'])[:120]
                                         for item in exc.errors(include_input=False, include_context=False)[:16])
            else:
                code = 'execution_failed'
        except AppliedEditError:
            code = 'effect_uncertain'
            reason = AuditReason.TOOL_EFFECT_UNCERTAIN
            data = context.data
        except WorkspaceConflict as exc:
            code, reason = 'conflict', AuditReason.TOOL_CONFLICT
            if stage == 'arguments':
                phase = AuditPhase.BLOCKED
                # Preparation errors contain bounded, internal diagnostics such
                # as a stale digest or a non-matching edit excerpt. They contain
                # no file contents, and let an agent distinguish a real race
                # from an invalid patch instead of blindly repeating it.
                conflict_detail = str(exc)[:240]
        except WorkspacePathMissing as exc:
            from mist.development import DevelopmentEnvironmentMissing,DependencyCacheMissing
            code=('dependency_cache_missing' if isinstance(exc,DependencyCacheMissing) else
                'environment_not_found' if isinstance(exc,DevelopmentEnvironmentMissing) else 'file_not_found')
        except FileReadError as exc:
            code = 'file_error'
            if stage == 'arguments':
                phase, reason = AuditPhase.BLOCKED, AuditReason.TOOL_ARGUMENTS_INVALID
                if name.startswith('python_'):
                    input_detail=terminal_text(str(exc),multiline=False)[:240]
        except MistError as exc:
            if exc.code is ErrorCode.AUDIT_FAILURE:
                code = 'audit_failed'
            elif exc.code is ErrorCode.CANCELLED:
                code, reason = 'cancelled', AuditReason.CANCELLED
            elif exc.code is ErrorCode.AUTHORIZATION_DENIED:
                code, phase, reason = 'permission_denied', AuditPhase.BLOCKED, AuditReason.AUTHORIZATION_DENIED
            elif exc.code is ErrorCode.TOOL_EFFECT_UNCERTAIN and stage=='request':
                code,phase,reason='replay_blocked',AuditPhase.BLOCKED,AuditReason.TOOL_EFFECT_UNCERTAIN
                proof=execution.journal.confirmed_replay(request,definition) if execution.journal is not None else None
                if proof is not None:data={'existing_operation':proof}
            else:
                code = 'execution_failed'
        except KeyboardInterrupt:
            code, reason = 'cancelled', AuditReason.CANCELLED
        except Exception:
            code = 'execution_failed'
        if self.suspended:
            code = 'audit_failed'
        effect = context.effect_state if context else 'none'
        if code and context and context.spec.effects != 'none' and not context.effect_known:
            effect = 'unknown'
        if context and context.data and isinstance(context.data.get('diff'), str) and context.data['diff']:
            diff = context.data['diff']
            self.changes.append(diff)
            self._notify(execution, 'diff', diff)
        if code != 'audit_failed':
            try:
                self._record(call_id, name, phase, reason,context.execution_audit if context and context.execution_audit else execution_audit)
            except MistError:
                code = 'audit_failed'
        if code:
            status = ('indeterminate' if effect != 'none' else 'denied' if phase is AuditPhase.BLOCKED
                      else 'cancelled' if code == 'cancelled' else 'failed')
            if context and context.result_recorded and result_validated and code==context.failure_code:
                status=context.terminal_status
            message=_MESSAGES[code]
            if code=='file_error' and input_detail:
                message=input_detail
                if name=='python_install_dependencies':
                    message+=" Use environment='.venv' como nome do ambiente e requirements=['pacote==versão']; não passe path. Se faltar wheel local, use python_install_dependencies_online com a mesma .venv e requisitos após aprovação humana."
                elif name=='python_create_environment':
                    message+=" Use environment='.venv' ou um nome .venv-...; não passe caminho de diretório."
            if code=='replay_blocked' and data and data.get('existing_operation'):
                message='A ação já tem recibo de sucesso nesta tarefa e não foi executada novamente. Prossiga para outro requisito ou inspecione o estado atual; o recibo histórico não comprova os arquivos atuais.'
                data['text']=message
            if code=='conflict' and conflict_detail:
                message=conflict_detail
            if code=='invalid_arguments' and definition is not None:
                message+=' Campos aceitos: '+', '.join(str(k)[:64] for k in list(definition.input_model.model_fields)[:32])+'. Consulte describe_tool para tipos e estruturas.'
                if 'cwd' in error_fields:message+=' Informe cwd explicitamente como caminho relativo, por exemplo . .'
                if name=='verify_python_project' and request.arguments.get('runner')=='pytest' and request.arguments.get('pattern','test*.py')!='test*.py':
                    message+=' pattern personalizado é exclusivo de unittest; pytest usa sua própria coleta. Para esta suíte unittest use runner="unittest" preservando pattern.'
                if name=='verify_python_project' and (not error_fields or 'path' in error_fields):
                    message+=' path deve ser um diretório, não o arquivo de teste.'
                if name=='python_create_environment' and 'interpreter' in error_fields:
                    message+=" interpreter aceita 'auto' (padrão) ou um caminho /usr/bin/python3[.versão]; não use somente python3."
                if name=='python_run' and 'env' in request.arguments:
                    message+=' Para janela gráfica use open_python_app(path=arquivo.py), com autorização de host. python_run é isolado; não aceita DISPLAY, XAUTHORITY, WAYLAND_DISPLAY ou XDG_RUNTIME_DIR.'
                if name in ('run_command','verify_cli') and 'environment' in request.arguments:
                    message+=' environment não é aceito aqui. Use python_run/verificadores Python para selecionar venv; env define variáveis, não nomes de ambientes.'
            outcome = ToolOutcome(call_id=call_id, name=name, status=status, data=data,
                                  error=ToolError(code=code, message=message, fields=error_fields,
                                      input_schema=definition.input_model.model_json_schema() if code=='invalid_arguments' and definition is not None and len(json.dumps(definition.input_model.model_json_schema()))<=12000 else None),
                                  effect_state=effect, tool_version=tool_version)
            if started:
                self._notify(execution, 'tool_failed', outcome.error.message)
        else:
            outcome = ToolOutcome(call_id=call_id, name=name, status='succeeded', data=data,
                                  effect_state=effect, tool_version=tool_version)
            self._notify(execution, 'tool_result', outcome.text + ('\n' + outcome.diff if outcome.diff else ''))
        if execution.journal is not None:execution.journal.outcome(outcome)
        self._notify(execution, 'tool_outcome', outcome.model_dump_json())
        return outcome

    def execute(self, call, execution, *, agent_only=False):
        """Adapter for legacy callers; all dispatch still passes through invoke()."""
        if isinstance(call, ToolCall):
            if call.name == 'edit_file':
                arguments = dict(path=call.path, old=call.old, new=call.new)
            elif call.name == 'share_context':
                arguments = dict(path=call.path, content=call.old)
            else:
                arguments = dict(path=call.path)
                if call.old or call.new:
                    arguments.update(old=call.old, new=call.new)
            raw = dict(name=call.name, arguments=arguments)
        else:
            raw = call
        outcome = self.invoke(raw, execution, agent_only=agent_only)
        if outcome.status == 'succeeded':
            return outcome
        code = outcome.error.code
        if outcome.status == 'indeterminate' and code != 'audit_failed':
            raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)
        if code in ('file_error', 'conflict', 'invalid_arguments') and isinstance(call, ToolCall):
            raise FileReadError(outcome.error.message)
        mapping = {'audit_failed': ErrorCode.AUDIT_FAILURE, 'cancelled': ErrorCode.CANCELLED,
                   'isolation_unavailable': ErrorCode.ISOLATION_UNAVAILABLE,
                   'conflict': ErrorCode.TOOL_CONFLICT,
                   'effect_uncertain': ErrorCode.TOOL_EFFECT_UNCERTAIN,
                   'replay_blocked': ErrorCode.TOOL_EFFECT_UNCERTAIN,
                   'unknown_tool': ErrorCode.AUTHORIZATION_DENIED, 'permission_denied': ErrorCode.AUTHORIZATION_DENIED}
        if code.startswith('process_') or code=='verification_failed':
            raise ToolReceiptError(ErrorCode.CANCELLED if code=='process_cancelled' else ErrorCode.PROCESS_FAILED,outcome)
        raise MistError(mapping.get(code, ErrorCode.TOOL_FAILURE))

    def authorize_share(self, path, content, execution):
        return self.execute(ToolRequest(name='share_context', arguments={'path': path, 'content': content}), execution)

    def close(self):
        browser=getattr(self.files,'_browser_runtime',None)
        if browser is not None:browser.close()
        runtime=getattr(self.files,'_execution_runtime',None)
        if runtime is not None:runtime.close()
        with self._lock:
            self.closed = True
            self.files.close()
