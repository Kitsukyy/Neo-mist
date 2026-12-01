"""Cross-process exclusion for Mist-managed Python environment mutations."""
from __future__ import annotations

import fcntl
import hashlib
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from mist.files import FileReadError


@contextmanager
def environment_lock(workspace_root: str | Path, environment: str):
    """Acquire a private, non-blocking lock shared by online and isolated installs."""
    root = Path(workspace_root).expanduser().resolve(strict=True)
    key = hashlib.sha256((str(root) + '\0' + environment).encode('utf-8')).hexdigest()
    base = Path(tempfile.gettempdir()) / f'mist-env-locks-{os.getuid()}'
    try:
        base.mkdir(mode=0o700, exist_ok=True)
        info = base.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise FileReadError('Pasta privada de bloqueio Python insegura.')
        fd = os.open(base / (key + '.lock'), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC |
            getattr(os, 'O_NOFOLLOW', 0), 0o600)
    except OSError:
        raise FileReadError('Não consegui preparar o bloqueio do ambiente Python.') from None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
            raise FileReadError('Arquivo de bloqueio Python inseguro.')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise FileReadError('Este ambiente já está sendo alterado por outra operação Mist.') from None
        yield
    finally:
        os.close(fd)
