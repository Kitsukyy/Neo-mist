from enum import StrEnum


class ErrorCode(StrEnum):
    IDENTITY_INVALID = 'IDENTITY_INVALID'
    IDENTITY_UNAVAILABLE = 'IDENTITY_UNAVAILABLE'
    IDENTITY_INCOMPATIBLE = 'IDENTITY_INCOMPATIBLE'
    IDENTITY_CONFLICT = 'IDENTITY_CONFLICT'
    AGENT_BUSY = "AGENT_BUSY"
    AGENT_LIMIT = "AGENT_LIMIT"
    CANCELLED = "CANCELLED"
    CONFIGURATION = "CONFIGURATION_ERROR"
    INVALID_INPUT = "INVALID_INPUT"
    UNKNOWN_MODEL = "UNKNOWN_MODEL"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    RESPONSE_LIMIT = "RESPONSE_LIMIT"
    GUARD_BLOCKED = "GUARD_BLOCKED"
    GUARD_FAILURE = "GUARD_FAILURE"
    AUDIT_FAILURE = "AUDIT_FAILURE"
    AUTHORIZATION_DENIED = "AUTHORIZATION_DENIED"
    TOOL_FAILURE = "TOOL_FAILURE"
    TOOL_CONFLICT = "TOOL_CONFLICT"
    TOOL_EFFECT_UNCERTAIN = "TOOL_EFFECT_UNCERTAIN"
    TOOL_CATALOG_LIMIT = "TOOL_CATALOG_LIMIT"
    ISOLATION_UNAVAILABLE = "ISOLATION_UNAVAILABLE"
    PROCESS_FAILED = "PROCESS_FAILED"
    PROVIDER_FAILURE = "PROVIDER_FAILURE"
    PROVIDER_AUTH = "PROVIDER_AUTH"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    RATE_LIMIT = "RATE_LIMIT"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    EXTERNAL_DISABLED = "EXTERNAL_DISABLED"
    MEMORY_INCOMPATIBLE = 'MEMORY_INCOMPATIBLE'
    MEMORY_UNAVAILABLE = "MEMORY_UNAVAILABLE"
    MEMORY_INVALID = "MEMORY_INVALID"
    MEMORY_NOT_FOUND = "MEMORY_NOT_FOUND"
    PROJECT_UNAVAILABLE = "PROJECT_UNAVAILABLE"
    PROJECT_INVALID = "PROJECT_INVALID"
    PROJECT_NOT_FOUND = "PROJECT_NOT_FOUND"
    PROJECT_ARCHIVED = "PROJECT_ARCHIVED"


MESSAGES = {
    ErrorCode.MEMORY_INCOMPATIBLE: 'Este armazenamento exige o backend correspondente ou uma migração verificada. Os dados foram preservados.',
    ErrorCode.IDENTITY_INVALID: 'Identidade inválida. Confira os campos e preserve os princípios canônicos.',
    ErrorCode.IDENTITY_UNAVAILABLE: 'Identidade persistente indisponível ou corrompida. Nenhuma geração foi iniciada; preserve o armazenamento e use recuperação explícita.',
    ErrorCode.IDENTITY_INCOMPATIBLE: 'Versão de identidade incompatível. O armazenamento foi preservado; use uma versão compatível da aplicação.',
    ErrorCode.IDENTITY_CONFLICT: 'A revisão da identidade mudou. Confira o núcleo atual e autorize uma nova alteração.',
    ErrorCode.AGENT_BUSY: "Já há uma tarefa agêntica nesta aplicação. Aguarde ou cancele a tarefa atual.",
    ErrorCode.AGENT_LIMIT: "A tarefa atingiu um limite de execução. Confira o estado e os resultados antes de continuar.",
    ErrorCode.ISOLATION_UNAVAILABLE: "Isolamento indisponível. O programa não foi iniciado no host. Consulte /tools run_host_command somente para código confiável e autorização explícita.",
    ErrorCode.PROCESS_FAILED: "O processo não concluiu com sucesso. Confira o resultado, a saída e o código de término.",
    ErrorCode.TOOL_CONFLICT: "Arquivo ou pasta mudou. Leia a versão atual e solicite uma nova prévia antes de repetir.",
    ErrorCode.TOOL_FAILURE: "A ferramenta não concluiu a operação ou retornou dados inválidos. Confira os detalhes da ferramenta.",
    ErrorCode.TOOL_EFFECT_UNCERTAIN: "A ferramenta pode ter aplicado efeitos, mas a operação não foi confirmada integralmente. Revise os resultados antes de repetir.",
    ErrorCode.TOOL_CATALOG_LIMIT: "O catálogo de ferramentas excede o orçamento do agente. Reduza o catálogo desta tarefa; nenhuma ferramenta foi executada.",
    ErrorCode.CANCELLED: "Execução cancelada. A resposta parcial não foi incorporada ao contexto; envios já realizados não são desfeitos.",
    ErrorCode.PROJECT_UNAVAILABLE: "Catálogo local de projetos indisponível. Confira o armazenamento; a operação não foi concluída.",
    ErrorCode.PROJECT_INVALID: "Operação de projeto inválida. Confira identificador, conteúdo, campos e limites.",
    ErrorCode.PROJECT_NOT_FOUND: "Projeto ou tarefa ausente ou fora do projeto informado.",
    ErrorCode.PROJECT_ARCHIVED: "Projeto arquivado. Reabra-o antes de selecionar ou atualizar tarefas.",
    ErrorCode.MEMORY_UNAVAILABLE: "O armazenamento local da sessão está indisponível ou ocupado. A resposta ou o progresso podem não ter sido salvos; confira o armazenamento.",
    ErrorCode.MEMORY_INVALID: "Operação de memória inválida. Confira o conteúdo, os campos e o escopo.",
    ErrorCode.MEMORY_NOT_FOUND: "Memória ausente, excluída ou fora do escopo atual.",
    ErrorCode.CONFIGURATION: "Configuração inválida. Confira os arquivos, campos e referências.",
    ErrorCode.INVALID_INPUT: "Entrada inválida ou maior que o orçamento de contexto.",
    ErrorCode.UNKNOWN_MODEL: "Modelo ou provedor indisponível na configuração.",
    ErrorCode.INVALID_RESPONSE: "O provedor devolveu uma resposta inválida.",
    ErrorCode.RESPONSE_LIMIT: "A resposta atingiu o limite de tamanho antes de terminar. Peça o texto em partes menores. O trecho incompleto não foi incorporado à conversa nem autorizou ferramentas.",
    ErrorCode.GUARD_BLOCKED: "Envio bloqueado pela política de privacidade.",
    ErrorCode.GUARD_FAILURE: "Não foi possível avaliar o envio. Nenhuma chamada foi realizada.",
    ErrorCode.AUDIT_FAILURE: "Auditoria indisponível. Geração suspensa; reinicie após corrigir o registro.",
    ErrorCode.AUTHORIZATION_DENIED: "Operação não autorizada pela política ou pela permissão desta tarefa.",
    ErrorCode.PROVIDER_FAILURE: "Falha no provedor. A solicitação não foi concluída.",
    ErrorCode.PROVIDER_AUTH: "Credencial ausente, inválida ou sem acesso ao provedor.",
    ErrorCode.PROVIDER_TIMEOUT: "O provedor excedeu o tempo de espera. Não houve nova tentativa automática.",
    ErrorCode.RATE_LIMIT: "Limite do provedor atingido. Envios NVIDIA pausados neste processo; sem nova tentativa automática. Aguarde e confira o serviço antes de iniciar outra sessão.",
    ErrorCode.PROVIDER_UNAVAILABLE: "Modelo ou serviço externo indisponível. Confira a configuração.",
    ErrorCode.EXTERNAL_DISABLED: "Envio externo desabilitado. Use --allow-external somente para a configuração desejada.",
}


class MistError(Exception):
    """Only predefined messages are safe to display or audit."""

    def __init__(self, code: ErrorCode):
        self.code = code
        super().__init__(MESSAGES[code])

class ToolReceiptError(MistError):
    """A process returned an auditable receipt, even though its command failed."""
    def __init__(self,code,outcome):
        super().__init__(code)
        self.outcome=outcome
