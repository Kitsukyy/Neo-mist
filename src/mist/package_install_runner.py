"""TTY-side package runner; stdin/out/err belong to the visible terminal."""
from __future__ import annotations

import argparse
import os
import re
import shlex
import signal
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mist.package_tools import InstallJob, _read_job, _requirement, _trusted_system_executable, _write_job
from mist.development import tree_from_fd
from mist.environment_lock import environment_lock
from mist.workspace import rename_atomic


def _command(job: InstallJob) -> list[str]:
    if job.manager == 'pip':
        root = Path(job.workspace_root).resolve(strict=True)
        environment = job.environment
        if not environment or not re.fullmatch(r'\.(?:venv|mist-python)(?:-[A-Za-z0-9_-]{1,40})?', environment):
            raise ValueError('Ambiente Python inválido.')
        env_path = root / environment
        python = env_path / 'bin' / 'python'
        if python != Path(job.interpreter or '') or env_path.is_symlink():
            raise ValueError('O ambiente mudou antes da instalação.')
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | getattr(os, 'O_NOFOLLOW', 0))
        try:
            env_fd = os.open(environment, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC |
                getattr(os, 'O_NOFOLLOW', 0), dir_fd=root_fd)
            try:
                environment_tree = tree_from_fd(env_fd)
            finally:
                os.close(env_fd)
        finally:
            os.close(root_fd)
        if environment_tree.digest != job.environment_digest:
            raise ValueError('O ambiente mudou desde a aprovação.')
        if not python.is_file() or not os.access(python, os.X_OK):
            raise ValueError('O Python do ambiente não está disponível.')
        if Path(job.cwd).resolve(strict=True) != root:
            raise ValueError('Workspace da instalação mudou.')
        for value in job.requirements:
            _requirement(value)
        return [str(python), '-I', '-m', 'pip', '--disable-pip-version-check',
            '--no-input', 'install', '--index-url', 'https://pypi.org/simple',
            '--only-binary=:all:', '--no-cache-dir', *job.requirements]
    if job.manager == 'pacman':
        sudo, pacman = _trusted_system_executable('sudo'), _trusted_system_executable('pacman')
        if not sudo or not pacman:
            raise ValueError('pacman/sudo indisponível.')
        packages = job.packages
        if not packages or any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9@._+-]{0,127}', p) for p in packages):
            raise ValueError('Nome de pacote inválido.')
        return [sudo, pacman, '-S', '--needed', *packages]
    if job.manager == 'yay':
        yay = _trusted_system_executable('yay')
        if not yay:
            raise ValueError('yay indisponível.')
        packages = job.packages
        if not packages or any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9@._+-]{0,127}', p) for p in packages):
            raise ValueError('Nome de pacote inválido.')
        return [yay, '-S', '--needed', *packages]
    raise ValueError('Gerenciador não suportado.')


def _update(path: Path, job: InstallJob, **changes) -> InstallJob:
    value = job.model_copy(update=changes)
    _write_job(path, value)
    return value


def _open_root(job: InstallJob) -> int:
    root = Path(job.workspace_root).resolve(strict=True)
    if Path(job.cwd).resolve(strict=True) != root:
        raise ValueError('Workspace de instalação mudou.')
    return os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | getattr(os, 'O_NOFOLLOW', 0))


def _tree_digest(root_fd: int, name: str) -> str:
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | getattr(os, 'O_NOFOLLOW', 0), dir_fd=root_fd)
    try:
        return tree_from_fd(fd).digest
    finally:
        os.close(fd)


def _create_rollback_snapshot(job: InstallJob) -> str:
    """Copy and verify the current venv before pip can mutate it."""
    if job.manager != 'pip' or not job.environment or not job.environment_digest:
        raise ValueError('Snapshot pip inválido.')
    name = '.mist-pip-rollback-' + job.call_id.hex
    root = Path(job.workspace_root).resolve(strict=True)
    source = root / job.environment
    destination = root / name
    root_fd = _open_root(job)
    try:
        if _tree_digest(root_fd, job.environment) != job.environment_digest:
            raise ValueError('A .venv mudou antes da cópia de recuperação.')
        if destination.exists() or destination.is_symlink():
            raise ValueError('O caminho privado de recuperação já existe.')
        shutil.copytree(source, destination, symlinks=True)
        os.chmod(destination, 0o700)
        if _tree_digest(root_fd, name) != job.environment_digest:
            raise ValueError('A cópia de recuperação não corresponde à .venv aprovada.')
        return name
    except Exception:
        try:
            shutil.rmtree(destination)
        except OSError:
            pass
        raise
    finally:
        os.close(root_fd)


def _restore_rollback_snapshot(job: InstallJob) -> tuple[str, str | None]:
    """Restore the exact pre-install venv via an atomic directory exchange."""
    if job.manager != 'pip' or job.rollback_state != 'prepared' or not job.rollback_path:
        return 'none', None
    root_fd = _open_root(job)
    try:
        if _tree_digest(root_fd, job.rollback_path) != job.environment_digest:
            return 'conflict', job.rollback_path
        if _tree_digest(root_fd, job.environment) != job.environment_digest:
            rename_atomic(root_fd, job.rollback_path, job.environment, 2)
        if _tree_digest(root_fd, job.environment) != job.environment_digest:
            return 'conflict', job.rollback_path
        try:
            shutil.rmtree(job.rollback_path, dir_fd=root_fd)
        except OSError:
            return 'preserved', job.rollback_path
        return 'restored', None
    except (OSError, ValueError):
        return 'preserved', job.rollback_path
    finally:
        os.close(root_fd)


def _discard_rollback_snapshot(job: InstallJob) -> tuple[str, str | None]:
    if not job.rollback_path:
        return 'none', None
    root_fd = _open_root(job)
    try:
        shutil.rmtree(job.rollback_path, dir_fd=root_fd)
        return 'none', None
    except OSError:
        return 'preserved', job.rollback_path
    finally:
        os.close(root_fd)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Instalador interativo autorizado pela Mist')
    parser.add_argument('--record', required=True)
    args = parser.parse_args(argv)
    record = Path(args.record)
    job = None
    lock = None
    lock_entered = False
    try:
        job = _read_job(record)
        if job.state != 'launching':
            raise ValueError('Registro não está aguardando execução.')
        if job.manager == 'pip':
            lock = environment_lock(job.workspace_root, job.environment)
            lock.__enter__()
            lock_entered = True
        command = _command(job)
    except Exception:
        if job is not None:
            try:
                _update(record, job, state='failed', exit_code=2, completed_at=time.time())
            except Exception:
                pass
        print('Não consegui preparar a instalação com segurança; nenhum pacote foi alterado.')
        if lock_entered:
            lock.__exit__(*sys.exc_info())
        return 2

    print('Instalação solicitada pela Mist. Revise o comando e a transação abaixo.')
    if job.manager == 'pip':
        print('Apenas wheels do PyPI oficial; instalação dentro do ambiente ' + str(job.environment) + '.')
    elif job.manager == 'yay':
        print('yay roda como seu usuário. Revise o PKGBUILD e as confirmações; não use sudo yay.')
    print('$ ' + shlex.join(command))
    print('Se sudo pedir senha, digite somente neste terminal. A Mist não lê esta entrada.')
    try:
        job = _update(record, job, state='running', pid=os.getpid())
    except Exception:
        print('Não consegui registrar a execução; nenhuma instalação foi iniciada.')
        if lock_entered:
            lock.__exit__(*sys.exc_info())
        return 2
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    for signum in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(signum, interrupted)
    try:
        # Deliberately inherit this terminal's TTY. Never capture output or pipe
        # stdin: sudo/yay own their password prompt directly.
        if job.manager == 'pip':
            rollback_path = _create_rollback_snapshot(job)
            job = _update(record, job, rollback_path=rollback_path, rollback_state='prepared')
            # A fresh HOME and disabled pip configuration keep .netrc tokens,
            # user index settings and configured extra indexes out of requests.
            with tempfile.TemporaryDirectory(prefix='mist-package-home-') as clean_home:
                environment = {'HOME': clean_home, 'PATH': os.defpath,
                    'LANG': 'C.UTF-8', 'PIP_CONFIG_FILE': os.devnull}
                result = subprocess.run(command, cwd=job.cwd, env=environment,
                    shell=False, check=False)
                if result.returncode == 0:
                    check = subprocess.run([command[0], '-I', '-m', 'pip',
                        '--disable-pip-version-check', 'check'], cwd=job.cwd, env=environment,
                        shell=False, check=False)
                    if check.returncode != 0:
                        result = check
            if result.returncode != 0:
                rollback_state, recovery_path = _restore_rollback_snapshot(job)
                job = _update(record, job, state='failed', exit_code=result.returncode,
                    completed_at=time.time(), pid=os.getpid(), rollback_state=rollback_state,
                    rollback_path=recovery_path)
                if rollback_state == 'restored':
                    print('\nA instalação falhou; a .venv voltou ao snapshot anterior.')
                elif rollback_state in ('preserved', 'conflict'):
                    print('\nA instalação falhou e a recuperação precisa de revisão: ' + str(recovery_path))
            else:
                rollback_state, recovery_path = _discard_rollback_snapshot(job)
                job = _update(record, job, state='completed', exit_code=0,
                    completed_at=time.time(), pid=os.getpid(), rollback_state=rollback_state,
                    rollback_path=recovery_path)
        else:
            result = subprocess.run(command, cwd=job.cwd, shell=False, check=False)
            state = 'completed' if result.returncode == 0 else 'failed'
            job = _update(record, job, state=state, exit_code=result.returncode,
                completed_at=time.time(), pid=os.getpid())
    except KeyboardInterrupt:
        rollback_state, recovery_path = _restore_rollback_snapshot(job)
        job = _update(record, job, state='cancelled', exit_code=130,
            completed_at=time.time(), pid=os.getpid(), rollback_state=rollback_state,
            rollback_path=recovery_path)
        print('\nInstalação interrompida no terminal.' +
            (' A .venv foi restaurada.' if rollback_state == 'restored' else
             (' A recuperação precisa de revisão: ' + str(recovery_path) if recovery_path else '')))
        return 130
    except Exception:
        rollback_state, recovery_path = _restore_rollback_snapshot(job)
        job = _update(record, job, state='failed', exit_code=127,
            completed_at=time.time(), pid=os.getpid(), rollback_state=rollback_state,
            rollback_path=recovery_path)
        print('\nNão consegui iniciar o gerenciador de pacotes.')
        return 127
    finally:
        if lock_entered:
            lock.__exit__(None, None, None)
    print('\nA instalação terminou com código ' + str(job.exit_code) + '.')
    if job.manager == 'pip' and job.exit_code == 0:
        print('pip check passou; o ambiente foi atualizado. A Mist ainda não testou o comportamento do projeto.')
    if job.rollback_state == 'preserved' and job.rollback_path:
        print('O snapshot ou a instalação parcial foi preservado em ' + job.rollback_path + '.')
    print('Volte à Mist para verificar o estado. Esta mensagem não confirma os critérios do projeto.')
    return int(job.exit_code or 0)


if __name__ == '__main__':
    raise SystemExit(main())
