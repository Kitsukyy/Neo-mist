"""Application-owned status, independent of probabilistic model explanations."""
from dataclasses import dataclass
from typing import Literal

from mist.schemas import Sensitivity


@dataclass(frozen=True)
class GenerationAttempt:
    """Ephemeral boundary observations; no payload, credentials or delivery claim."""
    external: bool
    simulated: bool = True
    stage: Literal['not_invoked', 'invoked', 'returned'] = 'not_invoked'
    outcome: Literal['pending', 'blocked', 'failed', 'cancelled', 'completed'] = 'pending'


def attempt_report(attempt: GenerationAttempt | None) -> str:
    prefix = 'Última tentativa no Gateway desta sessão (independente do projeto atual): '
    if attempt is None:
        return prefix + 'Nenhuma tentativa registrada. Entradas rejeitadas antes do Gateway não aparecem aqui.'
    if attempt.stage == 'not_invoked':
        status = 'Bloqueada' if attempt.outcome == 'blocked' else 'Não iniciada'
        return prefix + status + ': o provedor não foi chamado nesta tentativa. Isso não desfaz envios anteriores.'
    if not attempt.external:
        return prefix + (('simulação local, sem chamada externa. ' if attempt.simulated else 'modelo local, sem chamada externa. ') +
                         ('Geração concluída.' if attempt.outcome == 'completed' else 'A geração não foi concluída.'))
    if attempt.stage == 'invoked':
        return prefix + ('o adaptador externo foi chamado, mas não retornou conteúdo. '
                         'Isso não confirma se o serviço recebeu a mensagem; não é garantia de ausência de envio. '
                         'A geração não foi concluída.')
    if attempt.outcome == 'completed':
        return prefix + ('o adaptador da API externa retornou conteúdo; resposta validada tecnicamente e auditoria concluída. Isso não verifica a veracidade do texto. '
                         'A retenção no serviço não foi verificada.')
    return prefix + ('o adaptador da API externa retornou conteúdo, mas a geração não foi concluída '
                     'com validação e auditoria. Não é garantia de ausência de envio.')


def generation_facts(model, *, memory_enabled, sensitivity=Sensitivity.EXTERNAL_ALLOWED, tools_enabled=False, autonomy_level=0):
    blocked_local_only = model.external and sensitivity is Sensitivity.LOCAL_ONLY
    return {
        'external_generation': model.external,
        'persistent_memory_available': memory_enabled,
        'tools_enabled': tools_enabled,
        'autonomy_level': autonomy_level if tools_enabled else 0,
        'current_message_classification': sensitivity.value,
        'reply_origin': ('no_reply_blocked_local_only' if blocked_local_only else
                         'external_api' if model.external else 'local_language_model' if model.provider in ('ollama','llamacpp') else 'fake_simulation'),
        'provider_retention': 'not_verified' if model.external else 'not_applicable',
        'local_language_model_available': model.provider in ('ollama','llamacpp'),
        'memory_scope': 'global_plus_selected_project' if memory_enabled else 'disabled',
        'memory_privacy_can_be_changed_explicitly': memory_enabled,
        'memory_scope_can_exclude_global': False,
        'message_transport': ('blocked_before_external_call' if blocked_local_only else
                              'sent_to_external_api' if model.external else 'loopback_model' if model.provider in ('ollama','llamacpp') else 'offline_simulation'),
        'privacy_change_executed': False,
    }


def privacy_report(settings, *, memory_enabled, memory_paused=False, last_attempt=None, tools_enabled=False):
    """Explicit local command: configuration and observed last Gateway attempt."""
    external = any(model.external for model in settings.models)
    generation = (
        'A conversa está configurada para geração por API externa NVIDIA. '
        'Mensagens e contexto permitidos podem ser enviados ao gerar uma resposta. '
        'As condições de retenção do provedor não foram verificadas. '
        if external else
        'A conversa pode usar um modelo local via llama.cpp, sem envio a APIs externas. '
        if any(model.provider == 'llamacpp' for model in settings.models) else
        'A conversa pode usar um modelo local via Ollama, sem envio a APIs externas. '
        if any(model.provider in ('ollama','llamacpp') for model in settings.models) else
        'A conversa usa FakeModel: uma simulação local, sem interpretação por um modelo de linguagem. '
    )
    memory = (
        'Memória persistente está ativa: o contexto combina memórias globais e do projeto selecionado. '
        'Memórias novas ficam locais por padrão; /memory local ID restringe o registro e '
        '/memory allow-external ID permite seu envio explicitamente. '
        'Mudar a classificação da mensagem não muda a privacidade de uma memória. '
        'Excluir um registro local não apaga cópias já enviadas à API ou backups antigos. '
        if memory_enabled else 'Memória persistente está desligada; o histórico desta sessão é transitório. '
    )
    if memory_paused:
        memory=('Recuperação e captura de memórias estão pausadas nesta execução; o contexto de geração foi limpo. '
            'Projetos, transcrições e recibos operacionais conservam seus mecanismos próprios de persistência. '
            'Reativar memórias não habilita experiências agênticas automaticamente. A pausa não desfaz envios anteriores. ')
    return (
        'Informação da aplicação; esta consulta não chama a API nem altera configurações.\n'
        + attempt_report(last_attempt) + '\n'
        'Registro transitório da última tentativa, sem histórico de todos os envios; '
        'entradas rejeitadas antes do Gateway não alteram esse registro.\n'
        + generation + '\n'
        'Na interface, marque Somente local antes de enviar; no terminal use /local TEXTO. '
        'Com NVIDIA, isso bloqueia a chamada e não produz resposta do modelo. '
        'Escrever um pedido de bloqueio na conversa não aciona esses controles nem desfaz um envio anterior.\n'
        + memory + '\n'
        + ('Embeddings NEMOS: ' + settings.memory.embeddings.mode + '. Geração e embeddings têm autorizações separadas. '
           'Embeddings externos exigem orçamento explícito, destino permitido e consentimento de cada origem; consultas externas também exigem opt-in. '
           'Selecionar um modelo de geração externo não autoriza enviar consultas ou memórias para embeddings. '
           'A classificação externa de um registro não substitui o consentimento por escopo/destino.\n'
           if memory_enabled and settings.memory.backend=='nemos' else '')
        + ('Ferramentas locais estão ativas para a pasta escolhida. Cada alteração exige permissão. '
           'Conteúdo de arquivos só pode ser enviado a API externa com autorização separada. '
           'Programas dependem do runtime isolado e de permissão; host exige autorização humana específica. Não há navegação web integrada. '
           if tools_enabled else
           'Autonomia 0: ferramentas, comandos, navegação web e acesso ao computador estão desabilitados. ')
        + 'Geração por API não dá acesso ao seu dispositivo.'
    )
