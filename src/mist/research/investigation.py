"""Goal decomposition and attributed, extractive comparison; no invented resolutions."""
import re
from typing import Annotated,Literal
from pydantic import Field
from mist.tool_contracts import ToolModel
from mist.research.components import ComponentManifest
from mist.research.profiles import ResearchPolicy,POLICIES,PolicyRuntime
from mist.research.runtime import ResearchBudget

class PlanInput(ToolModel):
    objective: Annotated[str,Field(min_length=1,max_length=2000)]
    max_questions: Annotated[int,Field(ge=1,le=8)] = 4
class Question(ToolModel):
    id: str
    text: str
class InvestigationPlan(ToolModel):
    version: Literal[1] = 1
    objective: str
    questions: tuple[Question,...]
    method: Literal['explicit_question_split'] = 'explicit_question_split'
    limitations: tuple[str,...] = ('Lexical decomposition does not establish answerability or semantic coverage.',)


def plan(request):
    parts=[p.strip() for p in re.split(r'[;?\n]+',request.objective) if p.strip()]
    parts=list(dict.fromkeys(parts))
    # Do not drop user questions to fit a budget. Keep the unsplit goal if too many.
    if len(parts)>request.max_questions:parts=[request.objective]
    return InvestigationPlan(objective=request.objective,questions=tuple(Question(id=f'q{i+1}',text=t) for i,t in enumerate(parts)))


def register_planner(sdk):
    sdk.register(ComponentManifest(id='research_plan',kind='Tool',description='Decompose explicit investigation questions without source-derived instructions.',capability='read'),
        PlanInput,InvestigationPlan,lambda args,ctx:plan(args))

POLICIES.update({
 'research.auto':ResearchPolicy(id='research.auto',budget=ResearchBudget(max_calls=12,max_documents=6,max_bytes=600000,max_seconds=90.0,max_queries=4,excerpt_chars=1600),min_domains=2,adaptive=True,max_rounds=3),
 'research.deep':ResearchPolicy(id='research.deep',budget=ResearchBudget(max_calls=32,max_documents=16,max_bytes=1600000,max_seconds=300.0,max_queries=8,excerpt_chars=3000),min_domains=3,adaptive=True,max_rounds=6),
})

def select_research(objective,profile='auto'):
    key='research.'+profile.lower()
    if key not in ('research.auto','research.deep'):raise ValueError('research profile')
    return POLICIES[key]


def terms(text):return {w for w in re.findall(r'\w+',text.casefold()) if len(w)>3}

class InvestigationRuntime(PolicyRuntime):
    def __init__(self,app,tools,*,objective,profile='auto',urls=(),caps=None):
        self.plan=plan(PlanInput(objective=objective,max_questions=6 if profile=='deep' else 4))
        policy=select_research(objective,profile)
        # Questions are candidate queries, still subject to request and provider budgets.
        super().__init__(app,tools,objective=objective,policy=policy,urls=urls,
                         queries=tuple(q.text for q in self.plan.questions) if not urls else (),caps=caps)
    def _unanswered(self):
        return tuple(question.text for question in self.plan.questions
            if not any(terms(question.text)&terms(e.text) for e in self.engine.excerpts))
    def _decorate_report(self,report):
        findings=[]
        for question in self.plan.questions:
            target=terms(question.text);matched=[]
            for excerpt in self.engine.excerpts:
                shared=target & terms(excerpt.text)
                if shared:
                    citation=self.engine.cite(excerpt.id)
                    matched.append({'excerpt_id':excerpt.id,'url':citation.document.source.url,'quote':excerpt.text,'matched_terms':sorted(shared)})
            findings.append({'question_id':question.id,'question':question.text,
                'status':'lexical_evidence_found' if matched else 'unanswered',
                'evidence':matched,'comparison':'Attributed excerpts are presented together; differences remain unresolved unless explicitly reviewed.'})
        return report.model_copy(update={'status':('limited' if any(f['status']=='unanswered' for f in findings) and report.status=='complete' else report.status),'investigation':{'plan':self.plan.model_dump(mode='json'),'findings':findings,
            'adaptations':self.adaptations,'synthesis':'Extractive source comparison. No semantic adjudication or automatic truth promotion.',
            'unanswered':[f['question_id'] for f in findings if f['status']=='unanswered']}})
