"""Explicit local UI commands; never invoked by generated model text."""
import json
from datetime import datetime
from pathlib import Path
import shlex

from mist.errors import ErrorCode, MistError
from mist.memory_review import review_memories


def automatic_notice(item):
    record=item.candidate.preference
    if record is not None and record.review_revision==item.revision and item.candidate.state.value=='inferred':
        return f'Preferência provisória: {record.dimension}={record.value}. Deseja adotá-la? /memory confirm-preference {item.id} {item.revision}'
    state = 'guardada localmente' if item.status.value == 'active' else 'aguardando confirmação'
    return f'Memória automática: {item.id} — {state}.'


def describe(item):
    states = {'declared': 'declaração atribuída', 'inferred': 'inferência', 'hypothesis': 'hipótese'}
    statuses = {'active': 'ativa', 'candidate': 'aguardando confirmação', 'archived': 'arquivada', 'superseded': 'substituída'}
    privacy = 'somente local' if item.candidate.sensitivity.value == 'local_only' else 'envio externo permitido'
    return (f'{item.id} | {statuses[item.status.value]} | versão {item.revision}\n'
            f'{item.candidate.content}\n'
            f'{states[item.candidate.state.value]} | projeto: {item.candidate.project or "global"} | {privacy}\n'
            f'Fonte: {item.candidate.source.origin}, {item.candidate.source.timestamp}; {len(item.sources)} registro(s) de origem.')


def memory_command(app, line, *, summary_session=None, execution=None):
    try:
        parts = shlex.split(line)
    except ValueError:
        raise MistError(ErrorCode.MEMORY_INVALID) from None
    if len(parts)>=2 and parts[1] in ('status','use-memory'):
        from mist import memory_controls as controls
        if parts[1]=='status' and len(parts)==2:return json.dumps(controls.status(app),indent=2)
        if parts[1]=='use-memory' and len(parts)==3 and parts[2] in ('on','off'):
            app.set_memory_enabled(parts[2]=='on')
            return 'Recuperação/captura '+('ativas' if app.memory is not None else 'pausadas')+' nesta execução. Projetos, transcrições e recibos mantêm seus mecanismos próprios.'
        raise MistError(ErrorCode.INVALID_INPUT)
    store = app.require_memory()
    if len(parts) < 2:
        return ('/memory learning [on|off] | preferences | confirm-preference ID REVISAO\n'
                '/memory relationship | reset-relationship [session|profile]\n'
                '/memory relationship-consent [allow|reserve] [session|profile]\n'
                '/memory list | review | find TEXTO | show ID | remember TEXTO | replace ID TEXTO\n'
                '/memory accept ID | archive ID | delete ID | local ID | allow-external ID\n'
                '/memory consent status|allow|deny [DESTINO] (consentimento externo do escopo)\n'
                '/memory export ARQUIVO | backup ARQUIVO | restore ARQUIVO\n'
                '/memory summary-propose ID ID [ID...] -- TEXTO\n'
                '/memory summary-show TOKEN | summary-apply TOKEN | summary-discard TOKEN\n'
                '/memory status | use-memory on|off | experiences on|off DIAS\n'
                '/memory native-list | native-show ID | native-correct ID REV TEXTO\n'
                '/memory native-invalidate ID REV MOTIVO | native-delete ID REV\n'
                '/memory native-retention ID REV DIAS | native-purge\n'
                '/memory readings | retain-read RUN CALL SHA256 INICIO FIM [DIAS]\n'
                '/memory conclusion user|model inferred|hypothesis ID:REV [ID:REV...] -- TEXTO\n'
                '/memory decision TEXTO | continuity | ask-project TEXTO\n'
                'Memórias automáticas ficam locais. Backups/exportações contêm conteúdo privado.')
    operation, args = parts[1], parts[2:]
    if operation=='consent' and len(args) in (1,2) and args[0] in ('status','allow','deny'):
        from mist.memory_controls import disclosure_status,set_disclosure_consent
        model=app.router.models.get(app.selected_model)
        destination=(args[1] if len(args)==2 else model.destination if model is not None and model.external else None)
        if destination is None:raise MistError(ErrorCode.MEMORY_INVALID)
        status=disclosure_status(app,destination)
        if args[0]!='status':status=set_disclosure_consent(app,destination,args[0]=='allow',expected_revision=status['revision'])
        return ('Compartilhamento de memória com '+destination+': '+('permitido' if status['allowed'] else 'desativado')+
            '. Escopo: '+(app.project or 'perfil global')+'. Registros somente locais continuam protegidos.')
    if operation in ('experiences','native-list','native-show','native-correct','native-invalidate','native-delete','native-retention','native-purge','readings','retain-read','conclusion','decision','continuity','ask-project'):
        return integration_command(app,operation,args,execution=execution)
    if operation=='learning' and args in ([],['on'],['off']):
        if args:
            memory=app.settings.memory.model_copy(update={'learn_preferences':args[0]=='on'})
            app.settings=app.settings.model_copy(update={'memory':memory})
        return ('Aprendizado implícito: '+('ativo' if app.settings.memory.learn_preferences else 'desativado')+
                '. Controle da sessão, salvo junto às configurações da conversa; novas sessões usam memory.learn_preferences como padrão.')
    if operation=='preferences' and not args:
        items=app.preferences.load(app.session_id,app.project)
        return '\n\n'.join(describe(i)+'\n'+i.candidate.preference.model_dump_json() for i in items) or 'Nenhuma preferência aprendida neste escopo.'
    if operation=='confirm-preference' and len(args)==2:
        try:revision=int(args[1])
        except ValueError:raise MistError(ErrorCode.MEMORY_INVALID) from None
        item=app.checked_memory_item(args[0])
        saved=app.preferences.confirm(item,revision,app._source())
        app._history.clear();app._reset_context()
        return f'Preferência confirmada: {saved.id}, versão {saved.revision}.'
    if operation=='relationship' and not args:
        return app.relationship.resolve(app.relationship.load(app.session_id,app.project),app.session_id,app.project).model_dump_json(indent=2)
    if operation=='relationship-consent' and len(args) in (1, 2) and args[0] in ('allow', 'reserve') and (len(args) == 1 or args[1] in ('session', 'profile')):
        choice = args[0]
        scope = args[1] if len(args) == 2 else 'session'
        declaration = ('Correção: pode usar um tratamento mais próximo' if choice == 'allow'
                       else 'Correção: prefiro manter distância')
        candidate = app.relationship.candidate(
            declaration, app._source(), app.project,
            app.relationship.load(app.session_id, app.project), app._relationship_state,
            scope_override=scope)
        if candidate is None:
            raise MistError(ErrorCode.MEMORY_INVALID)
        item = store.remember(candidate)
        # Refresh the UI projection immediately. The active conversation and
        # its previous confirmed generation remain intact.
        app.last_relationship_state = None
        selected_scope = 'sessão' if scope == 'session' else 'perfil (até 30 dias)'
        status = 'consentimento registrado' if choice == 'allow' else 'limite de familiaridade registrado'
        return f'{status} no escopo {selected_scope}; registro {item.id}, revisão {item.revision}.'
    if operation=='reset-relationship' and args in ([],['session'],['profile']):
        count=app.relationship.reset(app.session_id,app.project,scope=args[0] if args else 'session')
        app._history.clear();app._reset_context()
        return f'{count} registro(s) relacionais excluídos neste escopo.'
    if operation.startswith('summary-'):
        if summary_session is None or summary_session.store is not store:
            raise MistError(ErrorCode.MEMORY_INVALID)
        if operation == 'summary-propose' and '--' in args:
            delimiter = args.index('--')
            if not 2 <= delimiter <= 8 or len(args) <= delimiter + 1:
                raise MistError(ErrorCode.MEMORY_INVALID)
            for key in args[:delimiter]:app.checked_memory_item(key)
            proposal = summary_session.propose(args[:delimiter], ' '.join(args[delimiter + 1:]),
                                               app._source(), app.project)
            token = str(proposal.id)
        elif operation == 'summary-show' and len(args) == 1:
            token = args[0]
        elif operation == 'summary-apply' and len(args) == 1:
            item = summary_session.apply(args[0], app._source(), app.project)
            app._history.clear()
            return (f'Resumo gravado: {item.id}, versão {item.revision}; {item.candidate.state.value}, somente local. '
                    'Fontes originais preservadas. Contexto transitório limpo.')
        elif operation == 'summary-discard' and len(args) == 1:
            summary_session.discard(args[0])
            return 'Proposta transitória descartada. Nenhuma memória foi alterada.'
        else:
            raise MistError(ErrorCode.MEMORY_INVALID)
        proposal, parents = summary_session.inspect(token, app.project)
        if any(not app.memory_item_visible(item) for item in parents):raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        expiries = [item.candidate.expires_at for item in parents if item.candidate.expires_at]
        expiry = min(expiries, key=datetime.fromisoformat) if expiries else 'sem vencimento herdado'
        state = 'hipótese' if any(item.candidate.state.value == 'hypothesis' for item in parents) else 'inferência'
        return (f'Proposta {token}: {state}; somente local; ainda não gravada. Validade: 10 minutos desde a criação.\n'
                f'Resumo: {proposal.content}\nVencimento após aplicação: {expiry}\n'
                + '\n\n'.join(describe(item) for item in parents)
                + f'\n\nConfira texto e fontes. Para gravar: /memory summary-apply {token}\n'
                  f'Para descartar: /memory summary-discard {token}. Sem envio à API.')
    if operation == 'review' and not args:
        report = review_memories(store, app.project)
        heading = (f'Revisão local: {report.scanned} item(ns) examinados; {report.eligible} elegíveis. '
                   'Sugestões para comparar, sem mesclar, corrigir ou excluir memórias. '
                   'Sem envio à API. Similaridade não comprova equivalência ou contradição.')
        if report.scan_truncated:
            heading += ' Limite de leitura atingido: existem itens não examinados.'
        if report.pairs_truncated:
            heading += ' Exibindo apenas os primeiros 20 pares.'
        sections = [heading]
        for pair in report.pairs:
            if not all(app.memory_item_visible(i) for i in (pair.left,pair.right)):continue
            reason = ('Mesmo campo: confira fontes e datas.' if pair.reason == 'same_slot_review'
                      else 'Vocabulário parecido: confira o significado, inclusive negações.')
            sections.append(reason + '\n' + describe(pair.left) + '\n\n' + describe(pair.right))
        if not report.pairs:
            sections.append('Nenhum par sugerido nesta amostra; isso não prova ausência de conflitos.')
        return '\n\n'.join(sections)
    if operation == 'remember' and args:
        item = app.remember(' '.join(args))
        return f'Memória guardada: {item.id} ({item.status.value}, local).'
    if operation == 'replace' and len(args) >= 2:
        item = app.replace_memory(args[0], ' '.join(args[1:]))
        if summary_session is not None:
            summary_session.clear()
        return f'Memória corrigida: {item.id}, versão {item.revision}. Contexto transitório limpo.'
    if operation == 'delete' and len(args) == 1:
        count = app.forget(args[0])
        if summary_session is not None:
            summary_session.clear()
        return f'{count} memória(s) e versões/derivados excluídos. Contexto transitório limpo. Backups antigos permanecem privados; a restauração respeita as exclusões.'
    if operation == 'list' and not args:
        items = tuple(i for i in store.list_items(app.project) if app.memory_item_visible(i))
    elif operation == 'find' and args:
        items = store.retrieve(' '.join(args), app.project, settings=app.settings.memory)
    elif operation == 'show' and len(args) == 1:
        items = (app.checked_memory_item(args[0]),)
    elif operation in ('archive', 'accept', 'local', 'allow-external') and len(args) == 1:
        app.checked_memory_item(args[0])
        action = {'local': store.restrict_local, 'allow-external': store.allow_external,
                  'archive': store.archive, 'accept': store.accept}[operation]
        action(args[0], app.project)
        if summary_session is not None:
            summary_session.clear()
        app._history.clear();app._reset_context()
        return 'Memória atualizada. Contexto transitório limpo.'
    elif operation in ('export', 'backup', 'restore') and len(args) == 1:
        path = Path(args[0])
        if operation == 'restore':
            count = store.restore(path)
            if summary_session is not None:
                summary_session.clear()
            app._history.clear()
            return f'{count} memória(s) restaurada(s) como locais; exclusões e versões recentes preservadas.'
        store.snapshot(path)
        return 'Arquivo privado criado, sem sobrescrever outro. Guarde o registro de exclusões junto do armazenamento; backups antigos podem conter textos depois excluídos.'
    else:
        raise MistError(ErrorCode.MEMORY_INVALID)
    return '\n\n'.join(describe(item) for item in items) if items else 'Nenhuma memória encontrada neste escopo.'


def integration_command(app,operation,args,*,execution=None):
    """Same host controls as the visual UI, called only by explicit human input."""
    from mist import memory_controls as controls
    try:
        result=None
        if operation=='experiences' and len(args)==2 and args[0] in ('on','off'):
            controls.configure_experiences(app,args[0]=='on',int(args[1]));result=controls.status(app)
        elif operation=='native-list' and not args:result=controls.listing(app)
        elif operation=='native-show' and len(args)==1:result=controls.inspect(app,args[0])
        elif operation=='native-correct' and len(args)>=3:result=controls.mutate(app,args[0],int(args[1]),'correct',text=' '.join(args[2:]))
        elif operation=='native-invalidate' and len(args)>=3:result=controls.mutate(app,args[0],int(args[1]),'invalidate',text=' '.join(args[2:]))
        elif operation=='native-delete' and len(args)==2:result=controls.mutate(app,args[0],int(args[1]),'delete',confirm=True)
        elif operation=='native-retention' and len(args)==3:result=controls.mutate(app,args[0],int(args[1]),'retention',days=int(args[2]))
        elif operation=='native-purge' and not args:result={'policies_applied':controls.enforce_retention(app)}
        elif operation=='readings' and not args:result=controls.readings(app)
        elif operation=='retain-read' and len(args) in (5,6):
            record=app.preserve_reading(args[0],args[1],expected_digest=args[2],start=int(args[3]),end=int(args[4]),retention_days=int(args[5]) if len(args)==6 else 30)
            result={'ref':record.ref().model_dump(mode='json')}
        elif operation=='conclusion' and '--' in args and args.index('--')>=3:
            delimiter=args.index('--');selections=[]
            for token in args[2:delimiter]:
                identifier,revision=token.rsplit(':',1);selections.append({'id':identifier,'revision':int(revision)})
            refs=controls.selected_refs(app,selections)
            record=app.preserve_research_conclusion(' '.join(args[delimiter+1:]),refs,origin=args[0],state=args[1])
            result={'ref':record.ref().model_dump(mode='json')}
        elif operation=='decision' and args:
            item=app.record_project_decision(' '.join(args));result={'id':str(item.id),'revision':item.revision,'state':item.candidate.state.value}
        elif operation=='continuity' and not args:
            from mist.files import terminal_text
            return terminal_text(app.project_continuity().text)
        elif operation=='ask-project' and args:
            from mist.schemas import Sensitivity
            from mist.files import terminal_text
            response=app.handle(' '.join(args),Sensitivity.LOCAL_ONLY,continuity=app.project_continuity(),execution=execution)
            return ('Resposta local concluída com contexto de continuidade revisado.' if execution is not None else terminal_text(response.text))
        else:raise MistError(ErrorCode.MEMORY_INVALID)
        # JSON escaping protects terminal control characters in acquired content.
        return json.dumps(result,indent=2,ensure_ascii=True)
    except (ValueError,TypeError,IndexError):raise MistError(ErrorCode.MEMORY_INVALID) from None
