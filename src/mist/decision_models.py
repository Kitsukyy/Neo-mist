"""Projection of CAMI selection, without another routing algorithm."""
from mist.decision import Alternative,DecisionRequest,DecisionPolicy,DecisionEngine

def project_routing(models,routing):
    excluded=dict(routing.excluded)
    request=DecisionRequest(objective='Model selection by CAMI',scope='model_routing',
        context='CAMI reason: '+routing.reason+'; evidence digests: '+','.join(routing.evidence_sha256),
        alternatives=tuple(Alternative(id=key,available=key not in excluded,
            criteria={'upstream_selection':1.0 if key==routing.selected else 0.0},
            constraints=(excluded[key],) if key in excluded else ()) for key in models),manual=routing.selected)
    result=DecisionEngine().evaluate(request,DecisionPolicy(weights={'upstream_selection':1.0}))
    return result.model_copy(update={'rationale':'CAMI:'+routing.reason,'uncertainty':('Delegated CAMI selection; upstream utility is not calibrated confidence.',)})

def publish_routing(execution,result,*,scope):
    from mist.decision import publish_decision
    request=result.request.model_copy(update={'scope':scope})
    publish_decision(execution,result.model_copy(update={'request':request}))
