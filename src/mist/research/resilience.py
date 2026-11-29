"""Scoped, bounded public-read composition. No autonomous agents or durable cache."""
import asyncio
from collections import OrderedDict
from threading import Lock
from time import monotonic,sleep
from typing import Annotated
from pydantic import Field,model_validator
from mist.tool_contracts import ToolModel,ToolSpec
from mist.research.sources import FetchInput,FetchResult,Limits,SourceFailure
from mist.research.web import canonical_url,PublicHTTP

class ResiliencePolicy(ToolModel):
    max_attempts: Annotated[int,Field(ge=1,le=3)] = 1
    backoff_seconds: Annotated[float,Field(ge=0,le=1)] = .05
    concurrency: Annotated[int,Field(ge=1,le=4)] = 2
    cache_seconds: Annotated[float,Field(ge=0,le=300)] = 30.0
    cache_entries: Annotated[int,Field(ge=0,le=64)] = 16
    min_interval: Annotated[float,Field(ge=0,le=5)] = .1

class BatchInput(ToolModel):
    requests: Annotated[tuple[FetchInput,...],Field(min_length=1,max_length=4)]
    @model_validator(mode='after')
    def aggregate(self):
        if sum(r.limits.max_bytes for r in self.requests)>131072:raise ValueError('batch byte budget')
        return self
class BatchResult(ToolModel):
    results: Annotated[tuple[FetchResult,...],Field(min_length=1,max_length=4)]
    unique_requests: Annotated[int,Field(ge=1,le=4)]
    duration_seconds: float

class ResilientHTTP:
    """One instance per authorized host profile/workspace. Cache never grants access.

    The registry invokes this adapter only after permission, including cache hits.
    max_attempts applies per source; each batch is at most four sources. Caller
    budget is thus bounded by sources * max_attempts (redirect cap remains HTTP's).
    """
    def __init__(self,*,scope,transport=None,policy=None):
        if not isinstance(scope,str) or not scope:raise ValueError('explicit cache scope')
        self.scope=scope;self.transport=transport or PublicHTTP();self.policy=policy or ResiliencePolicy()
        self._cache=OrderedDict();self._lock=Lock();self._next=0.0
    def clear(self):
        with self._lock:self._cache.clear()
    def _wait(self,seconds,execution):
        end=monotonic()+seconds
        while monotonic()<end:
            execution.check();sleep(min(.02,max(0,end-monotonic())))
        execution.check()
    def fetch(self,request,execution):
        execution.check();started=monotonic();deadline=started+request.limits.timeout_seconds
        try:url=canonical_url(request.url)
        except SourceFailure as error:return FetchResult(error=error.error,attempts=0)
        key=(self.scope,url,request.limits.max_bytes,request.limits.max_redirects)
        with self._lock:
            cached=self._cache.get(key)
            if cached is not None and cached[0]>monotonic():
                self._cache.move_to_end(key);return cached[1].model_copy(update={'attempts':0,'cache_hit':True})
            if cached is not None:del self._cache[key]
        result=None
        for attempt in range(1,self.policy.max_attempts+1):
            execution.check()
            with self._lock:
                slot=max(monotonic(),self._next);self._next=slot+self.policy.min_interval
            if slot>=deadline:return FetchResult(error=SourceFailure('timeout',retryable=True).error,attempts=attempt-1)
            self._wait(max(0,slot-monotonic()),execution)
            remaining=deadline-monotonic()
            if remaining<=0:break
            limits=Limits.model_validate_json(request.limits.model_copy(update={'timeout_seconds':float(remaining)}).model_dump_json())
            result=self.transport.fetch(FetchInput(url=url,limits=limits),execution)
            result=FetchResult.model_validate_json(result.model_copy(update={'attempts':attempt}).model_dump_json())
            if result.error is None or not result.error.retryable:break
            if attempt<self.policy.max_attempts:
                delay=max(self.policy.backoff_seconds*(2**(attempt-1)),result.error.retry_after_seconds or 0.0)
                if monotonic()+delay>=deadline:break
                self._wait(delay,execution)
        if result is None:result=FetchResult(error=SourceFailure('timeout',retryable=True).error,attempts=0)
        if result.document is not None and self.policy.cache_entries and self.policy.cache_seconds:
            with self._lock:
                self._cache[key]=(monotonic()+self.policy.cache_seconds,result)
                self._cache.move_to_end(key)
                while len(self._cache)>self.policy.cache_entries:self._cache.popitem(last=False)
        return result
    async def fetch_many(self,request,execution):
        request=BatchInput.model_validate_json(request.model_dump_json());start=monotonic()
        # Canonical key includes all limits; a relaxed request never substitutes for a stricter one.
        unique={};keys=[]
        for item in request.requests:
            key=item.model_dump_json();keys.append(key);unique.setdefault(key,item)
        semaphore=asyncio.Semaphore(self.policy.concurrency)
        async def fetch_one(key,item):
            async with semaphore:
                execution.check()
                value=await asyncio.to_thread(self.fetch,item,execution)
                execution.check();return key,value
        tasks=[asyncio.create_task(fetch_one(k,item)) for k,item in unique.items()]
        # Always join tasks, including cancellation/failure, before returning.
        values=await asyncio.gather(*tasks,return_exceptions=True)
        for value in values:
            if isinstance(value,BaseException):raise value
        results=dict(values)
        return BatchResult(results=tuple(results[k] for k in keys),unique_requests=len(unique),duration_seconds=monotonic()-start)


def register_batch_tool(registry,client):
    registry.register(ToolSpec(name='web_fetch_batch',description='Read up to four explicit public URLs concurrently under one exact network permission.',
        capability='network',max_output_bytes=1048576),BatchInput,BatchResult,
        lambda args,ctx:asyncio.run(client.fetch_many(args,ctx.execution)))
