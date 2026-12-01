"""Execution tools: one authorization/audit pipeline, explicit host policy."""
from pydantic import Field,model_validator
from mist.errors import MistError
from mist.files import FileReadError
from mist.runtime_contracts import HostApproval, RunRequest, RunResult, RuntimeAvailability,ApplicationRunResult
from mist.tool_contracts import ToolModel,ToolSpec
from mist.workspace import WorkspaceConflict
from mist.development import ENV_NAME

class RuntimeStatusInput(ToolModel):pass

class GraphicalPythonInput(ToolModel):
    path: str = Field(min_length=4,max_length=4096,pattern=r'\.py$')
    environment: str | None = Field(default=None,pattern=ENV_NAME.pattern,description='Ambiente do projeto. Auto usa tool.mist.python-environment do pyproject.toml ou .venv.')
    background: bool | None = Field(default=None,description='Auto libera a conversa em uma sessão persistente da Mist e aguarda em comandos pontuais. false aguarda o encerramento. true exige uma sessão persistente; o processo continua supervisionado e fechar a Mist o encerra.')
    timeout_seconds: float | None = Field(default=None,ge=.1,le=3600,description='Padrão null: a aplicação permanece aberta até encerrar, cancelar ou fechar a Mist, sem prazo de duração/CPU acumulada. Só informe segundos para um pedido explícito de execução temporária; um prazo curto encerra a janela. Timeout não comprova ausência de display.')
    @model_validator(mode='after')
    def script(self):
        from mist.files import _parts
        try:_parts(self.path)
        except FileReadError:raise ValueError('Relative Python script required') from None
        if not self.path.endswith('.py'):raise ValueError('Python script required')
        return self

def prepare_graphical(arguments,workspace):
    import os
    from pathlib import Path
    workspace.snapshot(arguments.path)
    if arguments.background is True and not workspace.execution_runtime.background_enabled:
        raise ValueError('Execução acompanhada em segundo plano exige uma sessão persistente da aplicação.')
    if not os.environ.get('DISPLAY'):raise FileReadError('Desktop X11 indisponível; não é possível abrir janela gráfica.')
    environment,interpreter=workspace.development_environment.host_interpreter(arguments.environment)
    env={key:os.environ[key] for key in ('DISPLAY','XAUTHORITY') if os.environ.get(key)}
    env.update(SDL_AUDIODRIVER='dummy',SDL_RENDER_DRIVER='software',SDL_FRAMEBUFFER_ACCELERATION='0',SDL_VIDEODRIVER='x11',PYGAME_HIDE_SUPPORT_PROMPT='1')
    from dataclasses import replace
    import hashlib,json
    plan=workspace.execution_runtime.prepare(RunRequest(argv=[interpreter,'./'+arguments.path],cwd='.',
        timeout_seconds=arguments.timeout_seconds,cpu_seconds=None,output_policy='truncate',memory_mb=512,env=env),'host')
    entries,truncated=workspace.walk(depth=16,limit=200)
    if truncated:raise FileReadError('Workspace gráfico excede a capacidade de inspeção; escolha uma pasta menor.')
    snapshots=tuple(workspace.snapshot(path) for path,kind in entries if kind=='arquivo' and path.endswith('.py'))
    binding=json.dumps([plan.audit.request_sha256,[(item.path,item.digest) for item in snapshots]])
    managed=workspace.execution_runtime.background_enabled and arguments.background is not False
    return replace(plan,files=snapshots,preview=plan.preview+'\nVersão do script: '+workspace.snapshot(arguments.path).digest+
        ('\nA conversa ficará disponível. A Mist acompanha o processo; fechar a Mist o encerra.' if managed else '\nAguardar o encerramento desta aplicação.'),
        audit=plan.audit.model_copy(update={'request_sha256':hashlib.sha256(binding.encode()).hexdigest()}))


PROCESS_ERRORS={
    'cancelled':'process_cancelled','timed_out':'process_timeout','output_limit':'process_output_limit',
    'resource_limit':'process_resource_limit','not_found':'process_not_found','permission_denied':'process_permission',
    'launch_failed':'process_launch_failed','isolation_unavailable':'isolation_unavailable','cleanup_failed':'process_cleanup_failed'}

def application_result(context,result,*,background):
    from mist.runtime_contracts import source_manifest_hash
    revision=source_manifest_hash(context.prepared.files)
    return ApplicationRunResult(**result.model_dump(mode='python'),background=background,
                                source_manifest_sha256=revision)

def run_process(arguments,context):
    plan=context.prepared
    try:
        result=context.files.execution_runtime.run(plan,context.execution,run_id=context.request.call_id,
            host_approval=HostApproval(call_id=context.request.call_id) if plan.mode=='host' else None)
    except (WorkspaceConflict,FileReadError,MistError):
        context.effect_known=True
        raise
    context.effect_state={'yes':'applied','no':'none','unknown':'unknown'}[result.execution_started]
    context.effect_known=True;context.result_recorded=True
    context.data=result.model_dump(mode='json')
    context.execution_audit=plan.audit.model_copy(update={'status':result.status,'exit_code':result.exit_code,
        'output_bytes':result.output_bytes,'cleanup_complete':result.cleanup_complete,'duration_ms':result.duration_ms})
    context.execution_audit=context.execution_audit.model_copy(update={'resource_backend':result.resource_backend,'resource_reason':result.resource_reason,
        'exit_code_origin':result.exit_code_origin,'cpu_usage_usec':result.cpu_usage_usec})
    context.failure_code=(PROCESS_ERRORS.get(result.status) if result.status!='exited' else
                          'process_failed' if result.exit_code!=0 else None)
    context.terminal_status='cancelled' if result.status=='cancelled' else 'failed'
    return result

def run_application(arguments,context):
    runtime=context.files.execution_runtime
    if not runtime.background_enabled or arguments.background is False:
        result=run_process(arguments,context)
        return application_result(context,result,background=False)
    journal=context.execution.journal
    def completed(result):
        import json
        from queue import Empty,Full
        from mist.tool_contracts import ToolOutcome,ToolError
        from mist.schemas import AuditPhase,AuditReason
        error_code=(PROCESS_ERRORS.get(result.status,'process_failed') if result.status!='exited'
                    else 'process_failed' if result.exit_code!=0 else None)
        if not result.cleanup_complete:error_code='process_cleanup_failed'
        succeeded=error_code is None
        data=application_result(context,result,background=True).model_dump(mode='json')
        outcome=ToolOutcome(call_id=context.request.call_id,name=context.request.name,
            status='succeeded' if succeeded else 'cancelled' if result.status=='cancelled' else 'failed',
            data=data,effect_state={'yes':'applied','no':'none','unknown':'unknown'}[result.execution_started],
            error=None if succeeded else ToolError(code=error_code,message='A aplicação não encerrou normalmente. Consulte os detalhes observados.'),
            tool_version=context.spec.version)
        audit=context.prepared.audit.model_copy(update={'status':result.status,'exit_code':result.exit_code,
            'duration_ms':result.duration_ms,'output_bytes':result.output_bytes,'cleanup_complete':result.cleanup_complete,
            'resource_backend':result.resource_backend,'resource_reason':result.resource_reason,
            'exit_code_origin':result.exit_code_origin,'cpu_usage_usec':result.cpu_usage_usec})
        context.system._record(context.request.call_id,context.request.name,
            AuditPhase.COMPLETED if succeeded else AuditPhase.FAILED,AuditReason.ALLOWED if succeeded else AuditReason.TOOL_FAILURE,audit)
        if journal is not None:
            journal.event('application_process_result',outcome.model_dump(mode='json'))
        queue=context.system.application_events
        try:queue.put_nowait(outcome.model_dump(mode='json'))
        except Full:
            try:queue.get_nowait()
            except Empty:pass
            try:queue.put_nowait(outcome.model_dump(mode='json'))
            except Full:pass # durable journal/audit and runtime status remain authoritative
    try:
        result=runtime.launch_application(context.prepared,context.execution,run_id=context.request.call_id,
            host_approval=HostApproval(call_id=context.request.call_id),on_complete=completed)
    except (WorkspaceConflict,FileReadError,MistError):
        context.effect_known=True
        raise
    context.effect_state={'yes':'applied','no':'none','unknown':'unknown'}[result.execution_started]
    context.effect_known=True;context.result_recorded=True;context.data=result.model_dump(mode='json')
    if result.status!='running':
        context.failure_code=(PROCESS_ERRORS.get(result.status) if result.status!='exited' else
                              'process_failed' if result.exit_code!=0 else None)
    context.execution_audit=context.prepared.audit
    return result

class ApplicationStatusInput(ToolModel):
    run_id: str | None = Field(default=None,description='ID de processo retornado por open_python_app. Omitir lista as aplicações desta instância, sem iniciar ou repetir nada.')
    @model_validator(mode='after')
    def valid_id(self):
        if self.run_id is not None:
            from uuid import UUID
            UUID(self.run_id)
        return self

class ApplicationStatusResult(ToolModel):
    text: str
    processes: list[dict]

def application_status(arguments,context):
    from uuid import UUID
    entries=context.files.execution_runtime.application_status(UUID(arguments.run_id) if arguments.run_id else None)
    return ApplicationStatusResult(text=('Estado das aplicações acompanhadas nesta instância. Início não comprova comportamento funcional.'
        if entries else 'Sem processo correspondente acompanhado por esta instância. Isso não comprova o estado de uma execução anterior.'),processes=entries)

def register_runtime_tools(registry):
    registry.register(ToolSpec(name='open_python_app',description='Abrir aplicação Python/Pygame em janela real do desktop; exige autorização humana de host. Usa o venv do projeto. Não é teste headless. Não configure DISPLAY ou XDG_RUNTIME_DIR em python_run.',capability='execute',effects='external',max_output_bytes=1048576),
        GraphicalPythonInput,ApplicationRunResult,run_application,prepare=prepare_graphical)

    registry.register(ToolSpec(name='application_status',description='Consultar processos gráficos acompanhados pela instância atual da Mist; não executa, não repete e não comprova comportamentos do programa.',capability='read',effects='none',max_output_bytes=1048576),
        ApplicationStatusInput,ApplicationStatusResult,application_status)

    registry.register(ToolSpec(name='runtime_status',description='Verificar isolamento Linux real; não executa código do projeto.',capability='read'),
        RuntimeStatusInput,RuntimeAvailability,lambda a,c:c.files.execution_runtime.availability())
    for name,mode,visible in (('run_command','isolated',True),('run_host_command','host',False)):
        registry.register(ToolSpec(name=name,description=('Executar argv isolado, com cwd explícito e workspace temporário.' if mode=='isolated'
            else 'HOST SEM SANDBOX: somente código confiável e autorização humana específica.'),
            capability='execute',effects='external',agent_visible=visible,max_output_bytes=1048576),RunRequest,RunResult,run_process,
            prepare=lambda a,w,m=mode:w.execution_runtime.prepare(a,m))
