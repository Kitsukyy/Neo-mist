"""Automation-first CLI over the terminal application, without importing Textual."""
import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

from mist import __version__
from mist.bootstrap import create_application
from mist.errors import MistError
from mist.files import terminal_text, FileReadError
from mist.terminal_application import TerminalApplication, TerminalCommand, TerminalEvent, TerminalResult
from mist.terminal_commands import COMMAND_HELP, command_line


def parser():
    p=argparse.ArgumentParser(prog='mist',description='Mist Atmosphere — comandos e automação',
        epilog='Sem --memory-dir, o perfil é temporário. Sem --interactive, pedidos de autorização são recusados. '
        'stdout contém resultados; stderr contém diagnósticos. A CLI legada aceita --message.')
    p.add_argument('command',choices=COMMAND_HELP,help='; '.join(k+': '+v for k,v in COMMAND_HELP.items()))
    p.add_argument('arguments',nargs='*')
    p.add_argument('--version',action='version',version=__version__)
    p.add_argument('--config-dir',type=Path)
    p.add_argument('--audit-path',type=Path)
    p.add_argument('--identity-dir',type=Path)
    p.add_argument('--memory-dir',type=Path)
    p.add_argument('--memory-backend',choices=('legacy','nemos'))
    p.add_argument('--project')
    p.add_argument('--session',help='Retomar sessão existente; requer --memory-dir')
    p.add_argument('--model',help='Modelo configurado ou auto; não ativa rede')
    p.add_argument('--root',type=Path)
    p.add_argument('--tools',action='store_true')
    p.add_argument('--read-only',action='store_true')
    p.add_argument('--allow-external',action='store_true')
    p.add_argument('--web',action='store_true',help='Habilitar ferramentas web; autorizações continuam por operação')
    p.add_argument('--browser',action='store_true',help='Habilitar ferramentas Chromium; abrir requer autorização')
    p.add_argument('--interactive',action='store_true',help='Permitir perguntas no terminal (stderr)')
    group=p.add_mutually_exclusive_group()
    group.add_argument('--json',action='store_true',help='Um resultado JSON versionado')
    group.add_argument('--ndjson',action='store_true',help='Eventos progressivos JSON, um por linha')
    group.add_argument('--stream',action='store_true',help='Texto progressivo sem decoração')
    p.add_argument('--quiet',action='store_true',help='Omitir avisos de progresso no stderr')
    return p


def main(argv=None):
    p=parser();args=p.parse_intermixed_args(argv)
    def diagnostic(message):print(terminal_text(message),file=sys.stderr,flush=True)
    def emit(row):print(json.dumps(row,ensure_ascii=False,separators=(',',':')),flush=True)
    def failure(code,message,exit_code=2):
        row=TerminalResult(str(uuid4()),'','failed','',error={'code':code,'message':message},exit_code=exit_code).to_dict()
        if args.json:emit(row)
        elif args.ndjson:emit(TerminalEvent(row['request_id'],'',1,'result',row).to_dict())
        diagnostic(code+': '+message)
        return exit_code
    if args.command=='completion':
        words=' '.join(COMMAND_HELP)
        shell=args.arguments[0] if args.arguments else 'bash'
        if shell=='bash':print("complete -W '"+words+"' mist")
        elif shell=='zsh':print("#compdef mist\n_mist_terminal_completion() {\n  _arguments '1:comando:("+words+")' '*:argumento:'\n}\ncompdef _mist_terminal_completion mist")
        else:return failure('INVALID_INPUT','Use completion bash ou zsh.')
        return 0
    if args.command in ('search','research'):
        if not args.tools:return failure('AUTHORIZATION_DENIED','Pesquisa requer --tools --root; cada acesso passa pelo Policy Gate.',3)
        args.web=True
    if args.tools and args.root is None:return failure('INVALID_INPUT','--tools requer --root explícito.')
    if args.read_only and not args.tools:return failure('INVALID_INPUT','--read-only requer --tools.')
    if (args.web or args.browser) and not args.tools:return failure('INVALID_INPUT','--web/--browser requer --tools --root.')
    if args.session and not args.memory_dir:return failure('INVALID_INPUT','--session requer --memory-dir.')
    if args.interactive and not (sys.stdin.isatty() and sys.stderr.isatty()):
        return failure('AUTHORIZATION_DENIED','--interactive requer stdin e stderr ligados a um terminal.',3)
    if args.command=='ask' and (not args.arguments or args.arguments==['-']):
        if sys.stdin.isatty():return failure('INVALID_INPUT','Informe a mensagem ou use stdin com ask -.')
        value=sys.stdin.read(16001)
        if len(value)>16000:return failure('INVALID_INPUT','stdin excede 16000 caracteres.')
        args.arguments=[value]
    try:line=command_line(args.command,args.arguments)
    except ValueError as exc:return failure('INVALID_INPUT',str(exc))
    streamed=False
    result_event=None
    def observe(event):
        nonlocal streamed, result_event
        if event.kind=='result':
            result_event=event
            return
        if args.ndjson:emit(event.to_dict())
        elif args.stream:
            if event.kind=='delta':
                sys.stdout.write(terminal_text(event.data));sys.stdout.flush();streamed=True
            elif event.kind in ('draft','replace'):
                # Corrections cannot erase bytes already in a pipeline. Mark
                # replacement explicitly; NDJSON preserves exact segment state.
                if streamed:sys.stdout.write('\n[resposta atualizada]\n')
                sys.stdout.write(terminal_text(event.data));sys.stdout.flush();streamed=True
            elif event.kind=='segment_end' and streamed:sys.stdout.write('\n');sys.stdout.flush()
        if event.kind=='notice' and args.command in ('ask','search','research','tool') and not args.quiet:diagnostic(event.data)
    def approve(call,execution):
        if not args.interactive:return False
        diagnostic(call.name+': '+getattr(call,'preview','')+'\n'+getattr(call,'arguments_json',''))
        if getattr(call,'execution_mode',None)=='host':
            diagnostic('Digite EXECUTAR NO HOST para autorizar:')
            from mist.runtime_contracts import HostApproval
            return HostApproval(call_id=call.call_id) if sys.stdin.readline().strip()=='EXECUTAR NO HOST' else False
        diagnostic('Autorizar uma vez? [s/N]')
        return sys.stdin.readline().strip().casefold()=='s'
    # Ephemeral profile never reads the user's default identity or memory.
    with tempfile.TemporaryDirectory(prefix='mist-terminal-') as tmp:
        base=Path(tmp);app=None;service=None
        try:
            memory=args.memory_dir or base/'memory'
            memory.mkdir(mode=0o700,parents=True,exist_ok=True)
            audit=args.audit_path or (memory/'terminal-audit.jsonl' if args.memory_dir else base/'audit.jsonl')
            app=create_application(args.config_dir,audit,allow_external=args.allow_external,
                memory_dir=memory,identity_dir=args.identity_dir,memory_backend=args.memory_backend,project=args.project)
            service=TerminalApplication(app,root=args.root.resolve() if args.root else None,
                tools=args.tools,read_only=args.read_only,approve=approve)
            for setup in ([('/resume '+args.session)] if args.session else []) + ([('/model '+args.model)] if args.model else []) + (['/web on'] if args.web else []) + (['/browser on'] if args.browser else []):
                setup_result=service.execute(setup)
                if setup_result.exit_code:return failure(setup_result.error['code'],setup_result.error['message'],setup_result.exit_code)
            result=service.execute(TerminalCommand(line,literal=args.command=='ask'),observer=observe)
            try:service.close()
            except Exception:
                result=replace(result,status='failed',error={'code':'MEMORY_UNAVAILABLE','message':'Não foi possível finalizar o armazenamento.'},exit_code=2)
            finally:service=None;app=None
            if args.ndjson:
                emit(replace(result_event,data=result.to_dict()).to_dict())
            elif args.json:emit(result.to_dict())
            elif not args.ndjson and (not args.stream or not streamed):print(terminal_text(result.text),flush=True)
            if result.error:diagnostic(result.error['code']+': '+result.error['message'])
            return result.exit_code
        except (MistError,FileReadError) as exc:
            return failure(exc.code.value if isinstance(exc,MistError) else 'FILE_ERROR',str(exc))
        except (KeyboardInterrupt,EOFError):return failure('CANCELLED','Interação interrompida.',130)
        except BrokenPipeError:
            try:
                fd=os.open(os.devnull,os.O_WRONLY)
                try:os.dup2(fd,sys.stdout.fileno())
                finally:os.close(fd)
            except (OSError,AttributeError,ValueError):pass
            return 0
        except (OSError,ValueError):return failure('TERMINAL_ERROR','Confira configuração, argumentos e armazenamento.')
        finally:
            try:
                if service is not None:service.close()
                elif app is not None:app.close()
            except Exception:diagnostic('Não foi possível finalizar o armazenamento.')
