"""Trusted bootstrap executed inside the namespace, before untrusted code."""
import fcntl
import os
import shutil
import sys
import termios

def main():
    # /input is a private, read-only copy, not the host workspace.
    shutil.copytree('/input','/workspace',dirs_exist_ok=True)
    os.makedirs('/tmp/mist-home',mode=0o700,exist_ok=True)
    os.chdir('/workspace' if sys.argv[1]=='.' else '/workspace/'+sys.argv[1])
    if os.isatty(0):
        try:
            if os.getsid(0)!=os.getpid():os.setsid()
            fcntl.ioctl(0,termios.TIOCSCTTY,0)
        except OSError:
            pass  # isatty/input still work; no host terminal is shared.
    try:
        os.execvpe(sys.argv[2],sys.argv[2:],os.environ)
    except FileNotFoundError:
        os.write(2,b'MIST_EXEC_NOT_FOUND\n');sys.exit(127)
    except PermissionError:
        os.write(2,b'MIST_EXEC_PERMISSION_DENIED\n');sys.exit(126)

if __name__=="__main__":main()
