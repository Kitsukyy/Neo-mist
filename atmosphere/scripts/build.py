#!/usr/bin/env python3
"""Gera a versão independente da Mist Atmosphere sem dependências externas."""
import argparse
import base64
from datetime import datetime
import hashlib
import mimetypes
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zoneinfo import ZoneInfo

PROJECT = Path(__file__).resolve().parents[1]
OUTPUT = PROJECT.parent / 'src/mist/atmosphere/index.html'
CSS_TAG = re.compile(r'<link rel="stylesheet" href="(\./styles/[^\"]+)">')
JS_TAG = re.compile(r'<script src="(\./scripts/[^\"]+)"></script>')
RUNTIME_ASSET = re.compile(r'(?:\.\./){1,2}assets/runtime/[a-zA-Z0-9.-]+')


def inline_assets(text):
    def replace(match):
        path = PROJECT / 'assets/runtime' / Path(match.group()).name
        mime = mimetypes.guess_type(path.name)[0]
        if not mime or not mime.startswith('image/'):
            raise ValueError('Recurso visual inválido: ' + str(path))
        return 'data:' + mime + ';base64,' + base64.b64encode(path.read_bytes()).decode()
    return RUNTIME_ASSET.sub(replace, text)


def assemble():
    html = (PROJECT / 'src/index.html').read_text()
    if len(CSS_TAG.findall(html)) != 3 or len(JS_TAG.findall(html)) != 6:
        raise ValueError('A V2 deve carregar três estilos e seis scripts, na ordem das fontes.')
    def include(match, kind):
        path = (PROJECT / 'src' / match.group(1)).resolve()
        if not path.is_relative_to((PROJECT / 'src').resolve()):
            raise ValueError('Fonte fora do projeto: ' + str(path))
        text = path.read_text()
        if ('</' + kind + '>') in text.lower():
            raise ValueError('Fechamento HTML inválido em ' + str(path))
        return '<' + kind + '>' + (inline_assets(text) if kind == 'style' else text) + '</' + kind + '>'
    html = CSS_TAG.sub(lambda match: include(match, 'style'), html)
    html = JS_TAG.sub(lambda match: include(match, 'script'), html)
    return inline_assets(html)


def check_javascript():
    node = shutil.which('node')
    if node:
        for path in sorted((PROJECT / 'src/scripts').glob('*.js')):
            subprocess.run([node, '--check', str(path)], check=True)
    else:
        print('Node.js indisponível: verificação de sintaxe JavaScript não executada.')


def write_if_changed(path, content):
    if path.exists() and path.read_bytes() == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    # Escreve no mesmo diretório e substitui ao final para evitar um HTML parcial.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(content)
        temporary = Path(temp.name)
    try:
        temporary.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o644)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return True


def install(content):
    live = Path.home() / 'Mist-UI-Atualizada.html'
    if live.exists() and live.read_bytes() != content:
        stamp = datetime.now(ZoneInfo('America/Sao_Paulo')).strftime('%Y%m%d-%H%M%S-%f')
        digest = hashlib.sha256(live.read_bytes()).hexdigest()[:12]
        backup = PROJECT / 'backups/instalacoes' / f'{stamp}-{digest}.html'
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(live, backup)
        print('Backup:', backup)
    changed = write_if_changed(live, content)
    print(('Atualizado: ' if changed else 'Já atualizado: ') + str(live))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true', help='Verifica fontes, sintaxe e distribuição sem alterar arquivos.')
    mode.add_argument('--install', action='store_true', help='Gera e atualiza também o HTML no caminho original do navegador.')
    args = parser.parse_args()
    content = assemble().encode()
    check_javascript()
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_bytes() != content:
            parser.exit(1, 'A distribuição está desatualizada. Execute python3 scripts/build.py.\n')
        print('Verificado: fontes e distribuição correspondem; JavaScript validado quando Node.js está disponível.')
        return
    changed = write_if_changed(OUTPUT, content)
    print(('Gerado: ' if changed else 'Já atualizado: ') + str(OUTPUT))
    if args.install:
        install(content)


if __name__ == '__main__':
    main()
