"""Text-only frontend to the same console service; no Textual dependency."""
import sys

from mist.terminal_application import TerminalApplication as Console
from mist.execution import Execution
from mist.files import FileReadError, terminal_text
from mist.errors import MistError
from mist.runtime_contracts import HostApproval, ProcessEvent


def run_plain(factory, *, root=None, tools=False, read_only=False, read=input, write=None, tool_registry=None):
    supplied_writer = write
    write = write or print
    def stream(text):
        if supplied_writer is None:
            sys.stdout.write(terminal_text(text))
            sys.stdout.flush()
        else:
            supplied_writer(terminal_text(text))
    def approve(call, execution):
        write(terminal_text(call.name + ': ' + call.path))
        if getattr(call, 'preview', ''):
            write(terminal_text(call.preview))
        elif call.name == 'edit_file':
            write(terminal_text('Substituir:\n' + call.old + '\nPor:\n' + call.new))
        elif call.name == 'share_context':
            write('Permitir envio externo deste resultado local?')
            write(terminal_text(call.old))
        else:
            write(terminal_text(call.arguments_json))
        if call.execution_mode=='host':
            return HostApproval(call_id=call.call_id) if read('Digite EXECUTAR NO HOST para autorizar: ').strip()=='EXECUTAR NO HOST' else False
        return read('Permitir uma vez? [s/N] ').casefold() == 's'
    app = factory()
    try:
        service = Console(app, root=root, tools=tools, approve=approve, read_only=read_only, tool_registry=tool_registry)
    except BaseException:
        app.close()
        raise
    write('Mist / atmosphere — /help para comandos; /quit para sair.')
    current = ''
    provisional = False
    def observe(event):
        nonlocal current, provisional
        if event.kind == 'delta':
            current += event.text
            stream(event.text)
        elif event.kind in ('draft', 'replace'):
            if event.kind == 'draft' and not provisional and event.text:
                write('Mist · em elaboração, sem verificação:')
                provisional = True
            elif event.kind == 'replace':
                provisional = False
            if event.text.startswith(current):
                stream(event.text[len(current):])
            elif event.text != current:
                write('\n' + terminal_text(event.text))
            current = event.text
        elif event.kind == 'segment_end':
            write('')
            current = ''
            provisional = False
        elif event.kind in ('notice', 'tool', 'tool_result', 'diff', 'files', 'file', 'changes','agent_list','agent_report','run_details'):
            write(terminal_text(event.text))
        elif event.kind=='process_event':
            item=ProcessEvent.model_validate_json(event.text)
            if item.kind in ('stdout','stderr','pty'):stream(item.text)
            elif item.kind=='input_ready':write('Entrada interativa ao vivo: use a TUI (/stdin TEXTO, /eof) ou a API Execution.')
        elif event.kind=='agent_event':
            from mist.agent_contracts import AgentEvent, TERMINAL
            item=AgentEvent.model_validate_json(event.text)
            if item.state in TERMINAL:
                write(f'Tarefa: {item.state.value} · {item.cycles} ciclos · {item.tool_calls} ferramentas · {item.reason}')
        elif event.kind=='verification_event':
            import json
            item=json.loads(event.text)
            if item['kind']=='summary':write(item['verification']['text'])
    try:
        while True:
            try:
                line = read('Você> ').strip()
                if line == '/quit':
                    return 0
                if not line:
                    continue
                current = ''
                provisional = False
                service.dispatch(line, Execution(observe))
                if current:
                    write('')
            except (MistError, FileReadError) as exc:
                write(str(exc))
            except KeyboardInterrupt:
                write('Interação interrompida; a resposta parcial não foi incorporada ao contexto.')
    except EOFError:
        return 0
    finally:
        service.close()
