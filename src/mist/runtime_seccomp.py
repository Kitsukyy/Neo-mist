"""Compile a sealed native-architecture filter; never install it in the app process."""
import ctypes
import ctypes.util
import fcntl
import os

from mist.runtime_linux import IsolationUnavailable

DENIED_SYSCALLS=('keyctl','add_key','request_key','ptrace','process_vm_readv','process_vm_writev',
                 'bpf','perf_event_open','userfaultfd','open_by_handle_at','mount','umount2','pivot_root',
                 'fsopen','fsconfig','fsmount','fspick','open_tree','move_mount','mount_setattr','unshare','setns')

def compile_filter():
    name=ctypes.util.find_library('seccomp')
    if not name:raise IsolationUnavailable('seccomp_unavailable')
    library=ctypes.CDLL(name)
    library.seccomp_init.argtypes=[ctypes.c_uint32];library.seccomp_init.restype=ctypes.c_void_p
    library.seccomp_release.argtypes=[ctypes.c_void_p]
    library.seccomp_syscall_resolve_name.argtypes=[ctypes.c_char_p];library.seccomp_syscall_resolve_name.restype=ctypes.c_int
    library.seccomp_rule_add.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint]
    library.seccomp_export_bpf.argtypes=[ctypes.c_void_p,ctypes.c_int]
    context=library.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW, with explicit denied operations.
    if not context:raise IsolationUnavailable('seccomp_initialization_failed')
    fd=None
    try:
        for syscall in DENIED_SYSCALLS:
            number=library.seccomp_syscall_resolve_name(syscall.encode())
            if number>=0 and library.seccomp_rule_add(context,0x00050001,number,0):
                raise IsolationUnavailable('seccomp_rule_failed')
        fd=os.memfd_create('mist-seccomp',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
        if library.seccomp_export_bpf(context,fd):raise IsolationUnavailable('seccomp_export_failed')
        os.lseek(fd,0,os.SEEK_SET)
        fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL)
        result=fd;fd=None;return result
    except OSError:raise IsolationUnavailable('seccomp_export_failed') from None
    finally:
        library.seccomp_release(context)
        if fd is not None:os.close(fd)
