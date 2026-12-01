from mist.schemas import ModelConfig, RouterMode, Settings


class Router:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.models = {model.id: model for model in settings.models}
        self.observations = ()
        self.observation_expiry = {}
        self.last_decision = None
        self.last_adc_decision = None

    def select(self, text: str, mode: RouterMode) -> ModelConfig:
        use_primary = mode is RouterMode.PRIMARY
        if mode is RouterMode.AUTO:
            use_primary = len(text) > 600 or any(
                term in text.casefold()
                for term in ("planeje", "arquitetura", "analise", "compare", "passo a passo")
            )
        model_id = self.settings.primary_model if use_primary else self.settings.fast_model
        return self.models[model_id]


    def select_contextual(self, text, mode, requirements, *, manual=None):
        from mist.model_intelligence import select
        self.prune_adc_observations()
        preferred = self.select(text, mode).id
        self.last_decision = select(self.models, preferred, requirements, self.observations, manual=manual)
        from mist.decision_models import project_routing
        self.last_adc_decision=project_routing(self.models,self.last_decision)
        return self.models[self.last_decision.selected]

    def prune_adc_observations(self,at=None):
        from datetime import datetime,timezone
        at=at or datetime.now(timezone.utc)
        expired={k for k,v in self.observation_expiry.items() if datetime.fromisoformat(v)<=at}
        self.observations=tuple(o for o in self.observations if o.model_id not in expired)
        for k in expired:self.observation_expiry.pop(k,None)
