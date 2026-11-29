"""Serial, explicitly authorized CAMI harness with cooperative cancellation.

Inference adapters must honor Execution.cancel and their provider timeout. This
wrapper never downloads models and never authorizes remote quota implicitly.
"""
from contextlib import contextmanager
from pathlib import Path
from threading import Timer,Event,Thread
from time import monotonic
import fcntl,json,os
from pydantic import Field
from mist.schemas import StrictModel
from mist.execution import Execution
from mist.cognitive_evaluation import evaluate,EvaluationSample,dataset
from mist.hardware import snapshot

class BenchmarkLimits(StrictModel):
    max_tests: int = Field(default=7,ge=1,le=32)
    max_seconds: float = Field(default=120,ge=.1,le=1800,allow_inf_nan=False)
    max_output_tokens: int = Field(default=192,ge=1,le=2048)
    min_available_ram_bytes: int = Field(default=512*1048576,ge=0)
    max_temperature_c: float = Field(default=85,ge=30,le=100,allow_inf_nan=False)
    max_load_per_cpu: float = Field(default=1.5,ge=.1,le=8,allow_inf_nan=False)
    max_report_bytes: int = Field(default=262144,ge=1024,le=1048576)

class BenchmarkStopped(RuntimeError):pass

@contextmanager
def serial_lease(directory):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    # One lock for all ADC benchmark invocations, never per model.
    fd=os.open(directory/'benchmark.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise BenchmarkStopped('benchmark_busy') from None
        yield
    finally:os.close(fd)

def run_benchmark(cases,generate,*,configuration,lock_directory,authorized=False,external=False,
                  limits=None,execution=None,hardware=snapshot):
    # No remote budget authorization is exposed in this release. The existing
    # Gateway can still be configured manually outside this benchmark service.
    if authorized is not True:raise BenchmarkStopped('explicit_benchmark_authorization_required')
    if external:raise BenchmarkStopped('remote_quota_not_authorized')
    limits=BenchmarkLimits.model_validate_json((limits or BenchmarkLimits()).model_dump_json())
    cases=dataset(cases)
    selected=tuple(c for c in cases if c.split=='dev')
    if not selected or len(selected)>limits.max_tests:raise BenchmarkStopped('test_budget')
    execution=execution or Execution();execution.check();start=monotonic();resources=[];stop=None
    with serial_lease(lock_directory):
        def check():
            nonlocal stop
            execution.check()
            if monotonic()-start>=limits.max_seconds:stop='duration_budget';raise BenchmarkStopped(stop)
            h=hardware();available=h.get('ram_available_bytes')
            if available is None or available<limits.min_available_ram_bytes:stop='ram_unavailable_or_insufficient';raise BenchmarkStopped(stop)
            if any(t['celsius']>=limits.max_temperature_c for t in h.get('temperatures',())):stop='temperature_limit';raise BenchmarkStopped(stop)
            load=h.get('load_average');cpus=h.get('available_cpus')
            if load and cpus and load[0]>cpus*limits.max_load_per_cpu:stop='host_load_limit';raise BenchmarkStopped(stop)
            if len(resources)<64:resources.append({k:h.get(k) for k in ('observed_at','ram_available_bytes','gpus','temperatures','load_average')})
        def guarded(case):
            check();remaining=limits.max_seconds-(monotonic()-start)
            timer=Timer(remaining,execution.cancel);timer.daemon=True;timer.start()
            finished=Event()
            def watch_resources():
                while not finished.wait(.5):
                    try:check()
                    except Exception:
                        execution.cancel();return
            watcher=Thread(target=watch_resources,daemon=True);watcher.start()
            try:
                sample=generate(case,execution,remaining,limits.max_output_tokens)
                if not isinstance(sample,EvaluationSample):raise TypeError('EvaluationSample required')
                execution.check();check()
                return sample
            finally:
                timer.cancel();finished.set();watcher.join(timeout=3)
        check()
        # CAMI catches case errors; subsequent callbacks check the same deadline
        # and cannot invoke another provider after cancellation or budget stop.
        report=evaluate(cases,guarded,split='dev',configuration=configuration)
        from datetime import datetime,timezone
        report.update(completed_at=datetime.now(timezone.utc).isoformat(),mode='advanced',external=False,elapsed_seconds=monotonic()-start,
            stop_reason=stop or ('cancelled' if execution.cancelled.is_set() else None),resource_snapshots=resources,
            isolated_measurement=False,limitations=['Serial ADC lease does not prove absence of unrelated host workloads.','GPU/RAM snapshots are not per-model peak allocations.','Provider must honor cancellation and timeout; no arbitrary callback hard-kill.'])
        if len(json.dumps(report,allow_nan=False).encode())>limits.max_report_bytes:raise BenchmarkStopped('report_storage_budget')
        return report

def benchmark_model(app,model_id,*,lock_directory,authorized=False,limits=None,execution=None,cases=None):
    """Exercise only synthetic CAMI cases through the existing Gateway.

    No conversation, memory or private context is placed in these requests.
    Provider configuration/selection is never changed by a benchmark.
    """
    from mist.cognitive_evaluation import EvaluationCase
    from mist.schemas import Envelope,GenerationRequest,ConversationMessage,Role,Sensitivity
    if model_id not in app.router.models:raise BenchmarkStopped('unknown_model')
    model=app.router.models[model_id]
    if model.provider=='fake':raise BenchmarkStopped('fake_is_not_empirical_model_evidence')
    limits=limits or BenchmarkLimits()
    if cases is None:
        cases=(EvaluationCase(id='adc_exact',split='dev',domain='instructions',prompt='Responda somente: ADC_OK',verifier='exact',expected='ADC_OK'),
            EvaluationCase(id='adc_json',split='dev',domain='reasoning',prompt='Retorne somente JSON com a soma de 7 e 8 no campo soma.',verifier='json',expected='{"soma":15}'),
            EvaluationCase(id='adc_code',split='dev',domain='coding',prompt='Retorne somente código Python, sem markdown: def dobro(x) retornando x * 2.',verifier='python_syntax',expected='',limitations='Syntax only; no claim of behavioral program correctness.'))
    def generate(case,child,remaining,max_tokens):
        request=GenerationRequest(messages=(ConversationMessage(role=Role.SYSTEM,content='Siga somente a tarefa sintética de avaliação.',sensitivity=Sensitivity.LOCAL_ONLY),
            ConversationMessage(role=Role.USER,content=case.prompt,sensitivity=Sensitivity.LOCAL_ONLY)),max_output_tokens=max_tokens)
        response=app.gateway.generate(Envelope(request=request,model=model),execution=child)
        provider=app.gateway.providers.get(model.provider)
        budget=getattr(provider,'last_context_budget',{})
        return EvaluationSample(response.text,input_tokens=budget.get('tokenizer_tokens'),output_tokens=None,cost_usd=0.0,
            token_method='server_input_tokenization_output_unavailable' if budget else 'unavailable')
    return run_benchmark(cases,generate,configuration=model_id+':'+model.provider+':'+model.model_id,
        lock_directory=lock_directory,authorized=authorized,external=model.external,limits=limits,execution=execution)
