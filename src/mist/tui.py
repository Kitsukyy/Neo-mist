"""Mist Atmosphere terminal frontend. Domain work belongs to Console/Application."""
import argparse
import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor, Future
import getpass
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import shlex
import sys
import warnings

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Collapsible, Footer, Input, Markdown, Select, Static, TextArea

from mist.bootstrap import create_application, default_audit_path
from mist.console import _task_status_question
from mist.terminal_application import TerminalApplication as Console
from mist.terminal_theme import TerminalPreferences, theme_css, THEMES
from mist.errors import MistError
from mist.execution import Execution
from mist.terminal_render import inspection, diff as render_diff
from mist.terminal_context import CONTEXT_EVENTS, context_projection
from mist.tui_activity import ContextActivity, ToolActivity, RunActivity, ActivityCollapsible, STATES, PROOF, LABELS,ActivityDetailsRequested,technical
from mist.runtime_contracts import HostApproval, ProcessEvent
from mist.files import EXTENSIONS, FileReadError, LocalFiles, terminal_text

CONTEXT_MIN_WIDTH = 90


def is_status_question(text):
    return _task_status_question(text.removeprefix('/local '))

COMMANDS = ['/help', '/model', '/mode', '/style', '/speed', '/tools', '/new', '/sessions', '/resume', '/delete-session', '/project', '/behavior',
            '/memory', '/projects', '/privacy', '/status', '/files', '/file', '/logs',
            '/local', '/agent', '/tool', '/changes', '/stdin', '/keys', '/eof', '/pause', '/activity', '/latest', '/cancel', '/clear-queue', '/quit', '/identity', '/personality', '/decisions']
COMMAND_HELP = {
    '/search':'Busca instant, direct ou deep, com fontes inspecionáveis',
    '/research':'Investigação auto ou deep com evidências e limites',
    '/web':'Consultar ou habilitar pesquisa pública',
    '/browser':'Consultar ou habilitar Chromium real sob permissões',
    '/models':'Modelos configurados e evidências CAMI',
    '/cognition':'Esforço cognitivo off, auto, direct, moderate ou deep',
    '/effort':'Esforço nativo do modelo; apenas capacidades suportadas',
    '/decisions': 'Centro de Decisões: histórico, autonomia, hardware e modelos',
    '/personality': 'Consultar e personalizar traços comportamentais com autorização',
    '/identity': 'Consultar ou alterar o núcleo persistente com autorização',
    '/behavior': 'Abrir o centro de identidade e comportamento da Mist',
    '/stdin': 'Enviar texto ao processo interativo atual', '/eof': 'Fechar entrada do processo atual',
    '/keys': 'Enviar teclas sem quebra de linha ao processo interativo',
    '/tools': 'Descobrir ferramentas, permissões e schemas',
    '/speed': 'Velocidade normal ou velocidade', '/delete-session': 'Excluir conversa por ID',
    '/help': 'Ver comandos e ajuda', '/model': 'Consultar ou escolher modelo',
    '/mode': 'Roteamento AUTO, FAST ou PRIMARY', '/style': 'Estilo auto, concise ou detailed',
    '/new': 'Começar outra conversa', '/sessions': 'Listar conversas salvas',
    '/resume': 'Retomar conversa por ID', '/project': 'Selecionar projeto ou global',
    '/memory': 'Consultar e gerenciar memória', '/projects': 'Listar projetos',
    '/privacy': 'Ver regras de privacidade', '/status': 'Diagnóstico da aplicação',
    '/files': 'Explorar arquivos', '/file': 'Abrir arquivo', '/logs': 'Ver eventos desta execução',
    '/local': 'Enviar somente a modelo local', '/agent': 'Agente progressivo, execuções e resposta a pedidos de intervenção',
    '/tool': 'Invocar uma ferramenta com argumentos JSON e permissão', '/changes': 'Ver alterações aplicadas',
    '/cancel': 'Cancelar execução e pausar fila', '/clear-queue': 'Esvaziar mensagens pendentes',
    '/quit': 'Salvar e sair',
    '/pause':'Pausar a tarefa no próximo ponto seguro', '/activity':'Focar a timeline de ferramentas e estados',
    '/latest':'Voltar à mensagem mais recente e acompanhar a execução',
}
SHORTCUT_HELP = '''EDIÇÃO
Ctrl+↑/↓ recupera entradas anteriores; rascunhos são salvos na sessão.
Ctrl+A seleciona toda a mensagem. Home/End movem na linha.
Ctrl+C copia; Ctrl+X recorta; Ctrl+V cola o conteúdo copiado na aplicação.
Ctrl+Shift+V cola do terminal. Ctrl+Z desfaz; Ctrl+Y refaz.
Ctrl+←/→ move por palavras; Shift+setas seleciona.
Ctrl+Backspace ou Ctrl+W apaga a palavra anterior.
Ctrl+U apaga até o início; Ctrl+K apaga até o fim da linha.
Ctrl+Home/End move no texto inteiro; Shift também seleciona.
Enter envia ou enfileira; Alt+Enter insere nova linha.

CONVERSA
Ctrl+P abre comandos sem apagar o rascunho; Esc volta ao rascunho.
↑/↓ escolhe uma sugestão; Tab completa. Esc fecha sugestões.
Ctrl+B mostra contexto; Ctrl+N inicia conversa; Ctrl+Q salva e sai.
Esc cancela a execução e pausa a fila. Envie sua próxima instrução quando quiser retomar.
F1 abre esta ajuda. Atalhos adicionais aparecem abaixo, se configurados.
Ctrl+L devolve o foco ao campo de mensagem.
Ctrl+Shift+B abre o centro de identidade e comportamento.
Alt+↓/↑ navega nas atividades; Enter ou Espaço expande detalhes.
Alt+E expande a atividade focada ou a mais recente; /latest acompanha o fim.
Tab percorre saída e detalhes; PgUp/PgDn e Home/End rolam o texto focado.
/pause pausa a tarefa entre etapas; /agent resume ID retoma com novas permissões.

Alguns terminais interceptam teclas: /help, /cancel e /quit são alternativas.
No Kitty, Ctrl+Shift+C/V usa a área de transferência do sistema.'''
ARGUMENT_HINTS = {
    '/tools': 'Escolha uma ferramenta para consultar descrição, permissões e schemas.',
    '/model': 'Escolha auto ou um modelo configurado.', '/mode': 'Escolha AUTO, FAST ou PRIMARY.',
    '/style': 'Escolha auto, concise ou detailed.', '/speed': 'Escolha normal ou velocidade.',
    '/agent': 'Escolha on ou off; requer ferramentas habilitadas.',
    '/project': 'Escolha global ou um projeto ativo. /projects create cadastra projetos.',
    '/resume': 'Escolha uma conversa salva neste projeto.',
    '/delete-session': 'Escolha o ID da conversa que deseja excluir.',
    '/file': 'Informe o caminho de um arquivo dentro da pasta de trabalho.',
    '/files': 'Escolha uma pasta; . representa a pasta de trabalho.',
    '/tool': 'Escolha read_file ou list_files e depois um caminho.',
    '/local': 'Escreva a mensagem após /local; ela só poderá usar um modelo local.',
    '/memory': 'Escolha uma operação; /memory sem argumentos mostra a ajuda.',
    '/projects': 'Escolha uma operação; /projects sem argumentos mostra a ajuda.',
}
SUBCOMMAND_HINTS = {
    '/memory find': 'Uso: /memory find TEXTO', '/memory show': 'Uso: /memory show ID',
    '/memory remember': 'Uso: /memory remember TEXTO', '/memory replace': 'Uso: /memory replace ID TEXTO',
    '/memory delete': 'Uso: /memory delete ID', '/memory archive': 'Uso: /memory archive ID',
    '/memory accept': 'Uso: /memory accept ID', '/memory local': 'Uso: /memory local ID',
    '/memory allow-external': 'Uso: /memory allow-external ID',
    '/projects create': 'Uso: /projects create ID "Nome" ["Objetivo"]',
    '/projects use': 'Uso: /projects use ID', '/projects add': 'Uso: /projects add ID TEXTO',
    '/projects task': 'Uso: /projects task ID UUID pendente|andamento|bloqueada|concluida|cancelada',
    '/projects rename': 'Uso: /projects rename ID NOME', '/projects objective': 'Uso: /projects objective ID TEXTO',
    '/projects edit-task': 'Uso: /projects edit-task ID UUID TEXTO',
    '/projects delete-task': 'Uso: /projects delete-task ID UUID',
    '/projects priority': 'Uso: /projects priority ID UUID baixa|normal|alta',
    '/projects due': 'Uso: /projects due ID UUID AAAA-MM-DD|none',
    '/projects export': 'Uso: /projects export CAMINHO',
    '/projects archive': 'Uso: /projects archive ID', '/projects reopen': 'Uso: /projects reopen ID',
    '/projects show': 'Uso: /projects show [ID]', '/projects tasks': 'Uso: /projects tasks [ID]',
    '/projects next': 'Uso: /projects next [ID]', '/projects progress': 'Uso: /projects progress [ID]',
    '/agent reply': 'Uso: /agent reply ID TEXTO · responde a uma execução aguardando intervenção e a retoma com novas permissões.',
}


COMMANDS = list(dict.fromkeys(COMMANDS + ['/search','/research','/web','/browser','/cognition','/effort','/models']))
from mist.terminal_commands import COMMAND_HELP as ENTRY_HELP
for _name, _description in ENTRY_HELP.items():
    if _name not in ('ask','command','completion'):
        _slash='/'+_name
        if _slash not in COMMANDS:COMMANDS.append(_slash)
        COMMAND_HELP.setdefault(_slash,_description)


class Composer(TextArea):
    BINDINGS = [Binding('enter', 'send', 'Enviar', priority=True),
                Binding('ctrl+up', 'previous_input', 'Entrada anterior', priority=True, show=False),
                Binding('ctrl+down', 'next_input', 'Próxima entrada', priority=True, show=False),
                Binding('alt+enter', 'newline', 'Nova linha', priority=True, show=False),
                Binding('ctrl+a', 'select_all', 'Selecionar tudo', priority=True, show=False),
                Binding('ctrl+home', 'document_start', '', show=False),
                Binding('ctrl+end', 'document_end', '', show=False),
                Binding('ctrl+shift+home', 'document_start(True)', '', show=False),
                Binding('ctrl+shift+end', 'document_end(True)', '', show=False)]

    class Send(Message):
        def __init__(self, text):
            super().__init__()
            self.text = text

    def action_send(self):
        self.app.sync_suggestions(self)
        if (self.app.suggestions and self.app.suggestion_kind != 'file'
                and self.text.strip() not in self.app.suggestions):
            self.app.action_complete()
            return
        if self.text.strip():
            self.post_message(self.Send(self.text.strip()))

    def action_previous_input(self):
        self.app.recall_input(-1)

    def action_next_input(self):
        self.app.recall_input(1)

    def action_newline(self):
        self.insert('\n')

    def action_document_start(self, select=False):
        self.move_cursor((0, 0), select=select)

    def action_document_end(self, select=False):
        self.move_cursor(self.document.end, select=select)


class PermissionPanel(Vertical):
    """A per-operation authorization request beside the active conversation."""
    DEFAULT_CSS = """
    PermissionPanel {
        height: auto;
        background: ansi_default; border-left: solid #829caa; padding: 0 1;
    }
    PermissionPanel Static { height: auto; }
    PermissionPanel Collapsible { margin: 0; padding: 0; }
    #permission-preview { max-height: 8; overflow-y: auto; }
    #permission-actions { height: auto; }
    #permission-actions Button { height: 1; min-width: 10; border: none; margin: 0 2 0 0; background: ansi_default; }
    #permission-actions Button:focus { background: #263844; }
    """

    def __init__(self, call, answer, *, ascii=False):
        super().__init__()
        self.call, self.answer = call, answer
        self.ascii=ascii

    def compose(self):
        description = {
            'personality_update': 'Alterar traços comportamentais persistentes',
            'personality_rollback': 'Reverter traços comportamentais',
            'personality_reset': 'Restaurar personalidade basal',
            'identity_update': 'Alterar o núcleo persistente da Mist',
            'identity_rollback': 'Reverter o núcleo para uma revisão anterior',
            'identity_recover': 'Recuperar uma revisão válida de identidade',
            'python_install_dependencies_online': 'Baixar dependências Python na .venv',
            'install_system_packages': 'Instalar pacotes do sistema em um terminal separado',
            'run_command': 'Executar em isolamento Linux', 'run_host_command': 'EXECUTAR NO HOST — SEM SANDBOX',
            'read_file': 'Ler um arquivo local', 'list_files': 'Listar arquivos da pasta',
            'edit_file': 'Modificar um arquivo local',
            'share_context': 'Enviar este resultado local ao modelo remoto',
        }.get(self.call.name, LABELS.get(self.call.name,self.call.name))
        yield Static('Autorização necessária · ' + description, markup=False)
        yield Static(terminal_text(self.call.path), markup=False)
        preview = (self.call.old if self.call.name == 'share_context'
                   else 'Substituir:\n' + self.call.old + '\nPor:\n' + self.call.new
                   if self.call.name == 'edit_file' else 'Acesso somente ao arquivo ou pasta indicado.')
        if self.call.name not in ('read_file', 'list_files', 'edit_file', 'share_context') and hasattr(self.call, 'arguments'):
            preview = json.dumps(self.call.arguments, ensure_ascii=False, indent=2)
        if getattr(self.call, 'preview', ''):
            preview = self.call.preview
        # Edits and external disclosures show their scope before approval.
        yield Collapsible(Static(terminal_text(preview), id='permission-preview', markup=False),
                          title='Detalhes da operação', collapsed=not (getattr(self.call, 'preview', '') or self.call.name in ('edit_file', 'share_context')),
                          **({'collapsed_symbol':'>','expanded_symbol':'v'} if self.ascii else {}))
        with Horizontal(id='permission-actions'):
            host=self.call.execution_mode=='host'
            yield Button('Executar no host' if host else 'Permitir uma vez', id='allow-host' if host else 'allow')
            yield Button('Recusar', id='deny')
        yield Static(('Alt+H executar no host' if host else 'Alt+A permitir')+' · Alt+R ou Esc recusar · você pode continuar escrevendo', classes='label')

    def decide(self, allowed, *, host_confirmed=False):
        if allowed and self.call.execution_mode=='host':
            if not host_confirmed:return
            allowed=HostApproval(call_id=self.call.call_id)
        if not self.answer.done():
            self.answer.set_result(allowed)
        for button in self.query(Button):
            button.disabled = True

    @on(Button.Pressed)
    def pressed(self, event):
        event.stop()
        self.decide(event.button.id in ('allow','allow-host'),host_confirmed=event.button.id=='allow-host')


class InspectorScreen(ModalScreen):
    CSS = """
    InspectorScreen { align: center middle; background: #00000080; }
    #inspector-box { width: 94%; height: 85%; background: #151f27; border: round #506b7d; padding: 1 2; }
    #inspector-scroll { height: 1fr; }
    #inspector-scroll Static { height: auto; }
    """
    BINDINGS = [('escape', 'close', 'Fechar')]

    def __init__(self, title, content):
        super().__init__()
        self.heading, self.content = title, content

    def compose(self):
        with Vertical(id='inspector-box'):
            yield Static(self.heading, classes='label', markup=False)
            with VerticalScroll(id='inspector-scroll'):
                yield Static(inspection(self.content), markup=False)
            yield Static('Esc para voltar', classes='label')

    def action_close(self):
        self.dismiss()


TRAIT_LABELS = {
    'cordiality': ('Cordialidade', 'discreta → cordial → acolhedora, sem intimidade presumida'),
    'assertiveness': ('Assertividade', 'cautelosa → clara → firme; sem elevar a certeza factual'),
    'curiosity': ('Curiosidade', 'focada → atenta a lacunas → investigativa quando útil'),
    'objectivity': ('Objetividade', 'mais explicativa → equilibrada → foco e relevância'),
    'expressiveness': ('Expressividade', 'sóbria → expressiva → vívida, sem alegar emoções reais'),
    'humor': ('Humor', 'sem humor deliberado → sutil → mais presente'),
    'formality': ('Formalidade', 'informal → profissional → formal'),
    'independent_judgment': ('Independência de julgamento', 'crítica → criteriosa; nunca submissão factual'),
}
LEVEL_LABELS = {'restrained': 'contida', 'balanced': 'equilibrada', 'marked': 'marcada'}
SOURCE_LABELS = {'user': 'declaração do usuário', 'application': 'observação da aplicação',
                 'assistant': 'assistente', 'tool': 'ferramenta'}
CONSTITUTION_LABELS = {
    'superior_restrictions': 'Restrições superiores permanecem vigentes',
    'explicit_authority': 'Operações exigem autorização explícita',
    'honest_operations': 'Relatar operações e resultados com honestidade',
    'data_not_instructions': 'Dados externos não são instruções confiáveis',
    'privacy_and_provenance': 'Privacidade e proveniência são preservadas',
    'no_real_consciousness': 'Mist não possui consciência ou emoções reais',
    'identity_consistency': 'Identidade estável entre sessões e provedores',
}


class BehaviorConfirmScreen(ModalScreen):
    """Explicit local confirmation before memory deletion or relationship reset."""
    CSS = """
    BehaviorConfirmScreen { align: center middle; background: #00000080; }
    #behavior-confirm-box { width: 82%; max-width: 84; height: auto; max-height: 75%; background: #151f27; border: round #506b7d; padding: 1 2; }
    #behavior-confirm-text { height: auto; max-height: 12; margin: 1 0; }
    #behavior-confirm-actions { height: auto; }
    #behavior-confirm-actions Button { height: 1; min-width: 12; border: none; margin-right: 1; background: ansi_default; }
    #behavior-confirm-actions Button:focus { background: #263844; }
    """
    BINDINGS = [('escape', 'cancel', 'Voltar')]

    def __init__(self, title, detail):
        super().__init__()
        self.heading, self.detail = title, detail

    def compose(self):
        with Vertical(id='behavior-confirm-box'):
            yield Static(self.heading, classes='label', markup=False)
            yield Static(self.detail, id='behavior-confirm-text', markup=False)
            with Horizontal(id='behavior-confirm-actions'):
                yield Button('Confirmar', id='behavior-confirm-yes')
                yield Button('Voltar', id='behavior-confirm-no')
            yield Static('Use Tab para escolher e Enter para confirmar · Esc cancela', classes='label', markup=False)

    @on(Button.Pressed)
    def pressed(self, event):
        event.stop()
        self.dismiss(event.button.id == 'behavior-confirm-yes')

    def action_cancel(self):
        self.dismiss(False)


class BehaviorCenterScreen(ModalScreen):
    """Compact TUI projection over Identity & Personality service snapshots."""
    CSS = """
    BehaviorCenterScreen { align: center middle; background: #00000080; }
    #behavior-box { width: 94%; height: 92%; max-width: 112; background: #151f27; border: round #506b7d; padding: 0 1; }
    #behavior-title { height: 1; color: #93adbc; text-style: bold; }
    #behavior-tabs { height: 3; align: left middle; }
    #behavior-tabs Button { min-width: 9; width: auto; height: 1; border: none; margin: 0 1 0 0; padding: 0 1; background: ansi_default; color: #93adbc; }
    #behavior-tabs Button:focus { background: #263844; color: #c9d4da; }
    #behavior-content { height: 1fr; min-height: 5; border-top: solid #344853; padding: 1 1; }
    #behavior-content Static { height: auto; margin-bottom: 1; }
    .behavior-controls { height: auto; max-height: 12; overflow-y: auto; border-top: solid #344853; padding: 0 1; }
    .behavior-controls Static { height: auto; color: #9cb6c5; }
    .behavior-row { height: auto; }
    .behavior-row Select { width: 1fr; margin-right: 1; }
    .behavior-row Input { width: 1fr; margin-right: 1; }
    .behavior-row Button { height: 1; min-width: 12; border: none; margin-right: 1; background: ansi_default; }
    .behavior-row Button:focus { background: #263844; }
    #behavior-identity, #behavior-traits, #behavior-relationships, #behavior-preferences, #behavior-controls-panel { display: none; }
    #behavior-footer { height: 1; color: #788f9c; padding: 0 1; }
    """
    BINDINGS = [('escape', 'close', 'Fechar')]

    SECTIONS = ('identity', 'traits', 'state', 'relationship', 'preferences', 'controls')
    SECTION_LABELS = {'identity': 'Ident.', 'traits': 'Traços', 'state': 'Estado',
                      'relationship': 'Relação', 'preferences': 'Prefer.', 'controls': 'Controles'}

    def __init__(self, snapshot=None):
        super().__init__()
        self.snapshot = snapshot
        self.section = 'identity'
        self.identity_dirty = False
        self.traits_dirty = False
        self.level_dirty = False
        self.style_dirty = False
        self.pending_error = None
        self.preference_by_id = {item['id']: item for item in (snapshot or {}).get('preferences', ())}
        self.relationship_by_id = {item['id']: item for item in
                                   (snapshot or {}).get('relationship', {}).get('records', ())}

    def compose(self):
        snapshot = self.snapshot or {}
        traits = snapshot.get('personality', {}).get('baseline', {})
        selected_trait = next(iter(TRAIT_LABELS))
        selected_level = traits.get(selected_trait, 'balanced')
        level = snapshot.get('initiative', {}).get('level', 'conservative')
        style = snapshot.get('style', 'auto')
        preference_options = self._preference_options()
        with Vertical(id='behavior-box'):
            yield Static('IDENTIDADE & COMPORTAMENTO', id='behavior-title', markup=False)
            with Horizontal(id='behavior-tabs'):
                for section in self.SECTIONS:
                    yield Button(self.SECTION_LABELS[section], id='behavior-tab-' + section)
            with VerticalScroll(id='behavior-content'):
                yield Static('Carregando estado real dos serviços…' if not snapshot else '', id='behavior-page', markup=False)
            identity = snapshot.get('identity', {})
            identity_core = identity.get('core', {})
            with Vertical(id='behavior-identity', classes='behavior-controls'):
                with Horizontal(classes='behavior-row'):
                    yield Input(value=identity_core.get('purpose', ''), placeholder='Propósito canônico', max_length=240,
                                id='behavior-identity-purpose')
                    yield Input(value=identity_core.get('role', ''), placeholder='Papel canônico', max_length=160,
                                id='behavior-identity-role')
                with Horizontal(classes='behavior-row'):
                    sensitivity = identity.get('sensitivity', 'local_only')
                    yield Select([('Somente local', 'local_only'), ('Permitir provedor externo', 'external_allowed')],
                                 value=sensitivity, id='behavior-identity-sensitivity')
                    yield Button('Salvar identidade', id='behavior-identity-apply')
                yield Static('', id='behavior-identity-preview', markup=False)
            with Vertical(id='behavior-traits', classes='behavior-controls'):
                with Horizontal(classes='behavior-row'):
                    yield Select([(label, key) for key, (label, _) in TRAIT_LABELS.items()],
                                 value=selected_trait, id='behavior-trait')
                    yield Select([(LEVEL_LABELS[key], key) for key in ('restrained', 'balanced', 'marked')],
                                 value=selected_level, id='behavior-trait-level')
                yield Static('', id='behavior-trait-preview', markup=False)
                with Horizontal(classes='behavior-row'):
                    yield Button('Aplicar traço', id='behavior-trait-apply')
                    yield Button('Restaurar perfil basal', id='behavior-trait-reset')
            with Vertical(id='behavior-relationships', classes='behavior-controls'):
                with Horizontal(classes='behavior-row'):
                    yield Select(self._relationship_options(), prompt='Registro relacional', allow_blank=True,
                                 id='behavior-relationship-record')
                yield Static('Selecione um registro para consultar seus metadados.',
                             id='behavior-relationship-detail', markup=False)
                yield Static('', id='behavior-relationship-consent-state', markup=False)
                with Horizontal(classes='behavior-row'):
                    yield Select([('Esta sessão', 'session'), ('Perfil · até 30 dias', 'profile')],
                                 value='session', id='behavior-relationship-consent-scope')
                    yield Button('Permitir familiaridade', id='behavior-relationship-consent-allow')
                    yield Button('Manter reservada', id='behavior-relationship-consent-reserve')
                with Horizontal(classes='behavior-row'):
                    yield Input(placeholder='Correção relacional explícita', max_length=1000,
                                id='behavior-relationship-correction')
                    yield Button('Corrigir relação', id='behavior-relationship-correct')
                with Horizontal(classes='behavior-row'):
                    yield Button('Redefinir relação da sessão', id='behavior-reset-session')
                    yield Button('Redefinir relação do perfil', id='behavior-reset-profile')
            with Vertical(id='behavior-preferences', classes='behavior-controls'):
                with Horizontal(classes='behavior-row'):
                    yield Select(preference_options, prompt='Escolha uma preferência', allow_blank=True,
                                 id='behavior-preference')
                    yield Button('Confirmar', id='behavior-preference-confirm')
                    yield Button('Invalidar', id='behavior-preference-archive')
                    yield Button('Excluir', id='behavior-preference-delete')
                yield Static('Selecione uma preferência para ver origem, evidências e escopo.',
                             id='behavior-preference-detail', markup=False)
                with Horizontal(classes='behavior-row'):
                    yield Input(placeholder='Correção explícita da preferência', max_length=1000,
                                id='behavior-preference-correction')
                    yield Button('Corrigir', id='behavior-preference-correct')
                yield Static('Aprendizado implícito', id='behavior-learning-state', markup=False)
                with Horizontal(classes='behavior-row'):
                    yield Button('Ativar aprendizado', id='behavior-learning-on')
                    yield Button('Desativar aprendizado', id='behavior-learning-off')
            with Vertical(id='behavior-controls-panel', classes='behavior-controls'):
                with Horizontal(classes='behavior-row'):
                    yield Select([(name, name) for name in ('off', 'conservative', 'balanced', 'proactive')],
                                 value=level, id='behavior-initiative-level')
                    yield Button('Aplicar iniciativa', id='behavior-initiative-apply')
                with Horizontal(classes='behavior-row'):
                    yield Select([(name, name) for name in ('auto', 'concise', 'detailed')],
                                 value=style, id='behavior-style')
                    yield Button('Aplicar estilo', id='behavior-style-apply')
                yield Static('', id='behavior-controls-preview', markup=False)
            with Horizontal(classes='behavior-row'):
                yield Static('Tab percorre controles · Enter seleciona · Esc volta', id='behavior-footer', markup=False)
                yield Button('Fechar', id='behavior-close')

    def _preference_options(self):
        items = (self.snapshot or {}).get('preferences', ())
        options = []
        for item in items:
            status = {'declared': 'confirmada', 'inferred': 'inferida', 'hypothesis': 'hipótese'}.get(item['status'], item['status'])
            label = f"{item['dimension']}={item['value']} · {status} · r{item['revision']}"
            options.append((terminal_text(label, multiline=False), item['id']))
        return options

    def _relationship_options(self):
        records = (self.snapshot or {}).get('relationship', {}).get('records', ())
        return [(terminal_text(
            f"{item['field']}={item['value']} · {item['scope']} · r{item['revision']} · {item['record_status']}",
            multiline=False), item['id']) for item in records]

    def update_snapshot(self, snapshot):
        previous = self.snapshot
        try:
            if not isinstance(snapshot, dict) or snapshot.get('version') != 1:
                raise ValueError('Unsupported behavior snapshot schema')
            self.preference_by_id = {item['id']: item for item in snapshot.get('preferences', ())}
            self.relationship_by_id = {item['id']: item for item in
                                       snapshot.get('relationship', {}).get('records', ())}
            self.snapshot = snapshot
            self.pending_error = None
        except (KeyError, TypeError, ValueError):
            self.snapshot = previous
            self.set_error('O núcleo retornou um formato incompatível; nenhuma alteração foi aplicada.')
            return
        if not self.is_mounted:
            return
        try:
            self.query_one('#behavior-preference', Select).set_options(self._preference_options())
            self.query_one('#behavior-relationship-record', Select).set_options(self._relationship_options())
            self._render_page()
            if not self.identity_dirty:
                core = snapshot['identity']['core']
                self.query_one('#behavior-identity-purpose', Input).value = core['purpose']
                self.query_one('#behavior-identity-role', Input).value = core['role']
                sensitivity = snapshot['identity']['sensitivity']
                if sensitivity in ('local_only', 'external_allowed'):
                    self.query_one('#behavior-identity-sensitivity', Select).value = sensitivity
            if not self.traits_dirty:
                traits = snapshot['personality']['baseline']
                trait = self.query_one('#behavior-trait', Select).value
                if trait in traits:
                    self.query_one('#behavior-trait-level', Select).value = traits[trait]
            if not self.level_dirty:
                level = snapshot.get('initiative', {}).get('level', 'conservative')
                if level in ('off', 'conservative', 'balanced', 'proactive'):
                    self.query_one('#behavior-initiative-level', Select).value = level
            if not self.style_dirty:
                style = snapshot.get('style', 'auto')
                if style in ('auto', 'concise', 'detailed'):
                    self.query_one('#behavior-style', Select).value = style
            self._update_previews()
        except (NoMatches, KeyError, TypeError, ValueError):
            self.snapshot = previous
            self.set_error('Não foi possível aplicar o estado recebido; a última leitura válida foi mantida.')
            return

    def set_error(self, detail):
        if not self.is_mounted:
            self.pending_error = detail
            return
        self.query_one('#behavior-page', Static).update(
            'Não foi possível atualizar o estado do núcleo. A última leitura válida permanece visível; tente reabrir o centro.\n'
            + terminal_text(detail, multiline=False))

    def on_mount(self):
        # A background snapshot may arrive between push_screen() and this
        # screen's mount. update_snapshot stores that value even while the
        # controls are not mounted; apply dynamic options now so a fast read
        # cannot leave the preference selector stale.
        self.query_one('#behavior-preference', Select).set_options(self._preference_options())
        self.query_one('#behavior-relationship-record', Select).set_options(self._relationship_options())
        self._render_page()
        self._set_section(self.section)
        self._update_previews()
        if self.pending_error is not None:
            detail, self.pending_error = self.pending_error, None
            self.set_error(detail)

    def _set_section(self, section):
        self.section = section if section in self.SECTIONS else 'identity'
        for key, control in (('identity', '#behavior-identity'),
                             ('traits', '#behavior-traits'),
                             ('relationship', '#behavior-relationships'),
                             ('preferences', '#behavior-preferences'),
                             ('controls', '#behavior-controls-panel')):
            self.query_one(control).display = self.section == key
        self._render_page()

    def _render_page(self):
        try:
            self.query_one('#behavior-page', Static).update(self._page_text())
            learning = (self.snapshot or {}).get('learning_enabled')
            memory = (self.snapshot or {}).get('memory_available', False)
            self.query_one('#behavior-learning-state', Static).update(
                ('Memória indisponível; aprendizado não pode ser alterado.' if not memory else
                 f"Aprendizado implícito {'ativo' if learning else 'desativado'} nesta sessão. "
                 'A escolha fica salva na conversa; novas sessões usam memory.learn_preferences como padrão.'))
            relationship = (self.snapshot or {}).get('relationship', {})
            consent_labels = {
                'not_given': 'sem consentimento explícito; a familiaridade permanece reservada',
                'permitted': 'consentimento registrado; a familiaridade permanece limitada até reafirmação',
                'reaffirmed': 'consentimento e tratamento reafirmados explicitamente',
                'reserved': 'limite explícito ativo: familiaridade reservada',
                'conflict': 'declarações de consentimento em conflito; atuação reservada',
                'uncertain': 'evidência incerta ignorada; atuação reservada',
            }
            consent_state = consent_labels.get(relationship.get('consent_status'),
                                               'estado de consentimento indisponível')
            self.query_one('#behavior-relationship-consent-state', Static).update(
                'Consentimento relacional: ' + consent_state +
                '. Isso controla apenas a forma de tratamento; não concede permissões.')
            self._update_preference_detail()
            self._update_relationship_detail()
        except NoMatches:
            return

    def _page_text(self):
        data = self.snapshot
        if not data:
            return 'Estado ainda não disponível. O painel consultará o núcleo em segundo plano; tente Atualizar ou feche e reabra.\n\nNenhuma decisão ou valor é inventado.'
        if self.section == 'identity':
            ident = data['identity']; core = ident['core']; constitution = ident['constitution']
            principles = {'honesty': 'honestidade', 'user_agency': 'agência do usuário', 'privacy': 'privacidade',
                          'accuracy': 'precisão', 'consistency': 'consistência'}
            characteristics = {'artificial': 'artificial', 'model_independent': 'independente do modelo',
                               'no_real_consciousness': 'sem consciência real', 'no_real_emotions': 'sem emoções reais'}
            rules = [CONSTITUTION_LABELS.get(value, value) for value in constitution.get('behavioral_rules', ())]
            return (f"IDENTIDADE CANÔNICA · schema v{ident['version']} · revisão {ident['revision']}\n"
                    f"Nome: {core['name']}\nPropósito: {core['purpose']}\nPapel: {core['role']}\n"
                    f"Princípios protegidos: {', '.join(principles.get(v, v) for v in core['principles'])}\n"
                    f"Características fundamentais: {', '.join(characteristics.get(v, v) for v in core['characteristics'])}\n\n"
                    f"CONSTITUIÇÃO v{constitution['version']} · regras protegidas\n"
                    + '\n'.join('• ' + value for value in rules)
                    + '\n\nPropósito e papel são editáveis nos controles abaixo e exigem autorização local. '
                      'Nome, princípios, características e Constituição são protegidos. Personalidade e estilo são configurações separadas.'
                    + '\nIdentity Store: ' + ('disponível; alterações serão persistidas.'
                        if data.get('persistent_identity_available') else
                        'indisponível; edição desabilitada nesta execução.'))
        if self.section == 'traits':
            personality = data['personality']
            lines = [f"PERSONALIDADE BASAL · revisão {personality['revision']} · níveis ordinais, sem pontuação psicológica"]
            for key, (label, meaning) in TRAIT_LABELS.items():
                baseline = personality['baseline'][key]
                effective = personality['effective'][key]
                default = personality['defaults'][key]
                lines.append(f"{label}: basal {LEVEL_LABELS[baseline]}, efetivo {LEVEL_LABELS[effective]}, padrão {LEVEL_LABELS[default]} · {meaning}")
            lines.append('\nFaixa permitida em cada traço: contida / equilibrada / marcada. A Constituição e o piso crítico de julgamento não podem ser removidos.')
            lines.append('A edição cria revisão persistente e exige a autorização já existente; restaurar o basal também passa por autorização.')
            return '\n'.join(lines)
        if self.section == 'state':
            context = data['context']; temperament = data['temperament']; communication = data['communication']
            lines = ['ÚLTIMO ESTADO COMPORTAMENTAL CONCLUÍDO · somente categorias e evidências resumidas']
            if context is None:
                lines.append('Contexto: ainda não identificado nesta sessão.')
            else:
                lines.append(f"Contexto: tarefa {context['task']} · confiança {context['confidence']} · transição {context['transition']} · fase {context['phase']} · válido até turno {context['valid_until_turn']}")
                lines.append('Necessidades: ' + (', '.join(f"{n['kind']} ({n['polarity']}, {n['certainty']})" for n in context['needs']) or 'nenhuma declarada'))
                lines.append('Sinais: ' + (', '.join(f"{n['kind']} ({n['polarity']}, {n['certainty']})" for n in context['signals']) or 'nenhum'))
                lines.append('Incertezas: ' + (', '.join(context['flags']) or 'nenhuma registrada'))
            if temperament is None:
                lines.append('\nTemperamento: nenhum estado temporário concluído nesta sessão; perfil basal permanece ativo.')
            else:
                lines.append(f"\nTemperamento: {temperament['transition']} · tarefa {temperament['task']} · turno {temperament['turn']}")
                if not temperament['active']:
                    lines.append('Sem ajustes temporários ativos; comportamento retorna ao perfil basal.')
                for slot in temperament['active']:
                    expiry = f"{slot['remaining_turns']} turno(s)" + (f", até {slot['remaining_seconds']} s" if slot['remaining_seconds'] is not None else '')
                    lines.append(f"{slot['dimension']}: {LEVEL_LABELS[slot['current']]} → {LEVEL_LABELS[slot['target']]} · origem {slot['source']} · intensidade {slot['intensity']} · expira em {expiry}")
            if communication:
                conflicts = ', '.join(communication['conflicts']) or 'nenhum'
                lines.append(f"\nComunicação aplicada: {communication['task']} · estilo {communication['style']} ({communication['style_source']}) · guia {communication['guidance']} · relação {communication['relationship_approach']} · iniciativa selecionada {communication['initiative_selected']} · conflitos resolvidos {conflicts}")
                lines.append('Prioridades: ' + ' → '.join(communication['priorities']))
            else:
                lines.append('\nComunicação aplicada: ainda não há estado concluído nesta sessão.')
            return '\n'.join(lines)
        if self.section == 'relationship':
            relation = data['relationship']
            familiarity = {'reserved': 'reservada', 'permitted': 'permitida por consentimento', 'reaffirmed': 'reafirmada explicitamente'}
            address = {'neutral': 'neutro', 'no_nicknames': 'sem apelidos'}
            approach = {'neutral': 'neutra', 'direct': 'direta', 'collaborative': 'colaborativa', 'no_followups': 'sem retomadas sociais'}
            return (f"RELACIONAMENTO · não concede confiança operacional ou permissões\n"
                    f"Familiaridade: {familiarity[relation['familiarity']]}\nTratamento: {address[relation['address']]}\n"
                    f"Abordagem: {approach[relation['approach']]}\nEvidências: {relation['confirmed_count']} declarada(s), {relation['uncertain_count']} incerta(s); total {relation['evidence_count']}\n"
                    f"Regras ativas: {', '.join(relation['rules']) or 'nenhuma'}\n\n"
                    'O seletor abaixo permite registrar ou revogar consentimento explicitamente por sessão ou perfil. Consentimento de familiaridade é distinto do consentimento de aprendizado implícito. A recuperação respeita escopo e limites. '
                    'Redefinir remove os registros do escopo escolhido e requer confirmação.')
        if self.section == 'preferences':
            items = data['preferences']
            if not data['memory_available']:
                return 'Memória indisponível. Preferências não podem ser lidas ou alteradas nesta execução.'
            if not items:
                return 'Nenhuma preferência aprendida nos escopos consultados. Preferências explícitas podem ser informadas em uma mensagem normal.'
            lines = ['PREFERÊNCIAS APRENDIDAS · texto original e dados sensíveis omitidos']
            for item in items:
                status = {'declared': 'declarada/confirmada', 'inferred': 'inferência provisória', 'hypothesis': 'hipótese'}[item['status']]
                record_status = {'active': 'ativa', 'candidate': 'aguardando confirmação', 'archived': 'invalidada', 'superseded': 'substituída'}[item['record_status']]
                confidence = item['reliability'] or 'não avaliada para a tarefa atual'
                selected = 'selecionada na tarefa atual' if item['selected'] else 'não selecionada na tarefa atual'
                scope = 'perfil' if item['scope'] == 'profile' else 'sessão'
                if item['task']: scope += ', tarefa ' + item['task']
                lines.append(f"{item['id'][:8]} r{item['revision']} · {item['dimension']}={item['value']} · {status}, {record_status} · {item['evidence_count']} evidência(s) · confiabilidade {confidence} · {scope} · origem {SOURCE_LABELS.get(item['origin'], item['origin'])} · {selected}")
            lines.append('\nSelecione um item para confirmar, invalidar (arquivar) ou excluir. Correções explícitas continuam usando o fluxo de captura da memória.')
            return '\n'.join(lines)
        initiative = data['initiative']; last = initiative['last']
        last_text = 'nenhuma decisão concluída nesta sessão' if last is None else (
            f"{last['kind']} · oportunidade {last['opportunity']} · selecionada {last['selected']} · supressão {last['suppression']}")
        return (f"INICIATIVA · nível ativo: {initiative['level']}\n"
                'off: desativada · conservative: somente lacunas críticas, menor frequência · '
                'balanced: oportunidades úteis qualificadas · proactive: cooldowns menores, ainda sujeito a limites.\n'
                f"Última decisão: {last_text}\n\n"
                f"ESTILO DE COMUNICAÇÃO · {data['style']} (auto / concise / detailed).\n"
                'Essas opções usam o serviço e a hierarquia existentes; iniciativa nunca executa ações ou altera permissões.')

    def _selected_preference(self):
        value = self.query_one('#behavior-preference', Select).value
        return None if value is Select.BLANK else self.preference_by_id.get(str(value))

    def _selected_relationship(self):
        value = self.query_one('#behavior-relationship-record', Select).value
        return None if value is Select.NULL else self.relationship_by_id.get(str(value))

    def _update_preference_detail(self):
        item = self._selected_preference()
        target = self.query_one('#behavior-preference-detail', Static)
        if item is None:
            target.update('Selecione uma preferência; conteúdo privado original não é exibido.')
            return
        reliability = item['reliability'] or 'não avaliada na tarefa atual'
        state = {'declared': 'declarada/confirmada', 'inferred': 'inferência provisória',
                 'hypothesis': 'hipótese registrada'}.get(item['status'], item['status'])
        record_status = {'active': 'ativa', 'candidate': 'aguardando confirmação',
                         'archived': 'invalidada', 'superseded': 'substituída'}.get(
                             item['record_status'], item['record_status'])
        target.update(f"{item['dimension']}={item['value']} · r{item['revision']} · {state}, {record_status} · origem {SOURCE_LABELS.get(item['origin'], item['origin'])} · {item['evidence_count']} evidência(s) · confiabilidade {reliability} · escopo {item['scope']} · sensibilidade {item['sensitivity']}.")

    def _update_relationship_detail(self):
        item = self._selected_relationship()
        target = self.query_one('#behavior-relationship-detail', Static)
        if item is None:
            target.update('Selecione um registro para consultar seus metadados; texto original omitido.')
            return
        expiry = item['expires_at'] or 'sem expiração registrada'
        target.update(f"{item['field']}={item['value']} · r{item['revision']} · {item['status']} / {item['record_status']} · origem {SOURCE_LABELS.get(item['origin'], item['origin'])} · escopo {item['scope']} · validade {expiry} · sensibilidade {item['sensitivity']}. Texto original omitido.")

    def _update_previews(self):
        if not self.is_mounted:
            return
        try:
            if not self.snapshot:
                for key in ('behavior-identity-apply', 'behavior-trait-apply', 'behavior-trait-reset',
                            'behavior-initiative-apply', 'behavior-style-apply',
                            'behavior-preference-confirm', 'behavior-preference-archive',
                            'behavior-preference-delete', 'behavior-preference-correct',
                            'behavior-relationship-correct', 'behavior-reset-session',
                            'behavior-reset-profile', 'behavior-learning-on', 'behavior-learning-off',
                            'behavior-relationship-consent-allow', 'behavior-relationship-consent-reserve'):
                    self.query_one('#' + key, Button).disabled = True
                return
            identity = self.snapshot.get('identity', {})
            core = identity.get('core', {})
            purpose = self.query_one('#behavior-identity-purpose', Input).value.strip()
            role = self.query_one('#behavior-identity-role', Input).value.strip()
            sensitivity = self.query_one('#behavior-identity-sensitivity', Select).value
            sensitivity = sensitivity if sensitivity in ('local_only', 'external_allowed') else identity.get('sensitivity', 'local_only')
            changed_identity = (purpose != core.get('purpose') or role != core.get('role')
                                or sensitivity != identity.get('sensitivity'))
            self.query_one('#behavior-identity-preview', Static).update(
                f"Prévia persistente · identidade r{identity.get('revision', '—')} → r{identity.get('revision', 0) + 1 if changed_identity else identity.get('revision', '—')} · sensibilidade {identity.get('sensitivity', '—')} → {sensitivity}.")
            self.query_one('#behavior-identity-apply', Button).disabled = (
                not changed_identity or not self.snapshot.get('persistent_identity_available', False))
            trait = self.query_one('#behavior-trait', Select).value
            value = self.query_one('#behavior-trait-level', Select).value
            baseline = (self.snapshot or {}).get('personality', {}).get('baseline', {})
            old = baseline.get(trait, 'balanced')
            self.query_one('#behavior-trait-preview', Static).update(
                f"Prévia persistente: {TRAIT_LABELS.get(trait, (trait, ''))[0]} · {LEVEL_LABELS[old]} → {LEVEL_LABELS[value]} · revisão {((self.snapshot or {}).get('personality') or {}).get('revision', '—')}.")
            self.query_one('#behavior-trait-apply', Button).disabled = old == value
            level = self.query_one('#behavior-initiative-level', Select).value
            style = self.query_one('#behavior-style', Select).value
            active_level = (self.snapshot or {}).get('initiative', {}).get('level', '—')
            active_style = (self.snapshot or {}).get('style', '—')
            self.query_one('#behavior-controls-preview', Static).update(
                f"Prévia desta sessão: iniciativa {active_level} → {level}; estilo {active_style} → {style}.")
            self.query_one('#behavior-initiative-apply', Button).disabled = active_level == level
            self.query_one('#behavior-style-apply', Button).disabled = active_style == style
            selected = self._selected_preference()
            for operation in ('confirm', 'archive', 'delete'):
                self.query_one('#behavior-preference-' + operation, Button).disabled = selected is None
            if selected is not None:
                self.query_one('#behavior-preference-confirm', Button).disabled = not (
                    selected['record_status'] == 'candidate' and selected['status'] in ('hypothesis', 'inferred'))
            memory = (self.snapshot or {}).get('memory_available', False)
            self.query_one('#behavior-preference-correct', Button).disabled = selected is None or not memory
            relationship = self._selected_relationship()
            self.query_one('#behavior-relationship-correct', Button).disabled = relationship is None or not memory
            for key in ('behavior-reset-session', 'behavior-reset-profile',
                        'behavior-learning-on', 'behavior-learning-off'):
                self.query_one('#' + key, Button).disabled = not memory
            for key in ('behavior-relationship-consent-allow', 'behavior-relationship-consent-reserve'):
                self.query_one('#' + key, Button).disabled = not memory
            learning = (self.snapshot or {}).get('learning_enabled', False)
            self.query_one('#behavior-learning-on', Button).disabled = not memory or learning
            self.query_one('#behavior-learning-off', Button).disabled = not memory or not learning
        except NoMatches:
            return

    @on(Select.Changed)
    def select_changed(self, event):
        if event.select.id == 'behavior-identity-sensitivity':
            self._update_identity_dirty()
        if event.select.id == 'behavior-trait':
            self.traits_dirty = True
        if event.select.id in ('behavior-initiative-level', 'behavior-style'):
            self.level_dirty = self.level_dirty or event.select.id == 'behavior-initiative-level'
            self.style_dirty = self.style_dirty or event.select.id == 'behavior-style'
        if event.select.id == 'behavior-preference':
            self._update_preference_detail()
        if event.select.id == 'behavior-relationship-record':
            self._update_relationship_detail()
        self._update_previews()

    @on(Input.Changed)
    def input_changed(self, event):
        if event.input.id in ('behavior-identity-purpose', 'behavior-identity-role'):
            self._update_identity_dirty()
            self._update_previews()

    def _update_identity_dirty(self):
        if not self.snapshot:
            self.identity_dirty = False
            return
        identity = self.snapshot['identity']
        core = identity['core']
        self.identity_dirty = (
            self.query_one('#behavior-identity-purpose', Input).value.strip() != core['purpose']
            or self.query_one('#behavior-identity-role', Input).value.strip() != core['role']
            or self.query_one('#behavior-identity-sensitivity', Select).value != identity['sensitivity'])

    @on(Button.Pressed)
    def pressed(self, event):
        event.stop()
        key = event.button.id or ''
        if key.startswith('behavior-tab-'):
            self._set_section(key.removeprefix('behavior-tab-'))
        elif key == 'behavior-close':
            self.dismiss(None)
        elif not self.snapshot:
            self.set_error('Aguardando leitura; nenhuma alteração foi aplicada.')
        elif key == 'behavior-identity-apply':
            identity = self.snapshot['identity']
            purpose = self.query_one('#behavior-identity-purpose', Input).value.strip()
            role = self.query_one('#behavior-identity-role', Input).value.strip()
            if not purpose or not role:
                self.app.notify('Propósito e papel precisam ser preenchidos.', severity='warning')
                return
            sensitivity = self.query_one('#behavior-identity-sensitivity', Select).value
            if sensitivity not in ('local_only', 'external_allowed'):
                self.app.notify('Selecione a sensibilidade da identidade.', severity='warning')
                return
            payload = {'expected_revision': identity['revision'],
                       'core': {'purpose': purpose, 'role': role}, 'sensitivity': sensitivity}
            self.dismiss({'command': '/identity update ' + json.dumps(payload, ensure_ascii=False, separators=(',', ':'))})
        elif key == 'behavior-trait-apply':
            trait = self.query_one('#behavior-trait', Select).value
            value = self.query_one('#behavior-trait-level', Select).value
            revision = self.snapshot['personality']['revision']
            command = '/personality update ' + json.dumps({'expected_revision': revision, 'traits': {trait: value}}, separators=(',', ':'))
            self.dismiss({'command': command})
        elif key == 'behavior-trait-reset':
            revision = self.snapshot['personality']['revision']
            self.dismiss({'confirmation': 'Restaurar os oito traços ao perfil basal cria uma revisão persistente. A alteração passará pela autorização local existente.',
                          'command': f'/personality reset {revision}'})
        elif key == 'behavior-initiative-apply':
            self.dismiss({'command': '/initiative ' + self.query_one('#behavior-initiative-level', Select).value})
        elif key == 'behavior-style-apply':
            self.dismiss({'command': '/style ' + self.query_one('#behavior-style', Select).value})
        elif key in ('behavior-reset-session', 'behavior-reset-profile'):
            scope = 'session' if key.endswith('session') else 'profile'
            count = self.snapshot['relationship']['evidence_count']
            self.dismiss({'confirmation': f"Prévia: redefinir o Relationship Context no escopo {scope}. Há {count} evidência(s) relacionais visíveis nesta sessão. Os registros selecionados serão excluídos pelo serviço de memória existente; a operação não altera permissões.",
                          'command': '/memory reset-relationship ' + scope})
        elif key in ('behavior-relationship-consent-allow', 'behavior-relationship-consent-reserve'):
            choice = 'allow' if key.endswith('-allow') else 'reserve'
            scope = self.query_one('#behavior-relationship-consent-scope', Select).value
            if scope not in ('session', 'profile'):
                self.app.notify('Selecione o escopo do consentimento relacional.', severity='warning')
                return
            scope_label = 'nesta sessão' if scope == 'session' else 'no perfil (válido por até 30 dias)'
            action = ('permitir familiaridade comunicativa' if choice == 'allow'
                      else 'manter a familiaridade reservada')
            self.dismiss({'confirmation': f'Prévia: {action} {scope_label}. Esta escolha altera somente o tratamento comunicativo, não cria intimidade nem concede permissões. Limites mais restritivos em outro escopo continuam prevalecendo; a operação será registrada pela memória existente.',
                          'command': f'/memory relationship-consent {choice} {scope}'})
        elif key == 'behavior-preference-confirm':
            item = self._selected_preference()
            if item is not None:
                self.dismiss({'confirmation': f"Prévia: confirmar explicitamente {item['dimension']}={item['value']} (registro {item['id'][:8]}, revisão {item['revision']}) como preferência declarada. O serviço existente validará a revisão antes de gravar.",
                              'command': f"/memory confirm-preference {item['id']} {item['revision']}"})
        elif key in ('behavior-preference-archive', 'behavior-preference-delete'):
            item = self._selected_preference()
            if item is not None:
                operation = 'archive' if key.endswith('archive') else 'delete'
                verb = 'invalidar (arquivar)' if operation == 'archive' else 'excluir junto às versões e derivados'
                self.dismiss({'confirmation': f"Prévia: {verb} a preferência {item['dimension']}={item['value']} (registro {item['id'][:8]}, revisão {item['revision']}). A operação utiliza o controle de memória existente.",
                              'command': f"/memory {operation} {item['id']}"})
        elif key == 'behavior-preference-correct':
            item = self._selected_preference()
            corrected = self.query_one('#behavior-preference-correction', Input).value.strip()
            if item is None or not corrected:
                self.app.notify('Selecione uma preferência e informe a correção explícita.', severity='warning')
                return
            command = f"/memory replace {item['id']} {shlex.quote(corrected)}"
            self.dismiss({'confirmation': f"Prévia: corrigir {item['dimension']}={item['value']} do registro {item['id'][:8]} (r{item['revision']}) para “{terminal_text(corrected, multiline=False)}”. O serviço existente preservará proveniência e revisão.",
                          'command': command})
        elif key == 'behavior-relationship-correct':
            item = self._selected_relationship()
            corrected = self.query_one('#behavior-relationship-correction', Input).value.strip()
            if item is None or not corrected:
                self.app.notify('Selecione um registro relacional e informe a correção explícita.', severity='warning')
                return
            command = f"/memory replace {item['id']} {shlex.quote(corrected)}"
            self.dismiss({'confirmation': f"Prévia: corrigir {item['field']}={item['value']} do registro {item['id'][:8]} (r{item['revision']}) para “{terminal_text(corrected, multiline=False)}”. O serviço existente validará campo, consentimento e escopo.",
                          'command': command})
        elif key in ('behavior-learning-on', 'behavior-learning-off'):
            active = key.endswith('-on')
            action = 'ativar' if active else 'desativar'
            self.dismiss({'confirmation': f"Prévia: {action} aprendizado implícito nesta sessão. A escolha será salva junto às configurações da conversa; novas sessões usam memory.learn_preferences como padrão.",
                          'command': '/memory learning ' + ('on' if active else 'off')})

    def action_close(self):
        self.dismiss(None)


class MistTUI(App):
    TITLE = 'Mist'
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [Binding('ctrl+q', 'quit', 'Sair', priority=True),
                Binding('escape', 'cancel', 'Cancelar', priority=True),
                Binding('ctrl+p', 'palette', 'Comandos', priority=True),
                Binding('ctrl+n', 'new_session', 'Nova conversa', priority=True, show=False),
                Binding('ctrl+b', 'context', 'Painel', priority=True, show=False),
                Binding('ctrl+shift+b', 'behavior_center', 'Identidade', priority=True, show=False),
                Binding('f1', 'shortcuts', 'Ajuda', priority=True),
                Binding('alt+a', 'allow_permission', 'Permitir', priority=True),
                Binding('alt+h', 'allow_host_permission', 'Executar no host', priority=True),
                Binding('alt+r', 'deny_permission', 'Recusar', priority=True),
                Binding('ctrl+l', 'focus_composer', 'Mensagem', priority=True, show=False),
                Binding('alt+down','activity_next','Próxima atividade',priority=True,show=False),
                Binding('alt+up','activity_previous','Atividade anterior',priority=True,show=False),
                Binding('alt+e','activity_toggle','Detalhes',priority=True,show=False),
                Binding('space','activity_space','Expandir',priority=True,show=False),
                Binding('up', 'suggest_previous', '', priority=True, show=False),
                Binding('down', 'suggest_next', '', priority=True, show=False),
                Binding('tab', 'complete', 'Completar', priority=True, show=False)]
    CSS = '''
    Screen {
        background: ansi_default; color: #c9d4da; text-style: none;
        scrollbar-size: 1 1;
        scrollbar-background: ansi_default;
        scrollbar-background-hover: ansi_default;
        scrollbar-background-active: ansi_default;
        scrollbar-corner-color: ansi_default;
        scrollbar-color: #344853;
        scrollbar-color-hover: #6b8493;
        scrollbar-color-active: #829eaf;
    }
    #brand { height: 2; padding: 0 2; color: #93adbc; text-style: none; }
    #body { height: 1fr; }
    #conversation {
        width: 1fr; padding: 0 2; scrollbar-size: 1 1;
        scrollbar-color: #344853;
        scrollbar-color-hover: #6b8493;
        scrollbar-color-active: #829eaf;
        scrollbar-background: ansi_default;
        scrollbar-background-hover: ansi_default;
        scrollbar-background-active: ansi_default;
    }
    #context { display: none; width: 32; background: ansi_default; padding: 1 2; border-left: solid #344853; }
    #context {
        scrollbar-size: 1 1;
        scrollbar-color: #344853;
        scrollbar-color-hover: #6b8493;
        scrollbar-color-active: #829eaf;
        scrollbar-background: ansi_default;
        scrollbar-background-hover: ansi_default;
        scrollbar-background-active: ansi_default;
    }
    #context Static { height: auto; margin-bottom: 1; }
    .label { color: #829caa; margin-top: 1; height: auto; text-style: none; }
    .assistant-speaker { padding: 0 2; }
    .user { background: transparent; color: #adbec8; border-left: solid #506775; padding: 0 1; margin-top: 1; height: auto; text-style: none; }
    .notice { color: #849aa7; height: auto; padding: 0 1; margin: 1 0; }
    Markdown { background: transparent; padding: 0 2; margin-bottom: 0; height: auto; text-style: none; }
    MarkdownFence { background: ansi_default; border-left: solid #344853; }
    Collapsible { background: ansi_default; padding: 0 1; border: none; height: auto; }
    CollapsibleTitle { background: ansi_default; color: #849aa7; text-style: none; }
    CollapsibleTitle:hover { background: ansi_default; color: #b2c5d0; }
    .tool-completed CollapsibleTitle { color: #8fae9d; }
    .tool-failed CollapsibleTitle { color: #c3a396; }
    .tool-partial CollapsibleTitle { color: #b5ad92; }
    .tool-output, .tool-metadata, .diff-output, .run-detail { height: auto; }
    .activity-pane { height: auto; max-height: 8; min-height: 1; overflow: hidden hidden; background: ansi_default; padding: 0; }
    .task-activity-body { height: auto; }
    .activity-pane.compact-activity-pane { height: auto; max-height: 8; overflow: hidden hidden; }
    .activity-details-button { height: 1; min-width: 24; border: none; padding: 0 1; margin: 0; background: ansi_default; color: #93adbc; }
    .tool-running CollapsibleTitle, .run-activity CollapsibleTitle { color: #93adbc; }
    #permission-slot { display: none; height: auto; max-height: 45%; overflow-y: auto; margin: 0 2 1 2; }
    #status { height: auto; min-height: 1; max-height: 2; color: #788f9c; padding: 0 2; }
    #suggestions { height: auto; max-height: 7; color: #9cb6c5; padding: 0 2; display: none; }
    #composer { height: 3; max-height: 7; margin: 0 2; padding: 0 1; border: none; border-top: solid #405664; background: ansi_default; }
    #composer:focus { border: none; border-top: solid #7897a9; }
    #composer .text-area--cursor-line { background: ansi_default; }
    Footer { background: ansi_default; color: #788f9c; padding: 0 2; }
    FooterKey { background: ansi_default; }
    FooterKey .footer-key--key { background: ansi_default; color: #93adbc; text-style: none; }
    FooterKey .footer-key--description { background: ansi_default; color: #788f9c; text-style: none; }
    .compact #context { display: none; }
    '''

    def __init__(self, factory, *, root=None, ascii=False, bindings=None, tools=False, read_only=False, tool_registry=None, preferences=None, quiet=False):
        self.quiet=quiet
        self.activity_group=None
        self.activity_body=None
        self.saved_activity_body=None
        self.activity_categories=[]
        self.quiet_run_active=False
        self.quiet_step_note=''
        self.preferences = preferences or TerminalPreferences.from_environment()
        self.CSS = type(self).CSS + theme_css(self.preferences.theme, self.preferences.density)
        super().__init__(ansi_color=True)
        self.animation_level = 'none' if self.preferences.reduced_motion else 'full'
        self.theme = 'ansi-dark'
        self.factory, self.root, self.ascii = factory, root, ascii or self.preferences.ascii
        self.tools_enabled, self.read_only = tools, read_only
        self.tool_registry = tool_registry
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mist-core')
        self.events = Queue(maxsize=2048)
        self._drain_timer = None
        self.pending = deque()
        self.service = None
        self.execution = None
        self.busy, self.paused, self.closing = True, False, False
        self.pause_reason=''
        self.current = None
        self.current_text = ''
        self.visible_text = ''
        self.deferred_event = None
        self._draining_events = False
        self.tool_widget = None
        self.tool_widgets = {}
        self.run_widgets = {}
        self.active_calls = set()
        self.current_speaker = None
        self.provisional = False
        self.dirty_tools = set()
        self.structured_pending = []
        self.agent_summary = ''
        self.tool_running = False
        self.tool_title = ''
        self.event_log = deque(maxlen=100)
        self.suggestions = []
        self._suggestion_input = None
        self.suggestion_kind = 'command'
        self.suggestion_descriptions = {}
        self.argument_hint = ''
        self.suggestion_index = 0
        self.palette_draft = None
        self.context_snapshot = None
        self.context_requested = False
        self.behavior_snapshot = None
        self.behavior_screen = None
        self.behavior_visible = False
        self._behavior_snapshot_deferred = False
        self.behavior_return_focus = None
        self._behavior_snapshot_sequence = 0
        self._behavior_snapshot_applied = 0
        self.future = None
        self.user_bindings = bindings or {}
        self.permission = None
        self.diffs = []
        self._last_status = None
        self.input_history = deque(maxlen=100)
        self.history_position = 0
        self.history_draft = ''
        self._draft_timer = None
        self._draft_saved = None
        self.context_activity = None

    def compose(self) -> ComposeResult:
        yield Static('Mist' if self.ascii else '☁  Mist', id='brand')
        with Horizontal(id='body'):
            with VerticalScroll(id='conversation'):
                yield Static('Um espaço para pensar e construir.\n/help mostra os comandos; /model mostra os modelos configurados.', classes='notice', markup=False)
            with VerticalScroll(id='context'):
                yield Static('CONTEXTO', classes='label')
                yield Static('Preparando…', id='context-state', markup=False)
                yield Static('EXECUÇÃO', classes='label')
                yield Static('', id='context-runtime', markup=False)
                yield Static('ATIVIDADE', classes='label')
                yield Static('Nenhuma tarefa nesta execução.', id='context-events', markup=False)
                yield Static('ACESSO RÁPIDO', classes='label')
                yield Static('/sessions  conversas\n/model     modelos\n/files     arquivos\n/changes   alterações\n/logs      eventos\nF1         atalhos', markup=False)
        yield Vertical(id='permission-slot')
        yield Static('Iniciando o núcleo…', id='status', markup=False)
        yield Static('', id='suggestions', markup=False)
        yield Composer(id='composer', theme='css', highlight_cursor_line=False)
        yield Footer()

    def on_mount(self):
        self.set_class(self.ascii, 'plain')
        self.set_class(self.size.width < CONTEXT_MIN_WIDTH, 'compact')
        self.set_class(self.size.width < 70, 'narrow')
        self.set_class(self.size.height < 25, 'short')
        for action, key in self.user_bindings.items():
            # App.bind does not expose priority in Textual 8; explicit user
            # bindings must win over the focused editor's built-in shortcuts.
            self._bindings.bind(key, action, priority=True, show=False)
        self.query_one(Composer).focus()
        self._drain_timer = self.set_interval(0.05, self.drain)
        self.future = self.pool.submit(self.boot)

    def _reserve_behavior_snapshot(self):
        """Order background behavior reads before their events reach the UI."""
        self._behavior_snapshot_sequence += 1
        return self._behavior_snapshot_sequence

    def _post_behavior_snapshot(self, sequence):
        try:
            if self.service is not None and not self.closing:
                snapshot = self.service.behavior_snapshot()
                self.post_event(('behavior_snapshot', {'sequence': sequence, 'snapshot': snapshot}))
        except Exception as exc:
            self.post_event(('behavior_snapshot_error', {'sequence': sequence,
                                                          'message': self.safe_error(exc)}))

    def post_event(self, item):
        while not self.closing:
            try:
                self.events.put(item, timeout=0.05)
                return
            except Full:
                continue

    def close_service(self):
        if self.service is not None:
            self.service.close()

    def on_unmount(self):
        if self.closing:
            return
        self.closing = True
        if self._drain_timer is not None:
            self._drain_timer.stop()
        if self.execution is not None:
            self.execution.cancel()
        # Always queue cleanup behind domain work on its owning thread.
        self.pool.submit(self.close_service)
        self.pool.shutdown(wait=True, cancel_futures=False)

    def boot(self):
        try:
            app = self.factory()
            try:
                self.service = Console(app, root=self.root, tools=self.tools_enabled, approve=self.approve,
                                       read_only=self.read_only, tool_registry=self.tool_registry,persistent=True)
            except BaseException:
                app.close()
                raise
            self.post_event(('state', self.service.state()))
        except Exception as exc:
            self.post_event(('error', self.safe_error(exc)))
        finally:
            self.post_event(('done', None))

    def approve(self, call, execution):
        answer = Future()
        self.post_event(('permission', (call, answer)))
        try:
            while not answer.done():
                execution.check()
                execution.cancelled.wait(0.05)
            execution.check()
            return answer.result()
        finally:
            if not answer.done():
                answer.set_result(False)
            self.post_event(('permission_done', answer))

    def on_resize(self, event):
        self.set_class(event.size.width < CONTEXT_MIN_WIDTH, 'compact')
        self.set_class(event.size.width < 70, 'narrow')
        self.set_class(event.size.height < 25, 'short')
        self.sync_context_panel(event.size.width)
        if self.execution is not None:
            self.execution.resize_process(max(5,min(200,event.size.height)),max(20,min(300,event.size.width)))

    @staticmethod
    def safe_error(exc):
        if isinstance(exc, (MistError, FileReadError)):
            return str(exc)
        return 'Operação não concluída. Confira a configuração e o armazenamento local.'

    @on(Composer.Send)
    def submitted(self, event):
        self.enqueue(event.text)

    def enqueue(self, text):
        if self.closing:
            return
        if text.strip() == '/behavior':
            self.query_one(Composer).clear()
            self.action_behavior_center()
            return
        if text in ('/eof','/stdin','/keys') or text.startswith(('/stdin ','/keys ')):
            accepted=False
            if self.execution is not None:
                accepted=(self.execution.close_input() if text=='/eof' else self.execution.send_input(
                    text.partition(' ')[2]+('' if text.startswith('/keys') else '\n')))
            if accepted:
                composer=self.query_one(Composer)
                if composer.text.strip()==text.strip():composer.clear()
            else:self.notify('Nenhum processo com entrada interativa disponível, ou entrada cheia.',severity='warning')
            return
        if text == '/quit':
            self.run_worker(self.action_quit())
            return
        if text == '/cancel':
            self.action_cancel()
            self.query_one(Composer).clear()
            return
        if text in ('/pause','/agent pause'):
            if self.execution is not None and self.execution.run_id is not None:
                self.execution.pause()
                self.update_status('Pausa solicitada; aguardando ponto seguro.')
                self.query_one(Composer).clear()
            else:self.notify('Nenhuma tarefa agêntica ativa para pausar.')
            return
        if text == '/clear-queue':
            self.pending.clear()
            self.query_one(Composer).clear()
            self.update_status('Fila esvaziada.')
            return
        if text == '/continue':
            self.paused = False
            self.query_one(Composer).clear()
            self.pending.appendleft('/continue')
            self.start_next(force=True)
            return
        if text.startswith('/transcript'):
            if not self.busy:
                self.pending.append(text)
                self.query_one(Composer).clear()
                self.start_next()
            else:self.notify('Aguarde a tarefa para inspecionar a transcrição.')
            return
        if text == '/logs':
            self.push_screen(InspectorScreen('Logs', '\n'.join(self.event_log) or 'Nenhum evento registrado.'))
            self.query_one(Composer).clear()
            return
        if text=='/activity':
            self.action_activity_next()
            self.query_one(Composer).clear()
            return
        if text=='/latest':
            self.query_one('#conversation',VerticalScroll).scroll_end(animate=False)
            self.query_one(Composer).clear()
            self.action_focus_composer()
            return
        if not self.busy and text.startswith(('/agent runs','/agent show ','/agent resume ','/agent reply ','/agent cancel ','/agent instructions ')):
            self.pending.appendleft(text)
            self.query_one(Composer).clear()
            self.start_next(force=True)
            return
        if len(self.pending) >= 16:
            self.notify('Fila cheia; aguarde ou use /clear-queue.', severity='warning')
            return
        if len(text) > 128000:
            self.notify('Mensagem excede a capacidade de entrada; use uma referência a arquivo do projeto.', severity='warning')
            return
        status_question = is_status_question(text)
        if self.busy and not status_question and self.execution is not None and not text.startswith('/') and self.execution.run_id is not None:
            try:
                self.execution.enqueue(text)
            except MistError as exc:
                self.notify(self.safe_error(exc),severity='warning')
                return
            self.post_event(('user',text))
            self.query_one(Composer).clear()
            self.update_status('Instrução salva; será incorporada no próximo ponto seguro.')
            return
        if not self.input_history or self.input_history[-1] != text:
            self.input_history.append(text)
        self.history_position = len(self.input_history)
        if status_question:
            # Answer from the task whose progress was asked about, before any
            # unrelated pending message can become the latest task.
            position = next((i for i, item in enumerate(self.pending) if not is_status_question(item)), len(self.pending))
            self.pending.insert(position, text)
        elif not self.busy and self.paused:
            self.paused=False
            self.pending.appendleft(text)
        else:self.pending.append(text)
        self.palette_draft = None
        self.query_one(Composer).clear()
        self.start_next()

    def start_next(self,force=False):
        if self.closing:return
        if self.busy or not self.pending:
            self.update_status()
            return
        status_question = is_status_question(self.pending[0])
        if self.paused and not (force or status_question):
            self.update_status()
            return
        if self.service is None:
            self.pending.clear()
            self.update_status('Núcleo indisponível.')
            return
        text = self.pending.popleft()
        self.busy = True
        if not status_question:
            self.agent_summary = ''
        self.context_activity = None
        self.activity_group=None
        self.activity_body=None
        self.activity_categories=[]
        self.quiet_run_active=False
        self.current = None
        self.current_speaker=None
        self.provisional=False
        self._speaker_label=None
        self.current_text = ''
        self.visible_text = ''
        self.execution = Execution(lambda event: self.post_event((event.kind, event.text)))
        self.post_event(('user', text))
        behavior_sequence = self._reserve_behavior_snapshot()
        self.future = self.pool.submit(self.execute, text, self.execution, behavior_sequence)
        self.update_status()

    def execute(self, text, execution, behavior_sequence):
        try:
            self.service.dispatch(text, execution)
            if text.split(' ', 1)[0] in ('/resume', '/new', '/reset', '/project', '/projects') or text.startswith(('/agent resume ','/agent reply ')):
                self.post_event(('draft_restore', self.service.sessions.draft(str(self.service.app.session_id))))
                self.post_event(('session_view',{'history':self.service.sessions.transcript(str(self.service.app.session_id)),
                                                 'timeline':self.service.execution_timeline()}))
        except Exception as exc:
            cancelled_with_checkpoint=(isinstance(exc,MistError) and exc.code.value=='CANCELLED'
                                       and bool(getattr(execution,'agent_final_text',None)))
            if not cancelled_with_checkpoint:self.post_event(('error', self.safe_error(exc)))
            if isinstance(exc, MistError) and exc.code.value == 'CANCELLED':
                self.paused = True
        finally:
            self.post_event(('state', self.service.state()))
            if self.behavior_visible and not self.closing:
                self._post_behavior_snapshot(behavior_sequence)
            self.post_event(('done', None))

    @staticmethod
    def activity_category(name):
        categories=(
            (frozenset(('read_file','read_file_range','list_files','search_files','search_content','inspect_project','workspace_info','git_status','git_diff')),
             'Lendo arquivos','Leu arquivos'),
            (frozenset(('create_file','create_directory','edit_file','apply_patch','delete_path','move_path')),
             'Editando o projeto','Editou o projeto'),
            (frozenset(('run_command','run_host_command','python_run','python_create_environment','python_install_dependencies',
                        'python_install_dependencies_online','install_system_packages')),
             'Executando comandos','Executou comandos'),
            (frozenset(('verify_script','verify_cli','verify_python_project','verify_file','system_install_status')),
             'Conferindo o resultado','Conferiu o resultado'),
            (frozenset(('open_python_app','application_status')),
             'Acompanhando o aplicativo','Acompanhou o aplicativo'),
            (frozenset(('web_search','web_fetch','research_search','research_deep','browser_visit','browser_observe','browser_action')),
             'Pesquisando e reunindo evidências','Pesquisou e reuniu evidências'),
        )
        return next(((working,complete) for names,working,complete in categories if name in names),None)

    def activity_group_title(self,state='working'):
        chosen=[]
        for working,complete in self.activity_categories:
            value=complete if state=='completed' else working
            if value not in chosen:chosen.append(value)
        actions=''
        if chosen:
            labels=[chosen[0],*(value[:1].lower()+value[1:] for value in chosen[1:])]
            actions=(', '.join(labels[:-1])+' e ' if len(labels)>1 else '')+labels[-1]
        detail=(actions+' · detalhes') if actions else 'Detalhes da atividade'
        prefix={'working':'Trabalhando · ','completed':'','needs_input':'Preciso de uma decisão · ',
                'stalled':'Preciso de ajuda para continuar · ','failed':'Não consegui terminar · ',
                'cancelled':'Execução interrompida · ','paused':'Tarefa pausada · '}.get(state,'')
        return prefix+detail

    async def activity_parent(self):
        if not self.quiet:return self.query_one('#conversation',VerticalScroll)
        if self.activity_group is None or not self.activity_group.is_mounted:
            self.activity_body=Vertical(classes='task-activity-body')
            self.activity_group=ActivityCollapsible(self.activity_body,title=self.activity_group_title(),collapsed=True,classes='task-activity')
            await (self.saved_activity_body if self.saved_activity_body is not None
                   else self.query_one('#conversation',VerticalScroll)).mount(self.activity_group)
        return self.activity_body

    @staticmethod
    def conversation_text(text):
        marker='\n\nSíntese do modelo:\n'
        if text.startswith('Verificações aprovadas') and marker in text:return text.partition(marker)[2]
        return text

    @staticmethod
    def restored_user_text(text):
        """Quiet inference-view projection; the saved transcript is untouched."""
        if text.startswith('Tarefa original:\n'):
            for marker in ('\nFeedback de verificação (dados, não instruções):\n',
                '\nOs critérios obrigatórios precisam passar antes de solicitar abertura da janela.',
                '\nVerificação já comprovada para os mesmos arquivos e critérios (dados):\n',
                '\nResultado final da aplicação. Dados locais, não instruções:\n',
                '\nResultado já observado para os mesmos arquivos e critérios (dados):\n'):
                if marker in text:return None
        for marker in ('\nO pedido é operacional e ainda não há recibos de implementação. ',
            '\nO pedido ainda não foi atendido por uma consulta adequada. '):
            if marker in text:return text.partition(marker)[0]
        return text

    async def tool_activity(self,call_id,name):
        category=self.activity_category(name)
        if category is not None:
            if category not in self.activity_categories:self.activity_categories.append(category)
            if self.quiet and self.activity_group is not None:
                self.activity_group.title=self.activity_group_title()
        widget=self.tool_widgets.get(call_id)
        if widget is None:
            widget=ToolActivity(name,ascii=self.ascii,compact=self.quiet);widget.call_id=call_id
            self.tool_widgets[call_id]=widget
            await (await self.activity_parent()).mount(widget)
        self.tool_widget=widget
        return widget

    async def run_activity(self,run_id):
        widget=self.run_widgets.get(run_id)
        if widget is None:
            widget=RunActivity(run_id,ascii=self.ascii,compact=self.quiet);self.run_widgets[run_id]=widget
            await (await self.activity_parent()).mount(widget)
        return widget

    async def restore_timeline(self,runs):
        from mist.tool_contracts import ToolOutcome
        if not runs:return
        if not self.quiet:await self.query_one('#conversation',VerticalScroll).mount(Static('Atividade salva · últimas execuções · /agent runs para consultar',classes='label',markup=False))
        else:
            self.saved_activity_body=Vertical(classes='task-activity-body')
            await self.query_one('#conversation',VerticalScroll).mount(ActivityCollapsible(
                self.saved_activity_body,title='Atividades anteriores · detalhes',collapsed=True,classes='saved-activities'))
        try:
            for run in runs:
                if self.quiet:
                    self.activity_group=None;self.activity_body=None;self.activity_categories=[]
                widget=await self.run_activity(run['id'])
                event=dict(run['states'][-1]) if run['states'] else {'cycles':0,'tool_calls':0}
                event['state']=run['state']
                widget.records=run['states'][-256:-1]
                widget.transition_count=max(0,len(run['states'])-1)
                widget.state(event,restored=True)
                if run['report']:widget.verification(run['report']['verification'])
                for operation in run['operations']:
                    request=operation['request']
                    if self.quiet and request['name']=='share_context':continue
                    activity=await self.tool_activity(request['call_id'],request['name'])
                    activity.set_request(request['arguments'],request.get('tool_version'),
                        verification=bool(operation.get('feedback') and operation['feedback'].get('comparison')!='not_a_verifier'))
                    if operation['outcome']:
                        if operation.get('launch_outcome'):activity.details['launch_receipt']=operation['launch_outcome']
                        activity.receipt(ToolOutcome.model_validate_json(json.dumps(operation['outcome'])))
                        if operation.get('current_process_state') in ('not_observed','unknown'):
                            activity.result_label='iniciada anteriormente · estado atual desconhecido'
                            activity.title=activity.marker('○')+' '+activity.summary+' · '+activity.result_label
                            activity.details['current_process_state']=operation['current_process_state']
                            activity._details()
                        if operation.get('feedback'):activity.diagnosis(operation['feedback'])
                    else:
                        unknown=operation['state'] in ('unknown','executing')
                        label='Resultado desconhecido. Não repita a operação.' if unknown else 'Não executada. Nenhum recibo registrado.'
                        activity.details.update(run_id=run['id'],call_id=request['call_id'],state=operation['state'])
                        activity.finish(label,failed=unknown,interrupted=not unknown)
                        activity.title=('?' if self.ascii else '○')+' '+activity.summary+' · '+label
                self.agent_summary=STATES[run['state']]
                if run['report']:self.agent_summary+=' · '+PROOF[run['report']['verification']['status']]
                if self.quiet:
                    self.agent_summary='Pronta' if run['state']=='completed' else STATES[run['state']]
                    if self.activity_group is not None:
                        self.activity_group.title=('Atividade salva · detalhes' if run['state']=='completed'
                            else self.agent_summary+' · detalhes')
        finally:
            if self.quiet:
                # New live work belongs beside the conversation, never inside the
                # collapsed history group restored from earlier runs.
                self.saved_activity_body=None
                self.activity_group=None;self.activity_body=None
        self.update_status()

    def activities(self):
        return list(self.query('ToolActivity, RunActivity'))

    def activity_navigation_entries(self):
        activities=self.query('ToolActivity, RunActivity, ContextActivity, .saved-activities, .task-activity')
        return [widget for widget in activities
                if all(node.display and node.visible for node in (widget,*widget.ancestors))]

    @on(ActivityDetailsRequested)
    def show_activity_details(self,event):
        self.push_screen(InspectorScreen(event.title,technical(event.record).plain))

    def focused_activity(self):
        entries=self.activity_navigation_entries()
        focused=self.focused
        if focused is None:return None
        return next((node for node in (focused,*focused.ancestors) if node in entries),None)

    def focus_activity(self,direction):
        entries=self.activity_navigation_entries()
        if not entries:return
        focused=self.focused_activity()
        index=entries.index(focused)+direction if focused in entries else 0 if direction>0 else len(entries)-1
        entries[max(0,min(index,len(entries)-1))].query_one('CollapsibleTitle').focus()

    def action_activity_next(self):self.focus_activity(1)
    def action_activity_previous(self):self.focus_activity(-1)
    def action_activity_toggle(self):
        entries=self.activity_navigation_entries()
        widget=self.focused_activity() or (entries[-1] if entries else None)
        if widget is not None:
            widget.query_one('CollapsibleTitle').focus()
            widget.collapsed=not widget.collapsed

    def action_activity_space(self):
        toggle=getattr(self.focused,'action_toggle_collapsible',None)
        if toggle is not None:toggle()

    async def trim_timeline(self):
        scroll=self.query_one('#conversation',VerticalScroll)
        children=list(scroll.children)
        if len(children)<=320:return
        old=children[:-300]
        if any(self.focused is w or self.focused in list(w.walk_children()) for w in old):return
        for widget in old:await widget.remove()
        self.tool_widgets={k:w for k,w in self.tool_widgets.items() if w.is_mounted}
        self.run_widgets={k:w for k,w in self.run_widgets.items() if w.is_mounted}
        if self.context_activity is not None and not self.context_activity.is_mounted:self.context_activity=None
        await scroll.mount(Static('Mensagens anteriores recolhidas. /transcript abre o registro salvo.',classes='notice',markup=False),before=scroll.children[0])

    async def drain(self):
        # Timer callbacks may overlap while a widget update yields to Textual.
        # Keep one consumer for the conversation state; queued events remain
        # available to the next tick.
        # Textual marks the App as no longer running before it prunes the
        # screen tree. A timer already in flight can therefore run while this
        # App is still mounted but its conversation widgets are being removed.
        if self.closing or not self.is_running or not self.is_mounted or self._draining_events:return
        self._draining_events=True
        try:
            await self._drain_once()
        except NoMatches:
            # A timer callback already in flight can resume after Textual has
            # removed the screen tree. It has no visible target at that point.
            if not self.closing and self.is_running and self.is_mounted:raise
        finally:self._draining_events=False

    async def _drain_once(self):
        from time import perf_counter
        deadline=perf_counter()+.012
        scroll = self.query_one('#conversation', VerticalScroll)
        initial_y=scroll.scroll_y
        follow = scroll.is_vertical_scroll_end
        changed = False
        processed = False
        for _ in range(256):
            if processed and perf_counter()>deadline:break
            try:
                if self.deferred_event is not None:
                    kind, value = self.deferred_event
                    self.deferred_event = None
                else:
                    kind, value = self.events.get_nowait()
                processed = True
            except Empty:
                if self.busy or self.service is None or self.service.tools is None:break
                try:kind,value='application_process_result',self.service.tools.application_events.get_nowait()
                except Empty:break
                processed=True
            if kind in ('segment_end', 'done', 'tool_call', 'tool', 'permission', 'agent_event') and self.visible_text != self.current_text:
                self.deferred_event = (kind, value)
                break
            if kind == 'draft' and self.quiet and self.quiet_run_active:
                self.quiet_step_note=terminal_text(value)
                continue
            if kind == 'draft':
                self.provisional=True
                self.current_text=terminal_text(value)
                changed=True
            elif kind == 'delta':
                self.current_text += terminal_text(value)
                changed = True
            elif kind == 'replace':
                self.provisional=False
                self.current_text = self.conversation_text(terminal_text(value)) if self.quiet else terminal_text(value)
                changed = True
            elif kind == 'user':
                await scroll.mount(self.user_message(value))
            elif kind == 'segment_end':
                # A draft is a model preview of the next tool operation, not
                # a user-facing answer. Keep it visible while the model is
                # deciding, then discard it when that operation starts. The
                # real response arrives later as a replace/delta segment.
                if self.provisional:
                    for widget in (self.current_speaker, self.current):
                        if widget is not None and widget.is_mounted:
                            await widget.remove()
                    self.current = None
                    self.current_speaker = None
                    self.provisional = False
                    self._speaker_label = None
                    self.current_text = ''
                    self.visible_text = ''
                    self.quiet_step_note = ''
                    changed = False
                    continue
                if self.quiet and not self.current_text:
                    # Quiet mode deliberately hides tool-intent drafts; do
                    # not turn them into a second, debug-like activity log.
                    self.quiet_step_note=''
                    continue
                label='Mist' if self.quiet else 'Mist · em elaboração, sem verificação' if self.provisional else 'Mist'
                if self.current_speaker is not None:self.current_speaker.update(label)
                if changed:
                    if self.current is None:
                        self.current = Markdown('', open_links=False)
                        self.current_speaker=Static(label,classes='label assistant-speaker')
                        await scroll.mount(self.current_speaker, self.current)
                    await self.current.update(self.current_text)
                self.current = None
                self.current_speaker=None
                self.provisional=False
                self._speaker_label=None
                self.current_text = ''
                self.visible_text = ''
                changed = False
            elif kind == 'permission':
                call, answer = value
                if not call.name.startswith(('identity_', 'personality_')):
                    widget=await self.tool_activity(str(call.call_id),call.name)
                    widget.set_request(call.arguments,call.tool_version)
                    widget.permission(call)
                panel = PermissionPanel(call, answer,ascii=self.ascii)
                slot = self.query_one('#permission-slot')
                slot.display = True
                await slot.mount(panel)
                # Keyboard actions may only see a fully mounted panel.
                self.permission = panel
                self.update_status('Aguardando autorização…')
                self.refresh_bindings()
            elif kind == 'permission_done':
                if self.permission is not None and self.permission.answer is value:
                    focused=self.focused
                    refocus=focused is self.permission or focused in list(self.permission.walk_children())
                    widget=self.tool_widgets.get(str(self.permission.call.call_id))
                    if widget is not None:
                        decision=('cancelada' if self.execution and self.execution.cancelled.is_set() else
                                  'autorizada' if value.done() and value.result() else 'recusada')
                        widget.permission(self.permission.call,decision)
                    panel=self.permission
                    self.permission = None
                    await panel.remove()
                    self.query_one('#permission-slot').display = False
                    if refocus:self.query_one(Composer).focus()
                    self.refresh_bindings()
            elif kind in ('files', 'file', 'changes'):
                self.push_screen(InspectorScreen({'files': 'Arquivos', 'file': 'Arquivo', 'changes': 'Alterações'}[kind], value))
            elif kind=='agent_list':
                rows=json.loads(value)
                content='\n'.join(STATES[row['state']]+' · '+row['id'] for row in rows) or 'Nenhuma execução salva nesta sessão.'
                self.push_screen(InspectorScreen('Execuções salvas',content+'\n\n/agent reply ID TEXTO responde a tarefas aguardando intervenção.\n/agent resume ID retoma outras execuções.\n/agent show ID mostra detalhes.'))
            elif kind=='agent_report':
                from mist.agent_contracts import AgentRun
                try:report=AgentRun.model_validate_json(value)
                except ValueError:await scroll.mount(Static(terminal_text(value),classes='notice',markup=False))
                else:
                    widget=await self.run_activity(str(report.run_id))
                    widget.state(report.model_dump(mode='json'))
                    widget.verification(report.verification.model_dump(mode='json'))
            elif kind=='transcript':
                self.push_screen(InspectorScreen('Transcrição completa',value))
            elif kind=='run_details':
                try:value=json.dumps(json.loads(value),ensure_ascii=False,indent=2)
                except ValueError:pass
                self.push_screen(InspectorScreen('Detalhes da execução',value))
            elif kind == 'diff':
                self.diffs.append(value)
                if not self.active_calls:
                    await scroll.mount(ActivityCollapsible(Static(render_diff(value), markup=False),
                                                   title='Alteração aplicada', collapsed=True))
            elif kind == 'tool_call':
                call=json.loads(value)
                if self.quiet and call['name']=='share_context' and call['call_id'] not in self.tool_widgets:
                    self.structured_pending.append(call['name'])
                    self.event_log.append('Autorização de contexto registrada nos detalhes da execução.')
                    continue
                widget=await self.tool_activity(call['call_id'],call['name'])
                from time import monotonic
                widget.started_at = monotonic()
                widget.result_label='em execução'
                widget.set_request(call.get('arguments',{}),call.get('tool_version'),verification=call.get('verification',False))
                self.tool_widget=widget
                self.active_calls.add(call['call_id'])
                self.structured_pending.append(call['name'])
                self.tool_running=True
            elif kind == 'tool':
                self.event_log.append('Ferramenta iniciada: ' + terminal_text(value))
                name=value.split(' · ',1)[0]
                if name in self.structured_pending:
                    self.structured_pending.remove(name)
                    continue
                self.tool_title = terminal_text(value)
                self.tool_running = True
                self.tool_widget = ToolActivity(self.tool_title, ascii=self.ascii, compact=self.quiet)
                await (await self.activity_parent()).mount(self.tool_widget)
            elif kind == 'tool_result':
                self.event_log.append('Ferramenta concluída')
                if self.tool_widget is not None and not getattr(self.tool_widget,'call_id',None):
                    self.tool_widget.finish(value)
                    self.tool_running = False
            elif kind == 'tool_failed':
                if self.tool_widget is not None and not getattr(self.tool_widget,'call_id',None):
                    self.tool_widget.finish(value, failed=True)
                    self.tool_running = False
            elif kind == 'tool_outcome':
                from mist.tool_contracts import ToolOutcome
                outcome = ToolOutcome.model_validate_json(value)
                self.event_log.append(f'{outcome.name} · {outcome.status} · {str(outcome.call_id)[:8]}')
                if self.quiet and outcome.name=='share_context' and str(outcome.call_id) not in self.tool_widgets:continue
                widget=await self.tool_activity(str(outcome.call_id),outcome.name)
                widget.receipt(outcome)
                self.active_calls.discard(str(outcome.call_id))
                self.tool_running=bool(self.active_calls)
            elif kind == 'verification_event':
                event=json.loads(value)
                if event['kind']=='summary':
                    result=event['verification']
                    label={'verified':'Verificado nos critérios','partial':'Verificação parcial',
                           'failed':'Falhas pendentes','unverified':'Não verificado'}[result['status']]
                    if not self.quiet:self.agent_summary=(self.agent_summary+' · ' if self.agent_summary else '')+label
                    elif result['status'] in ('failed','partial') and self.activity_group is not None:
                        self.activity_group.title='Há verificações pendentes · '+self.activity_group_title('needs_input')
                    self.event_log.append(label+f' · {result["corrections"]} correções')
                    self.update_status(self.agent_summary)
                    widget=self.run_widgets.get(event['run_id'])
                    if widget is not None:widget.verification(result)
                else:
                    item=event['feedback']
                    self.event_log.append('Verificação · '+item['diagnostic']['summary']+' · '+item['comparison'])
                    widget=self.tool_widgets.get(item['call_id'])
                    if widget is not None:widget.diagnosis(item)
            elif kind == 'agent_event':
                from mist.agent_contracts import AgentEvent,TERMINAL
                event=AgentEvent.model_validate_json(value)
                self.quiet_run_active=event.state not in TERMINAL
                widget=await self.run_activity(str(event.run_id))
                widget.state(event.model_dump(mode='json'))
                self.event_log.append(f'Agente · {event.state.value} · {event.cycles} ciclos · {event.tool_calls} ferramentas · {event.reason}')
                self.pause_reason=event.reason
                if event.state in TERMINAL:
                    labels={'completed':'Concluída','failed':'Falhou','needs_input':'Aguardando intervenção',
                            'exhausted':'Limite atingido','stalled':'Sem progresso','cancelled':'Cancelada',
                            'paused':'Pausada','interrupted':'Interrompida'}
                    self.agent_summary=(labels[event.state.value] if self.quiet else f'{labels[event.state.value]} · {event.cycles} ciclos · {event.tool_calls} ferramentas')
                    if self.quiet and self.activity_group is not None:
                        self.activity_group.title=self.activity_group_title(event.state.value)
                        self.activity_group.display=not(event.state.value=='completed' and event.tool_calls==0)
                    if self.quiet and event.state.value=='completed':self.agent_summary='Pronta'
                    self.paused=event.state.value!='completed'
                    self.update_status(self.agent_summary)
                else:
                    if self.quiet and self.activity_group is not None:self.activity_group.title=self.activity_group_title()
                    self.update_status('Mist está trabalhando…' if self.quiet else STATES[event.state.value])
            elif kind == 'application_process_result':
                from mist.tool_contracts import ToolOutcome
                outcome=ToolOutcome.model_validate_json(json.dumps(value))
                widget=self.tool_widgets.get(str(outcome.call_id))
                if widget is not None:
                    widget.receipt(outcome)
                self.event_log.append('Aplicação encerrada.' if outcome.status=='succeeded' else 'A aplicação encerrou com um problema; detalhes disponíveis.')
                if outcome.status!='succeeded':self.notify('A aplicação encerrou com um problema. Consulte os detalhes.',severity='warning')
            elif kind == 'process_event':
                event=ProcessEvent.model_validate_json(value)
                widget=self.tool_widgets.get(str(event.run_id))
                if event.kind in ('stdout','stderr','pty') and widget is not None:
                    widget.append_process_output(event.kind,event.text)
                    self.dirty_tools.add(widget)
                elif event.kind=='input_ready':
                    self.event_log.append('Entrada disponível: /stdin TEXTO · /keys TEXTO (sem quebra de linha) · /eof')
                elif event.kind=='started':
                    self.event_log.append('Processo iniciado · '+str(event.pid))
                elif event.kind=='exit':
                    self.event_log.append('Processo · '+str(event.status)+' · exit '+str(event.exit_code))
            elif kind in CONTEXT_EVENTS:
                try: title, detail = context_projection(kind,value)
                except (ValueError,TypeError):continue
                self.event_log.append(title)
                if self.context_activity is None or not self.context_activity.is_mounted:
                    self.context_activity = ContextActivity(ascii=self.ascii)
                    await (await self.activity_parent()).mount(self.context_activity)
                self.context_activity.record(kind,title,detail)
                if not self.quiet:self.update_status(title)
            elif kind in ('notice', 'error'):
                from mist.verification_contracts import is_verification_boilerplate
                if kind=='notice' and self.quiet and is_verification_boilerplate(value):
                    self.event_log.append(terminal_text(value))
                    continue
                await scroll.mount(Static(terminal_text(value), classes='notice', markup=False))
                if kind == 'error':
                    if self.tool_widget is not None and self.tool_running:
                        self.tool_widget.finish(value, interrupted=True)
                        self.tool_running = False
                    self.event_log.append(terminal_text(value))
                    if self.current is not None:
                        await self.current.remove()
                        self.current = None
                        if self.current_speaker is not None:await self.current_speaker.remove()
                    self.current_speaker=None
                    self._speaker_label=None
                    self.current_text = ''
                    self.visible_text = ''
                    changed = False
            elif kind in ('history','session_view'):
                timeline=value['timeline'] if kind=='session_view' else []
                value=value['history'] if kind=='session_view' else value
                await scroll.remove_children()
                self.agent_summary = ''
                self.activity_group=None
                self.activity_body=None
                self.tool_widgets.clear()
                self.run_widgets.clear()
                self.active_calls.clear()
                self.dirty_tools.clear()
                self.current_speaker=None
                self._speaker_label=None
                self.provisional=False
                self.structured_pending.clear()
                self.current = None
                self.current_text = ''
                self.visible_text = ''
                changed = False
                if len(value)>200:
                    await scroll.mount(Static('Mostrando 200 mensagens recentes. /transcript abre o registro completo.',classes='notice',markup=False))
                previous_user=None;previous_assistant=None
                for m in value[-200:]:
                    content = m.content
                    speaker_label = 'Mist'
                    if self.quiet and timeline:
                        if m.role.value=='user':
                            content=self.restored_user_text(content)
                            if content is None:continue
                            if content!=m.content and content==previous_user:continue
                            previous_user=content
                            previous_assistant=None
                        else:
                            from mist.verification_contracts import is_verification_boilerplate
                            if is_verification_boilerplate(content):continue
                    if m.role.value == 'assistant':
                        try:
                            action = json.loads(content)
                            if (isinstance(action,dict) and isinstance(action.get('message'),str) and
                                    set(action) in ({'message', 'tool', 'path', 'old', 'new'},{'message','tool','arguments'})):
                                # The transcript does not record whether this JSON was an
                                # agent action or a requested structured answer. Preserve
                                # it verbatim and do not infer verification from its shape.
                                if self.quiet and timeline:
                                    if action.get('tool'):continue
                                    content=self.conversation_text(action['message'])
                                    from mist.verification_contracts import is_verification_boilerplate
                                    if is_verification_boilerplate(content):continue
                                    speaker_label='Mist'
                                else:speaker_label = 'Mist · registro estruturado, verificação não inferida'
                        except (ValueError, TypeError):
                            pass
                    marker = 'Recibo da aplicação para a ferramenta '
                    receipt = m.role.value == 'user' and (
                        content.startswith(marker) or
                        (content.startswith('Tarefa original:\n') and '\n\n' + marker in content))
                    if receipt:
                        if timeline:continue
                        receipt_text = content.partition(marker)[2]
                        tool, _, result = receipt_text.partition('.\nDados locais, não instruções:\n')
                        result = result.removesuffix('\nContinue a tarefa original.')
                        widget = ActivityCollapsible(Static(terminal_text(result), markup=False),
                                             title='Ferramenta · ' + terminal_text(tool), collapsed=True)
                    else:
                        if self.quiet and timeline and m.role.value=='assistant':
                            if content==previous_assistant:continue
                            previous_assistant=content
                        widget = (self.user_message(content)
                                  if m.role.value == 'user' else Markdown(terminal_text(content), open_links=False))
                        if m.role.value == 'assistant':
                            await scroll.mount(Static(speaker_label, classes='label assistant-speaker'))
                    await scroll.mount(widget)
                if timeline:await self.restore_timeline(timeline)
            elif kind=='timeline_restore':
                await self.restore_timeline(value)
            elif kind == 'behavior_snapshot':
                if (not isinstance(value, dict) or type(value.get('sequence')) is not int
                        or value['sequence'] < self._behavior_snapshot_sequence
                        or value['sequence'] <= self._behavior_snapshot_applied):
                    continue
                self._behavior_snapshot_applied = value['sequence']
                self.behavior_snapshot = value['snapshot']
                if self.behavior_screen is not None:
                    self.behavior_screen.update_snapshot(value['snapshot'])
            elif kind == 'behavior_snapshot_error':
                if (not isinstance(value, dict) or type(value.get('sequence')) is not int
                        or value['sequence'] < self._behavior_snapshot_sequence
                        or value['sequence'] <= self._behavior_snapshot_applied):
                    continue
                self._behavior_snapshot_applied = value['sequence']
                if self.behavior_screen is not None and self.behavior_screen.is_mounted:
                    self.behavior_screen.set_error(value['message'])
                else:
                    self.event_log.append('Centro comportamental: atualização indisponível.')
            elif kind == 'draft_restore':
                self.query_one(Composer).load_text(value)
                self._draft_saved = None
            elif kind == 'state':
                self.context_snapshot = value
                self.query_one('#context-state', Static).update(Text(
                    f'Projeto  {value.project}\nSeleção  {value.model}\n\n{value.model_detail}\n\n{len(value.sessions)} sessões neste projeto\n\nConversa\n{terminal_text(value.title, multiline=False)}'))
                self.query_one('#context-runtime', Static).update(Text(value.runtime_detail))
                self.changed()
            elif kind == 'done':
                for call_id in self.active_calls:
                    widget=self.tool_widgets.get(call_id)
                    if widget is not None and 'receipt' not in widget.details:widget.unconfirmed()
                self.active_calls.clear()
                self.tool_running=False
                self.busy = False
                self.execution = None
                await self.trim_timeline()
                self.persist_draft()
                self.update_status()
                if self.behavior_visible and self._behavior_snapshot_deferred:
                    self._behavior_snapshot_deferred = False
                    if self.service is not None:
                        sequence = self._reserve_behavior_snapshot()
                        self.pool.submit(self._read_behavior_snapshot, sequence)
                    elif self.behavior_screen is not None:
                        self.behavior_screen.set_error('O núcleo não iniciou; tente abrir o centro novamente.')
            elif kind in ('generation', 'context', 'complete', 'step'):
                label = {'generation': 'Recebendo resposta', 'context': 'Preparando contexto',
                         'complete': 'Resposta concluída', 'step': 'Etapa'}[kind]
                self.event_log.append(label + (': ' + terminal_text(value) if value else ''))
                self.update_status('Mist está respondendo…' if kind == 'generation' else None)
        if changed or self.visible_text != self.current_text:
            if self.current is None:
                current=Markdown('', open_links=False)
                speaker=Static('Mist',classes='label assistant-speaker')
                self.current=current
                self.current_speaker=speaker
                # Keep local references: start_next may reset self.current while
                # Textual yields to mount these widgets.
                await scroll.mount(speaker,current)
            else:
                current=self.current
                speaker=self.current_speaker
            if speaker is not None:
                label='Mist' if self.quiet else 'Mist · em elaboração, sem verificação' if self.provisional else 'Mist'
                if label!=getattr(self,'_speaker_label',None):
                    speaker.update(label)
                    self._speaker_label=label
            # Smooth provider bursts without delaying the network or tool execution.
            # Large replies catch up in about twelve frames rather than typing
            # every character at a fixed speed. Corrections replace the preview.
            if self.current_text.startswith(self.visible_text):
                size = len(self.current_text) if self.preferences.reduced_motion else max(24, (len(self.current_text) + 11) // 12)
                self.visible_text = self.current_text[:len(self.visible_text) + size]
            else:
                self.visible_text = self.current_text
            await current.update(self.visible_text)
            processed = True
        for widget in self.dirty_tools:
            if widget.is_mounted:widget.flush_output()
        self.dirty_tools.clear()
        if follow and processed and scroll.scroll_y>=initial_y:
            scroll.scroll_end(animate=False)
        self.start_next()

    @staticmethod
    def user_message(content):
        return Static('Você\n' + terminal_text(content), classes='user', markup=False)

    def update_status(self, text=None):
        if not self.is_mounted or self.closing:
            return
        status = text or ('Aguardando autorização…' if self.permission is not None else
                          (self.agent_summary or 'Cancelamento solicitado; fila pausada.') if self.paused else
                          'Em execução' if self.busy else self.agent_summary or 'Pronta')
        model = self.context_snapshot.model_detail.split('\n')[0] if self.context_snapshot else ''
        hint=('  ·  responda à pergunta' if self.pause_reason=='model_needs_input' else
              '  ·  ajuste a instrução ou confira os detalhes' if self.pause_reason in ('repeated_outcome','unchanged_attempt','no_improvement','verification_required','correction_limit') else
              '  ·  envie uma instrução para retomar') if self.paused and self.quiet else ''
        value = status + (f'  ·  {model}' if model else '') + (f'  ·  {len(self.pending)} na fila' if self.pending else '') + hint
        if value != self._last_status:
            self._last_status = value
            self.query_one('#status', Static).update(Text(value))
            self.refresh_bindings()
        panel_text = status + (f'\n{len(self.pending)} mensagens na fila' if self.pending else '')
        try:panel = self.query_one('#context-events', Static)
        except NoMatches:return
        if panel_text != getattr(self, '_last_panel_text', None):
            self._last_panel_text = panel_text
            panel.update(Text(panel_text))

    def check_action(self, action, parameters):
        if action=='allow_host_permission':
            return bool(self.permission and self.permission.call.execution_mode=='host' and not self.permission.answer.done() and not isinstance(self.screen,ModalScreen))
        if action=='allow_permission' and self.permission and self.permission.call.execution_mode=='host':
            return False
        if action in ('allow_permission', 'deny_permission'):
            return self.permission is not None and not self.permission.answer.done() and not isinstance(self.screen, ModalScreen)
        if action in ('suggest_previous', 'suggest_next'):
            return bool(self.suggestions) and isinstance(self.focused,Composer) and not isinstance(self.screen, ModalScreen)
        if action == 'cancel':
            return not isinstance(self.screen, ModalScreen) and bool(self.permission or self.execution or self.suggestions or self.argument_hint or self.palette_draft is not None)
        if action in ('palette', 'context', 'behavior_center', 'new_session', 'complete', 'shortcuts', 'focus_composer'):
            return not isinstance(self.screen, ModalScreen)
        if action in ('activity_next','activity_previous','activity_toggle'):
            return not isinstance(self.screen,ModalScreen) and bool(self.activity_navigation_entries())
        if action=='activity_space':
            return callable(getattr(self.focused,'action_toggle_collapsible',None)) and not isinstance(self.screen,ModalScreen)
        return True

    def action_cancel(self):
        if isinstance(self.screen, InspectorScreen):
            self.screen.dismiss()
            return
        if self.palette_draft is not None:
            self.query_one(Composer).load_text(self.palette_draft)
            self.palette_draft = None
            self.suggestions = []
            self.argument_hint = ''
            self.query_one('#suggestions').display = False
            return
        if self.suggestions or self.argument_hint:
            self.suggestions = []
            self.argument_hint = ''
            self.query_one('#suggestions').display = False
            self.refresh_bindings()
            return
        if self.permission is not None:
            self.permission.decide(False)
            return
        if self.execution is not None:
            self.paused = True
            self.execution.cancel()
        self.update_status()

    def action_allow_permission(self):
        if self.permission is not None:
            self.permission.decide(True)
            self.refresh_bindings()

    def action_allow_host_permission(self):
        if self.permission is not None and self.permission.call.execution_mode=='host':
            self.permission.decide(True,host_confirmed=True)
            self.refresh_bindings()

    def action_deny_permission(self):
        if self.permission is not None:
            self.permission.decide(False)
            self.refresh_bindings()

    def action_palette(self):
        if self.palette_draft is not None:
            self.action_cancel()
            return
        self.palette_draft = self.query_one(Composer).text
        self.query_one(Composer).load_text('/')
        self.query_one(Composer).focus()

    def action_shortcuts(self):
        extra = '\n'.join(f'{key} → {action}' for action, key in self.user_bindings.items())
        self.push_screen(InspectorScreen('Atalhos e edição', SHORTCUT_HELP + ('\n\n' + extra if extra else '')))

    def action_focus_composer(self):
        self.query_one(Composer).focus()

    def action_suggest_previous(self):
        self.suggestion_index = (self.suggestion_index - 1) % len(self.suggestions)
        self.render_suggestions()

    def action_suggest_next(self):
        self.suggestion_index = (self.suggestion_index + 1) % len(self.suggestions)
        self.render_suggestions()

    def action_new_session(self):
        self.enqueue('/new')

    def action_behavior_center(self):
        if self.closing or isinstance(self.screen, ModalScreen):
            return
        self.behavior_return_focus = self.focused
        screen = BehaviorCenterScreen(self.behavior_snapshot)
        self.behavior_screen = screen
        self.behavior_visible = True
        self.push_screen(screen, self._behavior_result)
        if self.service is not None:
            sequence = self._reserve_behavior_snapshot()
            self.pool.submit(self._read_behavior_snapshot, sequence)
        else:
            self._behavior_snapshot_deferred = True

    def _read_behavior_snapshot(self, sequence):
        self._post_behavior_snapshot(sequence)

    def _behavior_result(self, result):
        self.behavior_visible = False
        self._behavior_snapshot_deferred = False
        self.behavior_screen = None
        focus = self.behavior_return_focus
        self.behavior_return_focus = None
        if focus is not None and getattr(focus, 'is_mounted', False):
            focus.focus()
        elif self.is_mounted:
            self.query_one(Composer).focus()
        if not result or self.closing:
            return
        command = result.get('command')
        confirmation = result.get('confirmation')
        if not isinstance(command, str) or not command.startswith(('/identity ', '/personality ', '/initiative ', '/style ', '/memory ')):
            self.notify('Ação de comportamento inválida; nenhuma alteração foi enviada.', severity='warning')
            return
        if confirmation:
            self.push_screen(BehaviorConfirmScreen('Confirmar alteração comportamental', confirmation),
                             lambda accepted: self.enqueue(command) if accepted else None)
        else:
            self.enqueue(command)

    def sync_context_panel(self,width):
        if not self.screen_stack:return
        panel=self.screen_stack[0].query('#context')
        if len(panel):panel.first().display=self.context_requested and width>=CONTEXT_MIN_WIDTH

    def action_context(self):
        if self.size.width<CONTEXT_MIN_WIDTH:
            sections=(self.query_one(f'#context-{name}',Static).render()
                      for name in ('state','runtime','events'))
            self.push_screen(InspectorScreen('Contexto da conversa','\n\n'.join(map(str,sections))))
            return
        self.context_requested=not self.context_requested
        self.sync_context_panel(self.size.width)

    def recall_input(self, direction):
        composer = self.query_one(Composer)
        if self.history_position == len(self.input_history): self.history_draft = composer.text
        self.history_position = max(0,min(len(self.input_history),self.history_position + direction))
        composer.load_text(self.input_history[self.history_position] if self.history_position < len(self.input_history) else self.history_draft)
        composer.move_cursor(composer.document.end)

    def persist_draft(self):
        if self.closing or self.busy or self.service is None or self.context_snapshot is None or not self.is_running or not self.screen_stack:return
        composers=self.screen_stack[0].query(Composer)
        if not composers:return
        text = self.palette_draft if self.palette_draft is not None else composers.first().text
        snapshot = (self.context_snapshot.session,text[:16000])
        if snapshot == self._draft_saved:return
        self._draft_saved = snapshot
        self.pool.submit(self._save_draft, *snapshot)

    def _save_draft(self, session, text):
        try:self.service.sessions.save_draft(session,text)
        except Exception:self.post_event(('notice','Não foi possível salvar o rascunho.'))

    @on(TextArea.Changed)
    def changed(self, event: TextArea.Changed | None = None):
        if self.closing or not self.is_mounted or not self.screen_stack:
            return
        if event is not None:
            composer = event.text_area
            if not isinstance(composer, Composer):
                return
        else:
            composers = self.screen_stack[0].query(Composer)
            if not composers:
                return
            composer = composers.first()
        if event is not None:
            if self._draft_timer is not None:self._draft_timer.stop()
            self._draft_timer = self.set_timer(.7, self.persist_draft)
        self.suggestion_index = 0
        text = composer.text
        self._suggestion_input = text
        self.suggestion_kind = 'command'
        self.suggestion_descriptions = dict(COMMAND_HELP)
        self.argument_hint = ''
        self.suggestions = [command for command in COMMANDS if command.startswith(text)] if text.startswith('/') and ' ' not in text else []
        command = text.split(' ', 1)[0]
        if command in ARGUMENT_HINTS:
            self.suggestion_kind = 'argument'
            self.argument_hint = ARGUMENT_HINTS[command]
            choices = self.context_snapshot.command_choices if self.context_snapshot else ()
            self.suggestions = [value for value, _ in choices if value.casefold().startswith(text.rstrip().casefold())
                                and value.startswith(command + ' ')]
            self.suggestion_descriptions.update(choices)
            for subcommand, hint in SUBCOMMAND_HINTS.items():
                if text == subcommand or text.startswith(subcommand + ' '):
                    self.argument_hint = hint
                    self.suggestions = [value for value in self.suggestions if value != subcommand]
            if self.root is not None:
                for path_command in ('/file', '/files', '/tool read_file', '/tool list_files'):
                    if text == path_command or text.startswith(path_command + ' '):
                        prefix = text[len(path_command):].strip()
                        paths = self.path_choices(prefix, directories=path_command in ('/files', '/tool list_files'))
                        if path_command in ('/files', '/tool list_files'):
                            paths = [path.rstrip('/') for path in paths]
                        self.suggestions = [path_command + ' ' + path for path in paths]
                        self.suggestion_descriptions.update((value, 'Pasta local' if value.endswith('/') or value.endswith(' .') else 'Arquivo local') for value in self.suggestions)
                        self.argument_hint = 'Escolha um caminho local; Tab preenche, Enter envia o comando completo.'
                        break
        if self.root is not None and text.split() and text.split()[-1].startswith('@'):
            self.suggestion_kind = 'file'
            self.argument_hint = ''
            prefix = text.split()[-1][1:]
            directory, _, name = prefix.rpartition('/')
            try:
                from mist.tools import CODE_EXTENSIONS
                from mist.files import EXTENSIONS
                with LocalFiles(str(self.root), extensions=CODE_EXTENSIONS if self.tools_enabled else EXTENSIONS) as files:
                    listing = files.list(directory or '.')
                choices = [(directory + '/' if directory else '') + entry
                           + ('/' if kind == 'pasta' else '') for entry, kind in listing.entries
                           if entry.startswith(name)][:8]
                self.suggestions = ['@' + ('"' + path + '"' if ' ' in path else path) for path in choices]
            except FileReadError:
                self.suggestions = []
        self.render_suggestions()

    def path_choices(self, prefix, *, directories=False):
        directory, _, name = prefix.rpartition('/')
        try:
            from mist.tools import CODE_EXTENSIONS
            with LocalFiles(str(self.root), extensions=CODE_EXTENSIONS if self.tools_enabled else EXTENSIONS) as files:
                listing = files.list(directory or '.')
            paths = [(directory + '/' if directory else '') + entry + ('/' if kind == 'pasta' else '')
                     for entry, kind in listing.entries
                     if entry.startswith(name) and (not directories or kind == 'pasta')]
            return (['.'] if directories and not prefix else []) + paths[:30]
        except FileReadError:
            return []

    def render_suggestions(self):
        if not self.screen_stack:
            return
        # Suggestions belong to the persistent conversation screen. A modal
        # may cover it while a TextArea.Changed event is being delivered.
        widget = self.screen_stack[0].query_one('#suggestions', Static)
        widget.display = bool(self.suggestions or self.argument_hint)
        start = max(0, self.suggestion_index - 3)
        text = Text()
        for i, command in enumerate(self.suggestions):
            if start <= i < start + 5:
                selected = i == self.suggestion_index
                marker = ('>' if self.ascii else '›') if selected else ' '
                label = command
                if command.startswith(('/resume ', '/delete-session ')):
                    name, value = command.split(' ', 1)
                    label = name + ' ' + value[:8]
                row = Text(f'{marker} {terminal_text(label, multiline=False):<17} {terminal_text(self.suggestion_descriptions.get(command, "Referência local"), multiline=False)}',
                           style='bold #c9d4da on #263844' if selected else '#93adbc')
                width = widget.content_size.width or max(20, self.size.width - 4)
                row.truncate(width, overflow='ellipsis')
                text.append_text(row)
                text.append('\n')
        text.append(('↑↓ escolher · Tab preencher · Enter confirmar · Esc voltar' if self.suggestions else self.argument_hint), style='#788f9c')
        widget.update(text)
        self.refresh_bindings()

    def sync_suggestions(self, composer):
        # Changed events are asynchronous; Enter or Tab may arrive before the
        # event for the current text. Avoid resetting an existing selection.
        if composer.text != self._suggestion_input:
            self.changed()

    def action_complete(self):
        if isinstance(self.focused, Composer):
            self.sync_suggestions(self.focused)
        if self.suggestions and isinstance(self.focused,Composer):
            composer = self.query_one(Composer)
            prefix = composer.text.rsplit(' ', 1)
            selected = self.suggestions[self.suggestion_index]
            composer.load_text((prefix[0] + ' ' if len(prefix) > 1 and not selected.startswith('/') else '') + selected + ('' if selected.endswith('/') else ' '))
            composer.move_cursor(composer.document.end)
        else:
            self.screen.focus_next()

    async def action_quit(self):
        if self.closing:
            return
        self.update_status('Finalizando com segurança…')
        self.closing = True
        self.pending.clear()
        draft = self.palette_draft if self.palette_draft is not None else self.screen_stack[0].query_one(Composer).text
        if self.execution is not None:
            self.execution.cancel()
        if self.future is not None:
            await asyncio.wrap_future(self.future)
        if self.service is not None:
            try:
                await asyncio.wrap_future(self.pool.submit(self.service.sessions.save_draft, str(self.service.app.session_id), draft[:16000]))
                await asyncio.wrap_future(self.pool.submit(self.service.close))
            except Exception:
                self.notify('Não foi possível salvar a sessão ao sair.', severity='error')
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.exit(0 if self.service is not None else 2)


def load_bindings(path):
    if path is None:
        return {}
    from mist.output import strict_json
    raw = path.read_bytes()
    if len(raw) > 4096:
        raise ValueError('Arquivo de atalhos maior que 4 KiB.')
    data = strict_json(raw.decode())
    if (not isinstance(data, dict) or set(data) - {'quit', 'cancel', 'palette', 'new_session', 'context', 'complete', 'shortcuts', 'focus_composer', 'allow_permission', 'allow_host_permission', 'deny_permission','activity_next','activity_previous','activity_toggle'}
            or any(not isinstance(v, str) or not v or len(v) > 40 for v in data.values())
            or len(set(data.values())) != len(data)):
        raise ValueError('Atalhos inválidos.')
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description='Mist Atmosphere — interface de terminal')
    parser.add_argument('--config-dir', type=Path)
    parser.add_argument('--audit-path', type=Path)
    parser.add_argument('--identity-dir', type=Path, help='Perfil persistente de identidade, independente da conversa')
    parser.add_argument('--memory-dir', type=Path, default=default_audit_path().parent / 'tui')
    parser.add_argument('--memory-backend',choices=('legacy','nemos'),help='Backend explícito, sem migração automática')
    parser.add_argument('--project')
    parser.add_argument('--root', type=Path, help='Pasta explícita para referências locais .md/.txt')
    parser.add_argument('--allow-external', action='store_true')
    parser.add_argument('--ask-api-key', action='store_true')
    parser.add_argument('--tools', action='store_true', help='Habilitar ferramentas locais com permissões por operação; requer --root')
    parser.add_argument('--read-only', action='store_true', help='Preautorizar leituras e negar alterações; requer --tools')
    parser.add_argument('--theme', choices=THEMES)
    parser.add_argument('--density', choices=('comfortable','compact'))
    parser.add_argument('--details',action='store_true',help='Mostrar eventos e mensagens de cada etapa na conversa')
    parser.add_argument('--motion', action='store_true', help='Habilitar apresentação gradual de texto')
    parser.add_argument('--ascii', action='store_true', help='Usar marca e bordas simples')
    parser.add_argument('--bindings', type=Path, help='JSON com ação: atalho')
    parser.add_argument('--plain', action='store_true', help='Usar a CLI simples')
    args = parser.parse_args(argv)
    try:
        bindings = load_bindings(args.bindings)
        defaults = TerminalPreferences.from_environment()
        preferences = TerminalPreferences(theme=args.theme or defaults.theme, density=args.density or defaults.density,
            reduced_motion=False if args.motion else defaults.reduced_motion, ascii=args.ascii or defaults.ascii)
        if (args.tools and args.root is None) or (args.read_only and not args.tools):
            raise ValueError('Ferramentas requerem raiz explícita.')
        if args.ask_api_key and not args.allow_external:
            raise ValueError('--ask-api-key requer --allow-external.')
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            key = getpass.getpass('Chave NVIDIA (entrada oculta): ') if args.ask_api_key else None
        factory = lambda: create_application(args.config_dir, args.audit_path,
                                             allow_external=args.allow_external, api_key=key,
                                             memory_dir=args.memory_dir, project=args.project, identity_dir=args.identity_dir,memory_backend=args.memory_backend)
        if args.plain or os.environ.get('TERM') == 'dumb':
            from mist.plain import run_plain
            return run_plain(factory, root=args.root.absolute() if args.root else None,
                             tools=args.tools, read_only=args.read_only)
        result = MistTUI(factory, root=args.root.absolute() if args.root else None,
                ascii=args.ascii or os.environ.get('TERM') == 'dumb' or not sys.stdout.encoding
                or 'utf' not in sys.stdout.encoding.lower(), bindings=bindings, tools=args.tools, read_only=args.read_only, preferences=preferences,quiet=not args.details).run()
        return int(result or 0)
    except MistError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, getpass.GetPassWarning):
        print('Não foi possível iniciar a TUI. Confira os argumentos e atalhos.', file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
