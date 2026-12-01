import json
import fcntl
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from mist.errors import ErrorCode, MistError
from mist.schemas import AuditEvent
from mist.safety import OutputGuard


def redact_metadata(event: AuditEvent) -> AuditEvent:
    """Preserve correlation/reason without copying recognized credential labels."""
    patterns = OutputGuard()._secret_patterns
    changes = {name: 'redacted' for name in ('provider', 'model')
               if any(pattern.search(getattr(event, name)) for pattern in patterns)}
    return event.model_copy(update=changes) if changes else event


class Audit(Protocol):
    def record(self, event: AuditEvent) -> None: ...


class JsonAudit:
    """Append metadata only, fsync before proceeding, owner-only regular files."""

    def __init__(self, path: Path):
        self.path = path

    def record(self, event: AuditEvent) -> None:
        fd = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            flags = (os.O_WRONLY | os.O_APPEND | os.O_CREAT
                     | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            fd = os.open(self.path, flags, 0o600)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise OSError("unsafe audit file")
            # Lock the inode across the whole record, including short writes/fsync.
            # Per-instance thread locks cannot coordinate Gateway/tools/processes.
            fcntl.flock(fd, fcntl.LOCK_EX)
            payload = redact_metadata(event).model_dump(mode="json")
            if payload.get("execution") is None:
                payload.pop("execution", None)
            if payload.get('identity') is None:
                payload.pop('identity', None)
            if payload.get('personality') is None:
                payload.pop('personality', None)
            if payload.get("context") is None:
                payload.pop("context", None)
            if payload.get("temperament") is None:
                payload.pop("temperament", None)
            if payload.get("preferences") is None:
                payload.pop("preferences", None)
            if payload.get("relationship") is None:
                payload.pop("relationship", None)
            if payload.get('initiative') is None:payload.pop('initiative',None)
            if payload.get('communication') is None:payload.pop('communication',None)
            payload["timestamp"] = datetime.now(timezone.utc).isoformat()
            data = (json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if written == 0:
                    raise OSError("incomplete audit write")
                view = view[written:]
            os.fsync(fd)
        except (OSError, ValueError, TypeError):
            raise MistError(ErrorCode.AUDIT_FAILURE) from None
        finally:
            if fd is not None:
                os.close(fd)
