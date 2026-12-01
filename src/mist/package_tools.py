"""Explicit package installation through a separate, user-visible terminal.

The Mist process never reads terminal input or captures package-manager output.
In particular, sudo/yay passwords stay on the system TTY and outside the model,
audit log, task journal, and Python process arguments.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from packaging.markers import default_environment
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from pydantic import Field, field_validator, model_validator

from mist.development import ENV_NAME
from mist.files import FileReadError
from mist.tool_contracts import ToolModel, ToolSpec

_PACKAGE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9@._+-]{0,127}$')
_MAX_PACKAGES = 64


def _requirement(value: str) -> Requirement:
    try:
        result = Requirement(value)
    except InvalidRequirement:
        raise ValueError('Use um requisito PEP 508, sem URL, caminho ou opção pip.') from None
    if result.url is not None:
        raise ValueError('Instalação direta por URL ou caminho não é aceita.')
    return result


class OnlinePythonInstallInput(ToolModel):
    environment: Annotated[str, Field(pattern=ENV_NAME.pattern,
        description='Ambiente existente .venv ou .venv-nome; instala somente nele.')]
    requirements: Annotated[list[Annotated[str, Field(min_length=1, max_length=300)]],
        Field(min_length=1, max_length=_MAX_PACKAGES)]

    @field_validator('requirements')
    @classmethod
    def valid_requirements(cls, values):
        parsed = [_requirement(value) for value in values]
        normalized = [canonicalize_name(item.name) for item in parsed]
        if len(set(normalized)) != len(normalized):
            raise ValueError('Remova requisitos repetidos antes de instalar.')
        return values


class SystemPackagesInput(ToolModel):
    manager: Literal['pacman', 'yay'] = Field(description='pacman para repositórios oficiais; yay para repositórios oficiais ou AUR.')
    packages: Annotated[list[Annotated[str, Field(min_length=1, max_length=128)]],
        Field(min_length=1, max_length=_MAX_PACKAGES)]

    @field_validator('packages')
    @classmethod
    def valid_packages(cls, values):
        if any(not _PACKAGE.fullmatch(value) for value in values):
            raise ValueError('Informe nomes simples de pacotes, sem flags, URL, caminho ou texto de shell.')
        if len(set(values)) != len(values):
            raise ValueError('Remova pacotes repetidos antes de instalar.')
        return values


class InstallStatusInput(ToolModel):
    call_id: UUID = Field(description='call_id retornado pela ferramenta de instalação.')


class InstallLaunchResult(ToolModel):
    text: str
    call_id: UUID
    manager: Literal['pip', 'pacman', 'yay']
    packages: list[str]
    state: Literal['terminal_opened', 'failed'] = 'terminal_opened'


class InstallStatusResult(ToolModel):
    text: str
    state: Literal['running', 'verified', 'failed', 'cancelled', 'indeterminate', 'unknown']
    manager: Literal['pip', 'pacman', 'yay'] | None = None
    packages: list[str] = Field(default_factory=list)
    installed: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    exit_code: int | None = None
    rollback_state: Literal['none', 'prepared', 'restored', 'preserved', 'conflict'] = 'none'
    verification_scope: Literal['distribution_metadata', 'pacman_query'] | None = None


class InstallJob(ToolModel):
    call_id: UUID
    manager: Literal['pip', 'pacman', 'yay']
    packages: list[str]
    requirements: list[str] = Field(default_factory=list)
    environment: str | None = None
    interpreter: str | None = None
    environment_digest: str | None = None
    workspace_root: str
    cwd: str
    state: Literal['launching', 'running', 'completed', 'failed', 'cancelled']
    pid: int | None = None
    exit_code: int | None = None
    rollback_path: str | None = None
    rollback_state: Literal['none', 'prepared', 'restored', 'preserved', 'conflict'] = 'none'
    created_at: float
    completed_at: float | None = None

    @model_validator(mode='after')
    def consistent(self):
        if self.manager == 'pip':
            if (not self.environment or not self.interpreter or not self.environment_digest
                    or not re.fullmatch(r'[0-9a-f]{64}', self.environment_digest)
                    or not self.requirements or self.packages):
                raise ValueError('Registro pip inconsistente.')
            if not ENV_NAME.fullmatch(self.environment):
                raise ValueError('Registro contém ambiente inválido.')
            if Path(self.interpreter) != Path(self.workspace_root) / self.environment / 'bin' / 'python':
                raise ValueError('Registro aponta para Python fora do ambiente.')
            parsed = [_requirement(value) for value in self.requirements]
            if len({canonicalize_name(item.name) for item in parsed}) != len(parsed):
                raise ValueError('Registro pip contém pacotes repetidos.')
            if self.rollback_path is not None and not re.fullmatch(r'\.mist-pip-rollback-[0-9a-f]{32}', self.rollback_path):
                raise ValueError('Registro contém caminho de recuperação inválido.')
        else:
            if (self.environment is not None or self.interpreter is not None or self.environment_digest is not None
                    or self.requirements or not self.packages or self.rollback_path is not None
                    or self.rollback_state!='none'):
                raise ValueError('Registro de pacotes do sistema inconsistente.')
            if any(not _PACKAGE.fullmatch(value) for value in self.packages):
                raise ValueError('Registro contém nome de pacote inválido.')
        if not Path(self.workspace_root).is_absolute() or not Path(self.cwd).is_absolute():
            raise ValueError('Registro contém workspace inválido.')
        if Path(self.cwd) != Path(self.workspace_root):
            raise ValueError('Registro aponta para cwd diferente do workspace.')
        return self


@dataclass(frozen=True)
class InstallPlan:
    manager: str
    packages: tuple[str, ...]
    requirements: tuple[str, ...]
    environment: str | None
    interpreter: str | None
    environment_digest: str | None
    terminal: str
    terminal_path: str
    preview: str
    mode: str = 'host'


def _trusted_system_executable(name: str) -> str | None:
    path = Path('/usr/bin') / name
    try:
        info = path.stat(follow_symlinks=False)
    except OSError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
            or info.st_mode & 0o022 or not os.access(path, os.X_OK)):
        return None
    return str(path)


def _terminal() -> tuple[str, str]:
    for name in ('kitty', 'foot'):
        executable = _trusted_system_executable(name)
        if executable:
            return name, executable
    raise FileReadError('Não encontrei Kitty ou foot para abrir um terminal separado. Nada foi executado.')


def _manager_available(manager: str) -> None:
    if manager == 'pacman':
        if not _trusted_system_executable('pacman') or not _trusted_system_executable('sudo'):
            raise FileReadError('pacman ou sudo não está disponível. Nada foi instalado.')
    elif manager == 'yay' and not _trusted_system_executable('yay'):
        raise FileReadError('yay não está disponível. Nada foi instalado.')


def prepare_python(arguments: OnlinePythonInstallInput, workspace) -> InstallPlan:
    requirements = tuple(arguments.requirements)
    for value in requirements:
        _requirement(value)
    service = workspace.development_environment
    environment = service.selected(arguments.environment)
    if environment is None:
        raise FileReadError('Crie primeiro um ambiente .venv do projeto; a instalação nunca usa Python global.')
    # Validate the environment using the same descriptor-safe tree inspection
    # as python_run. Symlinked environments and paths outside the workspace fail.
    environment_tree = service.tree(environment)
    _, interpreter = service.host_interpreter(environment)
    terminal, terminal_path = _terminal()
    preview = ('Abrir terminal separado; salvar snapshot recuperável da .venv, baixar somente wheels do PyPI oficial e instalar em '
        + environment + ': ' + ', '.join(requirements)
        + '. Executará pip check e restaurará o snapshot se a instalação falhar. Não usa sudo, índice configurado pelo usuário, URL direta ou cache local.')
    return InstallPlan('pip', tuple(), requirements, environment, interpreter, environment_tree.digest,
        terminal, terminal_path, preview)


def prepare_system(arguments: SystemPackagesInput, workspace) -> InstallPlan:
    workspace._anchor()
    _manager_available(arguments.manager)
    terminal, terminal_path = _terminal()
    packages = tuple(arguments.packages)
    command = ('sudo pacman -S --needed ' if arguments.manager == 'pacman' else 'yay -S --needed ')
    preview = ('Abrir terminal separado para: ' + command + ' '.join(packages)
        + '. A senha, se necessária, será pedida diretamente pelo sudo/yay nesse terminal. '
        + ('O yay pode compilar e executar PKGBUILD do AUR no seu usuário; revise as confirmações lá. '
           if arguments.manager == 'yay' else '')
        + 'Nada será confirmado automaticamente.')
    return InstallPlan(arguments.manager, packages, tuple(), None, None, None, terminal, terminal_path, preview)


def _jobs_dir(context, *, create: bool) -> Path | None:
    audit_path = getattr(context.system.audit, 'path', None)
    if audit_path is None:
        raise FileReadError('Registro isolado indisponível; a instalação não foi iniciada.')
    directory = Path(audit_path).expanduser().absolute().parent / 'package-install-jobs'
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        info = directory.lstat()
    except FileNotFoundError:
        if not create:
            return None
        raise FileReadError('Não há registro de instalação nesta sessão.') from None
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise FileReadError('Pasta de estado de instalação insegura; nada foi executado.')
    return directory


def _write_job(path: Path, job: InstallJob, *, create: bool = False) -> None:
    directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | getattr(os, 'O_NOFOLLOW', 0))
    try:
        directory_info = os.fstat(directory_fd)
        if (directory_info.st_uid != os.getuid() or stat.S_IMODE(directory_info.st_mode) & 0o077):
            raise OSError('unsafe package job directory')
        raw = (job.model_dump_json() + '\n').encode('utf-8')
        if create:
            fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC |
                getattr(os, 'O_NOFOLLOW', 0), 0o600, dir_fd=directory_fd)
            try:
                _write_all(fd, raw)
                os.fsync(fd)
            finally:
                os.close(fd)
        else:
            current_fd = os.open(path.name, os.O_RDONLY | os.O_CLOEXEC | getattr(os, 'O_NOFOLLOW', 0),
                dir_fd=directory_fd)
            try:
                current = os.fstat(current_fd)
                if (not stat.S_ISREG(current.st_mode) or current.st_uid != os.getuid()
                        or current.st_nlink != 1 or stat.S_IMODE(current.st_mode) & 0o077):
                    raise OSError('unsafe package job record')
            finally:
                os.close(current_fd)
            temporary = f'.{path.name}.{UUID(int=int.from_bytes(os.urandom(16), "big"))}.tmp'
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC |
                getattr(os, 'O_NOFOLLOW', 0), 0o600, dir_fd=directory_fd)
            try:
                _write_all(fd, raw)
                os.fsync(fd)
            except Exception:
                try: os.unlink(temporary, dir_fd=directory_fd)
                except OSError: pass
                raise
            finally:
                os.close(fd)
            os.replace(temporary, path.name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _write_all(fd: int, raw: bytes) -> None:
    view = memoryview(raw)
    while view:
        count = os.write(fd, view)
        if count <= 0:
            raise OSError('incomplete package job record')
        view = view[count:]


def _safe_terminal_environment() -> dict[str, str]:
    # The package terminal needs desktop/session variables and the current user,
    # but deliberately does not inherit API keys, pip tokens, or arbitrary Python
    # startup variables from the Mist process.
    names = ('HOME', 'USER', 'LOGNAME', 'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE',
        'DISPLAY', 'XAUTHORITY', 'WAYLAND_DISPLAY', 'XDG_RUNTIME_DIR',
        'XDG_SESSION_TYPE', 'XDG_CURRENT_DESKTOP', 'DBUS_SESSION_BUS_ADDRESS', 'TERM')
    result = {name: os.environ[name] for name in names if os.environ.get(name)}
    result['PATH'] = '/usr/local/sbin:/usr/local/bin:/usr/bin:/bin'
    result['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
    return result


def _title(job: InstallJob) -> str:
    packages = job.requirements or job.packages
    return 'Mist: instalar ' + ', '.join(packages[:3]) + ('…' if len(packages) > 3 else '')


def _terminal_argv(terminal: str, executable: str, job: InstallJob, record: Path) -> list[str]:
    child = [sys.executable, '-m', 'mist.package_install_runner', '--record', str(record)]
    if terminal == 'kitty':
        return [executable, '--detach', '--title', _title(job), '--directory', job.cwd, '--hold', *child]
    if terminal == 'foot':
        return [executable, '--title', _title(job), '--working-directory', job.cwd, '--hold', *child]
    raise FileReadError('Terminal interativo não suportado.')


def launch_install(arguments, context) -> InstallLaunchResult:
    plan: InstallPlan = context.prepared
    directory = _jobs_dir(context, create=True)
    call_id = context.request.call_id
    record = directory / f'{call_id}.json'
    job = InstallJob(call_id=call_id, manager=plan.manager, packages=list(plan.packages),
        requirements=list(plan.requirements), environment=plan.environment, interpreter=plan.interpreter,
        environment_digest=plan.environment_digest, workspace_root=str(context.files.root),
        cwd=str(context.files.root), state='launching', created_at=time.time())
    try:
        _write_job(record, job, create=True)
        terminal, executable = plan.terminal, _trusted_system_executable(plan.terminal)
        if not executable or executable != plan.terminal_path:
            raise FileReadError('O terminal interativo deixou de estar disponível. Nada foi executado.')
        command = _terminal_argv(terminal, executable, job, record)
        # Kitty/foot create a new PTY. stdin/stdout are not relayed to Mist and
        # the password is typed into sudo/yay directly in that window.
        opened = subprocess.Popen(command, cwd=job.cwd, env=_safe_terminal_environment(),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, shell=False)
        time.sleep(0.15)
        if opened.poll() not in (None, 0):
            raise FileReadError('O terminal não abriu; nenhum pacote foi instalado.')
    except Exception:
        try:
            failed = job.model_copy(update={'state': 'failed', 'completed_at': time.time()})
            if record.exists():
                _write_job(record, failed)
        except OSError:
            pass
        context.effect_known = True
        context.failure_code = 'process_launch_failed'
        context.terminal_status = 'failed'
        context.result_recorded = True
        context.data = {'text': 'O terminal de instalação não abriu. Nenhum pacote foi confirmado.'}
        return InstallLaunchResult(text=context.data['text'],
            manager=plan.manager, packages=list(plan.requirements or plan.packages), state='failed', call_id=call_id)
    result = InstallLaunchResult(text=(f'Terminal aberto para instalar {len(plan.requirements or plan.packages)} '
        f'item(ns) com {plan.manager}. A instalação ainda não foi confirmada; a senha, se necessária, '
        'fica no prompt do sistema nesse terminal. Volte aqui quando terminar para verificar.'),
        call_id=call_id, manager=plan.manager, packages=list(plan.requirements or plan.packages))
    context.applied(result.model_dump(mode='json'))
    return result


def _read_job(path: Path) -> InstallJob:
    try:
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC |
            getattr(os, 'O_NOFOLLOW', 0))
    except OSError:
        raise FileReadError('Pasta do registro de instalação insegura.') from None
    try:
        directory_info = os.fstat(directory_fd)
        if directory_info.st_uid != os.getuid() or stat.S_IMODE(directory_info.st_mode) & 0o077:
            raise FileReadError('Pasta do registro de instalação insegura.')
        fd = os.open(path.name, os.O_RDONLY | os.O_CLOEXEC | getattr(os, 'O_NOFOLLOW', 0), dir_fd=directory_fd)
    except FileNotFoundError:
        os.close(directory_fd)
        raise
    except OSError:
        os.close(directory_fd)
        raise FileReadError('Registro de instalação indisponível ou inseguro.') from None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > 131072):
            raise FileReadError('Registro de instalação inseguro.')
        raw = bytearray()
        while len(raw) <= info.st_size:
            chunk = os.read(fd, min(65536, info.st_size + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        if len(raw) != info.st_size or identity_from_stat(info) != identity_from_stat(os.fstat(fd)):
            raise FileReadError('Registro de instalação mudou durante a leitura.')
        return InstallJob.model_validate_json(raw)
    except (ValueError, OSError):
        raise FileReadError('Registro de instalação indisponível ou incompleto.') from None
    finally:
        os.close(fd)
        os.close(directory_fd)


def identity_from_stat(info) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _pid_exists(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as stream:
            command = stream.read(4096)
        stat_fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
        if not command or b'mist.package_install_runner' not in command or stat_fields[0] == 'Z':
            return False
        os.kill(pid, 0)
        return True
    except (FileNotFoundError, ProcessLookupError, IndexError, PermissionError):
        return False


def _verify_job(job: InstallJob, workspace) -> tuple[list[str], list[str]]:
    installed: list[str] = []
    missing: list[str] = []
    if job.manager == 'pip':
        try:
            tree = workspace.development_environment.tree(job.environment)
        except (FileReadError, TypeError):
            return [], list(job.requirements)
        from email.parser import BytesParser
        metadata = {}
        configuration = next((content for path, content, _, _ in tree.entries if path == 'pyvenv.cfg'), None)
        if configuration is None:
            return [], list(job.requirements)
        config_text = configuration.decode('utf-8', errors='replace')
        match = re.search(r'^version\s*=\s*(\d+\.\d+\.\d+)', config_text, re.M)
        if match is None:
            return [], list(job.requirements)
        markers = default_environment()
        markers['python_full_version'] = match.group(1)
        markers['python_version'] = '.'.join(match.group(1).split('.')[:2])
        for path, content, _, _ in tree.entries:
            if content is None or not path.endswith('.dist-info/METADATA'):
                continue
            try:
                message = BytesParser().parsebytes(content)
                name, version = message.get('Name'), message.get('Version')
                if name and version:
                    metadata[canonicalize_name(name)] = version
            except (ValueError, TypeError):
                continue
        for value in job.requirements:
            requirement = _requirement(value)
            if requirement.marker and not requirement.marker.evaluate(markers):
                continue
            version = metadata.get(canonicalize_name(requirement.name))
            try:
                satisfied = version is not None and requirement.specifier.contains(Version(version), prereleases=True)
            except InvalidVersion:
                satisfied = False
            if satisfied:
                installed.append(requirement.name + ' ' + version)
            else:
                missing.append(value)
        return installed, missing
    pacman = _trusted_system_executable('pacman')
    if pacman is None:
        return [], list(job.packages)
    safe_env = {key: value for key, value in _safe_terminal_environment().items()
                if key in ('HOME', 'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE')}
    for package in job.packages:
        try:
            query = subprocess.run([pacman, '-Q', '--', package], cwd=job.cwd, env=safe_env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, timeout=8, check=False, shell=False)
        except (OSError, subprocess.TimeoutExpired):
            query = None
        if query is not None and query.returncode == 0:
            installed.append(query.stdout.strip()[:256])
        else:
            missing.append(package)
    return installed, missing


def check_install_status(arguments: InstallStatusInput, context) -> InstallStatusResult:
    directory = _jobs_dir(context, create=False)
    if directory is None:
        return InstallStatusResult(text='Não encontrei o registro desta instalação; confira o terminal antes de repetir.',
            state='unknown')
    path = directory / f'{arguments.call_id}.json'
    try:
        job = _read_job(path)
    except FileNotFoundError:
        return InstallStatusResult(text='Não encontrei o registro desta instalação; confira o terminal antes de repetir.',
            state='unknown')
    if Path(job.workspace_root).resolve() != Path(context.files.root).resolve():
        raise FileReadError('Esta instalação pertence a outro workspace.')
    if job.state in ('launching', 'running'):
        if job.state == 'launching' and time.time() - job.created_at > 90:
            return InstallStatusResult(text='O terminal não confirmou que iniciou a instalação. Confira a janela antes de tentar novamente.',
                state='indeterminate', manager=job.manager, packages=job.requirements or job.packages)
        if job.state == 'running' and not _pid_exists(job.pid):
            note=(' O snapshot da .venv permanece em '+job.rollback_path+'; confira-o antes de repetir.'
                  if job.rollback_state=='prepared' and job.rollback_path else '')
            return InstallStatusResult(text='O terminal terminou sem registrar o resultado. Confira a janela; não vou afirmar que instalou.'+note,
                state='indeterminate', manager=job.manager, packages=job.requirements or job.packages,
                rollback_state=job.rollback_state)
        return InstallStatusResult(text='A instalação continua no terminal separado. Digite a senha somente no prompt do sudo/yay dessa janela.',
            state='running', manager=job.manager, packages=job.requirements or job.packages)
    if job.state == 'cancelled':
        return InstallStatusResult(text='A instalação foi interrompida no terminal.', state='cancelled',
            manager=job.manager, packages=job.requirements or job.packages, exit_code=job.exit_code)
    if job.state != 'completed' or job.exit_code != 0:
        if job.rollback_state=='restored':
            message='A instalação falhou e a .venv foi restaurada ao estado anterior.'
        elif job.rollback_state in ('preserved','conflict') and job.rollback_path:
            message='A instalação falhou; confira a recuperação preservada em '+job.rollback_path+'.'
        else:
            message='A instalação terminou sem sucesso. Consulte a saída no terminal separado.'
        return InstallStatusResult(text=message, state='failed', manager=job.manager,
            packages=job.requirements or job.packages, exit_code=job.exit_code, rollback_state=job.rollback_state)
    installed, missing = _verify_job(job, context.files)
    verified = not missing
    return InstallStatusResult(text=('Metadados e versões conferidos na .venv: ' + ', '.join(installed)
        if verified else 'A instalação terminou, mas ainda faltam dependências: ' + ', '.join(missing)),
        state='verified' if verified else 'failed', manager=job.manager,
        packages=job.requirements or job.packages, installed=installed, missing=missing, exit_code=job.exit_code,
        rollback_state=job.rollback_state, verification_scope='distribution_metadata' if job.manager=='pip' else 'pacman_query')


def register_package_tools(registry) -> None:
    registry.register(ToolSpec(name='python_install_dependencies_online',
        description=('Baixar requirements PEP 508 sem URL/caminho e instalar somente em .venv existente, '
            'usando wheels do PyPI oficial num terminal Kitty/foot separado. Sem sudo, sem config/token pip '
            'do usuário e sempre com aprovação específica; depois use system_install_status(call_id).'),
        capability='execute', effects='external', max_output_bytes=65536),
        OnlinePythonInstallInput, InstallLaunchResult, launch_install, prepare=prepare_python)
    registry.register(ToolSpec(name='install_system_packages',
        description=('Instalar nomes exatos de pacotes Arch via pacman ou yay num terminal Kitty/foot separado. '
            'Aprovação humana obrigatória. pacman usa sudo; yay roda como usuário. A senha fica no prompt '
            'do sistema nesse terminal e nunca é coletada pela Mist. Sem sudo yay, --noconfirm ou shell livre. '
            'yay/AUR pode compilar PKGBUILD; revise o que o terminal mostrar. Não significa que a instalação já terminou.'),
        capability='execute', effects='external', max_output_bytes=65536),
        SystemPackagesInput, InstallLaunchResult, launch_install, prepare=prepare_system)
    registry.register(ToolSpec(name='system_install_status',
        description=('Verificar se uma instalação pip/pacman/yay anterior terminou e conferir metadados/versões sem rede nem sudo. '
            'Isso não prova o comportamento do projeto. Use o call_id retornado pela instalação; ausência de recibo nunca comprova sucesso.'),
        capability='read'), InstallStatusInput, InstallStatusResult, check_install_status)
