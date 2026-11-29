"""Standalone Linux child supervisor. No application state or provider credentials.

Started in its own session; subreaping catches daemonized/orphaned descendants.
Untrusted jobs additionally have a private PID namespace and a cgroup owned by
this run. The parent can cgroup.kill even if this supervisor cannot respond.
"""
import ctypes
import fcntl
import json
import os
import resource
import select
import signal
import subprocess
import sys
import termios
import time


def main():
    config_fd,control_fd,status_fd,cwd_fd=map(int,sys.argv[1:5])
    with os.fdopen(config_fd) as stream:config=json.load(stream)
    def status(kind,**values):
        try:os.write(status_fd,(json.dumps({'kind':kind,**values})+'\n').encode())
        except (BrokenPipeError,OSError):pass
    libc=ctypes.CDLL(None,use_errno=True)
    if libc.prctl(36,1,0,0,0) or libc.prctl(38,1,0,0,0):
        status('start_error',error='launch_failed');return 1
    if config.get('cgroup'):
        try:
            with open(config['cgroup']+'/cgroup.procs','w') as stream:stream.write(str(os.getpid()))
        except OSError:
            status('start_error',error='isolation_unavailable' if config['mode']=='isolated' else 'launch_failed');return 1
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    resource.setrlimit(resource.RLIMIT_NOFILE,(128,128))
    resource.setrlimit(resource.RLIMIT_FSIZE,(8*1024*1024,8*1024*1024))
    if config['cpu_seconds'] is not None:
        resource.setrlimit(resource.RLIMIT_CPU,(config['cpu_seconds'],config['cpu_seconds']+1))
    resource.setrlimit(resource.RLIMIT_AS,(config['memory_mb']*1024*1024,config['memory_mb']*1024*1024))
    os.fchdir(cwd_fd);os.close(cwd_fd)
    if config['pty'] and config['mode']=='host':
        try:fcntl.ioctl(0,termios.TIOCSCTTY,0)
        except OSError:pass
    stopped=[False]
    def stop(*args):stopped[0]=True
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    os.set_blocking(control_fd,False)
    try:
        inherited=(config['seccomp_fd'],) if config.get('seccomp_fd') is not None else ()
        child=subprocess.Popen(config['argv'],env=config['env'],stdin=0,stdout=1,stderr=2,close_fds=True,pass_fds=inherited)
    except FileNotFoundError:status('start_error',error='not_found');return 0
    except PermissionError:status('start_error',error='permission_denied');return 0
    except OSError:status('start_error',error='launch_failed');return 0
    status('started',pid=child.pid,supervisor_pid=os.getpid())
    def descendants(pid):
        found=[]
        try:
            with open(f'/proc/{pid}/task/{pid}/children') as stream:children=[int(x) for x in stream.read().split()]
        except (OSError,ValueError):return found
        for number in children:
            found.extend(descendants(number));found.append(number)
        return found
    def send(pid,sig):
        try:
            fd=os.pidfd_open(pid)
            try:
                # Pin first, then recheck ancestry. A PID collected earlier may
                # have exited and been reused by an unrelated host process.
                if pid in descendants(os.getpid()):
                    signal.pidfd_send_signal(fd,sig)
            finally:os.close(fd)
        except (ProcessLookupError,PermissionError):pass
    cleanup_started=None;reaped=0;reported_quota=False
    while True:
        returncode=child.poll()
        if not config.get('cgroup') and not reported_quota and len(descendants(os.getpid()))>config['max_processes']:
            reported_quota=True;stopped[0]=True;status('resource_limit',reason='processes')
        try:
            readable,_,_=select.select([control_fd],[],[],.02)
            if readable:
                data=os.read(control_fd,4096)
                if not data or b'stop' in data:stopped[0]=True
        except OSError:stopped[0]=True
        if stopped[0] or returncode is not None:
            if cleanup_started is None:cleanup_started=time.monotonic()
            sig=signal.SIGTERM if time.monotonic()-cleanup_started<.2 else signal.SIGKILL
            for number in descendants(os.getpid()):send(number,sig)
            if child.poll() is not None:
                while True:
                    try:pid,_=os.waitpid(-1,os.WNOHANG)
                    except ChildProcessError:pid=0
                    if not pid:break
                    reaped+=1
                if not descendants(os.getpid()):
                    status('exit',returncode=child.returncode,reaped=reaped,cleanup_complete=True)
                    return 0
            if time.monotonic()-cleanup_started>1:
                status('exit',returncode=child.poll(),reaped=reaped,cleanup_complete=False)
                return 1

if __name__=='__main__':sys.exit(main())
