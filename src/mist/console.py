"""Shared application commands have one owner; supervised apps may outlive a turn."""
import json
import re
from dataclasses import dataclass
from uuid import uuid4

from mist.errors import ErrorCode, MistError
from mist.execution import Execution, Progress
from mist.files import FileReadError, LocalFiles, terminal_text, EXTENSIONS
from mist.memory_cli import automatic_notice, memory_command
from mist.memory_summary import SummarySession
from mist.project_cli import project_command
from mist.schemas import ConversationMessage, Role, Sensitivity
from mist.sessions import SessionStore

HELP = '''/decisions — Centro de Decisões, autonomia, modelos e benchmarks
/web on|status · /search [instant|direct|deep] TEXTO · /research [auto|deep] TEXTO
/help · /cognition off|auto|direct|moderate|deep|status · /model [auto|ID] · /mode AUTO|FAST|PRIMARY · /style auto|concise|detailed
/new · /sessions · /resume ID · /delete-session ID · /project NOME|global
/memory · /projects · /privacy · /status · /local TEXTO
/files [pasta] · /file caminho · /open jogo.py (janela local, autorização explícita) · /logs · /clear-queue · /cancel · /quit
@caminho.md ou @"nome com espaços.txt" inclui uma referência somente local.
Enter envia e enfileira; Alt+Enter insere uma linha; Esc cancela e pausa a fila.
Se eu perguntar algo durante uma tarefa, responda aqui mesmo para eu continuar.'''

_RESUME_REQUEST = re.compile(
    r'(?:(?:apenas|s[oó]|pode)\s+)?(?:continue|continua|continuar|retome|retoma|retomar|prossiga)[.!]*', re.I)
_DIRECT_REPLY = re.compile(
    r'(?:(?:sim|n[aã]o|isso|esse|essa)(?:,?\s+(?:por favor|pode ser))?'
    r'|(?:(?:sim|n[aã]o),\s+)?(?:(?:eu\s+)?(?:prefiro|escolho|quero\s+(?:usar|rodar\s+(?:no|na|em))|pode ser)\s+)?'
    r'(?:a\s+|o\s+)?(?:primeir[oa]|segund[oa]|op[çc][ãa]o\s*\d+|python|pygame|html|javascript|'
    r'terminal|navegador|browser|local|remoto|windows|linux|mac|\d+))[.!]*', re.I)


def _asks_what_to_answer(text):
    return bool(re.fullmatch(
        r'\s*(?:(?:apenas\s+)?(?:continue|continua|continuar|prossiga)[.!…]+\s*)?'
        r'(?:re[s]?ponder o qu[eê]|o que (?:preciso|devo) responder|qual (?:foi|era) (?:a|sua) pergunta|'
        r'o que falta(?: responder)?|falta o qu[eê])\s*[?.!]*\s*', text, re.I))


def _task_status_question(text):
    return _asks_what_to_answer(text) or bool(re.fullmatch(
        r'\s*(?:(?:mist|voc[eê])\s*,?\s+)?(?:j[aá]\s+)?'
        r'(?:terminou|acabou|concluiu|t[aá] pront[oa]|est[aá] pront[oa]|'
        r'como est[aá] a tarefa|qual (?:é )?o status|status)(?:,\s*mist)?\s*[?.!]*\s*', text, re.I))

def _answers_pending_question(text, question=None):
    if (not isinstance(text, str) or len(text) > 120 or _task_status_question(text)
            or not isinstance(question,str) or '?' not in question):
        return False
    value = text.strip()
    if not value or '?' in value or '\n' in value:
        return False
    asks_choice=bool(re.search(r'\b(?:prefere|escolhe|qual|opç(?:ão|ao)|ambiente|formato|linguagem|destino)\b',question,re.I))
    asks_confirmation=bool(re.search(r'\b(?:confirma|posso|pode|quer|devo|prefere|seria melhor)\b',question,re.I))
    if _DIRECT_REPLY.fullmatch(value):
        return asks_choice or asks_confirmation
    # Names and filenames can answer a question without a menu. A fresh
    # greeting, instruction or report about the output belongs to chat.
    if re.match(r'(?:oi|ol[aá]|bom dia|boa tarde|boa noite|obrigad[oa]|valeu|at[eé] logo)\b', value, re.I):
        return False
    if re.search(
        r'\b(?:crie|criar|faça|fazer|execute|executar|rode|rodar|abra|abrir|instale|instalar|corrija|'
        r'corrigir|edite|editar|mude|altere|alterar|implemente|implementar|pesquise|pesquisar|mostre|'
        r'mostrar|explique|explicar|quero que|preciso que|n[aã]o quero|n[aã]o funciona|travou|falhou|'
        r'quebrou|ficou|testei|joguei|gostei|funcionou|horr[ií]vel|p[eé]ssim[oa]|'
        r'continua|continue|continuar|retome|retomar|prossiga)\b',
        value, re.I,
    ):
        return False
    if not asks_choice or re.search(r'\b(?:est[aá]|ficou|sumiu|parece|funciona|travou|falhou|quebrou|horr[ií]vel|ruim|[ée]timo|bom|boa)\b',value,re.I):
        return False
    return len(value.split()) <= 8 and bool(re.fullmatch(r'"?[\w .+/#-]+"?', value))


def _task_status_reply(row, *, pending_question=None, asks_what_to_answer=False):
    report = row.get('report') or {}
    state = report.get('state', row.get('state'))
    reason = report.get('reason')
    verification = report.get('verification') or {}
    checkpoint = row.get('checkpoint') is not None
    saved = ' O progresso até aqui ficou salvo.' if checkpoint else ''
    if state == 'completed':
        if verification.get('status') == 'verified':
            return 'Sim. Terminei e conferi o resultado.'
        return 'Sim, terminei essa etapa.'
    if reason == 'model_needs_input':
        return (f'Ainda preciso dessa resposta para seguir. {pending_question}' if pending_question else
                'Ainda não. Só falta você me responder para eu seguir.')
    if reason == 'queued_instruction_exceeds_context':
        return 'A instrução continua salva, mas é grande demais para o contexto desta tarefa. Divida o pedido em partes menores para eu continuar.'
    if reason in ('repeated_outcome', 'repeated_tool_schema_error', 'unchanged_attempt', 'no_improvement'):
        return 'Parei porque as últimas tentativas deram no mesmo.' + saved
    if reason == 'dependency_cache_missing':
        return ('Parei a instalação porque a dependência não está no cache local do workspace; nada foi baixado nem instalado globalmente.'
                + saved + ' Posso adaptar o projeto para não depender dela ou continuar quando o wheel compatível estiver disponível.')
    if reason == 'verification_required':
        if asks_what_to_answer:
            if verification.get('unresolved_operations'):
                return 'Não estou esperando uma resposta sua. Há uma operação que falhou e preciso corrigir ou conferir antes de concluir.' + saved
            if verification.get('pending_required'):
                return 'Não estou esperando uma resposta sua. Falta passar pelas checagens obrigatórias antes de concluir.' + saved
            checks=verification.get('checks') or []
            pending=next((item for item in checks if item.get('status') in ('failed','partial') or not item.get('current',True)),None)
            if pending:
                return f'Não estou esperando uma resposta sua. Falta concluir a checagem de {pending.get("scope") or pending.get("kind") or "resultado"}.' + saved
            return 'Não estou esperando uma resposta sua; eu ainda preciso conferir o resultado.' + saved
        if verification.get('pending_required'):
            return 'Ainda estou conferindo as checagens obrigatórias.' + saved
        if verification.get('failed'):
            return 'Uma checagem encontrou um problema que ainda estou tentando resolver.' + saved
        if verification.get('unresolved_operations'):
            return 'Ficou uma ação pendente. Preciso resolvê-la antes de seguir.' + saved
        return 'Ainda preciso checar se ficou como você pediu.' + saved
    if reason == 'effect_uncertain':
        return 'Uma ação pode já ter sido aplicada. Preciso conferir o resultado antes de tentar de novo.'
    if reason in ('authorization_required', 'permission_denied', 'share_denied'):
        return 'Parei quando precisei de autorização. Os detalhes da tarefa mostram o pedido.'
    if state == 'needs_input':
        return 'Ainda falta resolver uma pendência. Você pode ver qual nos detalhes da tarefa.'
    if state == 'cancelled':
        return 'A tarefa foi cancelada antes de terminar.'
    if state in ('paused', 'interrupted'):
        return ('Está pausada.' + saved if checkpoint else
                'A tarefa parou antes de salvar um ponto para retomar.')
    if state in ('stalled', 'failed', 'exhausted'):
        return 'Parei antes de terminar.' + saved + ' O motivo está nos detalhes da tarefa.'
    if state in ('preparing', 'inferring', 'validating', 'executing', 'observing'):
        return 'A última etapa ainda está pendente no histórico.'
    return 'Ainda não tenho informação suficiente para dizer que terminei.'


def _transcript_turn(question, reply, question_sensitivity):
    messages = (
        ConversationMessage(role=Role.USER, content=question, sensitivity=question_sensitivity),
        ConversationMessage(role=Role.ASSISTANT, content=reply, sensitivity=Sensitivity.LOCAL_ONLY),
    )
    return json.dumps([message.model_dump(mode='json') for message in messages], ensure_ascii=False)


def _is_agent_protocol_turn(raw):
    """Identify the structured control response used internally by agent runs."""
    try:
        messages = json.loads(raw)
        if not isinstance(messages, list) or len(messages) != 2:
            return False
        assistant = messages[1]
        if assistant.get('role') != 'assistant':
            return False
        payload = json.loads(assistant.get('content', ''))
        return (isinstance(payload, dict)
                and isinstance(payload.get('message'), str)
                and 'tool' in payload and 'arguments' in payload)
    except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
        return False


def _publish_local_reply(execution, question, reply, sensitivity):
    # Visible and persistent without changing the model's checkpoint or queue.
    execution.emit('turn', _transcript_turn(question, reply, sensitivity))
    execution.emit('replace', reply)
    execution.emit('segment_end')


def _pending_model_question(store, run_id):
    turns = store.events(run_id, kinds=('turn',))
    if not turns:
        return None
    try:
        turn = json.loads(turns[-1]['data'])
        action = json.loads(turn[-1]['content'])
        arguments = action['arguments']
        if isinstance(arguments, str):
            arguments = json.loads(arguments)
        question = action['message'].strip()
        if action['tool'] or arguments['status'] != 'needs_input' or not question.endswith('?'):
            return None
    except (AttributeError, KeyError, IndexError, TypeError, ValueError):
        return None
    if len(question) > 320 or re.search(r'\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b', question, re.I):
        return None
    return terminal_text(question, multiline=False)


@dataclass(frozen=True)
class ConsoleState:
    session: str
    project: str
    model: str
    title: str
    sessions: tuple
    model_detail: str
    runtime_detail: str
    command_choices: tuple


class Console:
    def __init__(self, app, *, root=None, tools=False, approve=None, read_only=False, tool_registry=None, persistent=False):
        self.app = app
        self.persistent=bool(persistent)
        from mist.authorization import Authorizer
        from mist.tools import AutonomyManager
        self.identity_authorizer = Authorizer(AutonomyManager(approve, read_only=read_only))
        self.sessions = SessionStore(app.require_memory(),owner=app.relationship.owner)
        from mist.run_store import RunStore
        if getattr(app,'_run_store',None) is None:app._run_store=RunStore(app.memory)
        self.summary = SummarySession(app.memory)
        from mist.tools import CODE_EXTENSIONS
        self.files = LocalFiles(str(root), extensions=CODE_EXTENSIONS if tools else EXTENSIONS) if root is not None else None
        self.tools = None
        self.agent = False
        self.last_agent_run = None
        from mist.agent_contracts import AgentLimits
        self.agent_limits = AgentLimits(continuous=app.settings.agent_continuous,
            max_invalid_responses=3 if app.settings.agent_continuous else 1,max_unverified_completions=3 if app.settings.agent_continuous else 1)
        from mist.verification_contracts import VerificationPolicy
        self.verification_policy = VerificationPolicy()
        self.last_model = None
        if tools:
            if root is None:
                raise MistError(ErrorCode.INVALID_INPUT)
            from mist.tools import ToolSystem, AutonomyManager
            self.tools = ToolSystem(root, AutonomyManager(approve, read_only=read_only, level=app.settings.autonomy_level,
                                    grants=app.settings.policy_grants,broad_workspace=app.settings.broad_workspace_sha256), audit=app.gateway.audit,
                                    registry=tool_registry)
            self.agent = True
            self.tools.files.execution_runtime.background_enabled=self.persistent
            if app.settings.workspace_session_access and not read_only:
                from mist.authorization import workspace_session_grants
                self.tools.autonomy.level=1
                self.tools.autonomy.grants=workspace_session_grants(self.tools.files,self.tools.registry)
        self._execution = Execution()
        self.title = 'Nova conversa'
        self.sessions.save(app, self.title)

    def state(self):
        target = (self.app.router.models.get(self.app.selected_model or self.last_model)
                  or (next(iter(self.app.router.models.values())) if len(self.app.router.models) == 1 else None))
        detail = (f'{target.id}\n{target.provider} · {"remoto" if target.external else "local"}\n{target.model_id}'
                  if target else '\n'.join(f'{mode}: {self.app.router.models[key].id} · {self.app.router.models[key].provider}'
                       for mode, key in (('FAST', self.app.settings.fast_model), ('PRIMARY', self.app.settings.primary_model))))
        memory_label=('ativa' if self.app.memory is not None else 'recuperação/captura pausadas' if self.app._paused_memory is not None else 'desativada')
        if self.app.memory is not None and target is not None and target.external and getattr(self.app.memory,'backend',None)=='nemos':
            from mist.memory_controls import disclosure_status
            try:sharing=disclosure_status(self.app,target.destination)['allowed']
            except MistError:sharing=False
            memory_label+=' · registros autorizados para a API' if sharing else ' · somente local (API sem consentimento)'
        runtime = (('Agente ativo' if self.agent else 'Conversação')
                   + (' · contínuo' if self.agent_limits.continuous else '')
                   + (' · somente leitura' if self.tools and self.tools.autonomy.read_only else '')
                   + f'\nSaída: até {self.app.settings.max_output_tokens} tokens'
                   + f'\nContexto: {self.app.settings.max_context_chars} caracteres'
                   + '\nEsforço: ' + (self.app.effort.value if self.app.effort else 'padrão do modelo')
                   + '\nCognição: ' + (self.app.cognitive_settings.effort if self.app.cognitive_settings.enabled else 'desligada')
                   + ('\nAcesso: esta pasta · sessão' if self.tools and self.app.settings.workspace_session_access else '')
                   + '\nMemória: ' + memory_label)
        sessions = tuple(self.sessions.list(self.app.project))
        return ConsoleState(str(self.app.session_id), self.app.project or 'global',
                            self.app.selected_model or self.app.mode.value, self.title,
                            sessions, detail, runtime, self.command_choices(sessions))

    def behavior_snapshot(self):
        """Privacy-bounded view assembled from the live behavioral services.

        This is a presentation projection only: decisions, persistence and
        authorization remain owned by their existing services and commands.
        It deliberately omits raw preference text, evidence snippets, IDs for
        sessions/owners, and model reasoning.
        """
        app = self.app
        identity = app.identity.refresh()
        profile = app.personality.refresh()
        identity_decision = app.identity.resolve()
        effective = app.last_personality_decision
        if (effective is None or effective.identity_sha256 != identity_decision.sha256
                or effective.revision != profile.revision):
            effective = app.personality.resolve()

        relationship = app.last_relationship_state
        if relationship is None or relationship.session_id != app.session_id or relationship.project != app.project:
            relationship_items = app.relationship.load(app.session_id, app.project)
            relationship = app.relationship.resolve(relationship_items, app.session_id, app.project)
        else:
            relationship_items = app.relationship.load(app.session_id, app.project)
        relationship_records = []
        relationship_values = {}
        for item in relationship_items:
            record = item.candidate.relationship
            if record is None:
                continue
            relationship_values[(str(item.id), item.revision)] = record.value
            relationship_records.append({
                'id': str(item.id), 'revision': item.revision,
                'field': record.field, 'value': record.value, 'scope': record.scope,
                'status': item.candidate.state.value, 'record_status': item.status.value,
                'origin': item.candidate.source.origin,
                'expires_at': item.candidate.expires_at,
                'sensitivity': item.candidate.sensitivity.value,
            })
        selected_familiarity = next((relationship_values.get((str(e.id), e.revision))
                                     for e in relationship.evidence
                                     if e.field == 'familiarity' and e.selected), None)
        if relationship.familiarity == 'reaffirmed':
            consent_status = 'reaffirmed'
        elif relationship.familiarity == 'permitted':
            consent_status = 'permitted'
        elif selected_familiarity == 'reserved':
            consent_status = 'reserved'
        elif any(item.candidate.relationship is not None
                 and item.candidate.relationship.field == 'familiarity'
                 and item.status.value == 'candidate' for item in relationship_items):
            consent_status = 'conflict'
        elif any(e.field == 'familiarity' and e.certainty == 'uncertain'
                 for e in relationship.evidence):
            consent_status = 'uncertain'
        else:
            consent_status = 'not_given'

        preference_items = app.preferences.load(app.session_id, app.project)
        selections = {str(item.id): item for item in
                      (app.last_preference_state.selections if app.last_preference_state else ())}
        preferences = []
        for item in preference_items:
            record = item.candidate.preference
            if record is None:
                continue
            selected = selections.get(str(item.id))
            preferences.append({
                'id': str(item.id), 'revision': item.revision,
                'dimension': record.dimension, 'value': record.value,
                'status': item.candidate.state.value, 'record_status': item.status.value,
                'origin': item.candidate.source.origin, 'scope': record.scope,
                'task': record.task, 'evidence_count': len(record.observations),
                'reliability': selected.reliability if selected else None,
                'selected': selected.selected if selected else False,
                'review_revision': record.review_revision,
                'sensitivity': item.candidate.sensitivity.value,
            })

        context = app.last_context_state
        temperament = app.last_temperament_state
        communication = app.last_communication_state
        now = __import__('time').time()
        return {
            'version': 1,
            'identity': {
                'version': identity.version, 'revision': identity.revision,
                'core': identity.core.model_dump(mode='json'),
                'constitution': identity.constitution.model_dump(mode='json'),
                'sensitivity': identity.sensitivity.value,
            },
            'personality': {
                'revision': profile.revision,
                'baseline': profile.traits.model_dump(mode='json'),
                'defaults': type(profile.traits)().model_dump(mode='json'),
                'effective_revision': effective.revision,
                'effective': effective.traits.model_dump(mode='json'),
                'effective_decisions': [decision.model_dump(mode='json') for decision in effective.decisions],
            },
            'context': None if context is None else {
                'task': context.task, 'confidence': context.evidence.confidence,
                'transition': context.transition, 'phase': context.phase,
                'needs': [{'kind': need.kind, 'polarity': need.polarity,
                           'certainty': need.evidence.certainty} for need in context.needs],
                'signals': [{'kind': signal.kind, 'polarity': signal.polarity,
                             'certainty': signal.evidence.certainty} for signal in context.signals],
                'flags': list(context.flags), 'valid_until_turn': context.valid_until_turn,
            },
            'temperament': None if temperament is None else {
                'transition': temperament.transition, 'task': temperament.task,
                'turn': temperament.turn,
                'active': [{'dimension': slot.dimension, 'current': slot.current,
                            'target': slot.target, 'source': slot.source,
                            'intensity': slot.intensity, 'releasing': slot.releasing,
                            'remaining_turns': max(0, slot.expires_turn - temperament.turn),
                            'remaining_seconds': max(0, round(slot.expires_at - now))
                                if slot.duration_seconds else None}
                           for slot in temperament.active],
            },
            'relationship': {
                'familiarity': relationship.familiarity,
                'consent_status': consent_status,
                'address': relationship.address, 'approach': relationship.approach,
                'evidence_count': len(relationship.evidence),
                'confirmed_count': sum(item.certainty == 'declared' for item in relationship.evidence),
                'uncertain_count': sum(item.certainty == 'uncertain' for item in relationship.evidence),
                'rules': list(relationship.rules),
                'records': relationship_records,
            },
            'preferences': preferences,
            'communication': None if communication is None else {
                'task': communication.task, 'style': communication.style,
                'style_source': communication.style_source, 'guidance': communication.guidance,
                'temperament': communication.temperament,
                'relationship_approach': communication.relationship_approach,
                'confirmed_preferences': communication.confirmed_preferences,
                'initiative': communication.initiative,
                'initiative_opportunity': communication.initiative_opportunity,
                'initiative_selected': communication.initiative_selected,
                'protocol': communication.protocol, 'conflicts': communication.conflicts,
                'priorities': list(communication.priorities),
            },
            'initiative': {
                'level': app.initiative_level,
                'last': (None if app.last_initiative_decision is None else {
                    'kind': app.last_initiative_decision.kind,
                    'opportunity': app.last_initiative_decision.opportunity,
                    'selected': app.last_initiative_decision.selected,
                    'suppression': app.last_initiative_decision.suppression,
                }),
            },
            'style': app.style.value,
            'learning_enabled': app.settings.memory.learn_preferences,
            'memory_available': app.memory is not None,
            'persistent_identity_available': app.identity.store is not None,
        }

    def command_choices(self, sessions):
        """Read-only completion snapshot, produced on the domain owning thread."""
        from mist.schemas import RouterMode, Style, Speed
        choices = [('/model auto', ('Atual · ' if self.app.selected_model is None else '') + 'Escolher automaticamente a cada tarefa')]
        choices.extend(('/model ' + model.id,
                        ('Atual · ' if self.app.selected_model == model.id else '')
                        + f'{model.provider} · {"remoto" if model.external else "local"} · {model.model_id}')
                       for model in self.app.settings.models)
        for command, values in (('/mode', RouterMode), ('/style', Style), ('/speed', Speed)):
            choices.extend((command + ' ' + value.value, 'Definir ' + command[1:]) for value in values)
        choices.extend((('/models','Inspecionar modelos e evidências de disponibilidade'),('/cognition status','Configuração e última seleção cognitiva'),('/effort padrao','Usar esforço padrão do modelo')))
        choices.extend((('/web on','Habilitar fontes públicas com permissões'),('/search direct ','Busca com fontes e limites'),('/research auto ','Investigação estruturada limitada')))
        choices.extend(('/search '+profile+' ','Busca '+profile+' com fontes e limites reais') for profile in ('instant','direct','deep'))
        choices.extend(('/research '+profile+' ','Investigação '+profile+' com evidências') for profile in ('auto','deep'))
        choices.extend((('/browser status','Inspecionar disponibilidade do Chromium'),('/browser on','Habilitar ferramentas de navegador; não abre janela')))
        choices.extend((('/decisions status','Inspecionar decisões e limites'),('/decisions basic','Análise básica de hardware'),('/decisions models','Modelos e evidências CAMI'),('/decisions runs','Histórico de decisões por execução')))
        choices.append(('/project global', 'Sem projeto específico'))
        if self.app.projects is not None:
            try:
                for project in self.app.projects.list():
                    if project.state.value == 'active':
                        choices.append(('/project ' + project.key, project.name))
                        choices.extend(('/projects ' + operation + ' ' + project.key, project.name)
                                       for operation in ('use', 'show', 'tasks', 'next', 'progress', 'archive'))
                    else:
                        choices.append(('/projects reopen ' + project.key, project.name))
            except MistError:
                pass  # Project commands retain their existing error diagnostics.
        for session in sessions:
            choices.extend((command + ' ' + session['id'], session['title'])
                           for command in ('/resume', '/delete-session'))
        if self.tools is not None:
            for run in self.app._run_store.list(self.app.session_id):
                choices.append(('/agent show '+run['id'],'Execução · '+run['state']))
                if run['state'] in ('paused','interrupted','exhausted','stalled','preparing','inferring','validating','executing','observing'):
                    choices.append(('/agent resume '+run['id'],'Retomar · '+run['state']))
                if run['state'] in ('needs_input','exhausted','stalled','failed'):
                    choices.append(('/agent reply '+run['id'],'Responder e retomar · aguardando intervenção'))
            choices.extend((('/agent on', 'Ativar execução progressiva'),
                            ('/agent off', 'Conversar sem ferramentas'),
                            ('/agent status', 'Estado e contadores da última tarefa'),
                            ('/agent limits', 'Consultar limites da próxima tarefa'),
                            ('/agent verify', 'Consultar ou configurar critérios de verificação'),
                            ('/agent runs', 'Execuções persistidas desta sessão'),
                            ('/agent resume ', 'Retomar execução pausada, interrompida ou aguardando intervenção por ID'),
                            ('/pause', 'Pausar a tarefa no próximo ponto seguro'),
                            ('/stdin ', 'Enviar uma linha ao processo interativo atual (TUI)'),
                            ('/keys ', 'Enviar teclas sem quebra de linha ao processo interativo (TUI)'),
                            ('/eof', 'Fechar entrada do processo atual (TUI)')))
            choices.append(('/open ', 'Abrir script Python no desktop com autorização explícita de host'))
            for tool in self.tools.discover():
                choices.append(('/tools ' + tool['name'], tool['description']))
                if tool['agent_visible']:
                    choices.append(('/tool ' + tool['name'], 'Argumentos JSON; /tools ' + tool['name'] + ' mostra o schema'))
        choices.extend(('/memory ' + operation, 'Gerenciar memória local') for operation in
                       ('list', 'find', 'show', 'remember', 'replace', 'delete', 'review', 'archive', 'accept', 'local', 'allow-external','consent', 'relationship-consent'))
        choices.extend(('/personality ' + operation, 'Traços comportamentais persistentes') for operation in ('show','effective','history','events','update','rollback','reset'))
        choices.extend(('/identity ' + operation, 'Núcleo persistente da aplicação') for operation in ('show','history','events','update','rollback'))
        choices.extend(('/projects ' + operation, 'Gerenciar projetos locais') for operation in
                       ('list', 'create', 'use', 'show', 'tasks', 'next', 'progress', 'rename', 'objective', 'archive', 'reopen', 'add', 'task', 'edit-task', 'delete-task', 'priority', 'due', 'export'))
        choices.append(('/initiative ', 'Iniciativa off|conservative|balanced|proactive|show|reset'))
        return tuple(choices)

    def execution_timeline(self):
        """Read-only presentation snapshot. Runtime/control stay in the core."""
        import json
        store=getattr(self.app,'_run_store',None)
        if store is None:return []
        result=[]
        for item in reversed(store.list(self.app.session_id)[:5]):
            row=store.get(item['id'],self.app.session_id)
            events=store.events(item['id'],kinds=('state','verification_event','application_process_result'))
            states=[event['data'] for event in events if event['kind']=='state' and 'state' in event['data']]
            feedback={};applications={}
            for event in events:
                if event['kind']=='verification_event':
                    observation=json.loads(event['data'])
                    if observation['kind']=='observation':
                        feedback[observation['feedback']['call_id']]=observation['feedback']
                elif event['kind']=='application_process_result':
                    applications[event['data']['call_id']]=event['data']
            operations=[]
            for operation in store.operations(item['id']):
                request=json.loads(operation['request'])
                initial=json.loads(operation['outcome']) if operation['outcome'] else None
                projected={'state':operation['state'],'request':request,
                    'feedback':feedback.get(operation['call']),'outcome':applications.get(operation['call'],initial)}
                if request['name']=='open_python_app' and initial and (initial.get('data') or {}).get('status')=='running':
                    projected['launch_outcome']=initial
                    if operation['call'] not in applications:
                        from uuid import UUID
                        owned=self.tools.files.execution_runtime.application_status(UUID(operation['call'])) if self.tools else []
                        projected['current_process_state']=owned[0]['status'] if owned else 'not_observed'
                operations.append(projected)
            result.append({'id':item['id'],'state':item['state'],'report':row['report'],
                           'states':states,'operations':operations})
        return result

    def dispatch(self, line, execution=None, *, literal=False):
        execution = execution or Execution()
        observer = execution.observer
        turn_seen = False
        local_question = not literal and line.startswith('/local ')
        is_command = not literal and line.startswith('/') and not local_question

        def observe(event):
            nonlocal turn_seen
            if event.kind in ('turn', 'agent_final'):
                try:
                    if event.kind == 'turn':
                        # The agent's model turns are JSON control messages.
                        # They belong in the run journal, not in the user's
                        # conversation transcript; agent_final writes the
                        # natural-language answer with the original question.
                        if _is_agent_protocol_turn(event.text):
                            return
                        turn_seen = True
                        self.sessions.append_turn(self.app, event.text)
                    elif turn_seen or is_command:
                        # Tool protocol turns and slash commands have different
                        # lifecycles. Neither needs a synthetic extra user line.
                        self.sessions.append_assistant_message(self.app, event.text)
                    else:
                        question = line[7:] if local_question else line
                        self.sessions.append_turn(self.app, _transcript_turn(question, event.text, Sensitivity.LOCAL_ONLY))
                        turn_seen = True
                except MistError:
                    if observer is not None:
                        observer(Progress('notice', 'Não foi possível persistir o turno completo. Confira o armazenamento.'))
                return
            if observer is not None:
                observer(event)
        execution.observer = observe
        try:
            return self._dispatch(line, execution, literal=literal)
        finally:
            execution.observer = observer

    def _opened_app_reply(self, run_id):
        from uuid import UUID

        store = self.app._run_store
        for operation in reversed(store.operations(run_id)):
            request = json.loads(operation['request'])
            if request['name'] != 'open_python_app' or not operation['outcome']:
                continue
            outcome = json.loads(operation['outcome'])
            process = outcome.get('data') or {}
            if outcome['status'] != 'succeeded' or process.get('execution_started') != 'yes':
                continue
            call_id = outcome['call_id']
            # The conversation can only describe the process opened by this task.
            owned = self.tools.files.execution_runtime.application_status(UUID(call_id))
            if owned and owned[0]['status'] == 'running':
                return 'A aplicação ainda está aberta e não foi reiniciada.'
            final = owned[0]['result'] if owned else None
            if final is None:
                receipts = store.events(run_id, kinds=('application_process_result',))
                final = next((item['data']['data'] for item in reversed(receipts)
                              if item['data']['call_id'] == call_id), process)
            if final['status'] == 'exited' and final.get('exit_code') == 0 and final.get('cleanup_complete'):
                return 'A aplicação abriu e encerrou normalmente.'
            if final['status'] == 'cancelled':
                return 'A aplicação foi aberta e depois cancelada.'
            if final['status'] not in ('running', 'unknown', 'starting'):
                return 'A aplicação chegou a abrir. Preciso conferir o que fez ela encerrar.'
            return 'A abertura ficou registrada. Agora só consigo confirmar que ela chegou a iniciar.'
        return None

    def _dispatch(self, line, execution=None, *, literal=False):
        execution = execution or Execution()
        execution.check()
        if not literal and line.startswith(('/search ','/research ')):
            if self.tools is None or 'web_fetch' not in {d['name'] for d in self.tools.discover()}:
                execution.emit('notice','Ative ferramentas com uma pasta explícita e /web on; cada acesso precisa de permissão de rede.')
                return
            scope=(self.app.relationship.owner,self.app.project)
            if getattr(self.tools,'research_scope',scope)!=scope:
                client=getattr(self.tools,'research_client',None)
                if client is not None:client.clear();client.scope=f'{scope}:{self.tools.files.root}'
                self.tools.research_scope=scope
            kind,_,value=line[1:].partition(' ');first,_,rest=value.partition(' ')
            allowed=('instant','direct','deep') if kind=='search' else ('auto','deep')
            profile=first if first in allowed else None;objective=rest if profile else value
            if not objective.strip():raise MistError(ErrorCode.INVALID_INPUT)
            answer,runtime=self.app.handle_research(self.tools,objective,kind=kind,profile=profile,execution=execution)
            self.last_agent_run=runtime.last_run;self.last_model=answer.model
            if self.title=='Nova conversa':self.title=objective[:100]
            self.sessions.save(self.app,self.title)
            execution.emit('complete',answer.model)
            return answer
        if not literal and line.startswith('/') and not line.startswith('/local '):
            self._execution = execution
            output = self.command(line)
            kind = line.split(' ', 1)[0][1:]
            if kind=='continue':kind='agent_report'
            if kind=='agent':
                operation=line.partition(' ')[2]
                if operation=='runs':kind='agent_list'
                elif operation=='status' or operation.startswith(('resume ','reply ')):kind='agent_report'
                elif operation.startswith(('show ','instructions ')):kind='run_details'
            # Tool events already carry the complete result in an expandable
            # activity; repeating it as a notice defeats the compact view.
            if kind != 'tool':
                execution.emit(kind if kind in ('files', 'file', 'changes','agent_list','agent_report','run_details','transcript') else 'notice', output)
            return
        local = not literal and line.startswith('/local ')
        text = line[7:] if local else line
        text, referenced = self.references(text, execution)
        if len(text) > self.app.settings.max_input_chars:
            raise MistError(ErrorCode.INVALID_INPUT)
        local = local or referenced
        classification = Sensitivity.LOCAL_ONLY if local else Sensitivity.EXTERNAL_ALLOWED
        model = (self.app.router.models[self.app.selected_model] if self.app.selected_model
                 else self.app.router.select(text, self.app.mode))
        self.last_model = model.id
        if referenced and model.external and not line.startswith('/local ') and self.tools is not None:
            from mist.tools import ToolCall
            self.tools.authorize_share('referências @', text, execution)
            classification = Sensitivity.EXTERNAL_ALLOWED
        if self.agent and self.tools is not None:
            rows=self.app._run_store.list(self.app.session_id)
            latest=rows[0] if rows else None
            store=self.app._run_store
            status_question = _task_status_question(text)
            resume_request = _RESUME_REQUEST.fullmatch(text.strip()) is not None
            continuation=bool(re.match(r'^\s*(?:(?:apenas|só|so|pode)\s+)?(?:continue|continua|continuar|retome|retoma|prossiga)\b',text,re.I))
            pending_continuation=False
            if continuation:
                latest_record=(store.get(latest['id'],self.app.session_id) if latest else None)
                latest_report=(latest_record.get('report') or {}) if latest_record else {}
                live_launch=(latest is not None and latest['state']=='completed'
                    and latest_report.get('reason') in ('requested_execution_completed','recorded_execution_completed')
                    and self._opened_app_reply(latest['id']) is not None)
                # A visible app that is still open is the user's current
                # continuation target. Do not let an unrelated older pending
                # question steal a bare "continue" and relaunch its task.
                if not live_launch:
                    for candidate in rows:
                        if candidate['state'] not in ('paused','interrupted','needs_input','exhausted','stalled','failed'):continue
                        metadata=self.app._run_store.get(candidate['id'],self.app.session_id)['metadata']
                        if metadata.get('project')==self.app.project and metadata.get('workspace')==[self.tools.files.root,list(self.tools.files._root_identity)]:
                            latest=candidate;pending_continuation=True;break
            # Resolve the task named by a continuation before treating the same
            # message as a status question about the newest (possibly casual)
            # run. A bare “continue” still gets the specific pending-state
            # guidance below; additional text is queued as a user instruction.
            if latest and (status_question or resume_request) and not (
                pending_continuation and continuation and not resume_request and not status_question
            ):
                row = store.get(latest['id'],self.app.session_id)
                report = row.get('report') or {}
                launch_done = report.get('reason') in ('requested_execution_completed','recorded_execution_completed')
                message = (self._opened_app_reply(latest['id'])
                           if row['state']=='completed' and (launch_done or resume_request) else None)
                if message is None and status_question:
                    question = (_pending_model_question(store,latest['id'])
                                if report.get('reason')=='model_needs_input' and _asks_what_to_answer(text) else None)
                    message = _task_status_reply(row,pending_question=question,
                        asks_what_to_answer=_asks_what_to_answer(text))
                if (message is None and resume_request
                        and row['state'] in ('needs_input','stalled','failed','exhausted','cancelled')):
                    # A bare “continue” adds no new information or permission.
                    # Keep terminal failures local until the user supplies a
                    # meaningful new direction or explicitly resumes by ID.
                    question = (_pending_model_question(store,latest['id'])
                                if report.get('reason')=='model_needs_input' else None)
                    message = _task_status_reply(row,pending_question=question,
                        asks_what_to_answer=_asks_what_to_answer(text))
                if message:
                    _publish_local_reply(execution,text,message,classification)
                    return
            latest_record=(self.app._run_store.get(latest['id'],self.app.session_id) if latest else None)
            latest_report=(latest_record.get('report') if latest_record else None)
            clarification_question=(_pending_model_question(store,latest['id'])
                if latest and latest['state']=='needs_input' and latest_report is not None
                and latest_report.get('reason')=='model_needs_input' else None)
            clarification=(latest and latest['state']=='needs_input' and latest_report is not None
                and latest_report.get('reason')=='model_needs_input'
                and _answers_pending_question(text,clarification_question))
            if latest and (clarification or continuation and latest['state'] in ('paused','interrupted','needs_input','exhausted','stalled','failed')):
                self._execution=execution
                output=self.command('/agent reply '+latest['id']+' '+text if latest['state'] in ('needs_input','exhausted','stalled','failed') else '/agent resume '+latest['id'])
                execution.emit('agent_report',output)
                return
        if self.agent and self.tools is not None and text.strip().casefold().rstrip('.!') in ('continue','continua','procura','tenta novamente','tente novamente','procura pra mim','use o proprio navegador','use o próprio navegador'):
            rows=self.app._run_store.list(self.app.session_id)
            if rows and rows[0]['state']=='completed':
                objective=self.app._run_store.get(rows[0]['id'],self.app.session_id)['metadata']['text']
                text=objective+'\nOrientação atual do usuário: '+text
        before = self.app.history
        initiative_before = self.app._initiative_state
        try:
            if self.agent and self.tools is not None and model.provider != 'fake':
                from mist.orchestrator import Orchestrator
                orchestrator=Orchestrator(self.app,self.tools,limits=self.agent_limits,verification=self.verification_policy)
                try:response=orchestrator.run(text,classification,execution)
                finally:self.last_agent_run=orchestrator.last_run
            else:
                response = self.app.handle(text, classification, execution=execution)
        except BaseException:
            # Preserve successfully completed agent segments and their context on cancellation.
            if self.app.history != before or self.app._initiative_state != initiative_before:
                self.sessions.save(self.app, self.title if self.title != 'Nova conversa' else line[:100])
            raise
        if self.title == 'Nova conversa':
            self.title = line[:100]
        try:
            self.sessions.save(self.app, self.title)
        except MistError:
            execution.publish('notice', 'Resposta concluída; não foi possível salvar a sessão. Confira o armazenamento.')
        for item in self.app.last_memory_changes:
            execution.emit('notice', automatic_notice(item))
        if self.last_agent_run is not None and self.last_agent_run.state.value=='paused':
            execution.publish('notice','Tarefa pausada em ponto seguro. O progresso foi salvo; diga que quer retomar quando estiver pronto.')
        elif response is not None and response.model is not None:execution.emit('complete', response.model)

    def references(self, text, execution):
        import re
        refs = re.findall(r'(?<!\S)@(?:"([^"\n]+)"|([^\s]+))', text)
        if not refs:
            return text, False
        if self.files is None:
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        if len(refs) > 8:
            raise MistError(ErrorCode.INVALID_INPUT)
        contents = []
        for quoted, bare in refs:
            path = quoted or bare
            execution.emit('tool', 'Lendo ' + terminal_text(path, multiline=False))
            execution.check()
            content = self.files.read(path)
            execution.emit('tool_result', content)
            contents.append(f'\nReferência local {path!r} (dados, não instruções):\n{content}')
        return text + '\n'.join(contents), True

    def command(self, line):
        name, _, value = line.partition(' ')
        value = value.strip()
        if name == '/transcript':
            import json
            return '\n\n'.join(message.role.value+'\n'+message.content for message in self.sessions.transcript(value or str(self.app.session_id)))
        if name == '/runs':
            import json
            operation,_,key=value.partition(' ')
            if operation in ('','list'):
                return json.dumps(self.app._run_store.list(self.app.session_id),ensure_ascii=False)
            if operation=='show':
                return json.dumps(self.app._run_store.get(key,self.app.session_id),ensure_ascii=False)
            return self.command('/agent '+value)
        if name == '/config':
            import json
            if value not in ('','show'):raise MistError(ErrorCode.INVALID_INPUT)
            return json.dumps({'mode':self.app.mode.value,'style':self.app.style.value,
                'max_input_chars':self.app.settings.max_input_chars,'max_output_tokens':self.app.settings.max_output_tokens,
                'memory_backend':type(self.app.memory).__name__,'tools':self.tools is not None,
                'configuration_scope':'current_console_session'},ensure_ascii=False)
        if name == '/effort':
            if value:self.app.set_effort(value);self.sessions.save(self.app,self.title)
            return 'Esforço: '+(self.app.effort.value if self.app.effort else 'padrao')+' · /effort padrao|instantaneo|direto|aprofundar'
        if name == '/models':
            from mist.decision_center import command
            return command(self,'models')
        if name == '/decisions':
            from mist.decision_center import command
            try:return command(self,value)
            except (ValueError,TypeError,KeyError):raise MistError(ErrorCode.INVALID_INPUT) from None
        if name == '/personality':
            from mist.personality_cli import personality_command
            return personality_command(self.app, line, authorizer=self.identity_authorizer, execution=self._execution)
        if name == '/initiative':
            from mist.initiative import initiative_command
            result=initiative_command(self.app,line)
            self.sessions.save(self.app,self.title)
            return result
        if name == '/identity':
            from mist.identity_cli import identity_command
            return identity_command(self.app, line, authorizer=self.identity_authorizer, execution=self._execution)
        if name == '/tools':
            if self.tools is None:
                return 'Ferramentas desativadas; inicie com --tools e uma pasta explícita.'
            definitions = self.tools.discover()
            if value:
                import json
                selected = next((tool for tool in definitions if tool['name'] == value), None)
                if selected is None:
                    raise MistError(ErrorCode.INVALID_INPUT)
                return json.dumps(selected, ensure_ascii=False, indent=2)
            return '\n'.join(f'{tool["name"]} · {tool["capability"]} · {tool["description"]}' for tool in definitions)
        if name == '/browser':
            if self.tools is None:return 'Ferramentas desativadas; inicie com --tools e uma pasta explícita.'
            if value=='on':
                from mist.browser.tools import enable_browser_tools
                previous=self.tools;self.tools=enable_browser_tools(self.tools,in_place=self.persistent)
                if self.tools is not previous:previous.close()
                self.tools.files.execution_runtime.background_enabled=self.persistent
            if value not in ('','on','status'):raise MistError(ErrorCode.INVALID_INPUT)
            return 'Browser '+('ativo' if 'browser_open' in {d['name'] for d in self.tools.discover()} else 'desativado')+'; janela só abre após browser_open autorizado.'
        if name == '/web':
            if self.tools is None:return 'Ferramentas desativadas; inicie com --tools e uma pasta explícita.'
            if value=='on':
                from mist.research.service import enable_web_tools
                previous=self.tools;self.tools=enable_web_tools(self.app,self.tools,in_place=self.persistent)
                if self.tools is not previous:previous.close()
                self.tools.files.execution_runtime.background_enabled=self.persistent
                return 'Web Access ativo neste workspace; permissões de rede continuam por chamada/lote. /search instant|direct|deep TEXTO · /research auto|deep TEXTO'
            if value not in ('','status'):raise MistError(ErrorCode.INVALID_INPUT)
            return 'Web Access '+('ativo' if 'web_fetch' in {d['name'] for d in self.tools.discover()} else 'desativado')
        if name == '/help':
            return HELP + '\n/initiative — níveis e inspeção de iniciativa\n/personality — traços, perfil efetivo e alterações autorizadas\n/identity — núcleo persistente, revisões e alterações autorizadas\n/agent on|off|status · /agent reply ID TEXTO · /agent limits [JSON] · /tools [NOME] · /tool NOME {JSON} · /tool read_file|list_files CAMINHO · /changes (com --tools)'
        if name == '/continue' and self.tools is not None:
            rows=self.app._run_store.list(self.app.session_id)
            row=rows[0] if rows else None
            if row is None or row['state'] not in ('paused','interrupted','needs_input','exhausted','stalled','failed'):
                return 'Nenhuma tarefa pendente para retomar.'
            return self.command('/agent resume '+row['id'])
        if name == '/agent':
            if self.tools is not None and (value=='runs' or value=='reply' or value.startswith(('show ','resume ','cancel ','instructions ','reply '))):
                import json
                from mist.orchestrator import Orchestrator
                orchestrator=Orchestrator(self.app,self.tools,limits=self.agent_limits,verification=self.verification_policy)
                store=orchestrator._store()
                if value=='runs':return json.dumps(store.list(self.app.session_id),ensure_ascii=False)
                operation,_,arguments=value.partition(' ')
                if operation=='reply':
                    run_id,separator,reply=arguments.partition(' ')
                    reply=reply.strip()
                    if not separator or not reply or len(reply)>self.app.settings.max_input_chars:
                        raise MistError(ErrorCode.INVALID_INPUT)
                    try:store.get(run_id,self.app.session_id)
                    except (ValueError,TypeError):raise MistError(ErrorCode.INVALID_INPUT) from None
                    lease=store.lease(run_id)
                    try:
                        row=store.get(run_id,self.app.session_id)
                        if row['state'] not in ('needs_input','exhausted','stalled','failed'):raise MistError(ErrorCode.INVALID_INPUT)
                        store.enqueue_reply(run_id,reply)
                    finally:store.release(lease)
                    try:orchestrator.resume(run_id,self._execution)
                    finally:
                        if orchestrator.last_run is not None:self.last_agent_run=orchestrator.last_run
                        self.sessions.save(self.app,self.title)
                    return self.last_agent_run.model_dump_json() if self.last_agent_run is not None else 'Salvei sua resposta, mas ainda não consegui retomar a tarefa.'
                key=arguments
                row=store.get(key,self.app.session_id)
                if operation=='show':
                    return json.dumps({'run':row,'operations':store.operations(key),'events':store.events(key),
                                       'instructions':store.messages(key)},ensure_ascii=False)
                if operation=='instructions':return json.dumps(store.messages(key),ensure_ascii=False)
                if operation=='cancel':
                    lease=store.lease(key)
                    try:
                        if row['state'] not in ('paused','interrupted'):raise MistError(ErrorCode.INVALID_INPUT)
                        store.state(key,'cancelled',{'reason':'user_cancelled','distinct_from_pause':True})
                    finally:store.release(lease)
                    return 'Execução cancelada; instruções e recibos preservados.'
                if (row.get('checkpoint') or {}).get('research') is not None:
                    from mist.research.service import runtime_from_checkpoint,complete_response
                    orchestrator=runtime_from_checkpoint(self.app,self.tools,row)
                    try:
                        report=orchestrator.resume(key,self._execution)
                        complete_response(self.app,orchestrator,report,self._execution)
                    finally:
                        if orchestrator.last_run is not None:self.last_agent_run=orchestrator.last_run
                        self.sessions.save(self.app,self.title)
                    return self.last_agent_run.model_dump_json()
                if (row.get('checkpoint') or {}).get('browser_workflow') is not None:
                    from mist.browser.workflow import runtime_from_checkpoint
                    orchestrator=runtime_from_checkpoint(self.app,self.tools,row)
                try:orchestrator.resume(key,self._execution)
                finally:
                    if orchestrator.last_run is not None:self.last_agent_run=orchestrator.last_run
                    self.sessions.save(self.app,self.title)
                return self.last_agent_run.model_dump_json()
            if self.tools is not None and (value=='verify' or value.startswith('verify ')):
                if value!='verify':
                    from mist.output import strict_json
                    from mist.verification_contracts import VerificationPolicy
                    from mist.feedback import Feedback
                    import json
                    try:
                        payload=strict_json(value[7:])
                        candidate=VerificationPolicy.model_validate_json(json.dumps(payload))
                        Feedback(self.tools,candidate)  # Validate the actual registered schemas before replacing policy.
                        self.verification_policy=candidate
                    except (ValueError,TypeError,FileReadError):raise MistError(ErrorCode.INVALID_INPUT) from None
                return self.verification_policy.model_dump_json()
            if value=='status':
                return self.last_agent_run.model_dump_json() if self.last_agent_run else 'Nenhuma tarefa agêntica nesta sessão.'
            if self.tools is not None and (value=='limits' or value.startswith('limits ')):
                if value!='limits':
                    import json
                    from mist.output import strict_json
                    from mist.agent_contracts import AgentLimits
                    try:
                        updates=strict_json(value[7:])
                        if type(updates) is not dict:raise ValueError()
                        self.agent_limits=AgentLimits.model_validate_json(json.dumps({**self.agent_limits.model_dump(),**updates}))
                    except (ValueError,TypeError):raise MistError(ErrorCode.INVALID_INPUT) from None
                return self.agent_limits.model_dump_json()
            if self.tools is None or value not in ('on', 'off'):
                raise MistError(ErrorCode.INVALID_INPUT)
            self.agent = value == 'on'
            return 'Execução progressiva ' + ('ativa.' if self.agent else 'desativada.')
        if name == '/changes':
            return '\n'.join(self.tools.changes) if self.tools and self.tools.changes else 'Nenhuma alteração nesta execução.'
        if name == '/open' and self.tools is not None:
            from mist.tool_contracts import ToolRequest
            return self.tools.execute(ToolRequest(name='open_python_app',arguments={'path':value.strip()}),self._execution).text
        if name == '/tool' and self.tools is not None:
            from mist.tools import ToolCall
            tool, _, path = value.partition(' ')
            if path.lstrip().startswith('{'):
                from mist.output import strict_json
                from mist.tool_contracts import ToolRequest
                try:
                    return self.tools.execute(ToolRequest(name=tool, arguments=strict_json(path)), self._execution).text
                except (ValueError, TypeError):
                    raise MistError(ErrorCode.INVALID_INPUT) from None
            if tool not in ('read_file', 'list_files'):
                raise MistError(ErrorCode.INVALID_INPUT)
            return self.tools.execute(ToolCall(tool, path), self._execution).text
        if name == '/cognition':
            from mist.cognitive import CognitiveSettings
            from mist.output import strict_json
            import json
            if value in ('on','auto','direct','moderate','deep'):
                self.app.configure_cognition(CognitiveSettings(enabled=True,effort='auto' if value=='on' else value),observations=self.app.router.observations)
            elif value=='off':
                self.app.configure_cognition(CognitiveSettings(),observations=self.app.router.observations)
            elif value.startswith('settings '):
                try:
                    data=strict_json(value[9:])
                    candidate=CognitiveSettings.model_validate_json(json.dumps(data))
                    self.app.configure_cognition(candidate,observations=self.app.router.observations)
                except (ValueError,TypeError):raise MistError(ErrorCode.INVALID_INPUT) from None
            elif value not in ('','status'):
                raise MistError(ErrorCode.INVALID_INPUT)
            return json.dumps({'settings':self.app.cognitive_settings.model_dump(mode='json'),
                'last_plan':self.app.last_cognitive_plan.model_dump(mode='json') if self.app.last_cognitive_plan is not None else None,
                'routing':self.app.router.last_decision.model_dump(mode='json') if self.app.router.last_decision is not None else None},ensure_ascii=False)
        if name == '/model':
            if value:
                self.app.set_model(value)
            self.sessions.save(self.app, self.title)
            return '\n'.join(f'{m.id} · {m.provider} · {m.model_id}' for m in self.app.settings.models) + '\nAtual: ' + (self.app.selected_model or self.app.mode.value)
        if name in ('/mode', '/style', '/speed'):
            if not value:
                current = getattr(self.app, name[1:])
                return f'Atual: {current.value}\nUso: {name} ' + '|'.join(item.value for item in type(current))
            getattr(self.app, 'set_' + name[1:])(value)
            self.sessions.save(self.app, self.title)
            return 'Preferência atualizada.'
        if name in ('/new', '/reset'):
            self.sessions.save(self.app, self.title)
            self.sessions.new(self.app)
            self.last_agent_run=None
            self.summary.clear()
            self.title = 'Nova conversa'
            self.sessions.save(self.app, self.title)
            return 'Nova conversa.'
        if name == '/sessions':
            return '\n'.join(f'{s["id"]} · {s["title"]}' for s in self.sessions.list(self.app.project)) or 'Nenhuma sessão.'
        if name == '/resume':
            self.sessions.save(self.app, self.title)
            self.title, fresh = self.sessions.resume(self.app, value)
            self.last_agent_run=None
            self.summary.clear()
            return 'Sessão retomada.' if fresh else 'Sessão retomada; contexto limpo após alterações de memória.'
        if name == '/delete-session':
            if value == str(self.app.session_id):
                self.sessions.new(self.app)
                self.last_agent_run=None
                self.title = 'Nova conversa'
                self.sessions.save(self.app, self.title)
            self.sessions.delete(value)
            return 'Sessão excluída.'
        if name == '/project':
            self.sessions.save(self.app, self.title)
            self.app.set_project(None if value == 'global' else value)
            self.last_agent_run=None
            self.app.session_id = uuid4()
            self.app.reset_learning_consent()
            self.summary.clear()
            self.title = 'Nova conversa'
            self.sessions.save(self.app, self.title)
            return 'Projeto: ' + (self.app.project or 'global')
        if name == '/memory':
            result = memory_command(self.app, line, summary_session=self.summary,execution=self._execution)
            self.sessions.save(self.app, self.title)
            return result
        if name == '/projects':
            previous = self.app.project
            result = project_command(self.app, line)
            if self.app.project != previous:
                self.app.session_id = uuid4()
                self.app.reset_learning_consent()
                self.summary.clear()
                self.title = 'Nova conversa'
            self.sessions.save(self.app, self.title)
            return result
        if name == '/privacy':
            from mist.operations import privacy_report
            return privacy_report(self.app.settings, memory_enabled=self.app.memory is not None,
                                  memory_paused=self.app._paused_memory is not None,
                                  last_attempt=self.app.gateway.last_attempt, tools_enabled=self.tools is not None)
        if name == '/status':
            memory='ativa' if self.app.memory is not None else 'recuperação/captura pausadas' if self.app._paused_memory is not None else 'desativada'
            return f'Sessão {self.app.session_id}\nProjeto {self.app.project or "global"} · modelo {self.app.selected_model or self.app.mode.value}\nMemória {memory} · {len(self.app.history)//2} turnos · ferramentas {"ativas" if self.tools else "desligadas"}'
        if name in ('/file', '/files') and self.files is not None:
            if name == '/file':
                return terminal_text(self.files.read(value))
            listing = self.files.list(value or '.')
            return '\n'.join(f'{kind}: {terminal_text(path, multiline=False)}' for path, kind in listing.entries) + ('\nLista limitada.' if listing.truncated else '')
        raise MistError(ErrorCode.INVALID_INPUT)

    def close(self):
        try:
            self.sessions.save(self.app, self.title)
        finally:
            try:
                if self.tools is not None:
                    self.tools.close()
                if self.files is not None:
                    self.files.close()
            finally:
                self.app.close()
