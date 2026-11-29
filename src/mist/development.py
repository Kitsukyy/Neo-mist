"""Python/Linux environment adapter; execution belongs to ExecutionRuntime.

No activation scripts, package setup hooks, host imports or network installation.
Environment binaries are a separately bounded, immutable input image. Generic
workspace readers keep their existing text-only and hidden-path policy.
"""
from dataclasses import dataclass, replace
import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import tomllib

from packaging.requirements import Requirement, InvalidRequirement
from packaging.specifiers import SpecifierSet, InvalidSpecifier
from packaging.version import Version, InvalidVersion
from mist.files import FileReadError, WorkspacePathMissing
from mist.runtime import RuntimeImage
from mist.runtime_contracts import RunRequest
from mist.workspace import AppliedChangeError, WorkspaceConflict, identity, rename_atomic

ENV_NAME=re.compile(r'^\.(?:venv|mist-python)(?:-[a-zA-Z0-9_-]{1,40})?$')
INTERPRETER_PATTERN=r'^/usr/bin/python3(?:\.\d{1,2})?$'
INTERPRETER=re.compile(INTERPRETER_PATTERN)
MAX_TREE_BYTES=128*1024*1024
MAX_TREE_FILES=12000

class DevelopmentEnvironmentMissing(WorkspacePathMissing):
    """A requested virtual environment is absent; this is not a missing source path."""

class DependencyCacheMissing(WorkspacePathMissing):
    """No package input exists; nothing was installed or executed."""

@dataclass(frozen=True)
class Tree:
    entries: tuple
    digest: str
    identity: tuple


def tree_from_fd(fd,*,wheels=False):
    """Read descriptor-relative, never follow links or execute host environment code."""
    entries=[];total=0
    def visit(directory,prefix='',depth=0):
        nonlocal total
        if depth>24:raise FileReadError('Ambiente excede profundidade permitida.')
        before=identity(os.fstat(directory))
        for name in sorted(os.listdir(directory)):
            if name in ('.','..') or '/' in name or '\0' in name:raise FileReadError('Nome inválido no ambiente.')
            relative=prefix+name
            info=os.stat(name,dir_fd=directory,follow_symlinks=False)
            if len(entries)>=MAX_TREE_FILES:raise FileReadError('Ambiente excede limite de entradas.')
            if stat.S_ISLNK(info.st_mode):
                link=os.readlink(name,dir_fd=directory)
                # Standard venv interpreter aliases only. No linked packages,
                # directories, credential files or arbitrary external interpreters.
                allowed=not wheels and ((relative=='lib64' and link=='lib') or
                    (bool(re.fullmatch(r'bin/python3?(?:\.\d+)?',relative)) and
                     (bool(INTERPRETER.fullmatch(link)) or bool(re.fullmatch(r'python3?(?:\.\d+)?',link)))))
                if not allowed:raise FileReadError('Link não autorizado no ambiente: '+relative)
                entries.append((relative,None,0,link))
                if identity(info)!=identity(os.stat(name,dir_fd=directory,follow_symlinks=False)):
                    raise WorkspaceConflict('Link alterado durante leitura.')
                continue
            flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
            child=os.open(name,flags|(os.O_DIRECTORY if stat.S_ISDIR(info.st_mode) else 0),dir_fd=directory)
            try:
                actual=os.fstat(child)
                if identity(actual)!=identity(info):raise WorkspaceConflict('Ambiente alterado durante leitura.')
                if stat.S_ISDIR(actual.st_mode):
                    entries.append((relative,None,stat.S_IMODE(actual.st_mode)&0o777,None));visit(child,relative+'/',depth+1)
                elif stat.S_ISREG(actual.st_mode) and actual.st_nlink==1:
                    if wheels and not name.endswith('.whl'):raise FileReadError('Somente wheels locais são aceitos.')
                    total+=actual.st_size
                    if total>MAX_TREE_BYTES:raise FileReadError('Ambiente excede 128 MiB.')
                    content=bytearray()
                    while len(content)<=actual.st_size:
                        chunk=os.read(child,min(65536,actual.st_size+1-len(content)))
                        if not chunk:break
                        content.extend(chunk)
                    if len(content)!=actual.st_size:raise WorkspaceConflict('Arquivo alterado durante leitura.')
                    entries.append((relative,bytes(content),stat.S_IMODE(actual.st_mode)&0o777,None))
                else:raise FileReadError('Entrada especial ou hardlink no ambiente.')
                if identity(actual)!=identity(os.fstat(child)):raise WorkspaceConflict('Ambiente alterado durante leitura.')
            finally:os.close(child)
        if before!=identity(os.fstat(directory)):raise WorkspaceConflict('Pasta alterada durante leitura.')
    root_identity=identity(os.fstat(fd));visit(fd)
    values=[(p,hashlib.sha256(b).hexdigest() if b is not None else None,m,l) for p,b,m,l in entries]
    return Tree(tuple(entries),hashlib.sha256(json.dumps(values).encode()).hexdigest(),root_identity)

PROBE=r'''
import sys,json,os,glob,subprocess,importlib.metadata
if sys.argv[1]=='discover':
    result=[]
    for path in sorted(set(['/usr/bin/python3']+glob.glob('/usr/bin/python3.[0-9]*'))):
        if not os.path.isfile(path) or not os.access(path,os.X_OK):continue
        try:
            p=subprocess.run([path,'-I','-c','import sys,json; print(json.dumps(list(sys.version_info[:3])))'],capture_output=True,text=True,timeout=3)
            if p.returncode==0:result.append({'path':path,'version':'.'.join(map(str,json.loads(p.stdout)))})
        except (OSError,ValueError,subprocess.TimeoutExpired):pass
    print(json.dumps({'interpreters':result}))
else:
    packages={}
    for distribution in importlib.metadata.distributions():
        name=distribution.metadata.get('Name')
        if name:packages[name]=distribution.version
    check=None
    if sys.prefix!=sys.base_prefix:
        try:
            p=subprocess.run([sys.executable,'-I','-m','pip','--isolated','--disable-pip-version-check','check'],capture_output=True,text=True,timeout=10)
            check={'exit_code':p.returncode,'stdout':p.stdout[-8192:],'stderr':p.stderr[-8192:]}
        except (OSError,subprocess.TimeoutExpired):check={'exit_code':None,'stderr':'dependency_check_unavailable'}
    print(json.dumps({'version':'.'.join(map(str,sys.version_info[:3])),
        'prefix':sys.prefix,'base_prefix':sys.base_prefix,'packages':packages,
        'isolated_venv':sys.prefix!=sys.base_prefix,'dependency_check':check}))
'''

INSTALL=r'''
import subprocess,sys,json
requirements=json.loads(sys.argv[1])
base=[sys.executable,'-I','-m','pip','--isolated','--disable-pip-version-check']
result=subprocess.run(base+['install','--no-index','--no-cache-dir','--only-binary=:all:','--find-links=/packages',*requirements])
if result.returncode:sys.exit(result.returncode)
sys.exit(subprocess.run(base+['check']).returncode)
'''

SELECT=r'''
import sys,os,json,subprocess,glob
candidates,allowed,arguments=json.loads(sys.argv[1])
for candidate in candidates:
    try:
        probe=subprocess.run([candidate,'-I','-c','import sys,json;print(json.dumps(list(sys.version_info[:3])))'],capture_output=True,text=True,timeout=3)
        version=json.loads(probe.stdout)
        if probe.returncode==0 and version[0]==3 and 0<=version[2]<100 and (int(allowed.get(str(version[1]),'0'),16)>>version[2])&1:
            os.execv(candidate,[candidate,*arguments])
    except (OSError,ValueError,subprocess.TimeoutExpired):pass
print('MIST_PYTHON_INCOMPATIBLE: nenhum interpretador compatível disponível',file=sys.stderr)
sys.exit(78)
'''

def select_argv(argv,interpreter,configuration,*,wheel_names=()):
    """Compile PEP 440 safely in application, probe actual versions in sandbox."""
    if not configuration['requires_python'] and not wheel_names:return argv
    try:spec=SpecifierSet(configuration['requires_python'])
    except InvalidSpecifier:raise FileReadError('requires-python inválido.') from None
    candidates=[argv[0]]
    if interpreter=='auto' and argv[0]!='/environment/bin/python':
        candidates+=sorted('/usr/bin/'+n for n in os.listdir('/usr/bin') if re.fullmatch(r'python3\.\d{1,2}',n))
    allowed={str(minor):hex(sum(1<<patch for patch in range(100) if Version(f'3.{minor}.{patch}') in spec)) for minor in range(8,21)}
    if wheel_names and interpreter=='auto':
        from packaging.tags import cpython_tags,compatible_tags,platform_tags
        from packaging.utils import parse_wheel_filename,canonicalize_name
        groups={}
        for name in wheel_names:
            try:package,_,_,tags=parse_wheel_filename(name)
            except ValueError:continue
            groups.setdefault(package,set()).update(tags)
        requested={canonicalize_name(Requirement(value).name) for value in configuration['dependencies']}
        if requested:groups={name:tags for name,tags in groups.items() if name in requested}
        platforms=tuple(platform_tags());scores={}
        for minor in range(8,21):
            if not int(allowed[str(minor)],16):continue
            supported=set(cpython_tags((3,minor),abis=[f'cp3{minor}'],platforms=platforms))
            supported.update(compatible_tags((3,minor),interpreter=f'cp3{minor}',platforms=platforms))
            scores[minor]=sum(bool(supported&tags) for tags in groups.values())
        best=max(scores.values(),default=0)
        if best:
            allowed={minor:(value if scores.get(int(minor))==best else '0x0') for minor,value in allowed.items()}
    return ['/usr/bin/python3','-I','-c',SELECT,json.dumps([candidates,allowed,argv[1:]],separators=(',',':'))]

@dataclass(frozen=True)
class EnvironmentPlan:
    action: str
    arguments: object
    runtime_plan: object
    environment: str | None
    tree: Tree | None
    packages: Tree | None
    configuration: dict
    preview: str
    mode: str = 'isolated'
    diagnostic: str | None = None
    @property
    def audit(self):return self.runtime_plan.audit if self.runtime_plan else None


class DevelopmentEnvironmentManager:
    ecosystem='python'
    def __init__(self,workspace):self.workspace=workspace

    def names(self):
        # Revalidation must not inherit a cursor consumed by another scan.
        fd=self.workspace.execution_directory('.')
        try:return sorted(n for n in os.listdir(fd) if ENV_NAME.fullmatch(n))
        finally:os.close(fd)

    def selected(self,name=None):
        names=self.names()
        if name is not None:
            if not ENV_NAME.fullmatch(name):raise FileReadError('Use .venv ou .venv-nome na raiz autorizada.')
            if name not in names:raise DevelopmentEnvironmentMissing('Ambiente virtual inexistente; crie-o antes de executar ou remova environment para usar a seleção automática.')
            return name
        preferred=self.configuration().get('python_environment')
        if preferred:
            if preferred not in names:raise DevelopmentEnvironmentMissing('O ambiente escolhido no pyproject.toml ainda não existe.')
            return preferred
        if '.venv' in names:return '.venv'
        if len(names)>1:raise FileReadError('Múltiplos ambientes: escolha environment explicitamente.')
        return names[0] if names else None

    def host_interpreter(self,name=None):
        """The same project interpreter for host execution and terminal guidance."""
        environment=self.selected(name)
        return environment,(str(Path(self.workspace.root)/environment/'bin/python') if environment else '/usr/bin/python3')

    def tree(self,name,*,wheels=False):
        self.workspace._anchor()
        if wheels:
            # Package acquisition is explicit and separate; no network, index,
            # source archives, editable installs, requirements directives or URLs.
            if name!='.mist-wheels':raise FileReadError('Wheels devem estar em .mist-wheels na raiz.')
        elif not ENV_NAME.fullmatch(name):raise FileReadError('Nome de ambiente inválido.')
        try:
            fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=self.workspace._fd)
            try:tree=tree_from_fd(fd,wheels=wheels)
            finally:os.close(fd)
        except FileNotFoundError:
            if wheels:raise DependencyCacheMissing('Cache de pacotes ausente.') from None
            raise DevelopmentEnvironmentMissing('Ambiente Python ausente.') from None
        except OSError:raise FileReadError('Ambiente/pacotes indisponíveis ou contém link externo.') from None
        if not wheels:
            cfg=next((b for p,b,m,l in tree.entries if p=='pyvenv.cfg'),None)
            if cfg is None:raise FileReadError('pyvenv.cfg ausente.')
            try:text=cfg.decode('utf-8')
            except UnicodeError:raise FileReadError('pyvenv.cfg inválido.') from None
            if re.search(r'include-system-site-packages\s*=\s*true',text,re.I):
                raise FileReadError('Ambiente com pacotes globais não é isolado; crie outro ambiente.')
            if not any(p=='bin/python' for p,b,m,l in tree.entries):raise FileReadError('bin/python ausente.')
        return tree

    def configuration(self):
        files={};dependencies=[];requires_python='';issues=[];python_environment=None
        listing=self.workspace.list('.')
        if listing.truncated:raise FileReadError('Estrutura excede limite de inspeção de configuração.')
        names={n for n,k in listing.entries if k=='arquivo'}
        for name in ('pyproject.toml','requirements.txt','requirements-dev.txt','setup.cfg','setup.py','Pipfile','poetry.lock','uv.lock'):
            if name not in names:continue
            # Lock formats without supported extensions are still identified;
            # never parse/execute setup.py or imply lockfile resolution.
            if name.endswith(('.toml','.txt','.cfg','.py')):
                try:files[name]=self.workspace.read(name)
                except FileReadError:issues.append('configuration_unreadable:'+name);continue
            else:files[name]=None
        if files.get('pyproject.toml') is not None:
            try:
                config=tomllib.loads(files['pyproject.toml']);project=config.get('project',{})
                requires_python=project.get('requires-python','')
                dependencies=project.get('dependencies',[])
                if not isinstance(requires_python,str) or not isinstance(dependencies,list) or any(not isinstance(v,str) for v in dependencies):raise ValueError()
                if project.get('dynamic'):issues.append('dynamic_metadata_requires_intervention')
            except (ValueError,TypeError,AttributeError):
                requires_python='';dependencies=[];issues.append('invalid_pyproject')
        for requirement_file in ('requirements.txt','requirements-dev.txt'):
            if not files.get(requirement_file):continue
            for line in files[requirement_file].splitlines():
                line=line.strip()
                if not line or line.startswith('#'):continue
                if line.startswith('-') or '://' in line or line.endswith('\\'):
                    issues.append('unsupported_requirement:'+line[:120]);continue
                dependencies.append(line.split(' #',1)[0])
        if files.get('setup.cfg'):
            try:
                cfg=configparser.ConfigParser(interpolation=None);cfg.read_string(files['setup.cfg'])
                if cfg.has_section('options'):
                    if not requires_python:requires_python=cfg.get('options','python_requires',fallback='')
                    dependencies.extend(line.strip() for line in cfg.get('options','install_requires',fallback='').splitlines() if line.strip())
            except configparser.Error:issues.append('invalid_setup_cfg')
        if not dependencies and not requires_python and any(n in files for n in ('setup.py','Pipfile','poetry.lock','uv.lock')):
            issues.append('unsupported_project_metadata')
        if files.get('pyproject.toml'):
            try:
                tools=tomllib.loads(files['pyproject.toml']).get('tool',{})
                if 'poetry' in tools and not dependencies:issues.append('poetry_metadata_requires_intervention')
                requested=tools.get('mist',{}).get('python-environment')
                if requested is not None:
                    if not isinstance(requested,str) or not ENV_NAME.fullmatch(requested):issues.append('invalid_mist_python_environment')
                    else:python_environment=requested
            except (ValueError,AttributeError,TypeError):pass
        return {'files':files,'dependencies':dependencies,'requires_python':requires_python,'issues':issues,'python_environment':python_environment}

    def prepare(self,action,args):
        configuration=self.configuration();environment=None;tree=None;packages=None;wheel_names=()
        if action=='create':
            environment=args.environment
            if not ENV_NAME.fullmatch(environment):raise FileReadError('Nome inválido: .venv ou .venv-nome.')
            if environment in self.names():raise WorkspaceConflict('Ambiente já existe; não será sobrescrito.')
            argv=[('/usr/bin/python3' if args.interpreter=='auto' else args.interpreter),'-I','-m','venv','--copies']
            argv.append('/environment')
            if args.interpreter=='auto':
                try:cached=self.tree('.mist-wheels',wheels=True)
                except DependencyCacheMissing:cached=None
                if cached:wheel_names=tuple(path for path,_,_,link in cached.entries if link is None and path.endswith('.whl'))
        elif action=='discover':argv=['/usr/bin/python3','-I','-c',PROBE,'discover']
        else:
            if args.environment is not None and args.interpreter!='auto':
                raise FileReadError('Escolha environment ou interpreter; a combinação só é válida na criação.')
            try:
                environment=self.selected(args.environment) if args.interpreter=='auto' else None
                tree=self.tree(environment) if environment else None
            except FileReadError as exc:
                if action!='inspect':raise
                return EnvironmentPlan(action,args,None,environment,None,None,configuration,
                    'Inspecionar ambiente Python: '+str(exc),diagnostic=str(exc))
            python='/environment/bin/python' if tree else '/usr/bin/python3' if args.interpreter=='auto' else args.interpreter
            if action=='inspect':argv=[python,'-I','-c',PROBE,'inspect']
            elif action=='install':
                if tree is None:raise DevelopmentEnvironmentMissing('Crie um ambiente virtual antes de instalar dependências.')
                packages=self.tree('.mist-wheels',wheels=True)
                if not packages.entries:raise DependencyCacheMissing('Nenhum wheel local disponível.')
                requirements=args.requirements or configuration['dependencies']
                for requirement in requirements:
                    parsed=Requirement(requirement)
                    if parsed.url:raise FileReadError('URLs e caminhos não são aceitos; utilize wheels locais.')
                if not requirements:raise FileReadError('Nenhuma dependência configurada; informe requirements.')
                argv=[python,'-I','-c',INSTALL,json.dumps(requirements)]
            elif action=='run':
                if tree:self.check_compatibility(tree,configuration)
                self.workspace.snapshot(args.path).text
                argv=[python,'-u','/workspace/'+args.path,*args.arguments]
            else:raise ValueError('Unknown environment operation')
        if args.interpreter!='auto' and not INTERPRETER.fullmatch(args.interpreter):raise FileReadError('Interpretador suportado: /usr/bin/python3[.versão].')
        if action!='discover':argv=select_argv(argv,args.interpreter,configuration,wheel_names=wheel_names)
        request=RunRequest(argv=argv,cwd=args.cwd,timeout_seconds=args.timeout_seconds,
            output_limit_bytes=args.output_limit_bytes,pty=getattr(args,'pty',False),interactive=getattr(args,'interactive',False),
            stdin=getattr(args,'stdin',''),env=getattr(args,'env',{}),memory_mb=512,cpu_seconds=60)
        plan=self.workspace.execution_runtime.prepare(request)
        images=[]
        if tree:images.append(RuntimeImage('/environment',tree.entries))
        if packages:images.append(RuntimeImage('/packages',packages.entries))
        plan=replace(plan,images=tuple(images),input_digest=self.workspace.verification_snapshot()[0] if action!='discover' else None)
        binding={'request':args.model_dump(mode='json'),'action':action,'environment':tree.digest if tree else None,
                 'wheels':packages.digest if packages else None,'configuration':configuration}
        plan=replace(plan,audit=plan.audit.model_copy(update={'request_sha256':hashlib.sha256(json.dumps(binding,sort_keys=True).encode()).hexdigest()}))
        preview=plan.preview+'\nPython: '+(environment or args.interpreter)+'\nOperação: '+action
        if action in ('create','install'):
            preview+='\nAlteração atômica do ambiente '+environment+'. Sem rede, sem pacotes globais. Scripts/binários de dependências só executam no isolamento.'
        if tree:preview+='\nDigest do ambiente: '+tree.digest
        return EnvironmentPlan(action,args,plan,environment,tree,packages,configuration,preview)

    def revalidate(self,plan):
        self.workspace._anchor()
        if plan.configuration!=self.configuration():raise WorkspaceConflict('Configuração alterada desde a autorização.')
        if plan.action=='create':
            if plan.environment in self.names():raise WorkspaceConflict('Ambiente criado por outra operação.')
        elif plan.tree:
            current=self.tree(plan.environment)
            if current.digest!=plan.tree.digest or current.identity!=plan.tree.identity:
                raise WorkspaceConflict('Ambiente alterado desde a autorização.')
        if plan.packages and self.tree('.mist-wheels',wheels=True).digest!=plan.packages.digest:
            raise WorkspaceConflict('Wheels alterados desde a autorização.')

    def attach(self,runtime_plan,environment=None):
        name=self.selected(environment)
        configuration=self.configuration()
        tree=self.tree(name) if name else None
        if tree:self.check_compatibility(tree,configuration)
        request=RunRequest.model_validate_json(runtime_plan.request_json)
        argv=['/environment/bin/python' if tree else request.argv[0],*request.argv[1:]]
        argv=select_argv(argv,'auto',configuration)
        request=request.model_copy(update={'argv':argv})
        # Caller owns revalidation of this immutable selection before dispatch.
        return replace(runtime_plan,request_json=request.model_dump_json(),images=(RuntimeImage('/environment',tree.entries),) if tree else (),launch_error=None,
            input_digest=self.workspace.verification_snapshot()[0],
            preview=runtime_plan.preview+'\nPython efetivo: '+(name or 'seleção automática compatível')+'\nrequires-python: '+configuration['requires_python']+
                ('\nDigest do ambiente: '+tree.digest if tree else ''),
            audit=runtime_plan.audit.model_copy(update={'argv_sha256':hashlib.sha256(json.dumps(request.argv,ensure_ascii=False).encode()).hexdigest()}))

    @staticmethod
    def check_compatibility(tree,configuration):
        if configuration['issues']:raise FileReadError('Configuração requer diagnóstico antes da preparação/execução.')
        cfg=next((b for p,b,m,l in tree.entries if p=='pyvenv.cfg'),b'').decode('utf-8')
        version=re.search(r'^version\s*=\s*(\S+)',cfg,re.M)
        try:compatible=version is not None and Version(version[1]) in SpecifierSet(configuration['requires_python'])
        except (InvalidVersion,InvalidSpecifier):compatible=False
        if not compatible:raise FileReadError('Versão Python incompatível com requires-python.')

    def execute(self,plan,context):
        if plan.action in ('create','install'):
            from mist.environment_lock import environment_lock
            with environment_lock(self.workspace.root, plan.environment):
                return self._execute(plan, context)
        return self._execute(plan, context)

    def _execute(self,plan,context):
        from mist.runtime_tools import run_process
        context.effect_known=True
        self.revalidate(plan)
        if plan.action not in ('create','install'):
            context.prepared=plan.runtime_plan
            try:process=run_process(plan.arguments,context)
            finally:context.prepared=plan
            if plan.action in ('inspect','discover') and process.cleanup_complete:
                # The fixed probe runs against read-only images; launching that
                # probe is not a mutation of the project or its environment.
                context.effect_state='none';context.effect_known=True
            return process
        # Artifacts never write directly into an existing environment. A failed,
        # cancelled or stale operation discards staging and keeps the original.
        with tempfile.TemporaryDirectory(prefix='mist-python-') as temporary:
            export=str(Path(temporary)/'environment')
            images=[RuntimeImage('/environment',plan.tree.entries if plan.tree else (),export)]
            if plan.packages:images.append(RuntimeImage('/packages',plan.packages.entries))
            runtime_plan=replace(plan.runtime_plan,images=tuple(images))
            context.prepared=runtime_plan
            try:process=run_process(plan.arguments,context)
            finally:context.prepared=plan
            if process.status!='exited' or process.exit_code!=0 or not process.cleanup_complete:return process
            context.execution.check();self.revalidate(plan)
            fd=os.open(export,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:built=tree_from_fd(fd)
            finally:os.close(fd)
            # Validate the venv before publication, including external links.
            if not any(p=='pyvenv.cfg' for p,b,m,l in built.entries):raise FileReadError('Criação não produziu ambiente virtual.')
            try:self.check_compatibility(built,plan.configuration)
            except FileReadError:
                context.failure_code='verification_failed';context.terminal_status='failed'
                return process
            self._commit(plan,export,context)
            return process

    def _commit(self,plan,export,context):
        # Stage under the same filesystem, then atomically NOREPLACE or EXCHANGE.
        # Random private directory is not a model path and never escapes root.
        root=self.workspace._fd
        name='.mist-staging-'+os.urandom(12).hex()
        os.mkdir(name,mode=0o700,dir_fd=root)
        destination=Path('/proc/self/fd')/str(root)/name
        keep=False
        try:
            shutil.copytree(export,destination,dirs_exist_ok=True,symlinks=True)
            # Flush generated payloads before publication. No fsync through links.
            for directory,dirs,files in os.walk(destination):
                for file in files:
                    path=Path(directory)/file
                    if path.is_symlink():continue
                    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
                    try:os.fsync(fd)
                    finally:os.close(fd)
            for directory,dirs,files in os.walk(destination,topdown=False):
                fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:os.fsync(fd)
                finally:os.close(fd)
            with self.workspace._mutation_lock:
                context.execution.check();self.revalidate(plan)
                rename_atomic(root,name,plan.environment,2 if plan.tree else 1)
                if plan.tree:
                    # Close the check/rename race: never discard an unverified
                    # displaced environment, even if an external writer ignores
                    # Mist's workspace lock.
                    keep=True;matches=False
                    try:
                        oldfd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=root)
                        try:old=tree_from_fd(oldfd)
                        finally:os.close(oldfd)
                        without_ctime=lambda v:v[:5]+v[6:]
                        matches=old.digest==plan.tree.digest and without_ctime(old.identity)==without_ctime(plan.tree.identity)
                    except (OSError,FileReadError):pass
                    if not matches:
                        restored=False
                        try:rename_atomic(root,name,plan.environment,2);restored=True
                        except OSError:pass
                        context.applied({'text':'Conflito no commit; cópias preservadas para revisão.',
                            'environment':plan.environment,'recovery_path':name,'restored':restored,'durable':False})
                        raise AppliedChangeError(context.data)
                context.effect_state='applied';context.effect_known=True
                try:os.fsync(root)
                except OSError:
                    context.applied({'text':'Ambiente publicado, mas durabilidade não confirmada.',
                        'environment':plan.environment,'recovery_path':name if keep else None,'published':True,'durable':False})
                    raise AppliedChangeError(context.data) from None
                keep=False
        finally:
            # After exchange this is the old tree; remove it without following
            # links. Python's rmtree uses descriptor-safe traversal on Linux.
            if not keep:
                try:shutil.rmtree(name,dir_fd=root)
                except FileNotFoundError:pass


def dependency_report(configuration,probe):
    installed={re.sub('[-_.]+','-',k).lower():v for k,v in probe.get('packages',{}).items()}
    issues=list(configuration['issues']);dependencies=[];version=probe.get('version','')
    if probe.get('dependency_check') and probe['dependency_check'].get('exit_code')!=0:
        issues.append('installed_dependency_conflict')
    try:compatible=Version(version) in SpecifierSet(configuration['requires_python'])
    except (InvalidVersion,InvalidSpecifier):compatible=False;issues.append('invalid_python_constraint')
    if not compatible:issues.append('incompatible_python')
    for raw in configuration['dependencies']:
        try:
            requirement=Requirement(raw)
            if requirement.url:issues.append('unsupported_requirement:'+raw);continue
            marker_env={'python_version':'.'.join(version.split('.')[:2]),'python_full_version':version,'sys_platform':'linux','os_name':'posix','platform_python_implementation':'CPython'}
            if requirement.marker and not requirement.marker.evaluate(marker_env):continue
            name=re.sub('[-_.]+','-',requirement.name).lower();actual=installed.get(name)
            satisfied=actual is not None and Version(actual) in requirement.specifier
            dependencies.append({'requirement':raw,'installed':actual,'satisfied':satisfied})
            if not satisfied:issues.append('missing_or_incompatible_dependency:'+requirement.name)
            if requirement.extras:issues.append('extras_not_verified:'+requirement.name)
        except (InvalidRequirement,InvalidVersion):issues.append('invalid_requirement:'+raw[:120])
    return {'compatible':compatible,'dependencies':dependencies,'issues':issues}
