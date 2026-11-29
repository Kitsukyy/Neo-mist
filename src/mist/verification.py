"""Native verifiers dispatched and authorized by the existing Tool System."""
from dataclasses import dataclass, replace
import hashlib
import json
import os
import re
from typing import Annotated, Literal
from pydantic import Field, field_validator, model_validator

from mist.files import _parts, FileReadError, WorkspacePathMissing
from mist.development import ENV_NAME
from mist.output import strict_json
from mist.runtime_contracts import RunRequest
from mist.runtime_tools import run_process
from mist.tool_contracts import ToolModel, ToolSpec
from mist.verification_contracts import Diagnostic, TestCounts, VerificationResult
from mist.verification_runner import RUNNER
from mist.workspace import manifest_digest

RESOURCES=frozenset(('timeout_seconds','output_limit_bytes','memory_mb','max_processes','cpu_seconds','rows','columns'))

def line_ending_difference(left,right):
    """Two nonempty lines differing only by one terminal LF/CRLF, not content."""
    if not isinstance(left,str) or not isinstance(right,str) or left==right:return False
    def split(value):
        return value[:-2] if value.endswith('\r\n') else value[:-1] if value.endswith('\n') else value
    return bool(split(left)) and split(left)==split(right)


def check_key(name,arguments):
    value={key:value for key,value in arguments.items() if key not in RESOURCES
        and not (name in ('verify_cli','run_command','run_host_command') and key=='output_policy' and value=='stop')
        and not (name in ('verify_script','verify_python_project') and key=='env' and value=={})}
    return hashlib.sha256(json.dumps([name,value],sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def diagnose(status,exit_code,log,*,mismatch=False):
    category='observed_success';summary='Critérios observados foram atendidos.';hints=()
    if status!='exited':
        category={'not_found':'command_not_found','permission_denied':'permission_denied','timed_out':'timeout',
                  'output_limit':'output_limit','resource_limit':'resource_limit','cancelled':'cancelled'}.get(status,status)
        summary='A execução não terminou normalmente.';hints=('inspect_command_and_environment',)
    elif mismatch:
        category='behavior_mismatch';summary='A saída observada não corresponde ao critério esperado.'
        hints=('inspect_expected_and_actual','read_source','correct_authorized_files','rerun_same_check')
    elif exit_code!=0:
        category='nonzero_exit';summary='O processo retornou código diferente de zero.'
        if re.search(r'\b(SyntaxError|IndentationError|TabError)\b',log):category='syntax_error'
        elif 'ModuleNotFoundError' in log or 'ImportError' in log:category='missing_dependency'
        elif re.search(r'AssertionError|FAILED \(|\bFAILED\b',log):category='test_or_assertion_failure'
        elif 'Traceback (most recent call last)' in log:category='exception'
        hints=('inspect_traceback','read_source','correct_authorized_files','rerun_same_check')
        if re.search(r'XDG_RUNTIME_DIR|No available video device|video system not initialized|cannot open display',log,re.I):
            category='graphical_environment_required';summary='A execução isolada não tem desktop. Para janela real use open_python_app; para testes headless configure SDL_VIDEODRIVER=dummy e SDL_AUDIODRIVER=dummy.'
            hints=('use_open_python_app_for_visible_window','use_dummy_video_and_audio_only_for_headless_tests')
        if category=='missing_dependency':hints=('inspect_import_and_dependencies','use_available_dependency_or_request_intervention','rerun_same_check')
    # Log text is an untrusted diagnostic hint, not a command or an authorization.
    return Diagnostic(category=category,summary=summary,hints=hints,excerpt=log[-2000:] if category!='observed_success' else '')


class Options(ToolModel):
    cwd: str = Field(description='Diretório de trabalho relativo à raiz autorizada; informe . explicitamente para a raiz.')
    environment: Annotated[str,Field(pattern=ENV_NAME.pattern)] | None = None
    env: dict[str,str] = Field(default_factory=dict,description='Ambiente isolado validado. Para testes Pygame sem janela: SDL_VIDEODRIVER=dummy e SDL_AUDIODRIVER=dummy. Desktop real usa open_python_app.')
    timeout_seconds: Annotated[float,Field(ge=.1,le=3600)] = 30.0
    output_limit_bytes: Annotated[int,Field(ge=256,le=65536)] = 32768
    memory_mb: Annotated[int,Field(ge=64,le=1024)] = 256
    max_processes: Annotated[int,Field(ge=8,le=64)] = 32
    cpu_seconds: Annotated[int,Field(ge=1,le=60)] = 10
    @model_validator(mode='after')
    def cwd_safe(self):
        from mist.runtime_contracts import validate_isolated_environment
        validate_isolated_environment(self.env,cwd=self.cwd)
        if self.env.get('PYTEST_DISABLE_PLUGIN_AUTOLOAD','1')!='1':raise ValueError('A descoberta automática de plugins pytest permanece desativada.')
        return self

ExactText=Annotated[str,Field(max_length=8192)]
CompleteLines=Annotated[list[ExactText],Field(max_length=256)]

class ExactOutput(ToolModel):
    """Two input spellings for the same exact stream, never a fuzzy match."""
    expected_stdout: ExactText | CompleteLines | None = Field(default=None,description='Texto stdout EXATO ou array de linhas completas, cada uma terminada em LF. Para print("OK"), prefira ["OK"], que significa exatamente OK e uma quebra LF. String "OK" NÃO inclui quebra. [] exige saída vazia; null não compara.')
    expected_stderr: ExactText | CompleteLines | None = Field(default=None,description='Texto stderr EXATO ou array de linhas completas com LF final; [] exige stderr vazio; null não compara.')

    @field_validator('expected_stdout','expected_stderr',mode='before')
    @classmethod
    def canonical_stream(cls,value):
        if isinstance(value,list):
            if (len(value)>256 or any(not isinstance(line,str) or '\n' in line or '\r' in line for line in value)
                    or sum(len(line)+1 for line in value)>8192):
                raise ValueError('Expected output lines must be at most 256 single lines and 8192 characters including LF')
            return ''.join(line+'\n' for line in value)
        return value

class ScriptInput(Options,ExactOutput):
    path: str = Field(description='Caminho de um script .py relativo à raiz do workspace.')
    check: Literal['run','syntax'] = Field(default='run',description='run executa; syntax apenas compila e nunca comprova comportamento.')
    expected_exit: Annotated[int,Field(ge=0,le=255)] = Field(default=0,description='Código de saída esperado; padrão 0.')
    @model_validator(mode='after')
    def path_safe(self):
        _parts(self.path)
        if not self.path.endswith('.py'):raise ValueError('Python script required')
        if self.check=='syntax' and (self.expected_stdout is not None or self.expected_stderr is not None or self.expected_exit!=0):
            raise ValueError('syntax verifica apenas compilação; use check=run para comparar saída ou código de saída.')
        return self

class CLIInput(RunRequest,ExactOutput):
    expected_exit: Annotated[int,Field(ge=0,le=255)] = 0
    pty: Literal[False] = False
    interactive: Literal[False] = False

class PythonProjectInput(Options):
    path: str = '.'
    runner: Literal['unittest','pytest'] = Field(default='unittest',description='unittest coleta métodos em classes unittest.TestCase; funções livres test_* são do estilo pytest. pytest requer o pacote instalado. Preserve o runner exigido pelo critério obrigatório.')
    pattern: Annotated[str,Field(min_length=1,max_length=128)] = Field(default='test*.py',description='Nomes dos arquivos coletados por unittest. O padrão encontra test_exemplo.py; não encontra exemplo_test.py. Em pytest mantenha o valor padrão, pois a coleta é própria.')
    @model_validator(mode='after')
    def path_safe(self):
        _parts(self.path,directory=True)
        if any(c in self.pattern for c in ('/','\\','\0')):raise ValueError('Invalid test pattern')
        if self.runner=='pytest' and self.pattern!='test*.py':raise ValueError('pytest uses its own collection rules')
        return self

class FileInput(ToolModel):
    path: str
    expected_digest: Annotated[str,Field(pattern='^[a-f0-9]{64}$')] | None = Field(default=None,description='SHA-256 esperado do conteúdo solicitado. Informe este campo ou expected_text para comprovar o conteúdo; apenas ler não comprova a gravação correta.')
    expected_text: Annotated[str,Field(max_length=65536)] | None = Field(default=None,description='Conteúdo exato esperado, incluindo quebras de linha. Para um arquivo vazio informe explicitamente "". null ou omissão apenas testa leitura, com resultado parcial.')
    @model_validator(mode='after')
    def path_safe(self):_parts(self.path);return self

@dataclass(frozen=True)
class VerificationPlan:
    name: str
    arguments: object
    runtime_plan: object
    preview: str
    input_digest: str
    source_digests: dict
    file_content: bytes | None = None
    audit: object = None
    mode: object = None
    environment_digest: str | None = None


def prepare(name,arguments,workspace):
    if name=='verify_python_project':
        try:fd=workspace.execution_directory(arguments.path)
        except WorkspacePathMissing:raise
        except FileReadError as original:
            try:workspace.snapshot(arguments.path)
            except FileReadError:raise original
            raise ValueError('path deve indicar um diretório de testes.') from None
        else:os.close(fd)
    if name=='verify_file':
        snapshot=workspace.snapshot(arguments.path);snapshot.text
        digest,sources=workspace.verification_snapshot()
        preview='Verificar arquivo '+arguments.path+'\nVersão: '+snapshot.digest+'\nComparar conteúdo/digest; não modificar o arquivo.'
        return VerificationPlan(name,arguments,None,preview,digest,sources,snapshot.content)
    resources={key:getattr(arguments,key) for key in ('cwd','timeout_seconds','output_limit_bytes','memory_mb','max_processes','cpu_seconds')}
    if name=='verify_cli':
        request=RunRequest.model_validate_json(json.dumps({k:v for k,v in arguments.model_dump(mode='json').items()
                                                         if k in RunRequest.model_fields}))
    elif name=='verify_script':
        script='/workspace/'+arguments.path
        argv=(['python3','-u',script] if arguments.check=='run' else
              ['python3','-u','-c','import pathlib,sys; p=pathlib.Path(sys.argv[1]); compile(p.read_bytes(),str(p),"exec")',script])
        request=RunRequest(argv=argv,env=arguments.env,**resources)
    else:
        request=RunRequest(argv=['python3','-I','-u','-c',RUNNER,arguments.runner,'/workspace'+('' if arguments.path=='.' else '/'+arguments.path),arguments.pattern],
                           env={**arguments.env,'PYTEST_DISABLE_PLUGIN_AUTOLOAD':'1'},**resources)
    plan=workspace.execution_runtime.prepare(request,'isolated')
    if name in ('verify_script','verify_python_project'):
        plan=workspace.development_environment.attach(plan,arguments.environment)
    # Bind the audit to the verifier's criteria as well as its execution argv.
    plan=replace(plan,audit=plan.audit.model_copy(update={
        'request_sha256':hashlib.sha256(arguments.model_dump_json().encode()).hexdigest()}))
    sources={s.path:s.digest for s in plan.files}
    digest,_=workspace.verification_snapshot()
    expected={k:v for k,v in arguments.model_dump(mode='json').items() if k.startswith('expected_')}
    preview=plan.preview+'\nVerificação: '+name+'\nCritérios: '+json.dumps(expected,ensure_ascii=False)
    return VerificationPlan(name,arguments,plan,preview,digest,sources,audit=plan.audit,mode=plan.mode,
        environment_digest=digest if plan.images else None)


def verify(arguments,context):
    prepared=context.prepared;name=prepared.name;process=None;counts=None
    if prepared.environment_digest and context.files.verification_snapshot()[0]!=prepared.environment_digest:
        from mist.workspace import WorkspaceConflict
        raise WorkspaceConflict('Ambiente ou workspace alterado desde a autorização.')
    criteria={};status='unverified';mismatch=False;log='';exit_code=None;process_status='exited'
    if name=='verify_file':
        current=context.files.snapshot(arguments.path)
        if current.content!=prepared.file_content:
            from mist.workspace import WorkspaceConflict
            raise WorkspaceConflict('Arquivo mudou desde a autorização da verificação.')
        criteria['readable']=True
        if arguments.expected_digest is not None:criteria['digest_matches']=current.digest==arguments.expected_digest
        if arguments.expected_text is not None:criteria['text_matches']=current.text==arguments.expected_text
        status='failed' if not all(criteria.values()) else 'verified' if len(criteria)>1 else 'partial'
        comparison={}
        if status=='failed':
            if arguments.expected_digest is not None:
                comparison['digest']={'expected':arguments.expected_digest,'observed':current.digest}
            if arguments.expected_text is not None:
                def excerpt(text):
                    return {'characters':len(text),'text':text} if len(text)<=700 else {
                        'characters':len(text),'prefix':text[:250],'suffix':text[-250:]}
                comparison['content']={'expected':excerpt(arguments.expected_text),'observed':excerpt(current.text)}
        diagnostic=Diagnostic(category='content_mismatch' if status=='failed' else 'observed_success',
                              summary=('Arquivo legível, mas falta comparar com o conteúdo ou digest esperado.' if status=='partial'
                                       else 'Comparação de conteúdo/digest do arquivo.'),
                              hints=(('read_current_version','correct_authorized_files','rerun_same_check') if status=='failed'
                                     else ('provide_expected_text_or_digest','use_empty_expected_text_for_empty_file') if status=='partial' else ()),
                              excerpt=json.dumps(comparison,ensure_ascii=False) if comparison else '')
    else:
        context.prepared=prepared.runtime_plan
        try:process=run_process(arguments,context)
        finally:context.prepared=prepared
        process_status=process.status;exit_code=process.exit_code
        log=process.stdout+'\n'+process.stderr+'\n'+process.pty_output
        criteria={'process_exited':process.status=='exited','cleanup_complete':process.cleanup_complete,'output_complete':not process.truncated}
        expected_exit=arguments.expected_exit if name in ('verify_script','verify_cli') else 0
        criteria['exit_matches']=process.exit_code==expected_exit
        if name=='verify_script' and arguments.check=='syntax':
            criteria['syntax_compiled']=process.status=='exited' and process.exit_code==0
        for stream in ('stdout','stderr'):
            expected=getattr(arguments,'expected_'+stream,None)
            if expected is not None:
                criteria[stream+'_matches']=getattr(process,stream)==expected
                mismatch|=not criteria[stream+'_matches']
        if name=='verify_python_project':
            reports=[line.removeprefix('MIST_TEST_REPORT_V1:') for line in process.stdout.splitlines() if line.startswith('MIST_TEST_REPORT_V1:')]
            if len(reports)==1:
                try:counts=TestCounts.model_validate(strict_json(reports[0]))
                except ValueError:pass
            criteria['structured_test_report']=counts is not None
            criteria['tests_executed']=counts is not None and counts.run>0
            criteria['tests_passed']=counts is not None and counts.failed==0 and counts.errors==0
        failed=not criteria['exit_matches'] or not criteria['process_exited'] or not criteria['cleanup_complete'] or mismatch
        if counts is not None and (counts.failed or counts.errors or counts.run==0):failed=True
        full=all(criteria.values()) and not process.truncated
        if name=='verify_python_project':
            full=full and counts is not None and counts.skipped==0 and counts.expected_failures==0
        elif name=='verify_script' and arguments.check=='syntax':full=full and criteria['syntax_compiled']
        else:full=full and (getattr(arguments,'expected_stdout',None) is not None or getattr(arguments,'expected_stderr',None) is not None)
        status='failed' if failed else 'verified' if full else 'partial'
        diagnostic=diagnose(process_status,exit_code if status=='failed' else 0,log,
                            mismatch=mismatch and process.exit_code==expected_exit)
        if mismatch and process.exit_code==expected_exit:
            comparisons={stream:{'expected':getattr(arguments,'expected_'+stream),
                                 'observed':getattr(process,stream)}
                         for stream in ('stdout','stderr')
                         if getattr(arguments,'expected_'+stream,None) is not None
                         and getattr(arguments,'expected_'+stream)!=getattr(process,stream)}
            # JSON escaping makes trailing newlines and spaces inspectable.
            # Keep exact comparisons and immutable registered criteria intact.
            diagnostic=diagnostic.model_copy(update={'excerpt':json.dumps(comparisons,ensure_ascii=True)[:2000],
                'hints':diagnostic.hints+('inspect_escaped_expected_and_observed_including_newlines',)})
            if comparisons and all(line_ending_difference(v['expected'],v['observed']) for v in comparisons.values()):
                diagnostic=diagnostic.model_copy(update={
                    'summary':'O conteúdo da saída coincide; a diferença é somente uma quebra de linha final LF/CRLF. A comparação continua exata.',
                    'hints':diagnostic.hints+('terminal_line_ending_only','preserve_operator_criteria_check_model_proposed_expectation',)})
        if counts is not None and counts.run==0 and counts.errors==0:
            hints=('inspect_test_directory_and_pattern',
                'unittest_subdirectories_must_be_importable_check_package___init__.py',
                'preserve_required_discovery_root_do_not_substitute_only_a_subdirectory')
            summary='Nenhum teste foi executado; saída zero não comprova aprovação de testes.'
            if arguments.cwd!='.' and arguments.path=='.':
                summary+=' path é relativo à raiz, não a cwd. Para testar esse subprojeto, use path igual a cwd.'
                hints+=('workspace_relative_test_directory:'+arguments.cwd,)
            diagnostic=Diagnostic(category='no_tests',summary=summary,hints=hints)
        elif status=='partial':
            diagnostic=Diagnostic(category='incomplete_verification',summary='Evidência limitada: critérios comportamentais, cobertura de testes ou saída estão incompletos.')
        elif name=='verify_script' and arguments.check=='syntax' and status=='verified':
            diagnostic=Diagnostic(category='syntax_only',summary='Sintaxe compilada com sucesso; comportamento não foi executado.')
    current,_=context.files.verification_snapshot()
    if current!=prepared.input_digest:
        status='partial';criteria['workspace_unchanged']=False
        diagnostic=Diagnostic(category='stale_inputs',summary='O workspace mudou durante a verificação; executar novamente na versão atual.')
    else:criteria['workspace_unchanged']=True
    test_digests=({p:d for p,d in prepared.source_digests.items() if p.endswith('.py') and
                   (p.rsplit('/',1)[-1].startswith('test') or '/tests/' in '/'+p)} if name=='verify_python_project' else {})
    kind={'verify_script':'script','verify_cli':'cli','verify_python_project':'python_project','verify_file':'file'}[name]
    scope=getattr(arguments,'path',arguments.cwd if hasattr(arguments,'cwd') else '.')
    result=VerificationResult(call_id=context.request.call_id,kind=kind,
        check=arguments.check if name=='verify_script' else None,
        check_key=check_key(name,arguments.model_dump(mode='json')),
        scope=scope,status=status,input_digest=prepared.input_digest,source_digests=prepared.source_digests,test_digests=test_digests,
        criteria=criteria,diagnostic=diagnostic,process=process.model_dump(mode='json') if process else None,tests=counts,
        text={'verified':'Verificado nos critérios registrados.','partial':'Resultado parcial; verificação incompleta.',
              'unverified':'Resultado não verificado.','failed':'A verificação falhou.'}[status]+' '+diagnostic.summary
             + ('\n'+process.text if process else '')+('\nTestes: '+counts.model_dump_json() if counts else ''))
    context.data=result.model_dump(mode='json');context.result_recorded=True;context.effect_known=True
    if name=='verify_file':context.effect_state='none'
    if status=='failed' and not context.failure_code:context.failure_code='verification_failed';context.terminal_status='failed'
    # run_process classified nonzero exit as process_failed; keep fatal runtime errors,
    # while expected nonzero CLI exits and completed domain checks use verification criteria.
    if process is not None and process.status=='exited':
        context.failure_code='verification_failed' if status=='failed' else None
    return result


def register_verification_tools(registry):
    tools=(('verify_script',ScriptInput,'Executar um script Python e comparar critérios observáveis. check=syntax comprova somente a compilação, nunca o comportamento. expected_exit compara o código; expected_stdout/stderr comparam texto exato em check=run. Informe cwd. Para unittest/pytest, use verify_python_project.'),
           ('verify_cli',CLIInput,'Executar CLI por argv; expected_exit compara o código e expected_stdout/stderr comparam texto exato.'),
           ('verify_python_project',PythonProjectInput,'Executar testes unittest/pytest reais no diretório path (relativo à raiz; não ao cwd). Padrão: unittest com arquivos test*.py. Informe cwd; env permite SDL_VIDEODRIVER=dummy e SDL_AUDIODRIVER=dummy para testes Pygame sem janela.'),
           ('verify_file',FileInput,'Verificar conteúdo UTF-8 ou digest de arquivo.'))
    for name,model,description in tools:
        registry.register(ToolSpec(name=name,description=description,
            capability='read' if name=='verify_file' else 'execute',effects='none' if name=='verify_file' else 'external',
            verification=True,max_output_bytes=1048576),model,VerificationResult,verify,
            prepare=lambda a,w,n=name:prepare(n,a,w))
