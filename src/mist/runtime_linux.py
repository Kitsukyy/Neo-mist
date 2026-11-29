"""Linux backend: real namespaces, private mounts and dedicated cgroup-v2 quotas."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from mist.runtime_contracts import RunRequest, RuntimeAvailability

class IsolationUnavailable(Exception):
    pass

class LinuxCgroup:
    def __init__(self,request):
        # Delegated user manager, never a system/user-wide limit or existing unit.
        uid=os.getuid()
        base=Path('/sys/fs/cgroup/user.slice')/f'user-{uid}.slice'/f'user@{uid}.service'
        if not base.is_dir() or base.stat().st_uid!=uid:
            raise IsolationUnavailable('cgroup_delegation_unavailable')
        self.path=base/('mist-runtime-'+uuid4().hex)
        self.cpu_seconds=request.cpu_seconds
        try:
            self.path.mkdir(mode=0o700)
            for name,value in {'memory.max':request.memory_mb*1024*1024,'memory.swap.max':0,
                               'pids.max':request.max_processes,'cpu.max':'100000 100000'}.items():
                (self.path/name).write_text(str(value))
            if not (self.path/'cgroup.kill').exists():raise OSError('cgroup.kill unavailable')
        except OSError:
            if self.path.exists():
                try:self.path.rmdir()
                except OSError:pass
            raise IsolationUnavailable('cgroup_limits_unavailable') from None
    def populated(self):
        return 'populated 1' in (self.path/'cgroup.events').read_text()
    def kill(self):
        (self.path/'cgroup.kill').write_text('1')
    def resource_reason(self):
        memory=dict(line.split() for line in (self.path/'memory.events').read_text().splitlines())
        pids=dict(line.split() for line in (self.path/'pids.events').read_text().splitlines())
        if int(memory.get('oom_kill','0')):return 'memory'
        if int(pids.get('max','0')):return 'processes'
        return None
    def cpu_usage_usec(self):
        # Aggregate accounting is an observation, not evidence that any one
        # process violated its RLIMIT_CPU. cpu.max is a bandwidth quota.
        values=dict(line.split() for line in (self.path/'cpu.stat').read_text().splitlines())
        return int(values['usage_usec'])
    def cleanup(self):
        try:
            self.kill();deadline=time.monotonic()+2
            while self.populated() and time.monotonic()<deadline:time.sleep(.01)
            if self.populated():return False
            # Code in the sandbox cannot access cgroups. Host code is trusted-only;
            # remove only empty descendants of this run, never another unit.
            for child in sorted(self.path.rglob('*'),key=lambda p:len(p.parts),reverse=True):
                if child.is_dir():child.rmdir()
            self.path.rmdir();return True
        except FileNotFoundError:
            # Recovery and a resource supervisor may clean this recorded group
            # concurrently. Removal by the other caller is confirmed cleanup;
            # a missing control file in a still-existing group is not.
            return not self.path.exists()
        except OSError:return False

class LinuxBackend:
    name='linux-bubblewrap-v1'
    def __init__(self):self._cached=None;self._cached_at=0
    def create_cgroup(self,request):return LinuxCgroup(request)

    @staticmethod
    def recover_resource(record):
        """Only a durably recorded, same-inode user-owned group can be killed."""
        import re
        try:
            base=Path('/sys/fs/cgroup/user.slice')/f'user-{os.getuid()}.slice'/f'user@{os.getuid()}.service'
            path=Path(record['path'])
            if record['kind']!='linux_cgroup' or path.parent!=base or not re.fullmatch(r'mist-runtime-[0-9a-f]{32}',path.name):return False
            if not path.exists():return True
            info=path.lstat()
            import stat
            if not stat.S_ISDIR(info.st_mode) or [info.st_dev,info.st_ino,info.st_uid]!=record['identity'] or info.st_uid!=os.getuid():return False
            group=LinuxCgroup.__new__(LinuxCgroup);group.path=path
            return group.cleanup()
        except (OSError,KeyError,TypeError,ValueError):return False
    def _profile(self,request,input_directory=None):
        executable=shutil.which('bwrap',path=os.defpath)
        if not executable:raise IsolationUnavailable('bubblewrap_not_installed')
        args=[executable,'--unshare-all','--unshare-user','--disable-userns','--assert-userns-disabled',
              '--die-with-parent','--new-session','--cap-drop','ALL','--ro-bind','/usr','/usr']
        for path in ('bin','sbin','lib','lib64'):
            origin=Path('/')/path
            if origin.is_symlink():args+=['--symlink',os.readlink(origin),'/'+path]
            elif origin.is_dir():args+=['--ro-bind',str(origin),'/'+path]
        args+=['--proc','/proc','--dev','/dev','--size','33554432','--tmpfs','/tmp',
               '--size','67108864','--tmpfs','/workspace','--dir','/mist','--clearenv']
        if input_directory:
            args+=['--ro-bind',input_directory,'/input','--ro-bind',str(Path(__file__).with_name('runtime_bootstrap.py')),
                   '/mist/bootstrap.py']
        args+=['--remount-ro','/','--chdir','/workspace']
        for key,value in self.environment(request,'/tmp/mist-home').items():args+=['--setenv',key,value]
        return args
    @staticmethod
    def environment(request,home):
        return {'PATH':'/usr/bin:/bin','HOME':home,'TMPDIR':'/tmp','LANG':'C.UTF-8','LC_ALL':'C.UTF-8',
                'TERM':'xterm-256color' if request.pty else 'dumb','PYTHONDONTWRITEBYTECODE':'1',**request.env}
    def isolated_argv(self,request,input_directory,*,seccomp_fd,mounts=()):
        args=self._profile(request,input_directory)
        # Only internal runtime plans can add mounts. Public RunRequest has no
        # mount, network or writable-host-path fields.
        for source,target,writable in mounts:
            index=args.index('--remount-ro')
            args[index:index]=['--bind' if writable else '--ro-bind',source,target]
        return args+['--seccomp',str(seccomp_fd),'--','/usr/bin/python3','-I','-u','/mist/bootstrap.py',request.cwd,*request.argv]
    def availability(self):
        if self._cached is not None and time.monotonic()-self._cached_at<5:return self._cached
        reason='available';available=False;group=None;filter_fd=None
        if sys.platform!='linux':reason='platform_not_supported'
        else:
            try:
                request=RunRequest(argv=['/usr/bin/true'],cwd='.')
                group=self.create_cgroup(request)
                from mist.runtime_seccomp import compile_filter
                filter_fd=compile_filter()
                args=self._profile(request)+['--seccomp',str(filter_fd),'--','/usr/bin/true']
                # The probe itself joins this fresh cgroup; no application process moves.
                launcher='import os,sys; open(sys.argv[1]+"/cgroup.procs","w").write(str(os.getpid())); os.execve(sys.argv[2],sys.argv[2:],{"PATH":"/usr/bin:/bin"})'
                process=subprocess.Popen([sys.executable,'-I','-c',launcher,str(group.path),*args],
                        env={'PATH':os.defpath},stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,start_new_session=True,pass_fds=(filter_fd,))
                try:available=process.wait(timeout=5)==0
                except subprocess.TimeoutExpired:group.kill();process.wait();available=False
                reason='available' if available else 'namespace_probe_failed'
            except IsolationUnavailable as exc:reason=str(exc)
            except OSError:reason='backend_probe_failed'
            finally:
                if filter_fd is not None:os.close(filter_fd)
                if group is not None and not group.cleanup():reason='probe_cleanup_failed';available=False
        self._cached=RuntimeAvailability(platform=sys.platform,isolated_available=available,reason=reason,
            host_supported=sys.platform=='linux',text=('Isolamento Linux disponível: namespaces, mounts privados, seccomp e cgroup-v2.' if available
                else 'Isolamento indisponível ('+reason+'). Nenhum fallback automático para host.'))
        self._cached_at=time.monotonic();return self._cached
