from importlib.resources import files
import os
import stat
from pathlib import Path
from typing import TypeVar

from pydantic import ValidationError

from mist.errors import ErrorCode, MistError
from mist.output import strict_json
from mist.safety import OutputGuard
from mist.schemas import Constitution, Personality, Settings, StrictModel

T = TypeVar("T", bound=StrictModel)
MAX_DOCUMENT_BYTES = 65536
MAX_CREDENTIAL_FILE_BYTES = 4096


def load_document(name: str, schema: type[T], directory: Path | None) -> T:
    try:
        source = directory / name if directory is not None else files("mist").joinpath("defaults", name)
        if directory is not None:
            flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
            stream = os.fdopen(os.open(source, flags), "rb")
        else:
            stream = source.open("rb")
        with stream:
            if directory is not None and not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Regular configuration file required")
            raw = stream.read(MAX_DOCUMENT_BYTES + 1)
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError("Configuration document too large")
        strict_json(raw.decode("utf-8"))
        return schema.model_validate_json(raw)
    except (OSError, UnicodeError, ValidationError, ValueError, RecursionError):
        # ValidationError text can contain the original input, including secrets.
        raise MistError(ErrorCode.CONFIGURATION) from None


def load_config(directory: Path | None = None) -> tuple[Settings, Constitution, Personality]:
    settings = load_document("settings.json", Settings, directory)
    constitution = load_document("constitution.json", Constitution, directory)
    personality = load_document("personality.json", Personality, directory)
    ids = [model.id for model in settings.models]
    if len(set(ids)) != len(ids) or settings.fast_model not in ids or settings.primary_model not in ids:
        raise MistError(ErrorCode.CONFIGURATION)
    if settings.max_input_chars >= settings.max_context_chars:
        raise MistError(ErrorCode.CONFIGURATION)
    patterns = OutputGuard()._secret_patterns
    for model in settings.models:
        if any(pattern.search(model.model_dump_json()) for pattern in patterns):
            raise MistError(ErrorCode.CONFIGURATION)
        if model.provider == "fake":
            if model.external or model.destination != "offline" or model.enable_thinking is not None:
                raise MistError(ErrorCode.CONFIGURATION)
        elif model.provider == "ollama":
            if model.external or model.destination != "ollama-local" or model.enable_thinking is not None:
                raise MistError(ErrorCode.CONFIGURATION)
        elif model.provider == "llamacpp":
            if model.external or model.destination != "llamacpp-local" or model.enable_thinking is not None:
                raise MistError(ErrorCode.CONFIGURATION)
        elif model.provider == "nvidia":
            if not model.external or model.destination != "nvidia-integrate":
                raise MistError(ErrorCode.CONFIGURATION)
        else:
            raise MistError(ErrorCode.CONFIGURATION)
    if len(set(settings.allowed_external_destinations)) != len(settings.allowed_external_destinations):
        raise MistError(ErrorCode.CONFIGURATION)
    if any(destination != "nvidia-integrate" for destination in settings.allowed_external_destinations):
        raise MistError(ErrorCode.CONFIGURATION)
    return settings, constitution, personality


def load_nvidia_api_key(directory: Path) -> str | None:
    """Read only NVIDIA_API_KEY from a private .env file; never evaluate shell syntax."""
    root=Path(directory).expanduser()
    fd=directory_fd=None
    try:
        if any(part.is_symlink() for part in (root,*root.parents)):
            raise ValueError('Symlink path')
        directory_fd=os.open(root,os.O_RDONLY|getattr(os,'O_DIRECTORY',0)|getattr(os,'O_CLOEXEC',0)|
                             getattr(os,'O_NOFOLLOW',0))
        fd=os.open('.env',os.O_RDONLY|getattr(os,'O_CLOEXEC',0)|getattr(os,'O_NOFOLLOW',0)|
                    getattr(os,'O_NONBLOCK',0),dir_fd=directory_fd)
        before=os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.getuid() or
                before.st_mode&0o077 or before.st_nlink!=1 or before.st_size>MAX_CREDENTIAL_FILE_BYTES):
            raise ValueError('Unsafe credential file')
        raw=bytearray()
        while len(raw)<=MAX_CREDENTIAL_FILE_BYTES:
            block=os.read(fd,min(1024,MAX_CREDENTIAL_FILE_BYTES+1-len(raw)))
            if not block:break
            raw.extend(block)
        after=os.fstat(fd)
        if len(raw)>MAX_CREDENTIAL_FILE_BYTES or (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(
                after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise ValueError('Changed credential file')
        text=raw.decode('utf-8')
        found=[]
        for line in text.splitlines():
            line=line.strip()
            if not line or line.startswith('#'):continue
            if line.startswith('export '):line=line[7:].lstrip()
            name,separator,value=line.partition('=')
            if name.strip()!='NVIDIA_API_KEY':continue
            if not separator:raise ValueError('Malformed credential')
            value=value.strip()
            if len(value)>=2 and value[0]==value[-1] and value[0] in ('"',"'"):
                value=value[1:-1]
            if (not value or any(ord(char)<0x21 or ord(char)==0x7f for char in value) or
                    '$(' in value or '`' in value or '\\' in value):
                raise ValueError('Malformed credential')
            found.append(value)
        if len(found)>1:raise ValueError('Duplicate credential')
        return found[0] if found else None
    except FileNotFoundError:
        return None
    except (OSError,UnicodeError,ValueError):
        raise MistError(ErrorCode.CONFIGURATION) from None
    finally:
        if fd is not None:os.close(fd)
        if directory_fd is not None:os.close(directory_fd)
