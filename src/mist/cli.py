import argparse
import getpass
import sys
import warnings
from pathlib import Path

from mist import __version__
from mist.authorization import Authorizer
from mist.bootstrap import create_application, default_audit_path
from mist.errors import ErrorCode, MistError
from mist.output import load_output_contract
from mist.memory_cli import automatic_notice, memory_command
from mist.memory_recovery import recover_memory
from mist.memory_summary import SummarySession
from mist.project_cli import project_command
from mist.schemas import Sensitivity

HELP = (
    "/help | /mode AUTO|FAST|PRIMARY | /style auto|concise|detailed\n"
    "/speed normal|velocidade (experimental; ganho não garantido)\n"
    "/local TEXTO | /privacy (consulta local) | /status | /reset | /quit\n"
    "/memory e /projects (com --memory-dir) | /project NOME | /project global\n"
    "FakeModel é uma simulação. O modo NVIDIA envia contexto permitido à API. Ferramentas desabilitadas."
)


def _failed_memory_notices(app):
    for item in app.last_memory_changes:
        print(automatic_notice(item) + ' Geração não concluída.')


def main(argv: list[str] | None = None) -> int:
    actual = list(sys.argv[1:] if argv is None else argv)
    from mist.terminal_commands import COMMAND_HELP
    # Legacy option-only invocations retain their exact parser and behavior.
    option_values={'--config-dir','--audit-path','--identity-dir','--memory-dir','--memory-backend',
                   '--project','--session','--model','--root','--output-contract','--speed',
                   '--recover-identity','--recover-personality','--recover-memory'}
    skip=False
    entry=None
    for value in actual:
        if skip:skip=False;continue
        if value in option_values:skip=True;continue
        if value.startswith('-'):continue
        entry=value;break
    if '--message' not in actual and (entry in COMMAND_HELP or actual in (['--help'], ['-h'], ['--version'])):
        from mist.terminal_cli import main as terminal_main
        return terminal_main(actual)
    parser = argparse.ArgumentParser(description="Mist — FakeModel offline ou API NVIDIA explícita")
    parser.add_argument("--config-dir", type=Path, help="Diretório com os três arquivos JSON")
    parser.add_argument("--audit-path", type=Path, help="Arquivo privado para auditoria de metadados")
    parser.add_argument('--identity-dir', type=Path, help='Perfil persistente de identidade')
    parser.add_argument('--recover-personality', type=int, metavar='REVISAO', help='Recuperar explicitamente traços persistentes, sem inferência')
    parser.add_argument('--recover-identity', type=int, metavar='REVISAO', help='Recuperar explicitamente uma revisão válida, sem gerar resposta')
    parser.add_argument("--message", help="Executar uma interação e sair")
    parser.add_argument("--output-contract", type=Path, help="Contrato JSON de saída para --message")
    parser.add_argument("--allow-external", action="store_true", help="Habilitar envio ao destino externo configurado")
    parser.add_argument("--ask-api-key", action="store_true", help="Ler a chave NVIDIA com entrada oculta, sem salvá-la")
    parser.add_argument("--memory-dir", type=Path, help="Habilitar memória e projetos locais neste diretório privado (gravação automática de memória por padrão)")
    parser.add_argument('--memory-backend',choices=('legacy','nemos'),help='Backend explícito, sem migração automática')
    parser.add_argument("--project", help="Escopo de projeto das memórias; omitido usa escopo global")
    parser.add_argument("--speed", choices=('normal', 'velocidade'), default='normal',
                        help="Otimização experimental de transporte; sem garantia de multiplicador")
    parser.add_argument("--recover-memory", type=Path, help="Restaurar snapshot local mantendo o registro de exclusões; não inicia conversa nem rede")
    args = parser.parse_args(argv)
    from mist.tools import AutonomyManager
    from mist.execution import Execution
    def approve_identity(call, execution):
        print(call.preview)
        return input('Autorizar esta alteração persistente uma vez? [s/N] ').strip().casefold() == 's'
    identity_authorizer = Authorizer(AutonomyManager(approve_identity))
    if args.recover_personality is not None:
        store = None
        try:
            if args.recover_identity is not None or args.recover_memory is not None or args.allow_external or args.ask_api_key or args.message is not None:
                raise MistError(ErrorCode.IDENTITY_INVALID)
            from mist.identity_store import IdentityStore
            from mist.identity import Identity
            from mist.personality import PersonalityEngine
            from mist.config import load_config
            _, constitution, personality = load_config(args.config_dir)
            directory = args.identity_dir or (args.audit_path or default_audit_path()).parent / 'identity'
            if not (directory / 'profile').exists():
                raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
            store = IdentityStore(directory)
            engine = PersonalityEngine(Identity(constitution, personality, store=store), _recovery=True)
            recovered = engine.recover(args.recover_personality, authorizer=identity_authorizer, execution=Execution())
            print(f'Personalidade recuperada na revisão {recovered.revision}. Nenhuma geração iniciada.')
            return 0
        except (EOFError, KeyboardInterrupt):
            return 130
        except MistError as exc:
            print(f'{exc.code}: {exc}', file=sys.stderr)
            return 2
        finally:
            if store is not None:
                store.close()
    if args.recover_identity is not None:
        try:
            if args.recover_memory is not None or args.allow_external or args.ask_api_key or args.message is not None:
                raise MistError(ErrorCode.IDENTITY_INVALID)
            from mist.identity_store import IdentityStore
            directory = args.identity_dir or (args.audit_path or default_audit_path()).parent / 'identity'
            recovered = IdentityStore.recover(directory, args.recover_identity, identity_authorizer, Execution())
            print(f'Identidade recuperada na revisão {recovered.revision}, somente local. Nenhuma geração iniciada.')
            return 0
        except (EOFError, KeyboardInterrupt):
            return 130
        except MistError as exc:
            print(f'{exc.code}: {exc}', file=sys.stderr)
            return 2
    if args.recover_memory is not None:
        try:
            if args.memory_dir is None or args.allow_external or args.ask_api_key or args.message is not None:
                raise MistError(ErrorCode.MEMORY_INVALID)
            count = recover_memory(args.memory_dir, args.recover_memory)
            print(f'{count} memória(s) restaurada(s) como locais; registro de exclusões preservado.')
            return 0
        except MistError as exc:
            print(f'{exc.code}: {exc}', file=sys.stderr)
            return 2
    try:
        if args.output_contract is not None and args.message is None:
            raise MistError(ErrorCode.INVALID_INPUT)
        contract = load_output_contract(args.output_contract) if args.output_contract is not None else None
        if args.ask_api_key and not args.allow_external:
            raise MistError(ErrorCode.EXTERNAL_DISABLED)
        # Refuse getpass's echoing fallback when no private terminal is available.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key = getpass.getpass("Chave NVIDIA (entrada oculta): ") if args.ask_api_key else None
        app = create_application(args.config_dir, args.audit_path,
                                 allow_external=args.allow_external, api_key=key,
                                 memory_dir=args.memory_dir, project=args.project, identity_dir=args.identity_dir,memory_backend=args.memory_backend)
        key = None
        app.set_speed(args.speed)
    except (EOFError, KeyboardInterrupt):
        print("\nInicialização interrompida.", file=sys.stderr)
        return 130
    except getpass.GetPassWarning:
        print("Entrada oculta indisponível. Use um terminal interativo ou NVIDIA_API_KEY.", file=sys.stderr)
        return 2
    except MistError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        return 2
    if args.message is not None:
        try:
            response = app.handle(args.message, output_contract=contract)
            print(f"Mist ({response.model}): {response.text}")
            communication_notice=app.communication.notice(app.last_communication_output)
            if communication_notice:print(communication_notice)
            if app.last_initiative_notice:print(app.last_initiative_notice)
            for item in app.last_memory_changes:
                print(automatic_notice(item))
            return 0
        except MistError as exc:
            print(f"{exc.code}: {exc}", file=sys.stderr)
            _failed_memory_notices(app)
            return 2
        except KeyboardInterrupt:
            print("\nInteração interrompida.", file=sys.stderr)
            _failed_memory_notices(app)
            return 130
        finally:
            app.close()
    external = any(model.external for model in app.settings.models)
    label = "NVIDIA / envio externo habilitado" if external else "offline / FakeModel"
    print(f"Mist {__version__} — {label} / autonomia 0")
    print(HELP)
    summary_session = SummarySession(app.memory) if app.memory is not None else None
    while True:
        try:
            line = input("Você> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nSessão encerrada.")
            app.close()
            return 0
        if not line:
            continue
        app.last_memory_changes = ()
        try:
            if line == "/quit":
                app.close()
                return 0
            if line == "/help":
                print(HELP + '\n/personality — traços comportamentais persistentes\n/identity — núcleo persistente e alterações autorizadas')
            elif line == '/personality' or line.startswith('/personality '):
                from mist.personality_cli import personality_command
                print(personality_command(app, line, authorizer=identity_authorizer, execution=Execution()))
            elif line == '/identity' or line.startswith('/identity '):
                from mist.identity_cli import identity_command
                print(identity_command(app, line, authorizer=identity_authorizer, execution=Execution()))
            elif line == '/privacy':
                print(app.privacy_report())
            elif line.startswith("/mode "):
                app.set_mode(line[6:].strip())
                print(f"Modo: {app.mode}")
            elif line.startswith("/style "):
                app.set_style(line[7:].strip())
                print(f"Estilo: {app.style}")
            elif line.startswith("/speed "):
                app.set_speed(line[7:].strip())
                print(f"Velocidade: {app.speed.value}; experimental, ganho não garantido.")
            elif line == "/status":
                print(f"{label} | modo={app.mode} | estilo={app.style} | velocidade={app.speed.value} | teto de saída={app.settings.max_output_tokens} tokens | autonomia=0 | turnos={len(app.history)//2} | memória={'ativa' if app.memory else 'desligada'} | projeto={app.project or 'global'}")
            elif line == '/memory' or line.startswith('/memory '):
                print(memory_command(app, line, summary_session=summary_session))
            elif line == '/projects' or line.startswith('/projects '):
                previous_project = app.project
                try:
                    print(project_command(app,line))
                finally:
                    if summary_session is not None and app.project != previous_project:
                        summary_session.clear()
            elif line.split(' ',1)[0]=='/initiative':
                from mist.initiative import initiative_command
                print(initiative_command(app,line))
            elif line.startswith('/project '):
                name = line[9:].strip()
                if summary_session is not None:
                    summary_session.clear()
                app.set_project(None if name == 'global' else name)
                print(f'Escopo: {app.project or "global"}. Contexto transitório limpo.')
            elif line == "/reset":
                app.reset()
                if summary_session is not None:
                    summary_session.clear()
                print("Contexto e preferências da sessão reiniciados.")
            elif line.startswith("/tool "):
                Authorizer().require_tool(line[6:])
            elif line.startswith("/") and not line.startswith("/local "):
                raise MistError(ErrorCode.INVALID_INPUT)
            else:
                local = line.startswith("/local ")
                response = app.handle(line[7:] if local else line,
                                      Sensitivity.LOCAL_ONLY if local else Sensitivity.EXTERNAL_ALLOWED)
                print(f"Mist ({response.model}): {response.text}")
                communication_notice=app.communication.notice(app.last_communication_output)
                if communication_notice:print(communication_notice)
                if app.last_initiative_notice:print(app.last_initiative_notice)
                for item in app.last_memory_changes:
                    print(automatic_notice(item))
        except MistError as exc:
            print(f"{exc.code}: {exc}", file=sys.stderr)
            _failed_memory_notices(app)
        except KeyboardInterrupt:
            print("\nInteração interrompida.")
            _failed_memory_notices(app)
