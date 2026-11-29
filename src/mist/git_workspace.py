"""Read-only Git queries against a private, configuration-free metadata snapshot."""
import os
from pathlib import Path
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import time

from mist.files import FileReadError, _parts
from pathlib import PurePosixPath


def _run(args, env, temporary, execution):
    process=subprocess.Popen(args,env=env,cwd=temporary,stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    selector=selectors.DefaultSelector();output=bytearray();errors=bytearray();truncated=False
    try:
        selector.register(process.stdout,selectors.EVENT_READ,output)
        selector.register(process.stderr,selectors.EVENT_READ,errors)
        deadline=time.monotonic()+5
        while selector.get_map():
            execution.check()
            if time.monotonic()>deadline:raise FileReadError('Consulta Git excedeu cinco segundos.')
            for key,_ in selector.select(.05):
                chunk=os.read(key.fd,8192)
                if not chunk:selector.unregister(key.fileobj);continue
                if len(output)+len(errors)+len(chunk)>65536:
                    remaining=max(0,65536-len(output)-len(errors));key.data.extend(chunk[:remaining])
                    truncated=True;break
                key.data.extend(chunk)
            if truncated:break
        if not truncated and process.wait(timeout=1)!=0:
            raise FileReadError('Git não conseguiu consultar este repositório; metadados podem estar inconsistentes.')
    finally:
        selector.close()
        if process.poll() is None:
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
        process.wait();process.stdout.close();process.stderr.close()
    return bytes(output), truncated


def query_git(workspace, operation, execution, *, staged=False):
    executable=shutil.which('git',path=os.defpath)
    if executable is None:
        raise FileReadError('Git não está instalado.')
    workspace._anchor()
    source=None
    try:
        source=os.open('.git',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=workspace._fd)
        # Linked worktrees/alternates may refer to directories never authorized.
        for name in ('commondir','gitdir'):
            try:os.stat(name,dir_fd=source,follow_symlinks=False)
            except FileNotFoundError:pass
            else:raise FileReadError('Git com metadados compartilhados ou alternates exige escopo explícito.')
        with tempfile.TemporaryDirectory(prefix='mist-git-read-') as temporary:
            target=Path(temporary)/'git';target.mkdir(mode=0o700)
            budget=[0,0]
            def copy_tree(fd,destination):
                for name in sorted(os.listdir(fd)):
                    execution.check();budget[0]+=1
                    if name in ('alternates','http-alternates'):
                        raise FileReadError('Alternates Git não autorizados.')
                    if budget[0]>10000:raise FileReadError('Metadados Git excedem o limite de entradas.')
                    info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode):raise FileReadError('Links não permitidos em metadados Git.')
                    if stat.S_ISDIR(info.st_mode):
                        child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                        try:
                            (destination/name).mkdir(mode=0o700)
                            copy_tree(child,destination/name)
                        finally:os.close(child)
                    elif stat.S_ISREG(info.st_mode) and info.st_nlink==1:
                        stream=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
                        try:
                            with (destination/name).open('xb') as output:
                                while True:
                                    chunk=os.read(stream,8192)
                                    if not chunk:break
                                    budget[1]+=len(chunk)
                                    if budget[1]>32*1024*1024:raise FileReadError('Metadados Git maiores que 32 MiB.')
                                    output.write(chunk)
                        finally:os.close(stream)
                    else:raise FileReadError('Tipo não permitido em metadados Git.')
            for name in ('HEAD','index','packed-refs','shallow','refs','objects'):
                try:info=os.stat(name,dir_fd=source,follow_symlinks=False)
                except FileNotFoundError:continue
                if stat.S_ISDIR(info.st_mode):
                    fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=source)
                    try:(target/name).mkdir();copy_tree(fd,target/name)
                    finally:os.close(fd)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink==1:
                    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=source)
                    try:
                        content=os.read(fd,1024*1024+1)
                        if len(content)>1024*1024:raise FileReadError('Índice ou referência Git maior que 1 MiB.')
                        (target/name).write_bytes(content)
                    finally:os.close(fd)
                else:raise FileReadError('Metadados Git não regulares.')
            # No repository/global config, hooks, filters, external diff, alternates or network.
            (target/'config').write_text('[core]\nrepositoryformatversion = 0\nbare = false\n')
            env={'PATH':os.defpath,'HOME':temporary,'LC_ALL':'C.UTF-8','GIT_CONFIG_NOSYSTEM':'1',
                 'GIT_CONFIG_GLOBAL':os.devnull,'GIT_TERMINAL_PROMPT':'0','GIT_NO_LAZY_FETCH':'1'}
            view=Path(temporary)/'worktree';view.mkdir(mode=0o700)
            base=[executable,'--no-pager','--no-optional-locks','--git-dir='+str(target),'--work-tree='+str(view),
                  '-c','protocol.allow=never','-c','core.fsmonitor=false','-c','core.hooksPath='+os.devnull]
            tracked,partial=_run(base+['ls-files','-z'],env,temporary,execution)
            selected=set();seen=set()
            def stage(name,tracked=False):
                nonlocal partial
                if name in seen:return
                seen.add(name)
                if len(selected)>=200:partial=True;return
                try:
                    snapshot=workspace.snapshot(name);snapshot.text
                except FileReadError:
                    # Missing tracked paths represent deletions; blocked existing paths do not.
                    missing=False;parent=None
                    try:
                        workspace._anchor()
                        parts=_parts(name);parent=workspace._directory(parts[:-1])
                        os.stat(parts[-1],dir_fd=parent,follow_symlinks=False)
                    except FileNotFoundError:missing=True
                    except OSError:pass
                    finally:
                        if parent is not None:os.close(parent)
                    if tracked and missing:selected.add(name)
                    else:partial=True
                    return
                selected.add(name)
                destination=view/name;destination.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                destination.write_bytes(snapshot.content)
                destination.chmod(stat.S_IMODE(snapshot.identity[2]) & 0o777)
            for raw in tracked.split(b'\0'):
                if not raw:continue
                try:
                    name=raw.decode('utf-8');_parts(name)
                    if PurePosixPath(name).suffix.casefold() in workspace.extensions:stage(name,True)
                except (UnicodeError,FileReadError):continue
            entries,limited=workspace.walk(depth=8,limit=200,execution=execution);partial |= limited
            for name,kind in entries:
                if kind=='arquivo':stage(name)
            # Git never opens live workspace files. Hidden/unsupported paths are not selected.
            if not selected:
                return {'text':'','truncated':partial,'operation':operation,'scoped':True}
            pathspec=[':(literal)'+name for name in sorted(selected)]
            command=(['status','--porcelain=v1','--untracked-files=all','--ignore-submodules=all'] if operation=='git_status'
                     else ['diff',*(['--cached'] if staged else []),'--no-ext-diff','--no-textconv','--ignore-submodules=all','--no-color'])
            args=base+command+['--']+pathspec
            output,truncated=_run(args,env,temporary,execution)
            return {'text':output.decode('utf-8',errors='replace'),'truncated':truncated or partial,
                    'operation':operation,'scoped':True}
    except OSError:
        raise FileReadError('Repositório Git local indisponível ou não seguro.') from None
    finally:
        if source is not None:os.close(source)
