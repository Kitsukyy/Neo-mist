"""Optional trusted, restrictive operation budget. Never grants permission."""
from dataclasses import dataclass, field
from threading import RLock
from time import monotonic
from pydantic import Field
from mist.schemas import StrictModel
from mist.errors import ErrorCode, MistError

class OperationLimits(StrictModel):
    max_calls: int = Field(default=32,ge=0,le=128)
    max_seconds: float = Field(default=300,ge=.1,le=1800,allow_inf_nan=False)
    capabilities: tuple[str,...] = ('read','write','execute','share','network')
    sensitive_tools: tuple[str,...] = ('delete_path','share_context','browser_action')
    workspace_sha256: str | None = Field(default=None,pattern=r'^[0-9a-f]{64}$')

@dataclass
class OperationBudget:
    limits: OperationLimits
    started: float = field(default_factory=monotonic)
    calls: int = 0
    lock: RLock = field(default_factory=RLock,repr=False)

    def reserve(self,permission,capability):
        with self.lock:
            p=self.limits
            if (monotonic()-self.started>=p.max_seconds or self.calls>=p.max_calls
                or capability not in p.capabilities
                or p.workspace_sha256 is not None and getattr(permission,'workspace_sha256',None)!=p.workspace_sha256):
                raise MistError(ErrorCode.AUTHORIZATION_DENIED)
            self.calls+=1
            return permission.name in p.sensitive_tools

    def check_deadline(self):
        if monotonic()-self.started>=self.limits.max_seconds:
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
