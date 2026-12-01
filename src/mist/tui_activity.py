"""Compact presentation of core receipts. This module never executes operations."""
from collections import deque
import json
from time import monotonic
from mist.terminal_render import diff as render_diff
from rich.text import Text
from textual import on
from textual.containers import VerticalScroll
from textual.message import Message
from textual.widgets import Button,Collapsible, Static
from mist.files import terminal_text

MAX_PROCESS_CHARS = 262144
MAX_TRANSITIONS = 256
MAX_PREVIEW_CHARS = 320
MAX_PREVIEW_LINES = 8

LABELS = {'read_file':'Ler arquivo','list_files':'Listar arquivos','edit_file':'Editar arquivo',
          'workspace_info':'Pasta de trabalho','open_python_app':'Abrir aplicação','application_status':'Estado da aplicação','runtime_status':'Verificar execução',
          'read_file_range':'Ler intervalo de linhas','describe_tool':'Consultar ferramenta',
          'create_file':'Criar arquivo','create_directory':'Criar pasta','delete_path':'Excluir caminho',
          'apply_patch':'Aplicar patch','search_files':'Pesquisar arquivos','search_content':'Pesquisar conteúdo',
          'inspect_project':'Inspecionar projeto','git_status':'Git status','git_diff':'Git diff',
          'run_command':'Executar comando','run_host_command':'Executar no host',
          'verify_script':'Verificar script','verify_cli':'Verificar CLI','verify_file':'Verificar arquivo',
          'verify_python_project':'Executar testes Python','share_context':'Autorizar envio externo',
          'python_interpreters':'Detectar Python','python_environment':'Diagnosticar ambiente Python',
          'python_create_environment':'Criar ambiente Python','python_install_dependencies':'Instalar dependências Python',
          'python_install_dependencies_online':'Baixar dependências Python','install_system_packages':'Instalar pacotes do sistema',
          'system_install_status':'Verificar instalação',
          'python_run':'Executar Python'}
STATES = {'preparing':'Preparando','inferring':'Mist está respondendo','validating':'Validando a próxima ação',
          'executing':'Executando ferramentas','observing':'Conferindo resultados','completed':'Concluída',
          'failed':'Falhou','needs_input':'Aguardando intervenção','exhausted':'Limite atingido',
          'stalled':'Sem progresso','cancelled':'Cancelada','paused':'Pausada','interrupted':'Interrompida'}
PROOF = {'verified':'Verificado nos critérios','partial':'Verificação parcial',
         'failed':'Falhas pendentes','unverified':'Não verificado'}
DIAGNOSES={'syntax_error':'Erro de sintaxe','missing_dependency':'Dependência ausente',
           'test_or_assertion_failure':'Teste ou asserção falhou','behavior_mismatch':'Saída diferente da esperada',
           'command_not_found':'Comando inexistente','permission_denied':'Permissão recusada',
           'timeout':'Tempo esgotado','no_tests':'Nenhum teste executado','stale_inputs':'Arquivos mudaram durante a verificação',
           'test_integrity_changed':'Os testes originais foram alterados','exception':'Exceção no programa',
           'syntax_only':'Sintaxe validada; comportamento não executado'}


def _redact_environment(data):
    """Keep environment names visible without exposing values in UI details."""
    if isinstance(data, dict):
        return {key: ({name: '[oculto]' for name in value}
                      if key == 'env' and isinstance(value, dict)
                      else _redact_environment(value)) for key, value in data.items()}
    if isinstance(data, list):
        return [_redact_environment(item) for item in data]
    return data


def technical(data):
    return Text(terminal_text(json.dumps(_redact_environment(data),ensure_ascii=False,indent=2,default=str)))


class ActivityDetailsRequested(Message):
    def __init__(self,title,record):super().__init__();self.title=title;self.record=record

class ActivityPreview(Static):
    """Bounded preview in the conversation; full content has its own inspector."""
    def update(self,content=''):
        original=content if isinstance(content,Text) else Text(str(content))
        limited=original[:MAX_PREVIEW_CHARS]
        lines=limited.split('\n')
        truncated=len(original)>MAX_PREVIEW_CHARS or len(lines)>MAX_PREVIEW_LINES
        visible=lines[:MAX_PREVIEW_LINES]
        preview=Text('\n').join(visible)
        if truncated:
            hint=Text('… Abra o registro completo para consultar o restante.')
            preview=Text('\n').join([*visible[:MAX_PREVIEW_LINES-1],hint])
        self.preview_text=preview.plain
        self.preview_lines=min(len(visible),MAX_PREVIEW_LINES)
        return super().update(preview)

def activity_text(value,classes,*,compact=False):
    density=' compact-activity-pane' if compact else ''
    return ActivityPreview(value,classes=classes+' activity-pane'+density,markup=False)


class ActivityCollapsible(Collapsible):
    """Expandable secondary content that never steals the chat scroll position."""
    def _watch_collapsed(self,collapsed):
        scroll=None;position=None
        try:
            scroll=self.app.query_one('#conversation',VerticalScroll)
            position=scroll.scroll_y
        except Exception:
            pass
        self._update_collapsed(collapsed)
        self.post_message(self.Collapsed(self) if collapsed else self.Expanded(self))
        if scroll is not None and position is not None:
            def restore():
                if self.is_mounted and scroll.is_mounted:
                    scroll.scroll_to(y=position,animate=False,immediate=True)
            self.call_after_refresh(restore)


class ContextActivity(ActivityCollapsible):
    """Show recent research/browser observations beside the conversation."""
    def __init__(self, *, ascii=False):
        self.records=deque(maxlen=24)
        symbols={'collapsed_symbol':'>','expanded_symbol':'v'} if ascii else {}
        super().__init__(activity_text('', 'context-detail', compact=True),
                         Button('Registro completo',classes='activity-details-button'),
                         title='Pesquisa e navegação',collapsed=True,**symbols)

    def record(self, kind, title, detail):
        self.records.append((title, {'kind':kind, **detail}))
        self.title='Evidência observada' if kind=='research_evidence' else title[:72]
        recent=list(dict.fromkeys(label for label,_ in reversed(self.records)))[:4]
        self.query_one(ActivityPreview).update('\n'.join(reversed(recent)))

    @on(Button.Pressed,'.activity-details-button')
    def open_details(self,event):
        event.stop()
        self.post_message(ActivityDetailsRequested('Pesquisa e navegação',[record for _,record in self.records]))


class ToolActivity(ActivityCollapsible):
    """One row per call ID, from permission through receipt and diagnosis."""
    def __init__(self, operation, *, ascii=False,compact=False):
        self.compact=compact
        self.operation,self.ascii=operation,ascii
        self.kind,_,path=operation.partition(' · ')
        self.started_at = None
        self.observed_seconds = None
        self.summary=LABELS.get(self.kind,self.kind)+(' · '+terminal_text(path,multiline=False) if path else '')
        self.details={};self.process_output='';self.pending_output=False
        self.process_channel=None
        self.output_omitted = 0
        self.verified_tool=False
        self.result_label='em execução'
        symbols={'collapsed_symbol':'>','expanded_symbol':'v'} if ascii else {}
        diff=ActivityCollapsible(activity_text('','diff-output',compact=compact),title='Alteração aplicada',collapsed=True,classes='tool-diff',**symbols)
        diff.display=False
        super().__init__(activity_text('Em execução…','tool-output',compact=compact),
                         diff,
                         Button('Registro completo',classes='activity-details-button',disabled=True),
                         title=self.marker('○')+' '+self.summary+' · em execução',collapsed=True,classes='tool-running',**symbols)

    @on(Button.Pressed,'.activity-details-button')
    def open_details(self,event):
        event.stop()
        self.post_message(ActivityDetailsRequested(self.summary,{**self.details,'process_output':self.process_output}))

    def marker(self,symbol):return {'○':'...','✓':'[ok]','×':'[!]','?':'[?]'}.get(symbol,symbol) if self.ascii else symbol

    def set_request(self,arguments,version=None,*,verification=None):
        if verification is not None:self.verified_tool=verification is True
        self.details.update(arguments=arguments,tool_version=version)
        path=arguments.get('path') or arguments.get('cwd')
        if self.kind in ('run_command','run_host_command','verify_cli') and arguments.get('argv'):
            path=arguments['argv'][0]
        if path:self.summary=LABELS.get(self.kind,self.kind)+' · '+terminal_text(str(path),multiline=False)
        self.title=self.marker('○')+' '+self.summary+' · '+self.result_label
        self._details()

    def permission(self,call,decision='aguardando autorização'):
        self.details['permission']={'capability':call.capability,'effects':call.effects,
                                   'arguments':call.arguments,'preview':call.preview,'decision':decision}
        self.result_label=decision
        self.title=self.marker('?')+' '+self.summary+' · '+decision
        self._details()

    def _details(self):
        # Keep the record, not a JSON projection of it, in the conversation.
        # Serialization happens only when its separate inspector is requested.
        if self.is_mounted:
            self.query_one('.activity-details-button',Button).disabled=not bool(self.details or self.process_output)

    def on_mount(self):self._details()

    def append_process_output(self,kind,text):
        # UI work is coalesced once per frame, even when the provider emits tiny chunks.
        if kind!=self.process_channel:
            if self.process_output and not self.process_output.endswith('\n'):self.process_output+='\n'
            self.process_output+='['+kind+'] '
            self.process_channel=kind
        self.process_output+=text
        if len(self.process_output)>MAX_PROCESS_CHARS:
            self.output_omitted += len(self.process_output)-MAX_PROCESS_CHARS
            self.process_output=self.process_output[-MAX_PROCESS_CHARS:]
        self.pending_output=True

    def flush_output(self):
        if self.pending_output:
            self.query_one('.tool-output',Static).update(Text(terminal_text((f'[{self.output_omitted} caracteres anteriores omitidos da prévia; confira o recibo]\n' if self.output_omitted else '')+self.process_output)))
            self.pending_output=False
            self._details()

    def finish(self,text,*,failed=False,interrupted=False):
        self.pending_output=False
        if 'receipt' not in self.details:
            self.details['output']=text
            self._details()
        self.query_one('.tool-output',Static).update(Text(terminal_text(text)))
        self.remove_class('tool-running','tool-completed','tool-failed')
        self.add_class('tool-failed' if failed or interrupted else 'tool-completed')
        if failed or interrupted:self.result_label='interrompida' if interrupted else 'não concluída'
        elif self.kind=='list_files':
            count=sum(line.startswith(('arquivo: ','pasta: ')) for line in text.splitlines())
            self.result_label=f'{count} encontrados'+(' · lista limitada' if text.endswith('Lista limitada.') else '')
        elif self.kind=='read_file':
            count=len(text.splitlines());self.result_label=f'{count} '+('linha' if count==1 else 'linhas')
        else:self.result_label='concluída'
        self.title=self.marker('×' if failed or interrupted else '✓')+' '+self.summary+' · '+self.result_label

    def receipt(self,outcome):
        if (self.details.get('receipt',{}).get('data') or {}).get('status')=='running':
            self.details['launch_receipt']=self.details['receipt']
        self.details['receipt']=outcome.model_dump(mode='json')
        confirmed_replay=(outcome.error and outcome.error.code=='replay_blocked'
            and outcome.effect_state=='none' and outcome.data and outcome.data.get('existing_operation'))
        if self.started_at is not None:
            self.observed_seconds = max(0,monotonic()-self.started_at)
            self.details['observed_seconds'] = round(self.observed_seconds,3)
        if outcome.diff:
            self.query_one('.tool-diff',Collapsible).display=True
            self.query_one('.diff-output',Static).update(
                Text(terminal_text(outcome.diff)) if self.compact else render_diff(outcome.diff))
        text=(outcome.data or {}).get('text')
        if not isinstance(text,str):
            text=outcome.error.message if outcome.error else 'Resultado disponível no registro completo.'
        self.finish(text,failed=outcome.status!='succeeded' and not confirmed_replay,interrupted=outcome.status=='cancelled')
        data=outcome.data or {}
        process=(data.get('process') or (data if 'exit_code' in data else None)) if self.verified_tool or self.kind in (
            'run_command','run_host_command','open_python_app','python_interpreters','python_environment','python_create_environment','python_install_dependencies','python_run') else None
        if not isinstance(process,dict):process=None
        suffix=[]
        if self.observed_seconds is not None:suffix.append(f'{self.observed_seconds:.1f}s observados')
        if process is not None:
            suffix.append('exit '+str(process.get('exit_code')) if process.get('exit_code') is not None else str(process.get('status','')))
            if process.get('cleanup_complete') is False and process.get('status')!='running':suffix.append('encerramento não confirmado')
        tests=data.get('tests')
        if self.verified_tool and isinstance(tests,dict) and {'run','failed','errors'}<=set(tests):
            suffix.append(f'{tests["run"]} testes · {tests["failed"]} falhas · {tests["errors"]} erros')
        if self.verified_tool and isinstance(data.get('status'),str) and data['status'] in PROOF:
            self.result_label=PROOF[data['status']]
            if data.get('check')=='syntax' and data['status']=='verified':
                self.result_label='Sintaxe validada; comportamento não executado'
        if self.verified_tool and isinstance(data.get('diagnostic'),dict) and data['diagnostic'].get('category') in DIAGNOSES:
            suffix.append(DIAGNOSES[data['diagnostic']['category']])
        if outcome.status=='denied':self.result_label='não executada'+(' · '+outcome.error.message if not self.compact else '')
        elif outcome.status=='indeterminate':self.result_label='efeito aplicado; revisar' if outcome.effect_state=='applied' else 'resultado desconhecido; não repetir'
        marker='✓' if outcome.status=='succeeded' else '×'
        self.title=self.marker(marker)+' '+self.summary+' · '+self.result_label+(' · '+' · '.join(suffix) if suffix else '')
        if self.compact:
            self.title=self.marker('✓' if outcome.status=='succeeded' else '×')+' '+self.summary+' · '+self.result_label
        if outcome.status=='succeeded' and data.get('status')=='running':
            self.result_label='em execução'
            self.title=self.marker('○')+' '+self.summary+' · '+self.result_label
        if confirmed_replay:
            self.result_label='já realizada · sem repetir'
            self.title=self.marker('○')+' '+self.summary+' · '+self.result_label
        self._details()

    def diagnosis(self,feedback):
        self.details['feedback']=feedback
        if feedback['diagnostic']['category']=='process_running':
            self._details();return
        receipt=self.details.get('receipt',{})
        if (receipt.get('error') or {}).get('code')=='replay_blocked' and (receipt.get('data') or {}).get('existing_operation'):
            self._details();return
        original=(self.details.get('receipt',{}).get('data') or {}).get('status')
        effective=feedback.get('verification')
        if self.verified_tool and isinstance(original,str) and original in PROOF and effective in PROOF and effective!=original:
            self.title=self.title.replace(PROOF[original],PROOF[effective],1)
            self.title=self.title.replace(self.marker('✓')+' ',self.marker('?')+' ',1)
            self.remove_class('tool-completed','tool-failed','tool-partial')
            self.add_class('tool-failed' if effective=='failed' else 'tool-partial')
        category=DIAGNOSES.get(feedback['diagnostic']['category'],feedback['diagnostic']['summary'])
        if feedback.get('comparison')=='improved':category='corrigido'
        if self.compact and feedback['diagnostic']['category'] not in DIAGNOSES:category='Consulte os detalhes'
        if category not in self.title and feedback['diagnostic']['category'] not in ('observed_success','tool_result'):
            self.title+=' · '+terminal_text(category,multiline=False)
        elif feedback.get('comparison')=='improved':self.title+=' · corrigido'
        self._details()

    def unconfirmed(self):
        """A stopped dispatcher without a matching receipt proves neither success nor no effect."""
        self.details['receipt_missing']=True
        self.finish('Resultado desconhecido: a tarefa terminou sem um recibo confirmado. Não repita automaticamente.\n'
                    +self.process_output,interrupted=True)
        self.title=self.marker('?')+' '+self.summary+' · resultado desconhecido; não repetir'
        self._details()


class RunActivity(ActivityCollapsible):
    """A single compact run entry; transitions/counters remain expandable."""
    def __init__(self,run_id,*,ascii=False,compact=False):
        self.compact=compact
        self.run_id,self.ascii=run_id,ascii
        self.records=[];self.proof=None;self.latest={}
        self.transition_count=0
        symbols={'collapsed_symbol':'>','expanded_symbol':'v'} if ascii else {}
        super().__init__(activity_text('','run-detail',compact=True),
            Button('Registro completo',classes='activity-details-button'),
            title='Tarefa',collapsed=True,classes='run-activity',**symbols)

    @on(Button.Pressed,'.activity-details-button')
    def open_details(self,event):
        event.stop();self.post_message(ActivityDetailsRequested('Detalhes da tarefa',self.detail_record()))

    def detail_record(self):
        return {'run_id':self.run_id,'state':self.latest,'verification':self.proof,'transitions':self.records[-256:],
            'transitions_truncated':self.transition_count>MAX_TRANSITIONS,'full_record':'/agent show '+self.run_id}

    def state(self,event,*,restored=False,record=True):
        if event['state']=='preparing':self.proof=None
        self.latest=event
        if record:
            self.transition_count+=1
            self.records.append(event)
            del self.records[:-MAX_TRANSITIONS]
        label=STATES.get(event['state'],event['state'])
        if restored and event['state'] in ('preparing','inferring','validating','executing','observing'):
            label='Estado salvo · '+label
        marker='[tarefa]' if self.ascii else '☁'
        cycles,calls=event.get('cycles',0),event.get('tool_calls',0)
        self.title=marker+' '+label+f' · {cycles} '+('ciclo' if cycles==1 else 'ciclos')+f' · {calls} '+('ferramenta' if calls==1 else 'ferramentas')
        if self.proof:self.title+=' · '+PROOF[self.proof['status']]
        if self.compact:self.title=marker+' '+label
        self._update_detail()

    def verification(self,proof):
        self.proof=proof
        # Rebuild from the latest state without adding a duplicate transition.
        self.state(self.latest,record=False)
        self._update_detail()

    def _update_detail(self):
        if self.is_mounted:
            state=STATES.get(self.latest.get('state'),self.latest.get('state',''))
            proof=self.proof.get('text','') if self.proof else ''
            self.query_one('.run-detail',ActivityPreview).update('\n'.join(filter(None,(state,proof))))
