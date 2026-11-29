"""Environment tools registered in the existing authorization and audit pipeline."""
import json
from typing import Annotated
from pydantic import Field, model_validator, field_validator
from mist.development import DevelopmentEnvironmentManager, dependency_report, INTERPRETER_PATTERN, ENV_NAME, DependencyCacheMissing
from mist.files import _parts
from mist.tool_contracts import ToolModel, ToolSpec
from mist.verification import diagnose

class PythonOptions(ToolModel):
    cwd: str = Field(default='.',description='Diretório de trabalho relativo à raiz autorizada; use . para a raiz.')
    environment: Annotated[str,Field(pattern=ENV_NAME.pattern,description='Ambiente do projeto, por exemplo .venv. Para instalar ou executar nesse ambiente, deixe interpreter=auto.')] | None = None
    interpreter: Annotated[str,Field(pattern='^(?:auto|'+INTERPRETER_PATTERN[1:-1]+')$',description="Seleção automática ou Python /usr/bin/python3[.versão]. Aliases python3 e python3.11 são normalizados. Ao usar environment para instalar/executar, mantenha auto.")]='auto'
    timeout_seconds: Annotated[float,Field(ge=.1,le=3600)] = 60.0
    output_limit_bytes: Annotated[int,Field(ge=256,le=65536)] = 32768
    @field_validator('interpreter',mode='before')
    @classmethod
    def standard_alias(cls,value):
        import re
        if value=='python':return 'auto'
        if isinstance(value,str) and re.fullmatch(r'python3(?:\.\d{1,2})?',value):return '/usr/bin/'+value
        return value
    @model_validator(mode='after')
    def safe(self):
        _parts(self.cwd,directory=True)
        if self.environment is not None and self.interpreter!='auto' and not isinstance(self,CreateEnvironment):
            raise ValueError('Para instalar ou executar no environment selecionado, use interpreter=auto. Escolha de interpreter junto a environment só é válida para criar o ambiente.')
        return self

class CreateEnvironment(PythonOptions):
    environment: Annotated[str,Field(pattern=ENV_NAME.pattern)] = '.venv'

class InstallDependencies(PythonOptions):
    requirements: Annotated[list[Annotated[str,Field(min_length=1,max_length=300)]],Field(max_length=64)] = Field(default_factory=list)

class RunPython(PythonOptions):
    env: dict[str,str] = Field(default_factory=dict,description='Variáveis permitidas para execução isolada; para abrir janela gráfica use open_python_app.')
    path: str
    arguments: Annotated[list[Annotated[str,Field(max_length=4096)]],Field(max_length=48)] = Field(default_factory=list)
    pty: bool = False
    interactive: bool = False
    stdin: Annotated[str,Field(max_length=16384)] = ''
    @model_validator(mode='after')
    def script(self):
        from mist.runtime_contracts import validate_isolated_environment
        validate_isolated_environment(self.env,cwd=self.cwd)
        _parts(self.path)
        if not self.path.endswith('.py'):raise ValueError('Python script required')
        return self

class EnvironmentResult(ToolModel):
    ecosystem: str = 'python'
    operation: str
    environment: str | None
    configuration_files: list[str]
    requires_python: str
    environments: list[str]
    details: dict = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)
    published: bool = False
    process: dict | None
    text: str


def manager(workspace):return workspace.development_environment


def operate(arguments,context):
    prepared=context.prepared;service=manager(context.files)
    if prepared.diagnostic:
        context.files._anchor();context.effect_known=True
        context.failure_code='verification_failed';context.terminal_status='failed';context.result_recorded=True
        result=EnvironmentResult(operation=prepared.action,environment=prepared.environment,
            configuration_files=list(prepared.configuration['files']),requires_python=prepared.configuration['requires_python'],
            environments=service.names(),details={'diagnostic':prepared.diagnostic},issues=['environment_unavailable'],process=None,
            text='Ambiente Python indisponível: '+prepared.diagnostic)
        context.data=result.model_dump(mode='json');return result
    process=service.execute(prepared,context)
    issues=[];details={};published=False
    if process.status=='exited' and process.exit_code==0:
        if prepared.action in ('inspect','discover'):
            try:
                details=json.loads(process.stdout)
                if not isinstance(details,dict):raise ValueError()
                if prepared.action=='inspect':
                    details.update(dependency_report(prepared.configuration,details));issues.extend(details['issues'])
                    if prepared.environment and not details.get('isolated_venv'):issues.append('invalid_virtual_environment')
                elif prepared.configuration['requires_python']:
                    for interpreter in details['interpreters']:
                        interpreter['compatible']=dependency_report(prepared.configuration,interpreter)['compatible']
            except (ValueError,KeyError,TypeError):issues.append('invalid_environment_report')
        elif prepared.action in ('create','install'):
            published=context.effect_state=='applied' and not context.failure_code
        if prepared.action in ('inspect','discover'):
            try:
                cached=service.tree('.mist-wheels',wheels=True)
                details['local_packages']={'directory':'.mist-wheels',
                    'wheels':[path for path,_,_,link in cached.entries if link is None and path.endswith('.whl')]}
            except DependencyCacheMissing:
                details['local_packages']={'directory':'.mist-wheels','wheels':[]}
            details['configuration_issues']=prepared.configuration['issues']
            issues.extend(i for i in prepared.configuration['issues'] if i not in issues)
    else:
        diagnostic=diagnose(process.status,process.exit_code,process.stderr+process.stdout+process.pty_output)
        details['diagnostic']=diagnostic.model_dump(mode='json');issues.append(diagnostic.category)
        if 'MIST_PYTHON_INCOMPATIBLE:' in process.stderr:issues.append('incompatible_python')
    if context.failure_code=='verification_failed':issues.append('incompatible_python')
    if issues and not context.failure_code:
        context.failure_code='verification_failed';context.terminal_status='failed'
    result=EnvironmentResult(operation=prepared.action,environment=prepared.environment,
        configuration_files=list(prepared.configuration['files']),requires_python=prepared.configuration['requires_python'],
        environments=service.names(),details=details,issues=issues,published=published,
        process=process.model_dump(mode='json'),text=(('Ambiente Python: '+('; '.join(issues) if issues else 'operação concluída.'))+'\n'+process.text))
    context.data=result.model_dump(mode='json');context.result_recorded=True
    return result


def register_development_tools(registry):
    for name,action,model,description in (
        ('python_interpreters','discover',PythonOptions,'Detectar interpretadores Python Linux e versões compatíveis.'),
        ('python_environment','inspect',PythonOptions,'Diagnosticar Python, ambiente virtual, configuração e dependências instaladas.'),
        ('python_create_environment','create',CreateEnvironment,"Criar um ambiente Python isolado sem sobrescrever. environment é um nome como .venv ou .venv-nome, não um caminho; interpreter aceita auto, python3[.versão] ou /usr/bin/python3[.versão]. Para bibliotecas Python ausentes use python_install_dependencies_online; pacotes do sistema são instalados separadamente e não são importados automaticamente pela .venv."),
        ('python_install_dependencies','install',InstallDependencies,"Instalar pacotes em um ambiente existente a partir dos wheels locais. Use environment='.venv' (nome, não caminho) e requirements=['pygame==2.6.1'] (lista de requisitos, não arquivo/path; não passe path). Se .mist-wheels não tiver os wheels, não repita: ofereça python_install_dependencies_online, que baixa somente wheels do PyPI oficial para a mesma .venv num terminal separado após aprovação humana. Nunca peça senha na conversa. Para bibliotecas do sistema, use install_system_packages(manager='pacman'|'yay', packages=[nomes]); não construa comandos shell."),
        ('python_run','run',RunPython,'Executar script com o Python do projeto, streaming e PTY. Para testes use verify_python_project.')):
        registry.register(ToolSpec(name=name,description=description,capability='execute',effects='none' if action in ('discover','inspect') else 'external',max_output_bytes=1048576),
            model,EnvironmentResult,operate,prepare=lambda a,w,op=action:manager(w).prepare(op,a))
