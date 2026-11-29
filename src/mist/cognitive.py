"""Bounded strategies consumed by Gateway and Orchestrator, never another loop.

Plans are operational artifacts, not private model reasoning or proof of effects.
All inference, tools, authorization, context and memory remain in existing ports.
"""
from __future__ import annotations
import ast
import json
import hashlib
from dataclasses import dataclass
import re
from typing import Literal, Annotated
from pydantic import Field, model_validator
from mist.schemas import StrictModel
from mist.model_intelligence import RoutingRequirements

CheckTerm = Annotated[str,Field(min_length=1,max_length=240)]
CitationId = Annotated[str,Field(min_length=1,max_length=100,pattern=r'^[A-Za-z0-9_.:-]+$')]

class ResponseCriteria(StrictModel):
    format: Literal['text','integer','json'] = 'text'
    required_terms: tuple[CheckTerm,...] = Field(default=(),max_length=16)
    allowed_citations: tuple[CitationId,...] = Field(default=(),max_length=100)
    require_citation: bool = False
    python_function: str | None = Field(default=None,max_length=100,pattern=r'^[a-zA-Z_]\w*$')
    max_chars: int | None = Field(default=None,ge=1,le=32000)

class CognitiveSettings(StrictModel):
    enabled: bool = False
    effort: Literal['auto','direct','moderate','deep'] = 'auto'
    review: bool = False
    compact_context: bool = False
    max_response_calls: int = Field(default=2,ge=1,le=2)
    max_agent_calls: int = Field(default=18,ge=1,le=64)
    max_tokens: int = Field(default=256000,ge=1,le=2000000)
    max_seconds: float = Field(default=120.0,ge=.1,le=1800,allow_inf_nan=False)
    criteria: ResponseCriteria = Field(default_factory=ResponseCriteria)
    routing: RoutingRequirements = Field(default_factory=RoutingRequirements)

class TaskRequirement(StrictModel):
    id: str = Field(pattern=r'^r(?:[1-9]|1[0-6])$')
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    source: Literal['current_user_objective'] = 'current_user_objective'
    status: Literal['pending'] = 'pending'

    @model_validator(mode='after')
    def ordered_span(self):
        if self.end<=self.start:raise ValueError('Nonempty source span required')
        return self

class PlanStep(StrictModel):
    id: str = Field(pattern=r'^s[1-8]$')
    objective: Literal['deliver','inspect_evidence','implement','verify']
    depends_on: tuple[str,...] = ()
    status: Literal['planned'] = 'planned'
    proves_execution: Literal[False] = False

class CognitivePlan(StrictModel):
    version: Literal[1] = 1
    effort: Literal['direct','moderate','deep']
    strategy: Literal['direct','evidence_check','plan_verify']
    max_response_calls: int = Field(ge=1,le=2)
    max_agent_calls: int = Field(ge=1,le=64)
    max_cycles: int = Field(ge=1,le=64)
    max_tokens: int = Field(ge=1,le=2000000)
    max_seconds: float = Field(gt=0,le=1800,allow_inf_nan=False)
    criteria: ResponseCriteria
    steps: tuple[PlanStep,...] = Field(min_length=1,max_length=8)
    selection_reason: str
    compact_context: bool = False
    requirements: tuple[TaskRequirement,...] = Field(default=(),max_length=16)
    objective_sha256: str | None = Field(default=None,pattern=r'^[a-f0-9]{64}$')

    @model_validator(mode='after')
    def acyclic_operational_steps(self):
        seen=set()
        for step in self.steps:
            if step.id in seen or any(key not in seen for key in step.depends_on):
                raise ValueError('Plan requires unique ordered acyclic steps')
            seen.add(step.id)
        if len({r.id for r in self.requirements})!=len(self.requirements):raise ValueError('Duplicate requirement')
        if self.steps[-1].objective!='deliver':raise ValueError('Plan must end in delivery')
        return self


def workspace_command_requested(text):
    return bool(re.search(r'\b(?:diga|passe|passar|mostre|forneça|quero|preciso|qual|give|show)\b.{0,65}\b(?:comando|command)\b',text,re.I|re.S)
        and (re.search(r'\b(?:jogo|game)\b|\.py\b',text,re.I)
            or re.search(r'\b(?:abrir|rodar|executar|open|run)\b',text,re.I) and re.search(r'\b(?:arquivo|script|file)\b',text,re.I)))

def existing_app_launch_requested(text):
    """A narrow launch objective, never a request to verify program behavior.

    This changes completion criteria only; it grants no execution authority.
    Compound, implementation and testing requests retain the full agent loop.
    """
    if len(text)>300 or workspace_command_requested(text):return False
    if re.search(r'\b(?:não|nao|do not)\s+(?:execute|executa|rode|roda|abra|abre|run|open|quero|preciso|pode|consegue)\b|apenas responda|(?:só|so) quero saber',text,re.I):return False
    clean=re.sub(r'\b(?:sem|não|nao|do not)\s+(?:criar|crie|cria|gerar|gere|escrever|escreva|fazer)\s+(?:novos?\s+)?(?:testes|tests)\b',' ',text,flags=re.I)
    if re.search(r'\b(?:e|and|crie|cria|criar|implemente|corrija|corrigir|edite|editar|modifique|melhore|teste|testar|testes|verifique|validar|valide|leia|liste|mostre|pesquise|create|fix|test|verify|check|write)\b',clean,re.I):return False
    action=r'(?:execute|executa|executar|rode|roda|rodar|abra|abre|abrir|inicie|iniciar|open|run|launch)'
    requested=(re.match(r'\s*(?:(?:mist|por favor|só|so|apenas|somente)[,:]?\s+)*'+action+r'\b',clean,re.I)
               or re.search(r'\b(?:pode|consegue|quero|preciso)\b.{0,35}\b'+action+r'\b',clean,re.I))
    return bool(requested
                and re.search(r'\.py\b|\b(?:jogo|aplicação|aplicacao|programa|game|app|script)\b',clean,re.I))

def application_delivery_requested(text):
    """A user explicitly asks to create/modify an app and launch it for them."""
    if not isinstance(text,str) or len(text)>500:return False
    if re.search(r'\b(?:não|nao|do not)\b.{0,70}\b(?:execute|executa|executar|rode|roda|rodar|abra|abre|abrir|run|open|launch)\b',text,re.I):return False
    if re.search(r'\b(?:testes automáticos|testes automaticos|automatic tests|automated tests|crie testes|criar testes|execute testes|executar testes|rode testes|run tests|teste automaticamente|testar automaticamente)\b',text,re.I):return False
    creation=bool(re.search(r'\b(?:crie|cria|criar|faça|faca|fazer|implemente|implementar|desenvolva|desenvolver|build|create|implement)\b',text,re.I))
    launch=bool(re.search(r'\b(?:rode|roda|rodar|execute|executa|executar|abra|abre|abrir|inicie|iniciar|jogue|jogar|run|open|launch)\b',text,re.I))
    app=bool(re.search(r'\b(?:jogo|joguin(?:ho|ha)|aplicação|aplicacao|programa|app|game|script)\b|\.py\b',text,re.I))
    return creation and launch and app

def simple_application_delivery_requested(text):
    """Whether an app launch receipt alone can satisfy this delivery request.

    Multi-part deliverables must return to the model after the window launches;
    otherwise the launch receipt can prematurely discard, for example, a
    requested README or additional game feature.
    """
    if not application_delivery_requested(text):return False
    extras=r'\b(?:readme|document(?:ação|acao|ation)?|instruções|instrucoes|instructions|testes|tests|suite|níveis|niveis|levels|placar|score|persistente|persistent|also|também|tambem|além disso|alem disso|additionally|and also|e também|e tambem)\b'
    return not re.search(extras,text,re.I)

def application_verification_requested(text):
    """Only explicit requests for automated verification override launch UX."""
    if not isinstance(text,str):return False
    return bool(re.search(r'\b(?:crie|criar|escreva|escrever|rode|rodar|execute|executar|faça|fazer|run|write|create)\b.{0,50}\b(?:testes|tests|suíte|suite|verificação automática|automatic checks)\b',text,re.I)
        or re.search(r'\b(?:teste|testa|testar|verifique|verificar|comprove|comprovar|valide|validar|verify|validate)\b.{0,32}\b(?:automaticamente|o funcionamento|que funciona|se funciona|whether it works|behavior|behaviour)\b',text,re.I))

def reversible_text_defaults(text):
    """A generic text-file request has safe local choices, not missing secrets.

    This selects no filename, performs no write and grants no permission.
    Mandatory external locations and supplied sensitive/future data are excluded.
    """
    if not implementation_requested(text):return None
    if not re.search(r'(?<![\w.-])\.txt\b|\barquivo (?:de )?texto\b',text,re.I):return None
    if re.search(r'[\w-]+\.txt\b',text,re.I) or '/' in text or '~' in text:return None
    if re.search(r'\b(?:aguarde|espere|enviarei|fornecerei|senha|segredo|credencial|password|token|chave|não|nao)\b|apenas responda|(?:só|so) (?:responda|quero saber)',text,re.I):return None
    if re.search(r'\bhome\b',text,re.I) and not re.search(r'\bpode ser\b.{0,35}\bhome\b',text,re.I):return None
    return ('O pedido atual solicita criar um arquivo de texto, inclusive quando formulado como "consegue/pode criar". '
        'Use os dados fornecidos. Nome e conteúdo não especificados são escolhas reversíveis: escolha um nome novo e conteúdo simples ou vazio. '
        'Crie dentro da pasta autorizada, verifique e informe a localização. A home mencionada como alternativa opcional não exige nova escolha do usuário. '
        'Não peça confirmação de nome/conteúdo/local padrão; permissões reais continuam exclusivamente no Policy Gate.')

def workspace_facts_requested(text):
    """Read-only context needed by a concrete host/workspace question."""
    if (re.search(r'\b(?:não|nao)\s+(?:use ferramentas|acesse|leia|consulte|crie|faça|faca|execute nada)|do not use tools|apenas responda',text,re.I)
            or re.match(r'\s*(?:explique|explique-me|o que é|o que e|what is|how does)\b',text,re.I)):
        return False
    local=bool(re.search(r'\b(?:meu|seu)\s+(?:computador|pc|terminal|home)\b|\b(?:no|na)\s+home\b|\bonde\b.{0,50}\b(?:arquivo|salvo|salvou|pasta)\b',text,re.I))
    return local or workspace_command_requested(text)

def implementation_requested(text):
    """Conservative CAMI objective classification; never grants tool authority."""
    if re.search(r'\b(?:não|nao)\s+(?:crie|faça|faca|execute nada)\b|apenas responda|(?:só|so) quero saber',text,re.I):return False
    if re.search(r'\b(?:posso|podemos|vamos|quero)\s+(?:(?:só|so|apenas)\s+)?(?:conversar|falar|bater papo)\b',text,re.I):
        direct=re.search(r'\b(?:crie|cria|implemente|corrija|edite|execute|executa|rode|abra|abre|faça|faca|build|fix|create|run|open)\b',text,re.I)
        if not direct:return False
    command_question=re.search(r'\b(?:diga|passe|passar|mostre|forneça|quero|preciso|qual|give|show)\b.{0,65}\b(?:comando|command)\b',text,re.I|re.S)
    if command_question:
        explicit=re.sub(r'\b(?:não|nao|do not|don.t)\s+(?:execute|rode|abra|crie|run|create)\b','',text,flags=re.I)
        if not re.search(r'\b(?:crie|cria|implemente|corrija|edite|execute|executa|rode|roda|abra|abre|faça|faca|faz)\b|\b(?:pode|consegue)\s+(?:criar|executar|rodar|abrir)\b',explicit,re.I):
            return False
    if (re.match(r"\s*(explique|como|o que|explain|how|what|não|nao|do not|don't)\b", text, re.I)
            or re.search(r"\b(só|apenas|somente|only)\s+(explique|explique-me|explain|descreva)\b",text,re.I)):
        return False
    return existing_app_launch_requested(text) or bool(re.search(r"\b(crie|cria|criar|implemente|implementar|corrija|corrigir|edite|editar|debug|codifique|implement|fix|execute|executa|executar|roda|rodar|faz|faça|faca|abre|abrir|jogar|run|build)\b", text, re.I))


def research_requested(text):
    if re.match(r"\s*(explique|como funciona|explain|how does)\b",text,re.I):return False
    online=bool(re.search(r'https?://|\b(web|online|internet|youtube|navegador|browser)\b',text,re.I))
    local=bool(re.search(r'\b(?:arquivo|pasta|workspace|repositório|repositorio|diretório|diretorio)\b|[\w./-]+\.(?:txt|md|py|json|toml|yaml|yml|csv|js|ts)\b',text,re.I))
    if local and not online:return False
    return bool(re.search(r"\b(pesquise|pesquisa|pesquisar|procure|procura|busque|buscar|navegue)\b|use.{0,25}(?:navegador|browser)|(?:video|vídeo).{0,30}(?:recente|youtube)|(?:recente).{0,30}(?:video|vídeo)",text,re.I))


def browser_requested(text):
    return bool(re.search(r'(?:use|abra|abrir|navegue|navegar).{0,35}(?:navegador|browser)|(?:navegador|browser).{0,35}(?:conferir|pesquis|procura)',text,re.I))


def plan_for(text, settings, *, operational=False):
    if not isinstance(settings,CognitiveSettings) or not settings.enabled:
        return None
    if not isinstance(text,str) or not text.strip() or '\0' in text:
        from mist.errors import ErrorCode,MistError
        raise MistError(ErrorCode.INVALID_INPUT)
    try:text.encode('utf-8')
    except UnicodeEncodeError:
        from mist.errors import ErrorCode,MistError
        raise MistError(ErrorCode.INVALID_INPUT) from None
    # Explainable heuristic for resource allocation, not a quality prediction.
    features = []
    if len(text)>600:features.append('long_request')
    if len(re.findall(r'(?m)^\s*(?:\d+[.)]|[-*])\s',text))>=3:features.append('multiple_constraints')
    if any(word in text.casefold() for word in ('implemente','debug','corrija','arquitetura','compare','verifique','evidência','fontes')):features.append('verification_requested')
    if operational:features.append('tool_task')
    if operational and implementation_requested(text):features.extend(('implementation','verification_needed'))
    effort = settings.effort if settings.effort!='auto' else ('deep' if len(features)>=3 else 'moderate' if features else 'direct')
    calls,cycles,tokens,seconds = {'direct':(4,4,32000,30.),'moderate':(10,8,128000,90.),'deep':(18,16,256000,120.)}[effort]
    # The configured ceiling scales the proportional allocations; explicit
    # deep tasks may use a longer deadline without changing default budgets.
    seconds = max(.1,seconds * settings.max_seconds/120.0)
    tokens = max(1,int(tokens * settings.max_tokens/256000))
    criteria=ResponseCriteria() if operational else settings.criteria
    checked=bool(criteria.format!='text' or criteria.required_terms or criteria.python_function or criteria.require_citation or criteria.allowed_citations or criteria.max_chars)
    review_calls=2 if settings.review and checked and effort!='direct' and not operational else 1
    writing=implementation_requested(text)
    objectives = (('inspect_evidence','implement','verify','deliver') if writing else ('inspect_evidence','deliver')) if operational else ('inspect_evidence','verify','deliver') if effort!='direct' else ('deliver',)
    # Decompose explicit requirements into source-bound, inspectable artifacts.
    # Only spans and hashes are persisted; no user content or model reasoning.
    spans=list(re.finditer(r'(?m)^\s*(?:\d+[.)]|[-*])\s+[^\n]+',text))[:16]
    requirements=tuple(TaskRequirement(id=f'r{i+1}',start=match.start(),end=match.end(),sha256=hashlib.sha256(match.group().encode()).hexdigest()) for i,match in enumerate(spans))
    steps=tuple(PlanStep(id=f's{i+1}',objective=value,depends_on=(f's{i}',) if i else ()) for i,value in enumerate(objectives))
    return CognitivePlan(effort=effort,strategy='plan_verify' if operational else 'evidence_check' if effort!='direct' else 'direct',
        max_response_calls=min(settings.max_response_calls,review_calls),max_agent_calls=min(settings.max_agent_calls,calls),
        max_cycles=cycles,max_tokens=min(settings.max_tokens,tokens),max_seconds=min(settings.max_seconds,seconds),criteria=criteria,
        steps=steps,requirements=requirements,objective_sha256=hashlib.sha256(text.encode()).hexdigest(),compact_context=settings.compact_context,selection_reason='explicit' if settings.effort!='auto' else ','.join(features) or 'simple_request')

@dataclass(frozen=True)
class ResponseAssessment:
    passed: bool
    issues: tuple[str,...]
    scope: str = 'deterministic_constraints_only_not_factual_entailment'


def assess(text,criteria):
    issues=[]
    if not text.strip():issues.append('empty')
    if re.search(r'<\s*/?\s*(think|analysis|reasoning)\b',text,re.I):issues.append('private_reasoning')
    if criteria.format=='integer' and not re.fullmatch(r'-?\d+',text.strip()):issues.append('integer_format')
    if criteria.format=='json':
        from mist.output import strict_json
        try:strict_json(text)
        except (ValueError,TypeError,RecursionError):issues.append('json_format')
    if criteria.max_chars is not None and len(text)>criteria.max_chars:issues.append('length')
    if any(term not in text for term in criteria.required_terms):issues.append('required_term_absent')
    citations=set(re.findall(r'\[([A-Za-z0-9_.:-]+)\]',text))
    if criteria.require_citation and not citations:issues.append('citation_missing')
    if citations-set(criteria.allowed_citations) and (criteria.allowed_citations or criteria.require_citation):issues.append('unknown_citation')
    if criteria.python_function:
        try:
            tree=ast.parse(text)
            compile(tree,'<response-syntax-only>','exec')
            if criteria.python_function not in {node.name for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))}:issues.append('function_missing')
        except (SyntaxError,ValueError,TypeError,RecursionError):issues.append('python_syntax')
    return ResponseAssessment(not issues,tuple(issues))


def operational_guide(plan):
    """No inferred facts, authority, model drafts or successful-execution claims."""
    return ('\nPlano operacional CAMI (etapas planejadas; não comprova execução): '+
        ', '.join(step.objective for step in plan.steps)+
        ('; requisitos explícitos de origem: '+', '.join(r.id for r in plan.requirements) if plan.requirements else '')+
        '. Inspecione evidências antes de implementar; use os verificadores existentes. '
        'Corrija falhas observadas dentro do orçamento; se faltarem dados ou permissão, solicite entrada. '
        'Somente recibos e verificações reais sustentam conclusão. Não exponha raciocínio privado.')


def constrain_limits(limits,plan):
    from mist.agent_contracts import AgentLimits
    if limits.continuous:return limits
    values=limits.model_dump()
    for name,cap in (('max_model_calls',plan.max_agent_calls),('max_cycles',plan.max_cycles),('max_tokens',plan.max_tokens),('max_duration_seconds',plan.max_seconds)):
        values[name]=min(values[name],cap)
    return AgentLimits(**values)


def routing_requirements(text,settings,*,local_only=False):
    configured=settings.routing
    domain=configured.domain
    if domain=='general':
        lowered=text.casefold()
        if any(term in lowered for term in ('python','código','debug','programa','function','função')):domain='coding'
        elif any(term in lowered for term in ('fonte','evidência','referência')):domain='grounding'
        elif any(term in lowered for term in ('memória','lembre')):domain='memory'
        elif any(term in lowered for term in ('compare','calcule','resolva')):domain='reasoning'
    return configured.model_copy(update={'domain':domain,'local_only':local_only or configured.local_only})


class RecoveryAdvice(StrictModel):
    strategy: Literal['inspect_paths','inspect_existing','inspect_schema','request_authority','inspect_verification']
    reason: str = Field(max_length=100)
    tools: tuple[str,...] = Field(max_length=16)
    operation_sha256: tuple[Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')],...] = Field(default=(),max_length=16)
    grants_permission: Literal[False] = False
    proves_execution: Literal[False] = False


def operation_fingerprint(call):
    import hashlib,json
    return hashlib.sha256(json.dumps([call.name,call.arguments],sort_keys=True,ensure_ascii=True,allow_nan=False).encode()).hexdigest()


def recovery_from_outcomes(outcomes,calls=()):
    failures=[outcome for outcome in outcomes if outcome.error is not None]
    if not failures:return None
    codes={outcome.error.code for outcome in failures}
    names=tuple(sorted({outcome.name for outcome in failures}))[:16]
    # Existing Policy Gate owns authority. A denial must never trigger a retry
    # or a more permissive route selected by this policy.
    if 'permission_denied' in codes:
        return RecoveryAdvice(strategy='request_authority',reason='observed_permission_denied',tools=names)
    if 'conflict' in codes:
        bound=tuple(hashlib.sha256(json.dumps(call.arguments.get('path'),ensure_ascii=True).encode()).hexdigest()
                    for call,outcome in zip(calls,outcomes) if outcome.error is not None and outcome.error.code=='conflict'
                    and call.name in ('create_file','edit_file','apply_patch'))[:16]
        return RecoveryAdvice(strategy='inspect_existing',reason='observed_workspace_conflict',tools=names,operation_sha256=bound)
    if 'file_not_found' in codes:
        bound=tuple(operation_fingerprint(call) for call,outcome in zip(calls,outcomes)
                    if getattr(call,'call_id',None)==getattr(outcome,'call_id',None)
                    and outcome.error is not None and outcome.error.code=='file_not_found'
                    and call.name in ('read_file','read_file_range'))[:16]
        return RecoveryAdvice(strategy='inspect_paths',reason='observed_path_not_found',tools=names,operation_sha256=bound)
    if codes & {'invalid_arguments','unknown_tool','invalid_result'}:
        return RecoveryAdvice(strategy='inspect_schema',reason='observed_contract_error',tools=names)
    if codes & {'execution_failed','verification_failed','process_failed','process_not_found','process_timeout'}:
        return RecoveryAdvice(strategy='inspect_verification',reason='observed_check_failure',tools=names)
    return None


def recovery_guide(advice):
    if advice is None:return ''
    rules={
      'inspect_existing':('O arquivo já existe ou mudou. Leia o mesmo path, preserve o conteúdo atual e corrija por edit_file/apply_patch com digest novo. Não use create_file para sobrescrever. Um conflito sem efeito não requer intervenção humana.'),
      'inspect_paths':('O caminho anterior não foi encontrado. Preserve literalmente nomes de arquivos e identificadores do pedido: não os traduza, corrija por semelhança nem substitua por exemplos. Compare o path com o objetivo original e com recibos reais. Se ainda houver dúvida, use list_files no diretório autorizado antes de outra leitura. Não repita o mesmo path falho sem nova evidência.'),
      'inspect_schema':('A chamada anterior violou um contrato. Consulte describe_tool se disponível, ou use o schema completo já apresentado. Corrija apenas os campos rejeitados; não repita os mesmos argumentos inválidos.'),
      'request_authority':('A operação foi recusada. Não repita a chamada, não aumente autonomia nem troque de ferramenta para contornar a recusa. Registre a limitação e solicite entrada/autorização pelo fluxo existente.'),
      'inspect_verification':('A verificação observada falhou. Inspecione os diagnósticos e os arquivos pertinentes; corrija a causa dentro das permissões existentes. Preserve requisitos explícitos do operador e critérios/testes originais; não altere expectativas para encobrir um erro real. Uma expectativa de formatação criada por você deve representar fielmente o pedido: se você omitiu a quebra de linha exigida, corrija essa proposta, sem contrariar o usuário, e obtenha um NOVO recibo de comparação exata na versão atual. Não repita argumentos que já falharam sem corrigir a causa, nem afirme sucesso sem recibo aprovado.')}
    return '\nRecuperação cognitiva baseada em erro observado: '+rules[advice.strategy]



def recovery_inspection(advice,calls,registry):
    """Replace only a repeated failed read with one authorized directory inspection.

    No path is rewritten. Actual effects still require the existing ToolSystem,
    Policy Gate, budgets, state machine and fresh approval for the new request.
    """
    if advice is None or len(calls)!=1:return None
    call=calls[0]
    if advice.strategy=='inspect_existing':
        path=call.arguments.get('path')
        if call.name not in ('create_file','edit_file','apply_patch') or not isinstance(path,str):return None
        fingerprint=hashlib.sha256(json.dumps(path,ensure_ascii=True).encode()).hexdigest()
        definition=registry.get('read_file')
        if fingerprint in advice.operation_sha256 and definition is not None and definition.spec.capability=='read' and definition.spec.effects=='none':
            from mist.tool_contracts import ToolRequest
            return ToolRequest(name='read_file',arguments={'path':path})
        return None
    if advice.strategy!='inspect_paths':return None
    if call.name not in ('read_file','read_file_range') or operation_fingerprint(call) not in advice.operation_sha256:
        return None
    definition=registry.get('list_files')
    if definition is None or definition.spec.capability!='read' or definition.spec.effects!='none' or not definition.spec.agent_visible:
        return None
    from mist.tool_contracts import ToolRequest
    return ToolRequest(name='list_files',arguments={'path':'.'})
