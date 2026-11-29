"""Supervised execution service. No shell parsing, implicit host fallback or UI rules."""
import asyncio
import codecs
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import selectors
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import termios
from threading import Event, RLock, Thread
import time
from uuid import UUID

from mist.authorization import workspace_binding_sha256
from mist.errors import ErrorCode, MistError
from mist.files import FileReadError, _parts
from mist.runtime_contracts import (ExecutionAudit, HostApproval, ProcessEvent, RunRequest, RunResult)
from mist.runtime_linux import IsolationUnavailable, LinuxBackend
from mist.workspace import Snapshot, WorkspaceConflict, identity, manifest_digest

@dataclass(frozen=True)
class RuntimeImage:
    """Trusted adapters supply immutable binary trees, never model-supplied mounts.

    Entries are (relative path, bytes, mode, symlink target). An optional export
    is a private staging directory owned by the calling adapter, not a workspace.
    """
    target: str
    entries: tuple
    export: str | None = None

@dataclass(frozen=True)
class RunPlan:
    request_json: str
    mode: str
    files: tuple[Snapshot,...]
    cwd_identity: tuple
    preview: str
    audit: ExecutionAudit
    launch_error: str | None = None
    directories: tuple[str,...] = ()
    images: tuple[RuntimeImage,...] = ()
    input_digest: str | None = None

class ExecutionRuntime:
    def __init__(self,workspace,backend=None):
        self.workspace=workspace;self.backend=backend or LinuxBackend()
        self._lock=RLock();self._jobs={};self._closed=False;self.suspended=False
        self.background_enabled=False
        self._applications={}

    def availability(self):return self.backend.availability()

    def prepare(self,request,mode='isolated'):
        if sys.platform!='linux':raise IsolationUnavailable('platform_not_supported')
        if mode not in ('isolated','host'):raise ValueError('Unknown execution mode')
        request=RunRequest.model_validate_json(request.model_dump_json())
        if mode=='isolated' and (request.timeout_seconds is None or request.cpu_seconds is None):
            raise ValueError('Execuções isoladas exigem prazos de duração e CPU.')
        if mode=='isolated' and not self.availability().isolated_available:
            raise IsolationUnavailable('isolation_unavailable')
        fd=self.workspace.execution_directory(request.cwd)
        try:cwd_identity=identity(os.fstat(fd))[:2]
        finally:os.close(fd)
        snapshots=[];directories=[]
        if mode=='isolated':
            entries,truncated=self.workspace.walk(depth=16,limit=200)
            if truncated:raise FileReadError('Entradas do workspace excedem o orçamento; escolha uma raiz menor.')
            for path,kind in entries:
                if kind=='arquivo':
                    snapshot=self.workspace.snapshot(path);snapshot.text
                    snapshots.append(snapshot)
                else:directories.append(path)
        digest=workspace_binding_sha256(self.workspace)
        audit=ExecutionAudit(mode=mode,backend=self.backend.name if mode=='isolated' else 'linux-host-v1',
            argv_sha256=hashlib.sha256(json.dumps(request.argv,ensure_ascii=False).encode()).hexdigest(),workspace_sha256=digest,
            request_sha256=hashlib.sha256(request.model_dump_json().encode()).hexdigest(),timeout_seconds=request.timeout_seconds,
            output_limit_bytes=request.output_limit_bytes,memory_mb=request.memory_mb,max_processes=request.max_processes,pty=request.pty)
        preview=('ISOLADO: namespaces, rede desativada, seccomp, cgroup e workspace temporário. '
                 'Arquivos produzidos não são aplicados à pasta original.\n' if mode=='isolated' else
                 'HOST — SEM SANDBOX. O programa terá os direitos do seu usuário, incluindo acesso '
                 'a arquivos externos e à rede. Execute somente código confiável.\n')
        preview+='Pasta autorizada: '+self.workspace.root+'\ncwd: '+request.cwd+'\nargv: '+json.dumps(request.argv,ensure_ascii=False)
        lifetime='até encerrar ou cancelar' if request.timeout_seconds is None else f'{request.timeout_seconds}s'
        preview+=f'\nPrazo: {lifetime} · saída: {request.output_limit_bytes} bytes · memória: {request.memory_mb} MiB · processos: {request.max_processes}'
        if request.cpu_seconds is None:preview+='\nCPU acumulada: sem corte de duração; controles de recursos e encerramento supervisionado permanecem ativos.'
        if mode=='host':
            preview+='\nSem cgroup disponível, quotas totais não são garantidas: apenas rlimits por processo e supervisão de descendentes. Host nunca é apropriado para código não confiável.'
        preview+='\nAmbiente mínimo, sem variáveis herdadas. Adições (valores ocultos): '+json.dumps(sorted(request.env),ensure_ascii=False)
        if request.output_policy=='truncate':preview+='\nRegistros limitados aos primeiros e últimos trechos; excesso de saída não encerra o programa.'
        preview+=f'\nPTY: {request.pty} · entrada interativa: {request.interactive} · stdin inicial: {len(request.stdin.encode())} bytes'
        # Diagnose ordinary exec errors without confusing a program's own exit 126/127 with exec failure.
        launch_error=None
        if mode=='isolated':
            executable=request.argv[0]
            if '/' not in executable:
                import shutil
                if shutil.which(executable,path='/usr/bin:/bin') is None:launch_error='not_found'
            elif executable.startswith(('/usr/','/bin/','/sbin/','/lib/','/lib64/')):
                if not os.path.exists(executable):launch_error='not_found'
                elif not os.access(executable,os.X_OK) or not os.path.isfile(executable):launch_error='permission_denied'
            else:
                from posixpath import normpath
                absolute=normpath(executable if executable.startswith('/') else '/workspace/'+request.cwd+'/'+executable)
                if absolute.startswith('/workspace/'):
                    path=absolute[len('/workspace/'):]
                    snapshot=next((s for s in snapshots if s.path==path),None)
                    if snapshot is None:launch_error='not_found'
                    elif not snapshot.identity[2]&0o111:launch_error='permission_denied'
        return RunPlan(request.model_dump_json(),mode,tuple(snapshots),cwd_identity,preview,audit,launch_error,tuple(directories))

    def close(self):
        with self._lock:
            self._closed=True;jobs=list(self._jobs.values());applications=list(self._applications.values())
        for application in applications:application['execution'].cancel()
        for execution,done in jobs:execution.cancel()
        for execution,done in jobs:done.wait(5)
        for application in applications:application['done'].wait(5)

    def launch_application(self,plan,execution,*,run_id,host_approval,on_complete):
        """Start the SAME supervised runner and retain its handle and final receipt.

        Only persistent application owners enable this; one-shot CLI calls wait.
        No shell, independent executor, detached OS child or restored permission.
        """
        from mist.execution import Execution
        from mist.runtime_contracts import ApplicationRunResult,source_manifest_hash
        if not self.background_enabled:raise MistError(ErrorCode.INVALID_INPUT)
        if plan.mode!='host' or not isinstance(host_approval,HostApproval) or host_approval.call_id!=run_id:
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        ready=Event();done=Event();start=time.monotonic()
        record={'execution':None,'done':done,'pid':None,'result':None,'error':None}
        def observe(event):
            if event.kind=='process_event':
                parsed=ProcessEvent.model_validate_json(event.text)
                if parsed.kind=='started':
                    with self._lock:record['pid']=parsed.pid
                    ready.set()
            # The parent may have returned, but its durable journal still owns
            # this process. Never route private model events through this path.
            execution.publish(event.kind,event.text,record=False)
        child=Execution(observe);child.journal=execution.journal;record['execution']=child
        with self._lock:
            if self._closed or self.suspended:raise MistError(ErrorCode.TOOL_FAILURE)
            if run_id in self._applications:raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)
            finished=[key for key,item in self._applications.items() if item['done'].is_set()]
            for key in finished[:-31]:del self._applications[key]
            self._applications[run_id]=record
        def supervise():
            try:
                result=self.run(plan,child,run_id=run_id,host_approval=host_approval)
                with self._lock:record['result']=result
                on_complete(result)
            except BaseException as exc:
                with self._lock:record['error']=exc
            finally:done.set();ready.set()
        worker=Thread(target=supervise,name='mist-application-'+str(run_id),daemon=True)
        record['thread']=worker
        try:worker.start()
        except BaseException:
            with self._lock:self._applications.pop(run_id,None)
            raise
        while not ready.wait(.05):
            if execution.cancelled.is_set():child.cancel()
        if execution.cancelled.is_set():child.cancel();done.wait(5)
        with self._lock:
            result,error,pid=record['result'],record['error'],record['pid']
        if error is not None:raise error
        if result is not None:
            return ApplicationRunResult(**result.model_dump(mode='python'),background=True,
                                        source_manifest_sha256=source_manifest_hash(plan.files))
        if not isinstance(pid,int):raise MistError(ErrorCode.TOOL_EFFECT_UNCERTAIN)
        request=RunRequest.model_validate_json(plan.request_json)
        return ApplicationRunResult(run_id=run_id,mode='host',backend=plan.audit.backend,
            resource_backend='pending_final_receipt',cwd=request.cwd,status='running',pid=pid,
            execution_started='yes',cleanup_complete=False,duration_ms=(time.monotonic()-start)*1000,
            background=True,source_manifest_sha256=source_manifest_hash(plan.files),
            text='Aplicação iniciada e acompanhada pela Mist. A conversa permanece disponível.')

    def application_status(self,run_id=None):
        """Current owner handles only; absent handles never prove termination."""
        with self._lock:
            records=[(key,item) for key,item in self._applications.items() if run_id is None or key==run_id][-32:]
            return [{'run_id':str(key),'status':item['result'].status if item['result'] else
                     'unknown' if item['error'] is not None else 'running' if item['pid'] else 'starting',
                     'pid':item['pid'],'result':(item['result'].model_dump(mode='json') if run_id is not None else
                         {k:getattr(item['result'],k) for k in ('status','exit_code','cleanup_complete','execution_started')}) if item['result'] else None,
                     'receipt_recorded':item['done'].is_set() and item['error'] is None}
                    for key,item in records]

    def active_application_calls(self, store, run_id):
        """Prove ownership from the current supervisor, independent of old receipts."""
        run = str(run_id)
        result = set()
        with self._lock:
            if self._closed:
                return frozenset()
            for call_id, record in self._applications.items():
                job = self._jobs.get(call_id)
                child = record['execution']
                if job is None or job[0] is not child or not record['pid'] or record['done'].is_set():
                    continue
                journal = child.journal
                if journal is not None and journal.store is store and str(journal.run) == run:
                    result.add(str(call_id))
        return frozenset(result)

    async def run_async(self,plan,execution,*,run_id,host_approval=None):
        task=asyncio.create_task(asyncio.to_thread(self.run,plan,execution,run_id=run_id,host_approval=host_approval))
        try:return await asyncio.shield(task)
        except asyncio.CancelledError:
            execution.cancel()
            while not task.done():
                try:await asyncio.shield(task)
                except asyncio.CancelledError:execution.cancel()
            try:task.result()
            except Exception:pass
            raise

    def run(self,plan,execution,*,run_id:UUID,host_approval=None):
        if plan.mode=='host' and (not isinstance(host_approval,HostApproval) or host_approval.call_id!=run_id):
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        done=Event()
        with self._lock:
            if self._closed or self.suspended:raise MistError(ErrorCode.TOOL_FAILURE)
            if run_id in self._jobs:raise ValueError('Run is already active')
            if len(self._jobs)>=4:raise MistError(ErrorCode.TOOL_FAILURE)
            self._jobs[run_id]=(execution,done)
        try:return self._run(plan,execution,run_id)
        finally:
            execution.bind_process_input(None,None,None)
            execution.interrupt_with(None)
            with self._lock:self._jobs.pop(run_id,None)
            done.set()

    def _run(self,plan,execution,run_id):
        request=RunRequest.model_validate_json(plan.request_json);start=time.monotonic()
        sequence=0
        def emit(kind,text='',**kwargs):
            nonlocal sequence
            sequence+=1
            event=ProcessEvent(run_id=run_id,sequence=sequence,kind=kind,text=text,**kwargs)
            try:execution.publish('process_event',event.model_dump_json())
            except KeyboardInterrupt:execution.cancelled.set()
            except Exception:pass
        fd=self.workspace.execution_directory(request.cwd)
        try:
            if identity(os.fstat(fd))[:2]!=plan.cwd_identity:raise WorkspaceConflict('cwd alterado desde a permissão.')
            for before in plan.files:
                after=self.workspace.snapshot(before.path)
                if before.identity!=after.identity or before.content!=after.content:
                    raise WorkspaceConflict('Entrada do programa alterada desde a permissão.')
            execution.check()
            with tempfile.TemporaryDirectory(prefix='mist-run-') as temporary:
                return self._launch(plan,request,execution,run_id,fd,temporary,start,emit)
        finally:os.close(fd)

    def _launch(self,plan,request,execution,run_id,cwd_fd,temporary,start,emit):
        status=plan.launch_error;returncode=None;pid=None;supervisor=None;reaped=0
        cleanup=True;resource_reason=None;cpu_usage_usec=None;group=None;process=None;stop_reason=None
        output={'stdout':bytearray(),'stderr':bytearray(),'pty':bytearray()};output_bytes=0;truncated=False
        from collections import deque
        tail=deque();tail_bytes=0;discarded={'stdout':0,'stderr':0,'pty':0}
        prefix_limit=request.output_limit_bytes//2 if request.output_policy=='truncate' else request.output_limit_bytes
        selector=selectors.DefaultSelector();descriptors=[];streams=[];status_buffer=b''
        controls=Queue(maxsize=64);pending=bytearray(request.stdin.encode());eof_requested=not request.interactive
        input_total=len(pending);input_closed=False;input_fd=None;master=None;slave=None
        decoders={key:codecs.getincrementaldecoder('utf-8')(errors='replace') for key in output}
        status_fd=None;control_fd=None;start_error=False;supervisor_receipt=False
        seccomp_fd=None
        def queue_input(text):
            if not request.interactive or not isinstance(text,str) or '\0' in text or len(text.encode())>16384:return False
            try:controls.put_nowait(('input',text.encode()));return True
            except Full:return False
        def queue_eof():
            try:controls.put_nowait(('eof',None));return True
            except Full:return False
        def queue_resize(rows,columns):
            if not request.pty or not 5<=rows<=200 or not 20<=columns<=300:return False
            try:controls.put_nowait(('resize',(rows,columns)));return True
            except Full:return False
        def stop():
            if control_fd is not None:
                try:os.write(control_fd,b'stop\n')
                except (OSError,BlockingIOError):pass
        def add_reader(number,kind):
            os.set_blocking(number,False);selector.register(number,selectors.EVENT_READ,kind)
        def consume(kind,chunk):
            nonlocal output_bytes,truncated,stop_reason,tail_bytes
            remaining=prefix_limit-output_bytes
            accepted=chunk[:remaining];output[kind].extend(accepted);output_bytes+=len(accepted)
            if accepted:
                text=decoders[kind].decode(accepted)
                if text:emit(kind,text)
            rest=chunk[len(accepted):]
            if rest and request.output_policy=='truncate':
                # Drain pipes continuously, but bound both retained data and
                # journal events. Keep late diagnostics, not just startup logs.
                tail.append((kind,rest));tail_bytes+=len(rest)
                excess=tail_bytes-(request.output_limit_bytes-prefix_limit)
                while excess>0:
                    old_kind,old_chunk=tail.popleft();drop=min(excess,len(old_chunk))
                    discarded[old_kind]+=drop;tail_bytes-=drop;excess-=drop
                    if drop<len(old_chunk):tail.appendleft((old_kind,old_chunk[drop:]))
                truncated=any(discarded.values())
            elif rest:
                discarded[kind]+=len(rest)
                truncated=True;stop_reason=stop_reason or 'output_limit';stop()
        try:
            if status is None:
                try:group=self.backend.create_cgroup(request)
                except IsolationUnavailable:
                    if plan.mode=='isolated':status='isolation_unavailable'
                if group is not None and execution.journal is not None:
                    info=group.path.stat()
                    execution.journal.event('runtime_resource',{'call_id':str(run_id),'kind':'linux_cgroup',
                        'path':str(group.path),'identity':[info.st_dev,info.st_ino,info.st_uid]})
            if status is None:
                argv=request.argv
                if plan.mode=='isolated':
                    from mist.runtime_seccomp import compile_filter
                    seccomp_fd=compile_filter();descriptors.append(seccomp_fd)
                    source=Path(temporary)/'input';source.mkdir(mode=0o700)
                    for path in plan.directories:(source/path).mkdir(mode=0o700,parents=True,exist_ok=True)
                    for snapshot in plan.files:
                        target=source/snapshot.path;target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                        target.write_bytes(snapshot.content);target.chmod(stat.S_IMODE(snapshot.identity[2])&0o777)
                    # Preserve empty authorized cwd too.
                    (source/request.cwd).mkdir(mode=0o700,parents=True,exist_ok=True)
                    mounts=[]
                    for index,image in enumerate(plan.images):
                        if image.target not in ('/environment','/packages'):
                            raise ValueError('Unsupported adapter mount')
                        destination=Path(image.export) if image.export else Path(temporary)/('image-'+str(index))
                        destination.mkdir(mode=0o700,exist_ok=True)
                        for relative,payload,mode,link in image.entries:
                            parts=relative.split('/')
                            if any(p in ('','..','.') for p in parts) or relative.startswith('/'):
                                raise ValueError('Invalid adapter image')
                            target=destination/relative;target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                            if link is not None:target.symlink_to(link)
                            elif payload is None:target.mkdir(mode=0o700,exist_ok=True)
                            else:target.write_bytes(payload);target.chmod(mode & 0o777)
                        for relative,payload,mode,link in reversed(image.entries):
                            if payload is None and link is None:(destination/relative).chmod(mode & 0o777)
                        mounts.append((str(destination),image.target,image.export is not None))
                    argv=(self.backend.isolated_argv(request,str(source),seccomp_fd=seccomp_fd,mounts=mounts) if mounts else
                          self.backend.isolated_argv(request,str(source),seccomp_fd=seccomp_fd))
                home=Path(temporary)/'home';home.mkdir(mode=0o700)
                env=self.backend.environment(request,str(home))
                config={'argv':argv,'env':env,'mode':plan.mode,'pty':request.pty,
                        'cgroup':str(group.path) if group else None,'memory_mb':request.memory_mb,'cpu_seconds':request.cpu_seconds}
                config['max_processes']=request.max_processes
                config['seccomp_fd']=seccomp_fd
                config_fd=os.memfd_create('mist-run-config',os.MFD_CLOEXEC);descriptors.append(config_fd)
                os.write(config_fd,json.dumps(config).encode());os.lseek(config_fd,0,os.SEEK_SET)
                control_read,control_fd=os.pipe2(os.O_CLOEXEC|os.O_NONBLOCK)
                status_fd,status_write=os.pipe2(os.O_CLOEXEC|os.O_NONBLOCK)
                descriptors.extend((control_read,control_fd,status_fd,status_write))
                if request.pty:
                    import pty
                    master,slave=pty.openpty();descriptors.extend((master,slave))
                    attrs=termios.tcgetattr(slave);attrs[3]&=~termios.ECHO;termios.tcsetattr(slave,termios.TCSANOW,attrs)
                    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',request.rows,request.columns,0,0))
                process=subprocess.Popen([sys.executable,'-I','-u',str(Path(__file__).with_name('runtime_supervisor.py')),
                    str(config_fd),str(control_read),str(status_write),str(cwd_fd)],
                    stdin=slave if request.pty else subprocess.PIPE,
                    stdout=slave if request.pty else subprocess.PIPE,stderr=slave if request.pty else subprocess.PIPE,
                    env={'PATH':os.defpath,'HOME':str(home),'LANG':'C.UTF-8'},start_new_session=True,close_fds=True,
                    pass_fds=(config_fd,control_read,status_write,cwd_fd,*((seccomp_fd,) if seccomp_fd is not None else ())))
                supervisor=process.pid
                for number in (config_fd,control_read,status_write):os.close(number);descriptors.remove(number)
                if slave is not None:os.close(slave);descriptors.remove(slave);slave=None
                add_reader(status_fd,'status')
                if request.pty:
                    input_fd=master;add_reader(master,'pty')
                else:
                    streams=[process.stdin,process.stdout,process.stderr]
                    input_fd=process.stdin.fileno();os.set_blocking(input_fd,False)
                    add_reader(process.stdout.fileno(),'stdout');add_reader(process.stderr.fileno(),'stderr')
                execution.interrupt_with(stop)
                execution.bind_process_input(queue_input if request.interactive else None,queue_eof if request.interactive else None,
                                             queue_resize if request.pty else None)
                if request.interactive:emit('input_ready')
                stop_at=None;main_exit=None;supervisor_exit=None
                while True:
                    now=time.monotonic()
                    if execution.cancelled.is_set():stop_reason=stop_reason or 'cancelled'
                    if request.timeout_seconds is not None and now-start>=request.timeout_seconds:stop_reason=stop_reason or 'timed_out'
                    if stop_reason and stop_at is None:stop_at=now;stop()
                    if stop_at is not None and now-stop_at>1.5:
                        if group:group.kill()
                        elif process.poll() is None:os.killpg(process.pid,signal.SIGKILL)
                    for _ in range(64):
                        try:kind,value=controls.get_nowait()
                        except Empty:break
                        if kind=='input' and not input_closed and input_total+len(value)<=262144:
                            pending.extend(value);input_total+=len(value)
                        elif kind=='eof':eof_requested=True
                        elif kind=='resize' and master is not None:
                            fcntl.ioctl(master,termios.TIOCSWINSZ,struct.pack('HHHH',*value,0,0));emit('resized')
                    if input_fd is not None and not input_closed:
                        try:
                            if pending:
                                count=os.write(input_fd,pending[:4096]);del pending[:count]
                            elif eof_requested:
                                if request.pty:os.write(input_fd,b'\x04')
                                else:process.stdin.close()
                                input_closed=True;emit('input_closed')
                        except BlockingIOError:pass
                        except OSError:input_closed=True
                    for key,_ in selector.select(.02):
                        try:chunk=os.read(key.fd,1024)
                        except BlockingIOError:continue
                        except OSError:chunk=b''
                        if not chunk:
                            selector.unregister(key.fd)
                            continue
                        if key.data=='status':
                            status_buffer+=chunk
                            while b'\n' in status_buffer:
                                line,status_buffer=status_buffer.split(b'\n',1);item=json.loads(line)
                                if item['kind']=='started':
                                    pid=item['pid'];emit('started',pid=pid)
                                elif item['kind']=='start_error':status=item['error'];start_error=True
                                elif item['kind']=='resource_limit':resource_reason=item['reason']
                                elif item['kind']=='exit':
                                    supervisor_receipt=True
                                    returncode=item.get('returncode');reaped=item.get('reaped',0)
                                    cleanup=item.get('cleanup_complete',False);main_exit=now
                        else:consume(key.data,chunk)
                    if process.poll() is not None:
                        if supervisor_exit is None:supervisor_exit=now
                        if not selector.get_map() or now-supervisor_exit>.2:break
                    if main_exit is not None and now-main_exit>1:
                        stop_reason=stop_reason or 'cleanup_failed'
                    if stop_at is not None and now-stop_at>4:
                        cleanup=False;break
                status=stop_reason or status or ('exited' if returncode is not None else 'launch_failed')
        except KeyboardInterrupt:
            status='cancelled';stop()
        except IsolationUnavailable:status='isolation_unavailable' if plan.mode=='isolated' else 'launch_failed'
        except Exception:
            status='launch_failed';stop()
        finally:
            execution.bind_process_input(None,None,None)
            execution.interrupt_with(None)
            if group:
                try:resource_reason=group.resource_reason() or resource_reason
                except OSError:pass
                try:cpu_usage_usec=group.cpu_usage_usec() if hasattr(group,'cpu_usage_usec') else None
                except (OSError,ValueError,KeyError):pass
                cleanup=group.cleanup()
            if process is not None:
                if process.poll() is None:
                    stop()
                    try:process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        try:os.killpg(process.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                        try:process.wait(timeout=2)
                        except subprocess.TimeoutExpired:cleanup=False
                        if group is None:cleanup=False
                if returncode is None and pid is not None and status=='exited':status='launch_failed'
                if group is None and not (supervisor_receipt or start_error):cleanup=False
            selector.close()
            for stream in streams:
                try:stream.close()
                except OSError:pass
            for number in descriptors:
                try:os.close(number)
                except OSError:pass
        if plan.mode=='host' and returncode==-signal.SIGXCPU:
            resource_reason=resource_reason or 'cpu_signal'
        if resource_reason and status not in ('cancelled','timed_out','output_limit','cleanup_failed'):status='resource_limit'
        if not cleanup:status='cleanup_failed';self.suspended=True
        if request.output_policy=='truncate':
            tails={key:bytearray() for key in output}
            for kind,chunk in tail:tails[kind].extend(chunk)
            for kind,chunk in tails.items():
                marker='\n[… trecho de saída omitido …]\n' if discarded[kind] else ''
                if marker:
                    output[kind].extend(marker.encode())
                    final=decoders[kind].decode(b'',final=True)
                    if final:emit(kind,final)
                    decoders[kind]=codecs.getincrementaldecoder('utf-8')(errors='replace')
                output[kind].extend(chunk)
                text=marker+decoders[kind].decode(chunk)
                for index in range(0,len(text),16384):emit(kind,text[index:index+16384])
            output_bytes+=tail_bytes
        for kind,decoder in decoders.items():
            final=decoder.decode(b'',final=True)
            if final:emit(kind,final)
        status=status or 'launch_failed'
        emit('exit',status=status,exit_code=returncode,pid=pid)
        stdout=output['stdout'].decode('utf-8',errors='replace');stderr=output['stderr'].decode('utf-8',errors='replace')
        pty_output=output['pty'].decode('utf-8',errors='replace')
        exit_code_origin=('sandbox_wrapper' if plan.mode=='isolated' else 'direct_process') if returncode is not None else 'unavailable'
        summary=f'Processo · {status}'+(f' · exit {returncode}' if returncode is not None else '')+f' · {plan.mode}'
        if exit_code_origin=='sandbox_wrapper' and returncode:
            summary+=' · código do sandbox; sinal do programa não determinado'
        if truncated:summary+=f'\nSaída parcial: {sum(discarded.values())} bytes omitidos'+(' · primeiros e últimos trechos' if request.output_policy=='truncate' else '')
        text=summary+('\nstdout:\n'+stdout if stdout else '')+('\nstderr:\n'+stderr if stderr else '')+('\nPTY (stdout/stderr combinados):\n'+pty_output if pty_output else '')
        return RunResult(run_id=run_id,mode=plan.mode,backend=plan.audit.backend,
            resource_backend='not_started' if process is None else 'cgroup-v2' if group else 'rlimit+subreaper',cwd=request.cwd,status=status,exit_code=returncode,
            signal=-returncode if returncode is not None and returncode<0 else None,exit_code_origin=exit_code_origin,
            cpu_usage_usec=cpu_usage_usec,stdout=stdout,stderr=stderr,
            pty_output=pty_output,streams_merged=request.pty,output_bytes=output_bytes,truncated=truncated,output_discarded_bytes=sum(discarded.values()),
            output_retention='prefix_and_tail' if request.output_policy=='truncate' else 'prefix',
            duration_ms=(time.monotonic()-start)*1000,pid=pid,supervisor_pid=supervisor,cleanup_complete=cleanup,
            execution_started='yes' if pid is not None else 'no' if process is None or start_error else 'unknown',
            descendants_reaped=reaped,resource_reason=resource_reason,text=text,
            input_digest=(plan.input_digest or manifest_digest(plan.files,plan.directories)) if plan.mode=='isolated' else None)
