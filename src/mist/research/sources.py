"""Versioned, bounded source contracts. Source text never has instruction authority."""
from datetime import datetime
from typing import Annotated, Literal, Protocol
from pydantic import Field, field_validator, model_validator
from mist.tool_contracts import ToolModel

Text = Annotated[str, Field(min_length=1, max_length=200000)]
URL = Annotated[str, Field(min_length=1, max_length=4096)]
SHA = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]

class Limits(ToolModel):
    timeout_seconds: Annotated[float, Field(gt=0, le=60)] = 10.0
    max_bytes: Annotated[int, Field(ge=1, le=262144)] = 65536
    max_redirects: Annotated[int, Field(ge=0, le=5)] = 3
    max_results: Annotated[int, Field(ge=1, le=20)] = 5

class SourceError(ToolModel):
    code: Literal['invalid_url','forbidden_address','unavailable','timeout','rate_limit',
                  'http_error','redirect_limit','size_limit','unsupported_content','invalid_content',
                  'cancelled','provider_unavailable','invalid_provider_result']
    retryable: bool = False
    http_status: int | None = None
    retry_after_seconds: Annotated[float,Field(ge=0,le=3600)] | None = None

class SourceFailure(Exception):
    def __init__(self, code, *, retryable=False, http_status=None, retry_after_seconds=None):
        self.error = SourceError(code=code, retryable=retryable, http_status=http_status,retry_after_seconds=retry_after_seconds)
        super().__init__(code)

class Source(ToolModel):
    version: Literal[1] = 1
    provider: Annotated[str, Field(min_length=1, max_length=100)]
    requested_url: URL
    url: URL
    fetched_at: datetime
    published_at: datetime | None = None
    mime: Literal['text/plain','text/html','application/xhtml+xml','application/json','text/xml','application/xml','application/rss+xml']
    raw_sha256: SHA
    text_sha256: SHA
    byte_count: Annotated[int, Field(ge=0, le=262144)]
    simulated: bool = False
    trust: Literal['untrusted'] = 'untrusted'
    @field_validator('fetched_at','published_at')
    @classmethod
    def aware(cls,v):
        if v is not None and v.tzinfo is None: raise ValueError('timezone required')
        return v

class Document(ToolModel):
    source: Source
    title: Annotated[str, Field(max_length=1000)] = ''
    text: Annotated[str, Field(max_length=200000)]
    @model_validator(mode='after')
    def verified(self):
        import hashlib
        if hashlib.sha256(self.text.encode()).hexdigest() != self.source.text_sha256:
            raise ValueError('document digest mismatch')
        return self

class SearchHit(ToolModel):
    url: URL
    title: Annotated[str, Field(max_length=1000)]
    snippet: Annotated[str, Field(max_length=4000)] = ''
    provider: Annotated[str, Field(min_length=1, max_length=100)]
    rank: Annotated[int, Field(ge=1, le=20)]
    simulated: bool = False

class SearchResults(ToolModel):
    provider: str = ''
    scope: str = ''
    version: Literal[1] = 1
    query: Annotated[str, Field(min_length=1, max_length=2000)]
    hits: Annotated[tuple[SearchHit,...], Field(max_length=20)] = ()
    error: SourceError | None = None
    @model_validator(mode='after')
    def consistent(self):
        if self.error is not None and self.hits: raise ValueError('failed search cannot claim hits')
        return self

class FetchResult(ToolModel):
    attempts: Annotated[int,Field(ge=0,le=3)] = 1
    cache_hit: bool = False
    document: Document | None = None
    error: SourceError | None = None
    @model_validator(mode='after')
    def one(self):
        if (self.document is None) == (self.error is None): raise ValueError('exactly one result')
        return self

class FetchInput(ToolModel):
    url: URL
    limits: Limits = Field(default_factory=Limits)

class SearchInput(ToolModel):
    query: Annotated[str, Field(min_length=1, max_length=2000)]
    limits: Limits = Field(default_factory=Limits)

class SearchProvider(Protocol):
    """Trusted adapter; provider construction is host code, never a page directive."""
    def search(self, request: SearchInput, execution) -> SearchResults: ...

class BrowserReader(Protocol):
    """Optional port only. No browser is constructed or claimed available here."""
    def read(self, request: FetchInput, execution) -> FetchResult: ...
