"""Descriptor-scoped workspaces, approved snapshots and recoverable atomic commits."""
from dataclasses import dataclass
import ctypes
import difflib
import hashlib
import json
import os
from pathlib import PurePosixPath
import secrets
import stat
from threading import RLock

from mist.files import LocalFiles, FileReadError, WorkspacePathMissing, MAX_BYTES, _parts
from mist.errors import MistError

CODE_EXTENSIONS = frozenset(('.md','.txt','.py','.js','.ts','.tsx','.jsx','.css','.html','.json',
    '.toml','.yaml','.yml','.rs','.go','.java','.c','.h','.cpp','.sh','.sql','.svg','.ini','.cfg'))

class WorkspaceConflict(FileReadError):
    pass

class AppliedChangeError(Exception):
    def __init__(self, data):
        self.data = data
        self.diff = data.get('diff', '')
        super().__init__('Efeito aplicado ou recuperação necessária; revise o recibo.')

@dataclass(frozen=True)
class Snapshot:
    path: str
    content: bytes
    identity: tuple
    directory: bool = False
    @property
    def digest(self):
        return hashlib.sha256(self.content).hexdigest()
    @property
    def text(self):
        try:
            if b'\0' in self.content:
                raise ValueError()
            return self.content.decode('utf-8-sig')
        except (ValueError, UnicodeError):
            raise FileReadError('Arquivo binário ou codificação diferente de UTF-8.') from None

@dataclass(frozen=True)
class Change:
    operation: str
    path: str
    before: Snapshot | None
    after: bytes | None
    preview: str
    parent: tuple


def identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_uid, info.st_gid)


def manifest_digest(files, directories):
    """Content/executable-mode identity, shared by runtime and verification."""
    values=[(s.path,s.digest,stat.S_IMODE(s.identity[2]) & 0o111) for s in files]
    return hashlib.sha256(json.dumps([sorted(values),sorted(directories)],ensure_ascii=False).encode()).hexdigest()


def rename_atomic(directory, source, destination, flag):
    """Linux NOREPLACE/EXCHANGE; fail closed where the primitive is unavailable."""
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, 'renameat2', None)
    if rename is None:
        raise FileReadError('Commit seguro indisponível nesta plataforma.')
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(directory, os.fsencode(source), directory, os.fsencode(destination), flag):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


class WorkspaceManager(LocalFiles):
    """One explicitly authorized root. No symlinks, hidden paths or implicit roots."""
    def __init__(self, root):
        super().__init__(root, extensions=CODE_EXTENSIONS)
        self.root = root
        self._root_identity = identity(os.fstat(self._fd))[:2]
        self._mutation_lock = RLock()

    @property
    def development_environment(self):
        with self._mutation_lock:
            if self._fd is None:raise FileReadError('Workspace fechado.')
            if getattr(self,'_development_environment',None) is None:
                from mist.development import DevelopmentEnvironmentManager
                self._development_environment=DevelopmentEnvironmentManager(self)
            return self._development_environment

    @property
    def execution_runtime(self):
        with self._mutation_lock:
            if self._fd is None:raise FileReadError('Workspace fechado.')
            if getattr(self,'_execution_runtime',None) is None:
                from mist.runtime import ExecutionRuntime
                self._execution_runtime=ExecutionRuntime(self)
            return self._execution_runtime

    def execution_directory(self,path):
        self._anchor()
        try:return self._directory(_parts(path,directory=True))
        except FileNotFoundError:raise WorkspacePathMissing('cwd não encontrado na raiz autorizada.') from None
        except OSError:raise FileReadError('cwd indisponível, fora da raiz ou contém link.') from None

    def verification_snapshot(self):
        entries,truncated=self.walk(depth=16,limit=200)
        if truncated:raise FileReadError('Snapshot de verificação excede os limites do workspace.')
        files=[];directories=[]
        for path,kind in entries:
            if kind=='arquivo':
                snapshot=self.snapshot(path);snapshot.text
                files.append(snapshot)
            else:directories.append(path)
        digest=manifest_digest(files,directories)
        environments=self.development_environment.names()
        if environments:
            values=[]
            for name in environments:
                try:values.append((name,self.development_environment.tree(name).digest))
                except FileReadError:
                    # An unusable environment must not prevent creating a new,
                    # explicitly selected one. Never follow its external links.
                    try:
                        info=os.stat(name,dir_fd=self._fd,follow_symlinks=False)
                        values.append((name,'unavailable',identity(info),
                            os.readlink(name,dir_fd=self._fd) if stat.S_ISLNK(info.st_mode) else None))
                    except FileNotFoundError:values.append((name,'disappeared'))
            digest=hashlib.sha256(json.dumps([digest,values]).encode()).hexdigest()
        return digest,{s.path:s.digest for s in files}

    def close(self):
        runtime=getattr(self,'_execution_runtime',None)
        if runtime is not None:runtime.close()
        super().close()

    def _anchor(self):
        # A moved/replaced root must never silently select a new workspace.
        with LocalFiles(self.root, extensions=self.extensions) as current:
            if identity(os.fstat(current._fd))[:2] != self._root_identity:
                raise WorkspaceConflict('A pasta autorizada foi movida ou substituída.')

    def snapshot(self, path, *, directory=False):
        parts = _parts(path)
        if not directory and PurePosixPath(parts[-1]).suffix.casefold() not in self.extensions:
            raise FileReadError('Formato de arquivo não autorizado.')
        self._anchor()
        try:parent = self._directory(parts[:-1])
        except FileNotFoundError:raise WorkspacePathMissing('Pasta pai não encontrada na raiz autorizada.') from None
        except OSError:raise FileReadError('Pasta pai indisponível ou contém link.') from None
        fd = None
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
            fd = os.open(parts[-1], flags | (os.O_DIRECTORY if directory else 0), dir_fd=parent)
            before = os.fstat(fd)
            if directory:
                if os.listdir(fd):
                    raise FileReadError('Apenas diretórios vazios podem ser excluídos.')
                payload = b''
            else:
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > MAX_BYTES:
                    raise FileReadError('Arquivo não regular, com links ou maior que 64 KiB.')
                chunks=[];size=0
                while size<=MAX_BYTES:
                    chunk=os.read(fd,min(8192,MAX_BYTES+1-size))
                    if not chunk:break
                    chunks.append(chunk);size+=len(chunk)
                payload=b''.join(chunks)
                if len(payload) > MAX_BYTES:
                    raise FileReadError('Arquivo maior que 64 KiB.')
            after = os.fstat(fd)
            if identity(before) != identity(after):
                raise WorkspaceConflict('Arquivo alterado durante a leitura.')
            return Snapshot(path, payload, identity(after), directory)
        except FileNotFoundError:
            raise WorkspacePathMissing('Arquivo não encontrado na raiz autorizada.') from None
        except OSError:
            raise FileReadError('Caminho indisponível, contém link ou está fora do escopo.') from None
        finally:
            if fd is not None: os.close(fd)
            os.close(parent)

    def read(self, path):
        return self.snapshot(path).text

    def list(self, path='.'):
        self._anchor()
        return super().list(path)

    def prepare(self, operation, path, *, content=None, old=None, new=None, edits=None,
                expected_digest=None, directory=False):
        parts = _parts(path)
        self._anchor()
        try:parent = self._directory(parts[:-1])
        except FileNotFoundError:raise WorkspacePathMissing('Pasta pai não encontrada na raiz autorizada.') from None
        except OSError:raise FileReadError('Pasta pai indisponível ou contém link.') from None
        try:
            parent_id = identity(os.fstat(parent))[:2]
            if operation in ('create_file','create_directory'):
                try: os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError: pass
                else: raise WorkspaceConflict('O destino já existe; criação não sobrescreve caminhos.')
                before = None
            else:
                before = self.snapshot(path, directory=directory)
                if expected_digest is not None and expected_digest != before.digest:
                    raise WorkspaceConflict('A versão esperada do arquivo não corresponde à atual.')
            after = None
            if operation == 'create_file':
                if PurePosixPath(path).suffix.casefold() not in self.extensions:
                    raise FileReadError('Formato de arquivo não autorizado.')
                after = content.encode('utf-8')
            elif operation in ('edit_file','apply_patch'):
                if before.identity[6]!=os.getuid():
                    raise FileReadError('Edição exige arquivo pertencente ao usuário atual.')
                fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
                try:
                    if identity(os.fstat(fd))!=before.identity:
                        raise WorkspaceConflict('Arquivo alterado durante a preparação.')
                    if hasattr(os,'listxattr') and 'system.posix_acl_access' in os.listxattr(fd):
                        raise FileReadError('Arquivo com ACL exige preservação de metadados ainda não disponível.')
                finally:os.close(fd)
                text = before.text
                if operation == 'edit_file':
                    if not old or text.count(old) != 1:
                        raise WorkspaceConflict('Trecho original ausente ou ambíguo.')
                    text = text.replace(old, new, 1)
                else:
                    # Coordinates refer to the same base, never to intermediate edits.
                    lines = text.splitlines(keepends=True)
                    previous_end = 0;previous_start=0
                    for item in sorted(edits, key=lambda item: item.start_line):
                        if (item.start_line <= max(previous_end,previous_start) or item.end_line < item.start_line-1
                                or item.end_line > len(lines) or item.start_line>len(lines)+1):
                            raise WorkspaceConflict('Intervalos de patch inválidos ou sobrepostos.')
                        if ''.join(lines[item.start_line-1:item.end_line]) != item.old:
                            raise WorkspaceConflict('O contexto do patch não corresponde ao arquivo.')
                        previous_end = item.end_line
                        previous_start = item.start_line
                    for item in sorted(edits, key=lambda item: item.start_line, reverse=True):
                        lines[item.start_line-1:item.end_line] = [item.new]
                    text = ''.join(lines)
                after = (b'\xef\xbb\xbf' if before.content.startswith(b'\xef\xbb\xbf') else b'') + text.encode('utf-8')
            if after is not None:
                if len(after) > MAX_BYTES or b'\0' in after:
                    raise FileReadError('Conteúdo binário ou maior que 64 KiB não permitido.')
            if before is not None and not before.directory: before.text  # Refuse binary deletion too.
            left = before.text if before is not None and not before.directory else ''
            right = after.decode('utf-8-sig') if after is not None else ''
            preview=''.join(line if line.endswith('\n') else line+'\n\\ No newline at end of file\n'
                            for line in difflib.unified_diff(left.splitlines(True),right.splitlines(True),
                                fromfile=path if before else '/dev/null',
                                tofile='/dev/null' if operation=='delete_path' else path))
            if not preview: preview = f'{operation}: {path}'
            return Change(operation, path, before, after, preview, parent_id)
        except OSError:
            raise FileReadError('Não foi possível preparar o caminho autorizado.') from None
        finally:
            os.close(parent)

    def _matches(self, parent, name, snapshot, *, renamed=False):
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        actual = identity(info)
        # Rename itself may update ctime; data, inode, mode and mtime must still match.
        expected=snapshot.identity
        if (actual[:5]+actual[6:] if renamed else actual) != (expected[:5]+expected[6:] if renamed else expected):
            return False
        if snapshot.directory:
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            try: return not os.listdir(fd)
            finally: os.close(fd)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            return os.read(fd, MAX_BYTES+1) == snapshot.content and identity(os.fstat(fd)) == actual
        finally: os.close(fd)

    def _verify_parent(self, parts, expected):
        self._anchor()
        current=self._directory(parts[:-1])
        try:
            if identity(os.fstat(current))[:2]!=expected:
                raise WorkspaceConflict('A pasta pai foi movida ou substituída.')
        finally:os.close(current)

    def commit(self, change, execution):
        with self._mutation_lock:
            self._anchor()
            parts = _parts(change.path)
            try:parent = self._directory(parts[:-1])
            except OSError:raise FileReadError('Pasta pai indisponível ou contém link.') from None
            name = parts[-1]
            temp = '.mist-' + secrets.token_hex(12)
            staged = False
            committed = False
            keep = False
            data = {'text':'Alteração aplicada.','path':change.path,'operation':change.operation,
                    'diff':change.preview,'durable':True,'digest':hashlib.sha256(change.after).hexdigest() if change.after is not None else None,
                    'recovery_path':None}
            try:
                if identity(os.fstat(parent))[:2] != change.parent:
                    raise WorkspaceConflict('A pasta pai mudou desde a autorização.')
                if change.before is not None and not self._matches(parent,name,change.before):
                    raise WorkspaceConflict('Arquivo alterado desde a prévia; nova autorização necessária.')
                execution.check()
                self._verify_parent(parts,change.parent)
                if change.operation == 'create_directory':
                    os.mkdir(name, 0o700, dir_fd=parent)
                    committed = True
                elif change.operation == 'delete_path':
                    rename_atomic(parent,name,temp,1)
                    staged = True;keep = True  # Never discard an unverified displaced path.
                    if not self._matches(parent,temp,change.before,renamed=True):
                        try: rename_atomic(parent,temp,name,1); staged=False;keep=False
                        except OSError: keep=True
                        if keep:
                            data.update(text='Caminho preservado para recuperação.',durable=False,recovery_path='/'.join((*parts[:-1],temp)))
                            raise AppliedChangeError(data)
                        raise WorkspaceConflict('Conflito na exclusão; caminho original preservado.')
                    try:
                        if change.before.directory: os.rmdir(temp,dir_fd=parent)
                        else: os.unlink(temp,dir_fd=parent)
                    except OSError:
                        try: rename_atomic(parent,temp,name,1);staged=False;keep=False
                        except OSError:
                            keep=True
                            data.update(durable=False,recovery_path='/'.join((*parts[:-1],temp)))
                            raise AppliedChangeError(data) from None
                        raise FileReadError('Exclusão não concluída; caminho restaurado.') from None
                    staged=False;keep=False;committed=True
                else:
                    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=parent)
                    staged=True
                    with os.fdopen(fd,'wb') as stream:
                        stream.write(change.after);stream.flush()
                        if change.before:
                            if os.fstat(stream.fileno()).st_gid!=change.before.identity[7]:
                                os.fchown(stream.fileno(),-1,change.before.identity[7])
                            os.fchmod(stream.fileno(),stat.S_IMODE(change.before.identity[2]) & 0o777)
                        os.fsync(stream.fileno())
                    execution.check()
                    self._verify_parent(parts,change.parent)
                    if change.before is None:
                        rename_atomic(parent,temp,name,1)
                        staged=False;committed=True
                    else:
                        rename_atomic(parent,temp,name,2)
                        committed=True
                        if not self._matches(parent,temp,change.before,renamed=True):
                            # Capture and preserve the displaced writer, instead of losing it.
                            rename_atomic(parent,temp,name,2)
                            committed=False
                            # Keep the other side too if a writer touched the staged inode.
                            fd=os.open(temp,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
                            try: keep=os.read(fd,MAX_BYTES+1)!=change.after
                            finally: os.close(fd)
                            if keep:
                                data.update(text='Conflito; arquivo preservado para recuperação.',diff='',durable=False,recovery_path='/'.join((*parts[:-1],temp)))
                                raise AppliedChangeError(data)
                            raise WorkspaceConflict('Escrita concorrente detectada no commit; versão externa restaurada.')
                        os.unlink(temp,dir_fd=parent);staged=False
                try: os.fsync(parent)
                except OSError:
                    data['durable']=False
                    raise AppliedChangeError(data) from None
                return data
            except (OSError, FileReadError, KeyboardInterrupt, MistError) as exc:
                if committed or keep:
                    keep=staged
                    data.update(durable=False,recovery_path='/'.join((*parts[:-1],temp)) if staged else None)
                    raise AppliedChangeError(data) from None
                if isinstance(exc, (FileReadError,KeyboardInterrupt,MistError)): raise
                raise FileReadError('Falha de escrita ou conflito; operação não concluída.') from None
            finally:
                if staged and not keep:
                    try: os.unlink(temp,dir_fd=parent)
                    except OSError:
                        data.update(text='Operação incompleta; arquivo temporário preservado.',diff='',durable=False,
                                    recovery_path='/'.join((*parts[:-1],temp)))
                        os.close(parent)
                        raise AppliedChangeError(data) from None
                os.close(parent)

    def edit(self, path, old, new, execution):
        change=self.prepare('edit_file',path,old=old,new=new)
        return self.commit(change,execution)['diff']

    def walk(self, path='.', *, depth=4, limit=200, execution=None):
        entries=[];truncated=False;scanned=0
        def visit(relative, level):
            nonlocal truncated,scanned
            if execution: execution.check()
            listing=self.list(relative)
            truncated |= listing.truncated
            for name,kind in listing.entries:
                scanned+=1
                if len(entries)>=limit or scanned>1000:
                    truncated=True;return
                child=name if relative=='.' else relative+'/'+name
                entries.append((child,kind))
                if kind=='pasta' and level<depth: visit(child,level+1)
                if truncated and len(entries)>=limit:return
        visit(path,1)
        return entries,truncated
