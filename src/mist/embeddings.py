"""Optional local E5 and explicitly consented NIM embeddings.

Imports of tensor/model libraries are lazy. Local loading never downloads;
remote requests reuse the NVIDIA gate, fixed TLS host and safe error contract.
"""
from pathlib import Path
from typing import Literal
import http.client
import json
import math
import re
import ssl
import subprocess
from threading import RLock
from time import perf_counter

from pydantic import Field
from nemos import ErrorCode, NemosError, Operation, Sensitivity
from nemos.models import Model
from nemos.semantic import EmbeddingModel
from mist.nvidia import NVIDIA_REQUEST_GATE, MIN_REQUEST_INTERVAL


# Compatibility import: one authoritative configuration contract.
from mist.schemas import EmbeddingSettings


def require_hd(path: Path):
    """Do not silently put weights/cache on a remounted SSD or the root volume."""
    root=Path('/mnt/hd/Mist').resolve(strict=True)
    if root.stat().st_dev==Path('/').stat().st_dev:raise NemosError(ErrorCode.INVALID_INPUT)
    source=subprocess.check_output(['findmnt','-n','-o','SOURCE','--target',str(root)],text=True,timeout=3).strip()
    if not re.fullmatch(r'/dev/[A-Za-z0-9_.-]+',source):raise NemosError(ErrorCode.INVALID_INPUT)
    rotational=subprocess.check_output(['lsblk','-n','-d','-o','ROTA',source],text=True,timeout=3).strip()
    actual=Path(path).resolve(strict=True)
    if rotational!='1' or not actual.is_relative_to(root) or actual.stat().st_dev!=root.stat().st_dev:
        raise NemosError(ErrorCode.INVALID_INPUT)
    return actual


class LocalE5:
    def __init__(self, directory: Path, *, revision: str, cache_directory: Path, threads: int = 4):
        self.directory=require_hd(directory);self.cache_directory=require_hd(cache_directory)
        if not re.fullmatch(r'[a-f0-9]{40}',revision) or self.directory.name!=revision:
            raise NemosError(ErrorCode.INVALID_INPUT)
        if type(threads) is not int or not 1<=threads<=12:raise NemosError(ErrorCode.INVALID_INPUT)
        for name in ('config.json','tokenizer_config.json','tokenizer.json','model.safetensors'):
            if not require_hd(self.directory/name).is_file():raise NemosError(ErrorCode.INVALID_INPUT)
        self.threads=threads;self._lock=RLock();self._torch=None;self._tokenizer=None;self._model=None
        self.closed=False;self.failed=False;self.load_seconds=None;self.load_timings={};self.failure_type=None;self.failure_stage=None
        self.model=EmbeddingModel(id='intfloat.multilingual-e5-small',version=revision,dimension=384,local=True)

    @property
    def loaded(self):return self._model is not None

    def _ensure_loaded(self):
        with self._lock:
            if self.closed or self.failed:raise NemosError(ErrorCode.STORAGE_UNAVAILABLE)
            if self.loaded:return
            start=perf_counter()
            try:
                self.failure_stage='storage'
                # Recheck mount and resolved weights at the point of use.
                require_hd(self.directory);require_hd(self.cache_directory)
                for name in ('config.json','tokenizer_config.json','tokenizer.json','model.safetensors'):require_hd(self.directory/name)
                import os
                root=Path('/mnt/hd/Mist')
                os.environ.update(HF_HOME=str(self.cache_directory/'huggingface'),
                    HF_HUB_CACHE=str(self.cache_directory/'huggingface/hub'),TORCH_HOME=str(self.cache_directory/'torch'),
                    TORCHINDUCTOR_CACHE_DIR=str(self.cache_directory/'torchinductor'),TMPDIR=str(root/'tmp'),
                    HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false',HF_HUB_DISABLE_TELEMETRY='1',DO_NOT_TRACK='1')
                # No downloads or remote code. Optional imports occur only now.
                self.failure_stage='optional_imports'
                import torch
                from transformers import AutoTokenizer,AutoModel
                torch.set_num_threads(self.threads)
                self.load_timings['optional_imports_seconds']=perf_counter()-start
                self.failure_stage='tokenizer'
                token_start=perf_counter()
                tokenizer=AutoTokenizer.from_pretrained(self.directory,cache_dir=self.cache_directory/'huggingface',local_files_only=True,trust_remote_code=False)
                self.load_timings['tokenizer_seconds']=perf_counter()-token_start
                self.failure_stage='weights'
                weights_start=perf_counter()
                model=AutoModel.from_pretrained(self.directory,cache_dir=self.cache_directory/'huggingface',local_files_only=True,trust_remote_code=False,use_safetensors=True).to('cpu').eval()
                if model.config.hidden_size!=384:raise NemosError(ErrorCode.INVALID_INPUT)
                self.load_timings['weights_seconds']=perf_counter()-weights_start
                self._torch,self._tokenizer,self._model=torch,tokenizer,model
                self.load_seconds=perf_counter()-start;self.failure_stage=None
            except Exception as error:
                self.failure_type=type(error).__name__
                self.failed=True;self._torch=self._tokenizer=self._model=None
                raise NemosError(ErrorCode.STORAGE_UNAVAILABLE) from None

    @property
    def tokenizer(self):
        self._ensure_loaded();return self._tokenizer

    def close(self):
        with self._lock:
            self.closed=True;self._model=self._tokenizer=self._torch=None

    def count_tokens(self,text: str) -> int:
        with self._lock:return len(self.tokenizer.encode(text,add_special_tokens=False,verbose=False))

    def _encode(self,text: str,role: str) -> list[float]:
        if not isinstance(text,str) or not text.strip() or len(text)>16000:raise NemosError(ErrorCode.INVALID_INPUT)
        with self._lock:
            self._ensure_loaded()
            inputs=self._tokenizer(role+': '+text,return_tensors='pt',truncation=False)
            if inputs['input_ids'].shape[1]>512:raise NemosError(ErrorCode.INVALID_INPUT)
            with self._torch.inference_mode():
                output=self._model(**inputs);mask=inputs['attention_mask'][...,None]
                pooled=(output.last_hidden_state*mask).sum(1)/mask.sum(1)
                return self._torch.nn.functional.normalize(pooled,p=2,dim=1)[0].tolist()

    def embed(self,text: str) -> list[float]:return self.embed_document(text)
    def embed_document(self,text: str) -> list[float]:return self._encode(text,'passage')
    def embed_query(self,text: str) -> list[float]:return self._encode(text,'query')


class NvidiaEmbeddings:
    destination = 'nvidia-integrate'

    def __init__(self, api_key: str, *, model: str = 'nvidia/nemotron-3.5-embed-1b',
                 dimension: int = 2048, timeout: float = 30, max_chars: int = 2000, audit=None, request_budget: int = 0):
        if not isinstance(api_key, str) or not re.fullmatch(r'nvapi-[A-Za-z0-9_-]{20,200}', api_key):
            raise NemosError(ErrorCode.SCOPE_DENIED)
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._/-]{0,126}', model):
            raise NemosError(ErrorCode.INVALID_INPUT)
        if type(timeout) not in (int,float) or not 1 <= timeout <= 120 or type(max_chars) is not int or not 1 <= max_chars <= 16000:
            raise NemosError(ErrorCode.INVALID_INPUT)
        if type(request_budget) is not int or not 0<=request_budget<=10000:raise NemosError(ErrorCode.INVALID_INPUT)
        self.request_budget=request_budget;self.closed=False
        self.model = EmbeddingModel(id=model.replace('/','.'),version='nim-api-unversioned',dimension=dimension,local=False)
        self.model_id, self.timeout, self.max_chars = model, timeout, max_chars
        self._api_key = api_key
        self.calls = 0
        self.last_usage = None
        self.last_http_status = None
        self.last_request_failed = False
        self.audit = audit
        self.suspended = False

    @property
    def remaining_requests(self):return max(0,self.request_budget-self.calls)

    def close(self):
        self.closed=True;self._api_key=''

    def embed(self, text):
        # No raw/unscoped entry point: callers must supply record/query policy.
        raise NemosError(ErrorCode.SCOPE_DENIED)

    def _send(self, text, role):
        connection = http.client.HTTPSConnection('integrate.api.nvidia.com',timeout=self.timeout,context=ssl.create_default_context())
        try:
            body = json.dumps({'model':self.model_id,'input':[text],'input_type':role,
                               'encoding_format':'float','truncate':'NONE'})
            NVIDIA_REQUEST_GATE.mark_start(min_interval=MIN_REQUEST_INTERVAL)
            connection.request('POST','/v1/embeddings',body,{'Authorization':'Bearer '+self._api_key,'Content-Type':'application/json'})
            response = connection.getresponse()
            self.last_http_status = response.status
            if response.status == 429:
                NVIDIA_REQUEST_GATE.pause()
                raise NemosError(ErrorCode.RATE_LIMIT)
            if response.status != 200 or 'application/json' not in response.getheader('Content-Type','').lower():
                raise NemosError(ErrorCode.STORAGE_UNAVAILABLE)
            payload = response.read(256*1024+1)
            if len(payload)>256*1024:raise NemosError(ErrorCode.INVALID_INPUT)
            data = json.loads(payload)
            values = data['data']
            if len(values)!=1 or type(values[0].get('index')) is not int or values[0]['index']!=0:raise NemosError(ErrorCode.INVALID_INPUT)
            vector = values[0]['embedding']
            if (not isinstance(vector,list) or len(vector)!=self.model.dimension
                    or any(type(v) not in (int,float) or not math.isfinite(v) for v in vector)):
                raise NemosError(ErrorCode.INVALID_INPUT)
            self.last_usage = {k:v for k,v in data.get('usage',{}).items()
                               if k in ('prompt_tokens','total_tokens') and type(v) is int and v>=0}
            return vector
        except NemosError:raise
        except Exception:raise NemosError(ErrorCode.STORAGE_UNAVAILABLE) from None
        finally:connection.close()

    def _request(self, text, role, store, authorize):
        if self.closed or self.suspended:raise NemosError(ErrorCode.STORAGE_UNAVAILABLE)
        if getattr(NVIDIA_REQUEST_GATE,'paused',False) is True:raise NemosError(ErrorCode.RATE_LIMIT)
        if not isinstance(text,str) or not text.strip() or len(text)>self.max_chars:
            raise NemosError(ErrorCode.INVALID_INPUT)
        # Recheck after waiting for the shared gate, retaining the owning store's
        # lock until send returns: concurrent local revocation cannot slip past.
        from mist.safety import OutputGuard
        if any(pattern.search(text) for pattern in OutputGuard()._secret_patterns):
            raise NemosError(ErrorCode.SCOPE_DENIED)
        with NVIDIA_REQUEST_GATE.slot():
            with store._lock:
                authorize()
                if self.remaining_requests==0:raise NemosError(ErrorCode.BUDGET_EXHAUSTED)
                from uuid import uuid4
                from time import monotonic
                from mist.schemas import AuditEvent, AuditPhase, AuditReason
                request_id=uuid4()
                def record(phase, reason, duration=None):
                    if self.audit is None or self.suspended:
                        raise NemosError(ErrorCode.STORAGE_UNAVAILABLE)
                    try:
                        self.audit.record(AuditEvent(request_id=request_id,provider='nvidia-embeddings',
                            model=self.model_id,phase=phase,reason=reason,duration_ms=duration))
                    except Exception:
                        self.suspended=True
                        raise NemosError(ErrorCode.STORAGE_UNAVAILABLE) from None
                record(AuditPhase.APPROVED,AuditReason.ALLOWED)
                start=monotonic()
                try:
                    # Reserve every network attempt, including failures; no retry.
                    self.calls+=1;self.last_request_failed=False;self.last_http_status=None
                    result=self._send(text,role)
                except Exception:
                    self.last_request_failed=True
                    record(AuditPhase.FAILED,AuditReason.PROVIDER_FAILURE,(monotonic()-start)*1000)
                    raise
                record(AuditPhase.COMPLETED,AuditReason.ALLOWED,(monotonic()-start)*1000)
                return result

    def embed_record(self, record, grant, at, store):
        from nemos.governance import DisclosureQuery
        def authorize():
            if not store.can_disclose(DisclosureQuery(target=record.ref(),grant=grant,destination=self.destination,at=at)):
                raise NemosError(ErrorCode.SCOPE_DENIED)
        return self._request(record.assertion.content,'passage',store,authorize)

    def embed_recall(self, query, store):
        def authorize():
            if not query.allow_remote_embedding or query.embedding_sensitivity is not Sensitivity.EXTERNAL_ALLOWED:
                raise NemosError(ErrorCode.SCOPE_DENIED)
            with store._transaction() as db:
                store._allowed(query.grant,query.scope,Operation.READ)
                consent=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',
                    (store._scope(query.scope),self.destination)).fetchone()
                from datetime import datetime
                if consent is None or not consent['allowed'] or datetime.fromisoformat(consent['at'])>query.as_of:
                    raise NemosError(ErrorCode.SCOPE_DENIED)
        return self._request(query.text,'query',store,authorize)


def build_embeddings(settings: EmbeddingSettings, *, api_key: str | None = None, audit=None):
    settings=EmbeddingSettings.model_validate_json(settings.model_dump_json())
    if settings.mode=='disabled':return None
    if settings.mode=='local':
        if settings.local_directory is None:raise NemosError(ErrorCode.INVALID_INPUT)
        return LocalE5(Path(settings.local_directory),revision=settings.revision,
                       cache_directory=Path(settings.cache_directory),threads=settings.threads)
    return NvidiaEmbeddings(api_key,model=settings.remote_model,dimension=settings.remote_dimension,
                             timeout=settings.timeout,max_chars=settings.max_chars,audit=audit,request_budget=settings.request_budget)


class IndexReport(Model):
    scanned: int = Field(default=0,ge=0,strict=True)
    attempted: int = Field(default=0,ge=0,strict=True)
    indexed: int = Field(default=0,ge=0,strict=True)
    skipped: int = Field(default=0,ge=0,strict=True)
    partial: bool = False
    reason: str = Field(max_length=64)
    errors: tuple[str,...] = ()
    model: EmbeddingModel | None = None


class EmbeddingStatus(Model):
    mode: Literal['disabled','local','nvidia']
    available: bool
    reason: Literal['disabled','configured','ready','optional_provider_unavailable','external_disabled','budget_disabled','destination_denied','legacy_backend','provider_closed','rate_limited','audit_unavailable','remote_error','credentials_unavailable']
    loaded: bool = False
    remaining_requests: int | None = Field(default=None,ge=0,strict=True)
    last_http_status: int | None = Field(default=None,ge=100,le=599,strict=True)


def prepare_embeddings(settings: EmbeddingSettings, *, api_key: str | None = None, audit=None):
    """Return an observable lexical fallback when optional dependencies are absent.

    Invalid configuration is an error; unavailable optional runtime is reported.
    The returned provider is passed directly into the single Nemos instance.
    """
    settings=EmbeddingSettings.model_validate_json(settings.model_dump_json())
    if settings.mode=='disabled':
        return None,EmbeddingStatus(mode=settings.mode,available=False,reason='disabled')
    if settings.mode=='nvidia' and settings.request_budget==0:
        return None,EmbeddingStatus(mode='nvidia',available=False,reason='budget_disabled',remaining_requests=0)
    try:
        if settings.mode=='local':
            from importlib.util import find_spec
            if find_spec('torch') is None or find_spec('transformers') is None:raise ImportError('optional runtime unavailable')
        provider=build_embeddings(settings,api_key=api_key,audit=audit)
    except NemosError as error:
        reason='credentials_unavailable' if settings.mode=='nvidia' and error.code is ErrorCode.SCOPE_DENIED else 'optional_provider_unavailable'
        return None,EmbeddingStatus(mode=settings.mode,available=False,reason=reason)
    except (ImportError,OSError,RuntimeError,ValueError,subprocess.SubprocessError):
        return None,EmbeddingStatus(mode=settings.mode,available=False,reason='optional_provider_unavailable')
    return provider,EmbeddingStatus(mode=settings.mode,available=True,reason='configured',loaded=bool(getattr(provider,'loaded',False)),remaining_requests=getattr(provider,'remaining_requests',None))
