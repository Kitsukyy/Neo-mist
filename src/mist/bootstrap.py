import os
from pathlib import Path

from mist.audit import JsonAudit
from mist.config import load_config, load_nvidia_api_key
from mist.core import Application
from mist.errors import ErrorCode, MistError
from mist.gateway import Gateway
from mist.identity import Identity
from mist.identity_store import IdentityStore
from mist.memory import MemoryStore
from mist.nvidia import NvidiaProvider
from mist.providers import FakeModel
from mist.projects import ProjectStore
from mist.safety import OutputGuard


def default_audit_path() -> Path:
    state_home = os.environ.get("XDG_STATE_HOME")
    root = Path(state_home) if state_home else Path.home() / ".local" / "state"
    return root / "neo-mist" / "audit.jsonl"


def create_application(config_dir: Path | None = None, audit_path: Path | None = None,
                       *, allow_external: bool = False, api_key: str | None = None,
                       allow_configured_external_models: bool = False,
                       memory_dir: Path | None = None, project: str | None = None,
                       identity_dir: Path | None = None, memory_backend: str | None = None) -> Application:
    settings, constitution, personality = load_config(config_dir)
    backend=memory_backend or settings.memory.backend
    if backend not in ('legacy','nemos'):raise MistError(ErrorCode.CONFIGURATION)
    settings=settings.model_copy(update={'memory':settings.memory.model_copy(update={'backend':backend})})
    providers = {"fake": FakeModel()}
    if any(model.external for model in settings.models):
        if not allow_external and not allow_configured_external_models:
            raise MistError(ErrorCode.EXTERNAL_DISABLED)
        if allow_external:
            if api_key is None:
                api_key=os.environ.get('NVIDIA_API_KEY') or load_nvidia_api_key(
                    Path.home()/'.config'/'neo-mist') or ''
            providers["nvidia"] = NvidiaProvider(
                api_key,
                timeout=settings.provider_timeout_seconds, max_tokens=settings.max_output_tokens,
                min_interval=settings.provider_min_interval_seconds,
            )
    if any(model.provider == 'ollama' for model in settings.models):
        from mist.ollama import OllamaProvider
        providers['ollama'] = OllamaProvider(timeout=settings.provider_timeout_seconds,
                                              max_tokens=settings.max_output_tokens,
                                              port=settings.local_ollama_port)
    if any(model.provider == 'llamacpp' for model in settings.models):
        from mist.llamacpp import LlamaCppProvider
        providers['llamacpp'] = LlamaCppProvider(timeout=settings.provider_timeout_seconds,
                                                max_tokens=settings.max_output_tokens,
                                                port=settings.local_llamacpp_port)
    resolved_audit_path = audit_path if audit_path is not None else default_audit_path()
    gateway = Gateway(
        providers, OutputGuard(settings.allowed_external_destinations),
        JsonAudit(resolved_audit_path),
    )
    memory = None
    identity_store = None
    try:
        # A profile is shared across conversations, memory scopes and providers.
        # An explicit audit path also keeps embedded/test profiles self-contained.
        identity_store = IdentityStore(identity_dir if identity_dir is not None else resolved_audit_path.parent / 'identity', constitution)
        identity=Identity(constitution, personality, store=identity_store)
        if memory_dir is not None:
            from mist.memory_backend import open_memory
            from mist.relationship import profile_owner
            embedding_settings=settings.memory.embeddings
            if (backend=='nemos' and embedding_settings.mode=='nvidia' and embedding_settings.request_budget>0
                    and allow_external and 'nvidia-integrate' in settings.allowed_external_destinations and api_key is None):
                api_key=os.environ.get('NVIDIA_API_KEY') or load_nvidia_api_key(Path.home()/'.config'/'neo-mist') or ''
            memory=open_memory(memory_dir,backend=backend,profile=profile_owner(identity),embedding_settings=embedding_settings,
                embedding_api_key=api_key,embedding_audit=gateway.audit,allow_external=allow_external,
                allowed_destinations=settings.allowed_external_destinations)
        projects = ProjectStore(memory) if memory is not None else None
        return Application(settings, identity, gateway, memory, project, projects)
    except BaseException:
        if memory is not None:
            memory.close()
        if identity_store is not None:
            identity_store.close()
        raise
