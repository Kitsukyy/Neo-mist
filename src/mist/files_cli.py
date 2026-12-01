"""Standalone local viewer: contents never enter a conversation or persistent memory."""
import argparse
import sys

from mist.files import FileReadError, LocalFiles, terminal_text


def main(argv=None):
    parser = argparse.ArgumentParser(description='Mist: leitura local explícita de .txt e .md, sem envio à API.')
    parser.add_argument('--root', required=True, help='Pasta autorizada, com caminho absoluto; não há pasta padrão')
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('list', help='Listar uma pasta, sem ler conteúdos')
    listing.add_argument('path', nargs='?', default='.')
    reading = commands.add_parser('read', help='Exibir um arquivo UTF-8 de até 64 KiB')
    reading.add_argument('path')
    args = parser.parse_args(argv)
    try:
        with LocalFiles(args.root) as files:
            if args.command == 'read':
                content = files.read(args.path)
                print('Leitura local; conteúdo não enviado à API nem gravado em memória.')
                print(terminal_text(content))
            else:
                result = files.list(args.path)
                for name, kind in result.entries:
                    print(f'{kind}: {terminal_text(name, multiline=False)}')
                if not result.entries:
                    print('Nenhuma pasta ou arquivo .txt/.md visível nesta amostra.')
                if result.truncated:
                    print('Limite atingido: listagem parcial. Escolha uma subpasta para continuar.')
        return 0
    except FileReadError as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
