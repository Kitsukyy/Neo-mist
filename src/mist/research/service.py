"""Current Mist response-flow adapter. Extractive output never pretends to be LLM inference."""
import json,re
from urllib.parse import quote
from mist.errors import ErrorCode,MistError
from mist.execution import Execution
from mist.schemas import ConversationMessage,Role,Sensitivity
from mist.tool_contracts import ToolModel,ToolRegistry
from mist.tools import ToolSystem
from mist.research.evidence import EvidenceEngine
from mist.research.profiles import PolicyRuntime,select_search
from mist.research.investigation import InvestigationRuntime,register_planner
from mist.research.components import ComponentSDK
from mist.research.resilience import ResilientHTTP,ResiliencePolicy,register_batch_tool
from mist.research.web import register_web_tools,PublicWebSearch,canonical_url

class ResearchAnswer(ToolModel):
    text: str
    report: dict
    model: str
    simulated: bool


def safe_label(text):
    # Both Markdown and terminal controls from external titles/content are data.
    return re.sub(r'([\\`*_{}\[\]()<>#!|])',r'\\\1',''.join(c for c in text if c=='\n' or ord(c)>=32))


def render_report(report):
    engine=EvidenceEngine.restore(report.evidence)
    lines=[f'Pesquisa: {safe_label(report.objective)}',f'Estado: {report.status} · {report.stop_reason} · síntese extrativa']
    references=[]
    for i,excerpt in enumerate(engine.excerpts,1):
        citation=engine.cite(excerpt.id);doc=citation.document
        lines.extend(['',f'[{i}] Trecho observado:',*('> '+safe_label(line) for line in excerpt.text.splitlines())])
        url=quote(canonical_url(doc.source.url),safe=':/?=&%+;,@-._~')
        references.append(f'[{i}] [{safe_label(doc.title or doc.source.url)}]({url}) · coletado {doc.source.fetched_at.isoformat()} · sha256 {doc.source.text_sha256} · caracteres {excerpt.start}:{excerpt.end}')
    if not references:lines.append('Nenhuma fonte lida com sucesso.')
    if report.investigation:
        lines.extend(['','Questões:'])
        for finding in report.investigation['findings']:
            lines.append(f"- {safe_label(finding['question'])}: {finding['status']}")
    lines.extend(['','Incertezas:',*('- '+safe_label(v) for v in report.uncertainties)])
    if references:lines.extend(['','Fontes utilizadas:',*references])
    return '\n'.join(lines)


def research_response(app,tools,objective,*,kind='search',profile=None,urls=(),execution=None):
    execution=execution or Execution()
    names={d['name'] for d in tools.discover()}
    if 'web_fetch' not in names:raise MistError(ErrorCode.AUTHORIZATION_DENIED)
    if not urls:
        urls=tuple(re.findall(r'https?://[^\s<>]+',objective))
    if kind=='search':
        policy,reason=select_search(objective,profile)
        runtime=PolicyRuntime(app,tools,objective=objective,policy=policy,urls=urls)
    elif kind=='research':
        runtime=InvestigationRuntime(app,tools,objective=objective,profile=profile or 'auto',urls=urls);reason='explicit_investigation'
    else:raise MistError(ErrorCode.INVALID_INPUT)
    execution.emit('research',json.dumps({'policy':runtime.policy.id,'selection_reason':reason}))
    report=runtime.run(objective,Sensitivity.LOCAL_ONLY,execution)
    return complete_response(app,runtime,report,execution),runtime


def complete_response(app,runtime,report,execution):
    text=render_report(report)
    answer=ResearchAnswer(text=text,report=report.model_dump(mode='json'),model=runtime.request.policy_id+'-extractive',simulated=report.simulated)
    if report.status!='paused':
        app._history.extend((ConversationMessage(role=Role.USER,content=runtime.request.objective,sensitivity=Sensitivity.LOCAL_ONLY),
            ConversationMessage(role=Role.ASSISTANT,content=text,sensitivity=Sensitivity.LOCAL_ONLY)))
    execution.emit('replace',text);execution.emit('segment_end','')
    return answer


def runtime_from_checkpoint(app,tools,row):
    from mist.research.runtime import ResearchRequest,ResearchRuntime
    from mist.research.profiles import POLICIES
    request=ResearchRequest.model_validate_json(json.dumps(row['checkpoint']['research']['request']))
    if request.policy_id=='runtime':return ResearchRuntime(app,tools,request=request)
    if request.policy_id.startswith('research.'):
        return InvestigationRuntime(app,tools,objective=request.objective,profile=request.policy_id.split('.')[1],urls=request.urls,caps=request.budget)
    return PolicyRuntime(app,tools,objective=request.objective,policy=POLICIES[request.policy_id],urls=request.urls,queries=request.queries,caps=request.budget)


def enable_web_tools(app,tools,*,in_place=False):
    """Explicit host opt-in, preserving existing tool definitions and autonomy."""
    if any(d['name'].startswith('web_') for d in tools.discover()):return tools
    registry=ToolRegistry()
    for row in tools.discover():
        d=tools.registry.get(row['name']);registry.register(d.spec,d.input_model,d.output_model,d.handler,prepare=d.prepare)
    # Cache lifetime is one enabled console workspace; callbacks still authorize every use.
    client=ResilientHTTP(scope=f'{app.relationship.owner}:{app.project}:{tools.files.root}',policy=ResiliencePolicy())
    register_web_tools(registry,http=client,search=PublicWebSearch(client));register_batch_tool(registry,client)
    sdk=ComponentSDK(registry);register_planner(sdk)
    if in_place:
        tools.extend_registry(registry);sdk.bind(tools)
        tools.research_client=client;tools.research_scope=(app.relationship.owner,app.project)
        return tools
    replacement=ToolSystem(tools.files.root,tools.autonomy,audit=tools.audit,registry=registry);sdk.bind(replacement)
    if hasattr(tools.files,'_browser_runtime'):
        replacement.files._browser_runtime=tools.files._browser_runtime
        del tools.files._browser_runtime
    replacement.research_client=client;replacement.research_scope=(app.relationship.owner,app.project)
    return replacement
