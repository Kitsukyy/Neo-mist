"""Explicit selection of one memory authority; never auto-converts a directory."""
from pathlib import Path
from mist.errors import ErrorCode,MistError
from mist.memory import MemoryStore


def open_memory(directory: Path,*,backend='legacy',profile: str,embedding_settings=None,embedding_api_key=None,embedding_audit=None,allow_external=False,allowed_destinations=()):
    directory=Path(directory)
    if backend not in ('legacy','nemos'):raise MistError(ErrorCode.CONFIGURATION)
    conflicting='nemos.sqlite3' if backend=='legacy' else 'memory.sqlite3'
    if (directory/conflicting).exists():raise MistError(ErrorCode.MEMORY_INCOMPATIBLE)
    from mist.schemas import EmbeddingSettings
    from mist.embeddings import prepare_embeddings,EmbeddingStatus
    cfg=embedding_settings if embedding_settings is not None else EmbeddingSettings()
    cfg=EmbeddingSettings.model_validate_json(cfg.model_dump_json())
    if backend=='legacy':
        memory=MemoryStore(directory)
        memory.embedding_status=EmbeddingStatus(mode=cfg.mode,available=False,reason='legacy_backend' if cfg.mode!='disabled' else 'disabled')
        return memory
    provider=None
    if cfg.mode=='nvidia' and not allow_external:
        status=EmbeddingStatus(mode=cfg.mode,available=False,reason='external_disabled')
    elif cfg.mode=='nvidia' and 'nvidia-integrate' not in allowed_destinations:
        status=EmbeddingStatus(mode=cfg.mode,available=False,reason='destination_denied')
    else:provider,status=prepare_embeddings(cfg,api_key=embedding_api_key,audit=embedding_audit)
    from mist.nemos_memory import NemosMemoryStore
    try:memory=NemosMemoryStore(directory,profile=profile,embeddings=provider,embedding_settings=cfg)
    except BaseException:
        close=getattr(provider,'close',None)
        if callable(close):close()
        raise
    memory._embedding_status=status;memory._owns_embeddings=provider is not None
    return memory
