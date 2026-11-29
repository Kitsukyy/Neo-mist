"""Rendered-browser implementation of the existing BrowserReader protocol.

Construction is host opt-in with an already authorized session/tab. This adapter
is called only inside register_web_tools' existing network permission pipeline.
Evidence uses the same Document/EvidenceEngine/NEMOS provenance contracts.
"""
from mist.browser.contracts import Navigate,Observe
from mist.research.web import document
from mist.research.sources import FetchResult,SourceFailure
from time import monotonic

class BrowserReader:
    def __init__(self,runtime,session,tab):
        self.runtime,self.session,self.tab=runtime,session,tab

    def read(self,request,execution):
        started=monotonic()
        self.runtime.call('navigate',Navigate(session=self.session,tab=self.tab,url=request.url,
            timeout_ms=max(100,min(30000,int(request.limits.timeout_seconds*1000))),max_redirects=request.limits.max_redirects),execution)
        result=self.runtime.call('observe',Observe(session=self.session,tab=self.tab,
            max_chars=max(64,min(32000,request.limits.max_bytes))),execution)
        if monotonic()-started>request.limits.timeout_seconds:
            return FetchResult(error=SourceFailure('timeout',retryable=True).error)
        raw=result['text'].encode('utf-8')
        if len(raw)>request.limits.max_bytes:
            return FetchResult(error=SourceFailure('size_limit').error)
        doc=document(raw,url=result['url'],requested_url=request.url,mime='text/plain',provider='playwright-chromium')
        return FetchResult(document=doc.model_copy(update={'title':result['title']}))

from mist.research.runtime import ResearchRuntime
from mist.tool_contracts import ToolRequest

class BrowserResearchRuntime(ResearchRuntime):
    """Convenience adapter preserving the reader selection in durable checkpoints."""
    def __init__(self,app,tools,*,request,limits=None):
        super().__init__(app,tools,request=request.model_copy(update={'reader':'browser'}),limits=limits)
