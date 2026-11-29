"""Offline, explicit-label evaluation and conservative profile selection."""
import math
from uuid import UUID
from pydantic import AwareDatetime, Field, model_validator
from nemos.contracts import ErrorCode, NemosError
from nemos.hybrid import Profile
from nemos.models import Model, Scope


class Trial(Model):
    query_id: UUID
    relevant: frozenset[UUID] = Field(min_length=1, max_length=1000)
    baseline: tuple[UUID, ...] = Field(max_length=100)
    candidate: tuple[UUID, ...] = Field(max_length=100)
    @model_validator(mode='after')
    def unique(self):
        if len(set(self.baseline)) != len(self.baseline) or len(set(self.candidate)) != len(self.candidate):
            raise ValueError('duplicate ranked result')
        return self


class Scores(Model):
    recall: float = Field(ge=0, le=1, allow_inf_nan=False)
    mrr: float = Field(ge=0, le=1, allow_inf_nan=False)
    ndcg: float = Field(ge=0, le=1, allow_inf_nan=False)


class Assessment(Model):
    trials: int = Field(ge=1, strict=True)
    k: int = Field(ge=1, le=100, strict=True)
    baseline: Scores
    candidate: Scores


def evaluate(trials: tuple[Trial, ...], k: int) -> Assessment:
    """Compute paired metrics against caller-supplied, trusted binary labels."""
    if not isinstance(trials,(tuple,list)) or type(k) is not int or not 1 <= k <= 100 or not 1 <= len(trials) <= 10000:
        raise NemosError(ErrorCode.INVALID_INPUT)
    if any(not isinstance(t,Trial) for t in trials):raise NemosError(ErrorCode.INVALID_INPUT)
    trials = tuple(Trial.model_validate_json(t.model_dump_json()) for t in trials)
    if len({t.query_id for t in trials}) != len(trials): raise NemosError(ErrorCode.INVALID_INPUT)
    def metrics(side):
        recall=[]; reciprocal=[]; ndcg=[]
        for t in trials:
            ranking=getattr(t,side)[:k]
            grades=[int(item in t.relevant) for item in ranking]
            recall.append(sum(grades)/len(t.relevant))
            first=next((n for n,v in enumerate(grades,1) if v),None)
            reciprocal.append(1/first if first else 0)
            ideal=sum(1/math.log2(i+2) for i in range(min(k,len(t.relevant))))
            ndcg.append(sum(v/math.log2(i+2) for i,v in enumerate(grades))/ideal)
        n=len(trials)
        return Scores(recall=sum(recall)/n,mrr=sum(reciprocal)/n,ndcg=sum(ndcg)/n)
    return Assessment(trials=len(trials),k=k,baseline=metrics('baseline'),candidate=metrics('candidate'))


class Configuration(Model):
    version: int = Field(ge=1,strict=True)
    profile: Profile
    previous: Profile | None = None


def select(current: Configuration, candidate: Profile, assessment: Assessment, *,
           minimum_trials: int = 30, minimum_gain: float = 0.02) -> Configuration:
    """Require improvement in all metrics; labels and holdout are integrator duties."""
    if (type(minimum_trials) is not int or minimum_trials < 1 or type(minimum_gain) not in (int,float)
            or not math.isfinite(minimum_gain) or minimum_gain <= 0):
        raise NemosError(ErrorCode.INVALID_INPUT)
    if candidate == current.profile or assessment.trials < minimum_trials:
        return current
    old=assessment.baseline; new=assessment.candidate
    if not (new.ndcg >= old.ndcg+minimum_gain and new.recall >= old.recall and new.mrr >= old.mrr):
        return current
    return Configuration(version=current.version+1,profile=candidate,previous=current.profile)


def rollback(current: Configuration) -> Configuration:
    if current.previous is None: raise NemosError(ErrorCode.INVALID_TRANSITION)
    return Configuration(version=current.version+1,profile=current.previous,previous=current.profile)


class EvaluationDataset(Model):
    id: UUID
    scope: Scope
    baseline: Profile
    candidate: Profile
    k: int = Field(ge=1,le=100,strict=True)
    trials: tuple[Trial,...] = Field(min_length=1,max_length=10000)
    @model_validator(mode='after')
    def distinct(self):
        if self.baseline==self.candidate:raise ValueError('same strategy')
        return self


class EvaluationSummary(Model):
    dataset_id: UUID
    baseline: Profile
    candidate: Profile
    assessment: Assessment
    accepted: bool = Field(strict=True)
    @model_validator(mode='after')
    def distinct(self):
        if self.baseline==self.candidate:raise ValueError('same strategy')
        if self.accepted:
            old=self.assessment.baseline;new=self.assessment.candidate
            if self.assessment.trials<30 or new.ndcg<old.ndcg+0.02 or new.recall<old.recall or new.mrr<old.mrr:
                raise ValueError('insufficient evidence')
        return self


class EvaluationEntry(Model):
    summary: EvaluationSummary
    actor: UUID
    at: AwareDatetime


class AdaptationLedger:
    """Locally persist controlled decisions using an injected trusted holdout loader.

    The loader is the trust boundary for dataset provenance and labels. It must
    return immutable, independently labelled holdouts, never raw model feedback.
    Only aggregates and a dataset ID are stored; raw rankings are not persisted.
    """
    MINIMUM_TRIALS=30
    MINIMUM_GAIN=0.02
    @staticmethod
    def _latest(db,key):
        from datetime import datetime
        rows=db.execute('SELECT at FROM strategy_history WHERE scope=? UNION ALL SELECT at FROM strategy_evaluations WHERE scope=?',(key,key)).fetchall()
        return max((datetime.fromisoformat(row[0]) for row in rows),default=None)
    def __init__(self,store,load_holdout):
        if not callable(load_holdout):raise NemosError(ErrorCode.INVALID_INPUT)
        self.store=store;self.load_holdout=load_holdout

    def initialize(self,scope,grant,*,at,profile=Profile.BALANCED) -> Configuration:
        from pydantic import AwareDatetime,TypeAdapter
        from nemos.models import AccessGrant,Operation,Scope
        at=TypeAdapter(AwareDatetime).validate_python(at);scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        config=Configuration(version=1,profile=profile);store=self.store;key=store._scope(scope)
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.GOVERN)
            if db.execute('SELECT 1 FROM strategy_configs WHERE scope=?',(key,)).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
            db.execute('INSERT INTO strategy_configs VALUES(?,?,?)',(key,1,config.model_dump_json()))
            db.execute('INSERT INTO strategy_history VALUES(?,?,?,?,?)',(key,1,config.model_dump_json(),str(grant.actor),at.isoformat()))
            store._governance_event(db,grant,scope,'strategy_initialize',at,'strategy',1)
            return config

    def current(self,scope,grant) -> Configuration:
        from nemos.models import AccessGrant,Operation,Scope
        scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        with self.store._transaction() as db:
            self.store._allowed(grant,scope,Operation.READ)
            row=db.execute('SELECT payload FROM strategy_configs WHERE scope=?',(self.store._scope(scope),)).fetchone()
            if row is None:raise NemosError(ErrorCode.NOT_FOUND)
            return Configuration.model_validate_json(row[0])

    def history(self,scope,grant) -> tuple[tuple[Configuration,...], tuple[EvaluationEntry,...]]:
        from nemos.models import AccessGrant,Operation,Scope
        scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        key=self.store._scope(scope)
        with self.store._transaction() as db:
            self.store._allowed(grant,scope,Operation.GOVERN)
            configs=tuple(Configuration.model_validate_json(r[0]) for r in db.execute('SELECT payload FROM strategy_history WHERE scope=? ORDER BY version',(key,)))
            evaluations=tuple(EvaluationEntry(summary=EvaluationSummary.model_validate_json(r['assessment']),actor=UUID(r['actor']),at=r['at'])
                for r in db.execute('SELECT assessment,actor,at FROM strategy_evaluations WHERE scope=? ORDER BY rowid',(key,)))
            return configs,evaluations

    def evaluate_and_select(self,scope,grant,*,dataset_id: UUID,expected_version: int,at) -> tuple[Configuration,Assessment]:
        from datetime import datetime
        from pydantic import AwareDatetime,TypeAdapter
        from nemos.models import AccessGrant,Operation,Scope
        at=TypeAdapter(AwareDatetime).validate_python(at);scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        if not isinstance(dataset_id,UUID) or type(expected_version) is not int or expected_version<1:raise NemosError(ErrorCode.INVALID_INPUT)
        store=self.store;key=store._scope(scope)
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.GOVERN)
            row=db.execute('SELECT version FROM strategy_configs WHERE scope=?',(key,)).fetchone()
            if row is None:raise NemosError(ErrorCode.NOT_FOUND)
            if row[0]!=expected_version:raise NemosError(ErrorCode.REVISION_CONFLICT)
            if db.execute('SELECT 1 FROM strategy_evaluations WHERE scope=? AND dataset_id=?',(key,str(dataset_id))).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
        try:
            dataset=self.load_holdout(dataset_id)
            if not isinstance(dataset,EvaluationDataset):raise ValueError('invalid dataset')
            dataset=EvaluationDataset.model_validate_json(dataset.model_dump_json())
        except Exception:raise NemosError(ErrorCode.INVALID_INPUT) from None
        if dataset.id!=dataset_id:raise NemosError(ErrorCode.INVALID_INPUT)
        if dataset.scope!=scope:raise NemosError(ErrorCode.SCOPE_DENIED)
        assessment=evaluate(dataset.trials,dataset.k)
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.GOVERN)
            row=db.execute('SELECT version,payload FROM strategy_configs WHERE scope=?',(key,)).fetchone()
            if row is None or row['version']!=expected_version:raise NemosError(ErrorCode.REVISION_CONFLICT)
            if db.execute('SELECT 1 FROM strategy_evaluations WHERE scope=? AND dataset_id=?',(key,str(dataset_id))).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
            current=Configuration.model_validate_json(row['payload'])
            last=self._latest(db,key)
            if (last is not None and last>at) or dataset.baseline is not current.profile:raise NemosError(ErrorCode.INVALID_INPUT)
            selected=select(current,dataset.candidate,assessment,minimum_trials=self.MINIMUM_TRIALS,minimum_gain=self.MINIMUM_GAIN)
            changed=selected!=current
            summary=EvaluationSummary(dataset_id=dataset.id,baseline=dataset.baseline,candidate=dataset.candidate,assessment=assessment,accepted=changed)
            db.execute('INSERT INTO strategy_evaluations VALUES(?,?,?,?,?,?)',(key,str(dataset.id),summary.model_dump_json(),int(changed),str(grant.actor),at.isoformat()))
            if changed:
                db.execute('UPDATE strategy_configs SET version=?,payload=? WHERE scope=?',(selected.version,selected.model_dump_json(),key))
                db.execute('INSERT INTO strategy_history VALUES(?,?,?,?,?)',(key,selected.version,selected.model_dump_json(),str(grant.actor),at.isoformat()))
            store._governance_event(db,grant,scope,'strategy_evaluate',at,str(dataset.id),selected.version)
            return selected,assessment

    def rollback(self,scope,grant,*,expected_version: int,at) -> Configuration:
        from datetime import datetime
        from pydantic import AwareDatetime,TypeAdapter
        from nemos.models import AccessGrant,Operation,Scope
        at=TypeAdapter(AwareDatetime).validate_python(at);scope=Scope.model_validate_json(scope.model_dump_json());grant=AccessGrant.model_validate_json(grant.model_dump_json())
        if type(expected_version) is not int or expected_version<1:raise NemosError(ErrorCode.INVALID_INPUT)
        store=self.store;key=store._scope(scope)
        with store._transaction() as db:
            store._allowed(grant,scope,Operation.GOVERN)
            row=db.execute('SELECT version,payload FROM strategy_configs WHERE scope=?',(key,)).fetchone()
            if row is None:raise NemosError(ErrorCode.NOT_FOUND)
            if row['version']!=expected_version:raise NemosError(ErrorCode.REVISION_CONFLICT)
            last=self._latest(db,key)
            if last is not None and last>at:raise NemosError(ErrorCode.INVALID_INPUT)
            config=rollback(Configuration.model_validate_json(row['payload']))
            db.execute('UPDATE strategy_configs SET version=?,payload=? WHERE scope=?',(config.version,config.model_dump_json(),key))
            db.execute('INSERT INTO strategy_history VALUES(?,?,?,?,?)',(key,config.version,config.model_dump_json(),str(grant.actor),at.isoformat()))
            store._governance_event(db,grant,scope,'strategy_rollback',at,'strategy',config.version)
            return config
