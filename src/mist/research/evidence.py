"""Temporary, content-addressed evidence. Durability requires explicit NEMOS selection.

References prove what was read, not that the source's statements are world truth.
"""
import hashlib,json
from datetime import datetime
from typing import Annotated,Literal
from pydantic import Field,model_validator
from mist.tool_contracts import ToolModel
from mist.research.sources import Document,SHA,Text
from mist.research.web import canonical_url


def digest(value):return hashlib.sha256(value.encode()).hexdigest()

class Excerpt(ToolModel):
    id: SHA
    document_id: SHA
    start: Annotated[int,Field(ge=0)]
    end: Annotated[int,Field(gt=0)]
    text: Text
    @model_validator(mode='after')
    def interval(self):
        if self.end<=self.start or len(self.text)!=self.end-self.start:raise ValueError('excerpt interval')
        return self

class Claim(ToolModel):
    id: SHA
    text: Annotated[str,Field(min_length=1,max_length=4000)]
    kind: Literal['observed','interpretation','conclusion','hypothesis']
    evidence_ids: Annotated[tuple[SHA,...],Field(min_length=1,max_length=20)]
    certainty: Literal['unassessed','uncertain'] = 'unassessed'

class SourceAssessment(ToolModel):
    document_id: SHA
    assessor: Annotated[str,Field(min_length=1,max_length=100)]
    rationale: Annotated[str,Field(min_length=1,max_length=2000)]
    label: Literal['unassessed','primary','secondary','questionable'] = 'unassessed'
    # A label is attributed assessment, never a factual accuracy score.

class Conflict(ToolModel):
    left: SHA
    right: SHA
    rationale: Annotated[str,Field(min_length=1,max_length=2000)]
    status: Literal['unresolved','different_scope','resolved'] = 'unresolved'
    resolution: Annotated[str,Field(max_length=2000)] = ''
    @model_validator(mode='after')
    def consistent(self):
        if self.left==self.right or (self.status!='unresolved' and not self.resolution):raise ValueError('conflict resolution')
        return self

class Citation(ToolModel):
    excerpt: Excerpt
    document: Document
    @model_validator(mode='after')
    def verify(self):
        doc=self.document;e=self.excerpt
        if document_key(doc)!=e.document_id or doc.text[e.start:e.end]!=e.text or excerpt_key(e.document_id,e.start,e.end,e.text)!=e.id:
            raise ValueError('citation provenance mismatch')
        return self


def document_key(doc):return digest(json.dumps([doc.source.url,doc.source.raw_sha256,doc.source.text_sha256],separators=(',',':')))
def excerpt_key(doc_id,start,end,text):return digest(json.dumps([doc_id,start,end,text],separators=(',',':')))

class EvidenceEngine:
    """One bounded research workspace; no automatic durable memory or permissions."""
    def __init__(self, *, max_documents=40,max_excerpts=200,max_claims=100):
        if any(type(v) is not int or v<1 or v>1000 for v in (max_documents,max_excerpts,max_claims)):
            raise ValueError('evidence bounds')
        self.max_documents,self.max_excerpts,self.max_claims=max_documents,max_excerpts,max_claims
        self._documents={};self._excerpts={};self._claims={};self._observations={};self._assessments={};self._conflicts=[]
    @property
    def documents(self):return tuple(self._documents.values())
    @property
    def excerpts(self):return tuple(self._excerpts.values())
    @property
    def claims(self):return tuple(self._claims.values())
    @property
    def conflicts(self):return tuple(self._conflicts)
    def add(self,doc):
        doc=Document.model_validate_json(doc.model_dump_json())
        if canonical_url(doc.source.url)!=doc.source.url:raise ValueError('noncanonical source')
        key=document_key(doc)
        if key not in self._documents:
            if len(self._documents)>=self.max_documents:raise ValueError('document budget')
            self._documents[key]=doc;self._observations[key]=[]
        if doc.source.fetched_at not in self._observations[key]:self._observations[key].append(doc.source.fetched_at)
        return key
    def select(self,doc_id,start,end):
        doc=self._documents[doc_id]
        if type(start) is not int or type(end) is not int or not 0<=start<end<=len(doc.text):raise ValueError('selection range')
        text=doc.text[start:end];key=excerpt_key(doc_id,start,end,text)
        if key not in self._excerpts:
            if len(self._excerpts)>=self.max_excerpts:raise ValueError('excerpt budget')
            self._excerpts[key]=Excerpt(id=key,document_id=doc_id,start=start,end=end,text=text)
        return self._excerpts[key]
    def claim(self,text,evidence_ids, *, kind='observed',certainty='unassessed'):
        refs=tuple(evidence_ids)
        if len(set(refs))!=len(refs) or any(ref not in self._excerpts for ref in refs):raise ValueError('unknown/duplicate evidence')
        if kind=='observed' and not any(text in self._excerpts[ref].text for ref in refs):raise ValueError('observation must quote an actual excerpt')
        key=digest(json.dumps([text,refs,kind,certainty],separators=(',',':')))
        candidate=Claim(id=key,text=text,kind=kind,evidence_ids=refs,certainty=certainty)
        if key not in self._claims and len(self._claims)>=self.max_claims:raise ValueError('claim budget')
        self._claims[key]=candidate;return candidate
    def cite(self,excerpt_id):
        e=self._excerpts[excerpt_id];return Citation(excerpt=e,document=self._documents[e.document_id])
    def assess(self,assessment):
        value=SourceAssessment.model_validate_json(assessment.model_dump_json())
        if value.document_id not in self._documents:raise ValueError('unknown source')
        self._assessments[value.document_id]=value
    def compare(self,left,right,rationale, *, status='unresolved',resolution=''):
        if left not in self._claims or right not in self._claims:raise ValueError('unknown claims')
        value=Conflict(left=left,right=right,rationale=rationale,status=status,resolution=resolution)
        if len(self._conflicts)>=self.max_claims:raise ValueError('comparison budget')
        self._conflicts.append(value);return value
    def snapshot(self):
        return {'version':1,'documents':[d.model_dump(mode='json') for d in self.documents],
                'excerpts':[e.model_dump(mode='json') for e in self.excerpts],
                'claims':[c.model_dump(mode='json') for c in self.claims],
                'observations':{k:[t.isoformat() for t in v] for k,v in self._observations.items()},
                'assessments':[a.model_dump(mode='json') for a in self._assessments.values()],
                'conflicts':[c.model_dump(mode='json') for c in self.conflicts]}
    @classmethod
    def restore(cls,payload):
        # Rebuild through invariant checks; payload contains no authorization.
        if not isinstance(payload,dict) or set(payload)!={'version','documents','excerpts','claims','observations','assessments','conflicts'} or payload['version']!=1:
            raise ValueError('snapshot version/schema')
        if len(payload['documents'])>40 or len(payload['excerpts'])>200 or len(payload['claims'])>100:raise ValueError('snapshot budget')
        engine=cls()
        for raw in payload['documents']:engine.add(Document.model_validate_json(json.dumps(raw)))
        for raw in payload['excerpts']:
            e=Excerpt.model_validate_json(json.dumps(raw));actual=engine.select(e.document_id,e.start,e.end)
            if actual!=e:raise ValueError('snapshot excerpt tampered')
        for raw in payload['claims']:
            c=Claim.model_validate_json(json.dumps(raw));actual=engine.claim(c.text,c.evidence_ids,kind=c.kind,certainty=c.certainty)
            if actual!=c:raise ValueError('snapshot claim tampered')
        if set(payload['observations'])!=set(engine._documents):raise ValueError('snapshot observations')
        for key,values in payload['observations'].items():
            if len(values)>1000:raise ValueError('observation budget')
            times=[datetime.fromisoformat(t) for t in values]
            if any(t.tzinfo is None for t in times) or engine._documents[key].source.fetched_at not in times:raise ValueError('observation date')
            engine._observations[key]=times
        for raw in payload['assessments']:engine.assess(SourceAssessment.model_validate_json(json.dumps(raw)))
        for raw in payload['conflicts']:
            c=Conflict.model_validate_json(json.dumps(raw));engine.compare(c.left,c.right,c.rationale,status=c.status,resolution=c.resolution)
        return engine
