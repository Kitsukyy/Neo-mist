"""Explicit local UTF-8 viewer. No model, memory, writes, or automatic discovery."""
from dataclasses import dataclass
import os
from pathlib import PurePosixPath
import stat

MAX_BYTES = 65536
MAX_ENTRIES = 200
MAX_SCANNED = 1000
EXTENSIONS = frozenset(('.txt', '.md'))


class FileReadError(Exception):
    pass

class WorkspacePathMissing(FileReadError):
    """A valid path was absent inside an anchored authorized root."""
    pass


@dataclass(frozen=True)
class FileListing:
    entries: tuple[tuple[str, str], ...]
    truncated: bool


def _parts(relative, *, directory=False):
    if not isinstance(relative, str) or '\x00' in relative or '\\' in relative:
        raise FileReadError('Caminho relativo inválido.')
    if relative == '.' and directory:
        return ()
    parts = relative.split('/')
    if relative.startswith('/') or len(parts) > 16 or any(not part or part.startswith('.') for part in parts):
        raise FileReadError('Use um caminho relativo dentro da pasta, sem itens ocultos ou .. .')
    return tuple(parts)


def terminal_text(text, *, multiline=True):
    # Render escape/control characters visibly instead of letting file text control the terminal.
    return ''.join(c if ((multiline and c in '\n\t') or c.isprintable()) else f'\\u{ord(c):04x}' for c in text)


class LocalFiles:
    def __init__(self, root, *, extensions=EXTENSIONS):
        self.extensions = frozenset(extensions)
        self._fd = None
        try:
            if (os.name != 'posix' or not all(hasattr(os, name) for name in
                    ('O_DIRECTORY', 'O_NOFOLLOW', 'O_CLOEXEC', 'O_NONBLOCK'))):
                raise FileReadError('Leitor disponível apenas em sistemas POSIX com abertura segura por pasta.')
            if not isinstance(root, str) or not root.startswith('/') or '\x00' in root:
                raise FileReadError('Escolha explicitamente uma pasta com caminho absoluto.')
            parts = root.split('/')[1:]
            if any(part in ('.', '..') for part in parts):
                raise FileReadError('Pasta raiz inválida.')
            fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            try:
                for part in filter(None, parts):
                    new = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                    os.close(fd)
                    fd = new
                self._fd = fd
            except BaseException:
                os.close(fd)
                raise
        except OSError:
            raise FileReadError('Pasta indisponível ou contém link simbólico. Nada foi lido.') from None

    def close(self):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _directory(self, parts):
        if self._fd is None:
            raise FileReadError('Leitor fechado.')
        # dup shares the directory cursor. Interleaved scans or directory
        # mutations can otherwise skip entries (notably on Btrfs). Keep the
        # same anchored directory, with an independent open-file description.
        fd = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                     dir_fd=self._fd)
        try:
            for part in parts:
                new = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                os.close(fd)
                fd = new
            return fd
        except BaseException:
            os.close(fd)
            raise

    def read(self, relative):
        parts = _parts(relative)
        if PurePosixPath(parts[-1]).suffix.casefold() not in self.extensions:
            raise FileReadError('Formato não permitido. Escolha .txt ou .md.')
        directory = fd = None
        try:
            directory = self._directory(parts[:-1])
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise FileReadError('Escolha um arquivo regular, sem links.')
            if info.st_size > MAX_BYTES:
                raise FileReadError('Arquivo maior que o limite de 64 KiB. Conteúdo não exibido.')
            chunks, size = [], 0
            while size <= MAX_BYTES:
                chunk = os.read(fd, min(8192, MAX_BYTES + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            if size > MAX_BYTES:
                raise FileReadError('Arquivo maior que o limite de 64 KiB. Conteúdo não exibido.')
            payload = b''.join(chunks)
            if b'\x00' in payload:
                raise FileReadError('Arquivo binário não permitido.')
            try:
                return payload.decode('utf-8-sig')
            except UnicodeDecodeError:
                raise FileReadError('Arquivo não está em UTF-8. Conteúdo não exibido.') from None
        except OSError:
            raise FileReadError('Arquivo indisponível, fora do escopo ou contém link. Nada foi exibido.') from None
        finally:
            if fd is not None:
                os.close(fd)
            if directory is not None:
                os.close(directory)

    def list(self, relative='.'):
        parts = _parts(relative, directory=True)
        fd = None
        try:
            fd = self._directory(parts)
            entries, truncated = [], False
            with os.scandir(fd) as scan:
                for index, entry in enumerate(scan):
                    if index >= MAX_SCANNED:
                        truncated = True
                        break
                    if entry.name.startswith('.') or entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        kind = 'pasta'
                    elif entry.is_file(follow_symlinks=False) and PurePosixPath(entry.name).suffix.casefold() in self.extensions:
                        kind = 'arquivo'
                    else:
                        continue
                    if len(entries) >= MAX_ENTRIES:
                        truncated = True
                        break
                    entries.append((entry.name, kind))
            return FileListing(tuple(sorted(entries)), truncated)
        except OSError:
            raise FileReadError('Pasta indisponível ou contém link. Nada foi listado.') from None
        finally:
            if fd is not None:
                os.close(fd)
