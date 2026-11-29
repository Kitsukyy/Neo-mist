"""Portable execution requests, receipts and events. Backends supply OS mechanisms."""
from typing import Annotated, Literal, Protocol
from uuid import UUID
from pydantic import Field, field_validator, model_validator
from mist.files import _parts
from mist.tool_contracts import ToolModel

RunStatus = Literal['exited','cancelled','timed_out','output_limit','resource_limit',
                    'not_found','permission_denied','launch_failed','isolation_unavailable','cleanup_failed']
ExecutionMode = Literal['isolated','host']

class RunRequest(ToolModel):
    argv: Annotated[list[str], Field(min_length=1,max_length=64)]
    cwd: Annotated[str, Field(min_length=1,max_length=4096)]
    timeout_seconds: Annotated[float | None, Field(ge=.1,le=3600)] = 30.0
    output_limit_bytes: Annotated[int, Field(ge=256,le=65536)] = 32768
    output_policy: Literal['stop','truncate'] = 'stop'
    memory_mb: Annotated[int, Field(ge=64,le=1024)] = 256
    max_processes: Annotated[int, Field(ge=8,le=64)] = 32
    cpu_seconds: Annotated[int | None, Field(ge=1,le=60)] = 10
    env: dict[str,str] = Field(default_factory=dict)
    stdin: Annotated[str, Field(max_length=16384)] = ''
    pty: bool = False
    interactive: bool = False
    rows: Annotated[int,Field(ge=5,le=200)] = 24
    columns: Annotated[int,Field(ge=20,le=300)] = 80

    @field_validator('argv')
    @classmethod
    def valid_argv(cls,value):
        if any(not item or '\0' in item or len(item.encode('utf-8'))>4096 for item in value[:1]):
            raise ValueError('Invalid executable')
        if any('\0' in item or len(item.encode('utf-8'))>4096 for item in value):
            raise ValueError('Invalid argument')
        if sum(len(item.encode('utf-8')) for item in value)>32768:raise ValueError('Arguments too large')
        return value

    @field_validator('cwd')
    @classmethod
    def relative_cwd(cls,value):
        _parts(value,directory=True)
        return value

    @model_validator(mode='after')
    def valid_environment(self):
        import re
        reserved={'PATH','HOME','TMPDIR','USER','LOGNAME','SHELL','ENV','BASH_ENV','SHELLOPTS',
                  'PYTHONPATH','PYTHONHOME','PYTHONSTARTUP','PYTHONINSPECT','TERM','PWD','OLDPWD'}
        if len(self.env)>32:raise ValueError('Too many environment variables')
        for key,value in self.env.items():
            if (not re.fullmatch('[A-Z][A-Z0-9_]{0,63}',key) or key in reserved or
                key.startswith(('LD_','DYLD_','GIT_','SSH_','NVIDIA_','OPENAI_','AWS_','DBUS_','XDG_')) or
                any(word in key for word in ('SECRET','TOKEN','PASSWORD','API_KEY'))):
                raise ValueError('Reserved environment variable')
            if '\0' in value or len(value.encode('utf-8'))>4096:raise ValueError('Invalid environment value')
        if sum(len(v.encode('utf-8')) for v in self.env.values())>16384:raise ValueError('Environment too large')
        if '\0' in self.stdin or len(self.stdin.encode('utf-8'))>16384:raise ValueError('Invalid stdin')
        return self

def validate_isolated_environment(env,*,cwd='.'):
    """One environment contract for isolated Python runs and verifiers."""
    RunRequest(argv=['python3'],cwd=cwd,env=env)
    if any(key in env for key in ('DISPLAY','XAUTHORITY','WAYLAND_DISPLAY')):
        raise ValueError('Use open_python_app para janela gráfica.')


class HostApproval(ToolModel):
    """Only trusted presentation code can grant this scoped, explicit host decision."""
    call_id: UUID

class RuntimeAvailability(ToolModel):
    platform: str
    isolated_available: bool
    backend: str = 'linux-bubblewrap-v1'
    reason: str
    host_supported: bool
    host_requires_explicit_approval: bool = True
    text: str

class ProcessEvent(ToolModel):
    version: Literal[1] = 1
    run_id: UUID
    sequence: Annotated[int,Field(ge=1)]
    kind: Literal['started','stdout','stderr','pty','input_ready','input_closed','resized','exit']
    text: Annotated[str,Field(max_length=16384)] = ''
    pid: int | None = None
    status: RunStatus | None = None
    exit_code: int | None = None

class RunResult(ToolModel):
    version: Literal[1] = 1
    run_id: UUID
    mode: ExecutionMode
    backend: str
    resource_backend: str
    cwd: str
    status: RunStatus
    exit_code: int | None = None
    signal: int | None = None
    exit_code_origin: Literal['direct_process','sandbox_wrapper','unavailable'] = 'unavailable'
    cpu_usage_usec: Annotated[int | None,Field(ge=0)] = None
    stdout: str = ''
    stderr: str = ''
    pty_output: str = ''
    streams_merged: bool = False
    output_bytes: Annotated[int,Field(ge=0,le=65536)] = 0
    truncated: bool = False
    output_discarded_bytes: Annotated[int,Field(ge=0)] = 0
    output_retention: Literal['prefix','prefix_and_tail'] = 'prefix'
    duration_ms: Annotated[float,Field(ge=0)]
    pid: int | None = None
    supervisor_pid: int | None = None
    execution_started: Literal['yes','no','unknown'] = 'no'
    cleanup_complete: bool
    descendants_reaped: int = 0
    resource_reason: str | None = None
    text: str
    input_digest: str | None = None

class ApplicationRunResult(RunResult):
    """A supervised launch receipt is not a receipt of process completion."""
    status: RunStatus | Literal['running']
    background: bool = False
    # Binds a delivery receipt to the Python sources authorized at launch.
    # It is evidence of the revision launched, never a functional test result.
    source_manifest_sha256: Annotated[str | None,Field(pattern=r'^[a-f0-9]{64}$')] = None

def source_manifest_hash(files):
    import hashlib,json
    manifest=sorted((item.path,item.digest) for item in files)
    return hashlib.sha256(json.dumps(manifest,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

class ExecutionAudit(ToolModel):
    mode: ExecutionMode
    backend: str
    argv_sha256: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    request_sha256: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    workspace_sha256: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    status: RunStatus | None = None
    exit_code: int | None = None
    output_bytes: int = 0
    cleanup_complete: bool | None = None
    duration_ms: float | None = None
    timeout_seconds: float | None
    output_limit_bytes: int
    memory_mb: int
    max_processes: int
    pty: bool
    resource_backend: str | None = None
    resource_reason: str | None = None
    exit_code_origin: Literal['direct_process','sandbox_wrapper','unavailable'] = 'unavailable'
    cpu_usage_usec: Annotated[int | None,Field(ge=0)] = None

class ExecutionBackend(Protocol):
    """Portable service boundary; Linux cgroup/seccomp/handle details stay internal.

    Prepared plans are opaque to callers and cannot select a weaker execution
    mode. A future OS implementation keeps these requests, receipts and events.
    """
    def availability(self) -> RuntimeAvailability: ...
    def prepare(self, request: RunRequest, mode: ExecutionMode = 'isolated') -> object: ...
    def run(self, plan: object, execution, *, run_id: UUID, host_approval: HostApproval | None = None) -> RunResult: ...
    def close(self) -> None: ...
