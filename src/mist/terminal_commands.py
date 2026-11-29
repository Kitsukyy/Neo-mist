"""Discoverable terminal entry points; execution remains in Console."""
COMMAND_HELP = {
 'ask':'Enviar uma mensagem (use - para ler stdin)',
 'search':'Pesquisar: instant|direct|deep TEXTO',
 'research':'Investigar: auto|deep TEXTO',
 'models':'Listar modelos e evidências; select ID seleciona um modelo',
 'memory':'Memória existente: list|find|show|remember|replace|delete|review',
 'decisions':'Centro de Decisões: status|models|runs|policy|autonomy',
 'runs':'Execuções: list|show ID|resume ID|reply ID TEXTO|cancel ID',
 'transcript':'Consultar transcrição salva da sessão atual ou de ID autorizado',
 'sessions':'Listar sessões; --session ID retoma uma sessão',
 'projects':'Projetos existentes: list|show|create|use',
 'config':'Consultar configuração efetiva da sessão',
 'tools':'Catálogo e schemas; requer --tools --root',
 'tool':'Executar NOME {JSON} pelo Policy Gate',
 'browser':'Consultar ou habilitar Chromium real',
 'cognition':'Consultar ou configurar esforço cognitivo',
 'command':'Executar um comando / do Console sem TUI',
 'completion':'Gerar autocomplete bash|zsh',
}

def command_line(name,arguments):
    value=' '.join(arguments)
    if name=='ask':return value
    if name=='command':
        if not value.startswith('/'):raise ValueError('command requer um comando / explícito')
        return value
    if name=='models':
        if not value:return '/models'
        if arguments[0]=='select' and len(arguments)==2:return '/model '+arguments[1]
        raise ValueError('Uso: models [select ID]')
    if name=='runs':return '/runs '+(value or 'list')
    if name=='sessions' and arguments:raise ValueError('Uso: sessions [--session ID]')
    return '/'+name+(' '+value if value else '')
