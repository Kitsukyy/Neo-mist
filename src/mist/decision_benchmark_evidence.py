"""Explicit host review of empirical benchmark reports before CAMI use."""
from datetime import datetime,timezone,timedelta
import hashlib,json
from mist.model_intelligence import observations_from_evaluation,RoutingRequirements,select
from mist.decision_benchmark import BenchmarkStopped

def apply_reviewed_report(app,report,*,model_id,comparison_group,available,confirmed=False,at=None):
    if confirmed is not True or type(available) is not bool:raise BenchmarkStopped('explicit_evidence_review_required')
    if model_id not in app.router.models:raise BenchmarkStopped('unknown_model')
    model=app.router.models[model_id]
    if model.external or model.provider=='fake' or report.get('external') is not False:raise BenchmarkStopped('local_empirical_report_required')
    at=at or datetime.now(timezone.utc)
    completed=datetime.fromisoformat(report['completed_at'])
    if completed.tzinfo is None or completed>at or at-completed>timedelta(hours=1):raise BenchmarkStopped('stale_or_future_benchmark')
    if report.get('stop_reason') or report['configuration']!=model.id+':'+model.provider+':'+model.model_id:raise BenchmarkStopped('incomplete_or_mismatched_benchmark')
    rows=observations_from_evaluation(model_id,report,comparison_group=comparison_group,available=available)
    if not rows:raise BenchmarkStopped('no_measured_domains')
    app.router.observations=tuple(o for o in app.router.observations if o.model_id!=model_id)+rows
    app.router.observation_expiry[model_id]=(at+timedelta(hours=1)).isoformat()
    return {'model_id':model_id,'observations':[o.model_dump(mode='json') for o in rows],
        'expires_at':app.router.observation_expiry[model_id],'report_sha256':hashlib.sha256(json.dumps(report,sort_keys=True,allow_nan=False).encode()).hexdigest(),
        'availability_source':'explicit_host_declaration','comparison_source':'host_reviewed_group','configuration_scope':'current_console_session'}

def recommend(app,requirements,*,manual=None):
    requirements=RoutingRequirements.model_validate_json(requirements.model_dump_json())
    app.router.prune_adc_observations()
    preferred=app.selected_model or app.settings.primary_model
    return select(app.router.models,preferred,requirements,app.router.observations,manual=manual)
