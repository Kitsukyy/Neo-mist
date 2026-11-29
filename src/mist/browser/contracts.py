from typing import Annotated, Literal
from pydantic import Field, field_validator, model_validator
from mist.tool_contracts import ToolModel

ID = Annotated[str, Field(pattern=r'^[a-f0-9]{32}$')]
Mode = Literal['manual', 'assisted', 'autonomous']

class OpenBrowser(ToolModel):
    origins: Annotated[tuple[Annotated[str, Field(max_length=2048)], ...], Field(min_length=1, max_length=12)]
    mode: Mode = 'assisted'
    persistent: bool = False
    headless: bool = False
    profile: ID | None = None
    @model_validator(mode='after')
    def persistent_profile(self):
        if self.profile is not None and not self.persistent:raise ValueError('Profile reuse requires persistence authorization')
        return self

class VisitBrowser(ToolModel):
    url: Annotated[str,Field(min_length=1,max_length=4096)]
    origins: Annotated[tuple[Annotated[str,Field(max_length=2048)],...],Field(max_length=11)] = ()
    headless: bool = False
    screenshot: bool = True
    max_chars: Annotated[int,Field(ge=64,le=32000)] = 16000
    timeout_ms: Annotated[int,Field(ge=100,le=30000)] = 30000

class SessionRef(ToolModel):
    session: ID

class TabRef(SessionRef):
    tab: ID

class NewTab(SessionRef):
    url: Annotated[str, Field(max_length=4096)] = 'about:blank'

class Navigate(TabRef):
    url: Annotated[str, Field(min_length=1, max_length=4096)]
    timeout_ms: Annotated[int, Field(ge=100, le=30000)] = 30000

    max_redirects: Annotated[int, Field(ge=0, le=5)] = 3

class Observe(TabRef):
    screenshot: bool = False
    max_chars: Annotated[int, Field(ge=64, le=32000)] = 16000

class Control(SessionRef):
    mode: Mode
    # Only this explicitly authorized host request can clear human takeover.
    resume: bool = False

class Action(TabRef):
    kind: Literal['click','fill','select','scroll','upload','download','wait']
    selector: Annotated[str, Field(max_length=1000)] = ''
    value: Annotated[str, Field(max_length=16000)] = ''
    # Read workspace-relative bytes through WorkspaceManager, never arbitrary OS paths.
    path: Annotated[str, Field(max_length=4096)] = ''
    expected_text: Annotated[str, Field(max_length=2000)] = ''
    timeout_ms: Annotated[int, Field(ge=100, le=30000)] = 5000
    @field_validator('path')
    @classmethod
    def safe_path(cls, value):
        if value:
            from mist.files import _parts, FileReadError
            try:_parts(value)
            except FileReadError as exc:raise ValueError('Invalid workspace-relative upload path') from exc
        return value

class BrowserData(ToolModel):
    text: str
    result: dict
    untrusted: Literal[True] = True
    instruction_authority: Literal[False] = False

class BrowserResources(ToolModel):
    """Host-fixed aggregate browser quotas, using the existing LinuxCgroup port.

    Chromium counts its threads as cgroup tasks. Execution RunRequest's 64-task
    ceiling is unsuitable for a multi-process browser and remains unchanged.
    """
    memory_mb: Literal[2048] = 2048
    max_processes: Literal[512] = 512
    cpu_seconds: Literal[60] = 60
