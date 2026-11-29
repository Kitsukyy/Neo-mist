from dataclasses import dataclass
from typing import Literal
from types import MappingProxyType

from mist.errors import ErrorCode, MistError
from mist.schemas import Effort, ModelConfig

SUPER_MODEL = "nvidia/nemotron-3-super-120b-a12b"
ULTRA_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
ANSWER_RESERVE = 256


@dataclass(frozen=True)
class ResponsePolicy:
    """Product intent and current execution limit, independent of any provider."""
    effort: Effort
    priority: Literal["latency", "proportional", "rigor"]
    instructions: str
    max_model_calls: int = 1
    tools_enabled: bool = False


RESPONSE_POLICIES = MappingProxyType({
    Effort.INSTANT: ResponsePolicy(Effort.INSTANT, "latency",
        "Modo Instantâneo: responda diretamente ao pedido, sem planejamento narrado ou "
        "detalhes não solicitados. Preserve todas as restrições, verificações essenciais "
        "e o formato e a extensão pedidos; não invente informação para responder rápido."),
    Effort.DIRECT: ResponsePolicy(Effort.DIRECT, "proportional",
        "Modo Direto: identifique o objetivo e as restrições relevantes e entregue uma "
        "resposta completa e proporcional ao pedido. Confira a consistência entre a "
        "conclusão e a justificativa; apresente somente a resposta, sem tentativas abandonadas."),
    Effort.IN_DEPTH: ResponsePolicy(Effort.IN_DEPTH, "rigor",
        "Modo Aprofundar: dedique maior atenção às premissas, restrições e alternativas "
        "relevantes; verifique internamente a conclusão e sua justificativa. Explicite "
        "incerteza quando não puder confirmar um resultado. Entregue uma síntese final "
        "proporcional ao pedido, sem rascunhos de raciocínio; mantenha a resposta curta "
        "quando isso for solicitado. Não crie etapas desnecessárias para perguntas simples."),
})

# Existing experimental controls, not quality-qualified defaults for all models.
# Provider translation remains separate from the product policies above.
_SUPER_CONTROLS = MappingProxyType({
    Effort.INSTANT: ("none", None),
    Effort.DIRECT: ("low", 128),
    Effort.IN_DEPTH: ("high", 2048),
})


# Declared capabilities are model-specific; availability and quality require
# separate real evaluation. This does not select a model or change a default.
_NVIDIA_CONTROLS = MappingProxyType({
    SUPER_MODEL: _SUPER_CONTROLS,
    ULTRA_MODEL: MappingProxyType({
        Effort.INSTANT: ("none", None),
        Effort.DIRECT: ("medium", -1),
        Effort.IN_DEPTH: ("high", -1),
    }),
})


def response_policy(effort: Effort | None) -> ResponsePolicy | None:
    if effort is None:
        return None
    if not isinstance(effort, Effort):
        raise MistError(ErrorCode.INVALID_INPUT)
    return RESPONSE_POLICIES[effort]


@dataclass(frozen=True)
class EffortPlan:
    reasoning_effort: Literal["none", "low", "medium", "high"] | None
    reasoning_budget: int | None
    simulated: bool


def resolve_effort(model: ModelConfig, effort: Effort | None,
                   max_output_tokens: int) -> EffortPlan | None:
    """Resolve one request without changing its model, timeout or output ceiling."""
    policy = response_policy(effort)
    if policy is None:
        return None
    simulated = model.provider == "fake" and not model.external and model.destination == "offline"
    supported = (model.provider == "nvidia" and model.external
                 and model.destination == "nvidia-integrate" and model.model_id in _NVIDIA_CONTROLS)
    if not simulated and not supported:
        # Universal response policy still applies in Core. Unknown capabilities
        # mean no mode-specific native parameters, not a rejected response mode.
        return EffortPlan(None, None, False)
    controls = _SUPER_CONTROLS if simulated else _NVIDIA_CONTROLS[model.model_id]
    reasoning, budget = controls[policy.effort]
    # The offline FakeModel only exercises the selection flow; its limits do not
    # describe a provider request. Real calls must fit the requested budget and
    # answer reserve instead of silently making two levels equivalent.
    if budget is not None and not simulated:
        minimum = ANSWER_RESERVE + max(0, budget)
        if max_output_tokens < minimum:
            # Product modes remain usable under smaller configured ceilings.
            # Omit the incompatible native binding rather than shrinking it,
            # changing the model or rejecting the universal response policy.
            return EffortPlan(None, None, False)
    # -1 disables the internal forced cutoff; it does not reserve answer tokens
    # or remove the total output ceiling. Truncated responses remain invalid.
    return EffortPlan(reasoning, budget, simulated)
