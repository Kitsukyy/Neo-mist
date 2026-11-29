"""Deterministic feedback over actual tool receipts; never executes code itself."""
import json
from pathlib import PurePosixPath

from mist.files import FileReadError
from mist.tool_contracts import ToolRequest
from mist.verification import check_key, diagnose
from mist.verification_contracts import Diagnostic, VerificationPolicy, VerificationResult, VerificationSummary

_ENVIRONMENT_VERIFIERS=frozenset(('verify_script','verify_python_project'))
_ENVIRONMENT_DIAGNOSTICS=frozenset(('python_environment','python_interpreters'))


class Feedback:
    def __init__(self,tools,policy=None):
        self.tools=tools;self.policy=policy or VerificationPolicy()
        self.checks={};self.required={};self.baseline_tests={};self.baseline_counts={}
        self.failed_operations={};self.executed={};self.history=[];self.corrections=0;self.no_improvement=0
        self.activity=False;self.deferrals=0;self.last=[];self._raw_to_identity={}
        self.package_installs={};self.non_package_effects=False
        self.unverified_edits={}
        self._required_calls=[];self._verification_calls={}
        # Protect tests that belonged to the project before this task. Tests
        # created by this task can themselves contain implementation mistakes.
        # Their collection cannot shrink, and operator criteria still apply.
        try:
            entries,truncated=tools.files.walk(depth=16,limit=200)
            self.initial_files=(None if truncated else {path:tools.files.snapshot(path).digest
                for path,kind in entries if kind=='arquivo'})
        except FileReadError:self.initial_files=None
        for requirement in self.policy.checks:
            call=ToolRequest(name=requirement.tool,arguments=requirement.arguments)
            definition=tools.registry.get(call.name)
            if definition is None or not definition.spec.verification:raise ValueError('Unknown verifier')
            arguments=definition.input_model.model_validate_json(json.dumps(call.arguments))
            canonical=arguments.model_dump(mode='json')
            raw_key=check_key(call.name,canonical)
            identity_key=self.identity_key(call.name,canonical)
            self._required_calls.append(call)
            self.required[identity_key]=call
            self._raw_to_identity[raw_key]=identity_key

    def identity_key(self,name,arguments):
        """Key equivalent auto/.venv checks together only when selection proves they match.

        VerificationResult.check_key remains bound to the exact request. This separate
        internal key lets policy matching and repeat detection recognize an explicit
        .venv as the auto-selected environment, without conflating different setups.
        """
        raw_key=check_key(name,arguments)
        if name not in _ENVIRONMENT_VERIFIERS or arguments.get('environment') not in (None,'.venv'):
            return raw_key
        try:
            manager=self.tools.files.development_environment
            automatic=manager.selected(None)
            explicit=manager.selected('.venv')
        except (FileReadError,OSError):
            # Ambiguous auto selection, missing .venv, and unsafe workspace states
            # retain their distinct request identities.
            return raw_key
        if automatic!=explicit:
            return raw_key
        normalized=dict(arguments);normalized['environment']=explicit
        return check_key(name,normalized)

    def _refresh_identities(self):
        """Re-key required and observed evidence when safe selection changes.

        The check's recorded input digest is deliberately untouched: creating or
        changing an environment invalidates prior proof and automatic_checks will
        require a fresh execution against the new workspace snapshot.
        """
        old_raw_to_identity=self._raw_to_identity
        required={};raw_to_identity={};candidates={}
        for call in self._required_calls:
            arguments=self.canonical(call)
            if arguments is None:continue
            raw=check_key(call.name,arguments)
            identity=self.identity_key(call.name,arguments)
            previous=old_raw_to_identity.get(raw,raw)
            candidates.setdefault(previous,[]).append((raw,identity))
            required[identity]=call
            raw_to_identity[raw]=identity
        for raw,call in self._verification_calls.items():
            arguments=self.canonical(call)
            if arguments is None:continue
            identity=self.identity_key(call.name,arguments)
            previous=old_raw_to_identity.get(raw,raw)
            candidates.setdefault(previous,[]).append((raw,identity))
            raw_to_identity[raw]=identity
        remap={}
        for previous,options in candidates.items():
            targets={identity for _,identity in options}
            if len(targets)==1:
                remap[previous]=next(iter(targets))
                continue
            # A formerly equivalent auto/.venv identity can split if the
            # environment disappears or selection becomes ambiguous. Keep its
            # receipt with the exact raw request it actually verified.
            result=self.checks.get(previous)
            if result is not None:
                remap[previous]=next((identity for raw,identity in options
                                      if raw==result.check_key),previous)
        if remap:
            for name in ('executed','baseline_tests','baseline_counts'):
                values=getattr(self,name)
                setattr(self,name,{remap.get(key,key):value for key,value in values.items()})
            migrated={}
            for key,result in self.checks.items():migrated[remap.get(key,key)]=result
            self.checks=migrated
        self.required=required
        self._raw_to_identity=raw_to_identity

    def current(self):
        try:return self.tools.files.verification_snapshot()[0]
        except FileReadError:return None

    def snapshot(self):
        self._refresh_identities()
        names=('baseline_tests','baseline_counts','failed_operations','executed','history',
               'corrections','no_improvement','activity','deferrals','last','package_installs','non_package_effects',
               'unverified_edits')
        return json.loads(json.dumps({**{name:getattr(self,name) for name in names},
                'initial_files':self.initial_files,
                'checks':{key:result.model_dump(mode='json') for key,result in self.checks.items()},
                'verification_calls':{key:{'name':call.name,'arguments':call.arguments}
                                      for key,call in self._verification_calls.items()}},
                default=lambda value:sorted(value) if isinstance(value,set) else str(value)))

    def restore(self, data):
        # Optional for compatibility with checkpoints written before ad hoc
        # verifier calls were persisted. Required calls remain derivable from
        # the current trusted policy.
        self._verification_calls={}
        self.initial_files=data.get('initial_files')
        for raw,value in data.get('verification_calls',{}).items():
            call=ToolRequest(name=value['name'],arguments=value['arguments'])
            arguments=self.canonical(call)
            if arguments is not None and check_key(call.name,arguments)==raw:
                self._verification_calls[raw]=call
        self._refresh_identities()
        for name in ('baseline_tests','baseline_counts','failed_operations','executed','history',
                     'corrections','no_improvement','activity','deferrals','last'):
            value=data[name]
            if name in ('baseline_tests','baseline_counts','executed'):
                value={self._raw_to_identity.get(key,key):item for key,item in value.items()}
            setattr(self,name,value)
        self.package_installs=data.get('package_installs',{})
        self.non_package_effects=data.get('non_package_effects',False)
        self.unverified_edits=data.get('unverified_edits',{})
        self.checks={self._raw_to_identity.get(key,key):VerificationResult.model_validate_json(json.dumps(value))
                     for key,value in data['checks'].items()}
        # Older checkpoints classified environment inspection as an unresolved
        # execution. Inspection has no effects and its missing-dependency report
        # must not survive as an unrepairable operation after installation.
        self.failed_operations={key:value for key,value in self.failed_operations.items()
            if not (value['name'] in _ENVIRONMENT_DIAGNOSTICS and value.get('effect_state') in ('none','applied'))}
        for pending in self.failed_operations.values():pending['targets']=set(pending['targets'])
        self._refresh_identities()

    def canonical(self,call):
        definition=self.tools.registry.get(call.name)
        if definition is None:return None
        try:return definition.input_model.model_validate_json(json.dumps(call.arguments)).model_dump(mode='json')
        except (ValueError,FileReadError):return None

    def before(self,calls,limits):
        self._refresh_identities()
        version=self.current()
        for call in calls:
            definition=self.tools.registry.get(call.name)
            if (definition is not None and definition.spec.capability=='write'
                    and (self.failed_operations or any(r.status=='failed' for r in self.checks.values()))
                    and limits.reached('max_corrections',self.corrections)):return 'correction_limit'
            arguments=self.canonical(call)
            if arguments is None:continue
            if limits.continuous and definition is not None and definition.spec.capability=='write':
                if any(self.unverified_edits.get(path,0)>=5 for path in self.targets(arguments)):
                    return 'progress_checkpoint_required'
            key=self.identity_key(call.name,arguments)
            if self.executed.get(key)==version and version is not None:
                return 'unchanged_attempt'
            retry=(key in self.executed or definition.spec.verification and key not in self.required and
                   (self.failed_operations or any(r.status=='failed' for r in self.checks.values())))
            if retry and limits.reached('max_corrections',self.corrections):
                return 'correction_limit'
        return None

    def progress_guidance(self):
        pending=sorted(((count,path) for path,count in self.unverified_edits.items() if count>=3),reverse=True)
        if not pending:return ''
        count,path=pending[0]
        return (f'\nO arquivo {path} já recebeu {count} alterações sem verificação funcional aprovada. '
            'Antes de editar esse arquivo novamente, faça uma checagem adequada ao pedido (sem criar teste auxiliar desnecessário) '
            'ou pare e peça ao usuário para observar a versão atual. O contador é por arquivo, não limita o tamanho total da tarefa.')

    @staticmethod
    def targets(arguments):
        result=set()
        if isinstance(arguments.get('path'),str):result.add(arguments['path'])
        for argument in arguments.get('argv',[]):
            absolute=argument.startswith('/workspace/')
            if argument.startswith('/workspace/'):argument=argument[len('/workspace/'):]
            if argument.endswith('.py') and not PurePosixPath(argument).is_absolute() and '..' not in PurePosixPath(argument).parts:
                cwd=arguments.get('cwd','.')
                result.add(argument if absolute else str(PurePosixPath(cwd)/argument))
        return result

    def observe(self,call,outcome):
        self._refresh_identities()
        definition=self.tools.registry.get(call.name)
        arguments=self.canonical(call) or call.arguments
        raw_key=check_key(call.name,arguments)
        if definition is not None and definition.spec.verification:
            self._verification_calls[raw_key]=ToolRequest(name=call.name,arguments=arguments)
        key=self.identity_key(call.name,arguments)
        confirmed_replay=(outcome.effect_state=='none' and outcome.error and outcome.error.code=='replay_blocked'
            and outcome.data and outcome.data.get('existing_operation'))
        if definition is not None and definition.spec.capability in ('write','execute'):self.activity=True
        if (definition is not None and definition.spec.effects!='none'
                and call.name not in ('python_create_environment','python_install_dependencies',
                    'python_install_dependencies_online','install_system_packages')):
            self.non_package_effects=True
        previous=self.checks.get(key)
        had_failures=bool(self.failed_operations or any(r.status=='failed' for r in self.checks.values()))
        result=None
        if definition is not None and definition.spec.verification and outcome.data and outcome.status!='indeterminate':
            result=VerificationResult.model_validate_json(json.dumps(outcome.data))
            if result.call_id!=outcome.call_id or result.check_key!=raw_key:raise ValueError('Invalid verification correlation')
            if result.tests is not None:
                original=(result.test_digests if self.initial_files is None else
                    {path:sha for path,sha in self.initial_files.items() if path in result.test_digests})
                baseline=self.baseline_tests.setdefault(key,original)
                count=self.baseline_counts.setdefault(key,result.tests.run)
                preserved=all(result.test_digests.get(path)==sha for path,sha in baseline.items())
                if ((not preserved and not self.policy.allow_test_changes) or result.tests.run<count):
                    result=result.model_copy(update={'status':'failed' if result.status=='failed' else 'partial','criteria':{**result.criteria,'original_tests_preserved':False},
                        'text':'Resultado parcial: os testes originais mudaram ou a quantidade executada diminuiu.',
                        'diagnostic':Diagnostic(category='test_integrity_changed',summary='Os testes originais mudaram ou a quantidade executada diminuiu.',
                            hints=('restore_original_tests','request_explicit_test_change_policy'))})
                elif preserved:
                    # Additive files increase coverage; an empty initial collection
                    # must not permanently prevent the agent from writing tests.
                    self.baseline_tests[key]={**baseline,**original}
                    self.baseline_counts[key]=max(count,result.tests.run)
            if (previous is not None and previous.status!='verified' and previous.input_digest!=result.input_digest or
                    previous is None and key not in self.required and had_failures):
                self.corrections+=1
            self.checks[key]=result
            self.executed[key]=result.input_digest
            diagnostic=result.diagnostic.model_dump(mode='json')
            signature=lambda r:(r.status,r.diagnostic.category,r.criteria,
                r.tests.model_dump() if r.tests else None)
            comparison=('baseline' if previous is None else 'improved' if previous.status!='verified' and result.status=='verified'
                        else 'no_improvement' if signature(previous)==signature(result) else 'changed')
            if comparison=='no_improvement' and result.status!='verified':self.no_improvement+=1
            elif comparison in ('improved','changed'):self.no_improvement=0
            if result.status=='verified':
                if result.kind=='cli':
                    from mist.runtime_contracts import RunRequest
                    runtime_args=RunRequest.model_validate_json(json.dumps({k:v for k,v in arguments.items() if k in RunRequest.model_fields}))
                    self.failed_operations.pop(check_key('run_command',runtime_args.model_dump(mode='json')),None)
                covered=(set(result.source_digests) if result.kind=='python_project' else
                         {result.scope} if result.kind in ('script','file') else self.targets(arguments))
                for target in covered:
                    self.unverified_edits.pop(target,None)
                for pending in list(self.failed_operations):
                    targets=self.failed_operations[pending]['targets']
                    if targets and targets<=covered and (result.kind!='file' or not self.failed_operations[pending]['execute']):
                        del self.failed_operations[pending]
            observation={'call_id':str(outcome.call_id),'tool':call.name,'verification':result.status,
                'diagnostic':diagnostic,'comparison':comparison,'previous':self.brief(previous) if previous else None,
                'current':self.brief(result),'corrections':self.corrections}
        else:
            process=(outcome.data if call.name in ('run_command','run_host_command','open_python_app') else
                     outcome.data.get('process') if outcome.data and call.name in
                     ('python_interpreters','python_environment','python_create_environment','python_install_dependencies','python_run') else None)
            # Errors and duplicate-effect references are not process receipts.
            # Never infer a fresh process state from their unrelated data keys.
            if not isinstance(process,dict) or 'status' not in process or 'exit_code' not in process:process=None
            if (outcome.error and outcome.error.code not in ('invalid_arguments','unknown_tool','file_not_found','environment_not_found','dependency_cache_missing')
                    and not (call.name in _ENVIRONMENT_DIAGNOSTICS and outcome.effect_state in ('none','applied'))
                    and not (outcome.effect_state=='none' and outcome.error.code in ('file_error','conflict'))
                    and not confirmed_replay
                    and not (definition is not None and definition.spec.capability=='read' and outcome.effect_state=='none')):
                self.failed_operations[key]={'targets':self.targets(arguments),'name':call.name,
                    'execute':definition is not None and definition.spec.capability=='execute',
                    'error_code':outcome.error.code,'effect_state':outcome.effect_state}
            elif outcome.status=='succeeded':self.failed_operations.pop(key,None)
            elif confirmed_replay and self.failed_operations.get(key,{}).get('error_code')=='replay_blocked':
                # Older checkpoints treated a confirmed duplicate as an
                # unresolved operation. The original effect remains historical;
                # remove only that duplicate blocker, never an execution error.
                self.failed_operations.pop(key,None)
            if process is not None:
                log=process.get('stdout','')+'\n'+process.get('stderr','')
                diagnostic=({'category':'process_running','summary':'Processo iniciado; o encerramento ainda não foi observado.',
                             'hints':['application_status'],'excerpt':''} if process['status']=='running' else
                            diagnose(process['status'],process['exit_code'],log).model_dump(mode='json'))
                if outcome.status!='succeeded' and process.get('input_digest'):
                    if key in self.executed and self.executed[key]!=process['input_digest']:self.corrections+=1
                    self.executed[key]=process['input_digest']
            else:diagnostic={'category':outcome.error.code if outcome.error else 'tool_result','summary':outcome.error.message if outcome.error else 'Recibo observado.','hints':[],'excerpt':''}
            observation={'call_id':str(outcome.call_id),'tool':call.name,'verification':'unverified',
                         'diagnostic':diagnostic,'comparison':'not_a_verifier','corrections':self.corrections}
            if (definition is not None and definition.spec.capability=='write' and outcome.status=='succeeded'
                    and outcome.effect_state=='applied'):
                for target in self.targets(arguments):
                    self.unverified_edits[target]=self.unverified_edits.get(target,0)+1
        if call.name=='system_install_status' and outcome.status=='succeeded' and outcome.data:
            package_call_id=str(arguments.get('call_id',''))
            if package_call_id:
                self.package_installs[package_call_id]={
                    'call_id':package_call_id,'state':outcome.data.get('state','unknown'),
                    'manager':outcome.data.get('manager'),'packages':list(outcome.data.get('packages',[])),
                    'installed':list(outcome.data.get('installed',[])),
                }
        self.history.append(observation);self.last.append(observation)
        return observation

    @staticmethod
    def brief(result):
        return {'call_id':str(result.call_id),'status':result.status,'input_digest':result.input_digest,
                'exit_code':result.process.get('exit_code') if result.process else None,
                'tests':result.tests.model_dump(mode='json') if result.tests else None,'criteria':result.criteria}

    def automatic_checks(self,*,recover_stale=False):
        self._refresh_identities()
        current=self.current()
        required=[ToolRequest(name=call.name,arguments=call.arguments) for key,call in self.required.items()
                if key not in self.checks or self.checks[key].input_digest!=current]
        if required or not recover_stale or current is None:return required
        # Continuous tasks may repair earlier model-proposed evidence after a
        # real file change. These are ordinary verifier requests, not reused
        # receipts; the existing Gate and isolated runner authorize each one.
        superseded=self._superseded_checks(current);seen=set();stale=[]
        for call in self._verification_calls.values():
            arguments=self.canonical(call)
            if arguments is None:continue
            key=self.identity_key(call.name,arguments);proof=self.checks.get(key)
            if key in seen or key in self.required or key in superseded or proof is None or proof.input_digest==current:continue
            seen.add(key);stale.append(ToolRequest(name=call.name,arguments=call.arguments))
        return stale

    def bind_required_criteria(self,call):
        """The model selects an execution; operator-owned criteria stay fixed."""
        from mist.verification import RESOURCES
        arguments=self.canonical(call)
        if arguments is None or call.name not in ('verify_cli','verify_script','verify_file'):return call
        criteria=(('expected_text','expected_digest') if call.name=='verify_file'
                  else ('expected_exit','expected_stdout','expected_stderr'))
        ignored=(*RESOURCES,*criteria)
        execution={k:v for k,v in arguments.items() if k not in ignored}
        for required in self.required.values():
            canonical=self.canonical(required)
            if required.name==call.name and canonical is not None and {k:v for k,v in canonical.items() if k not in ignored}==execution:
                if any(arguments.get(k)!=canonical.get(k) for k in criteria):
                    return ToolRequest(name=required.name,arguments=required.arguments)
        return call

    def _superseded_checks(self,current):
        """Resolve criteria revisions using fresh exact evidence, retaining history.

        Operator criteria outrank contradictory model proposals. A model-only
        line terminator can also be corrected after a new exact run of the same
        unchanged program. Match the entire execution, not merely its directory;
        never remove an original test, mandatory criterion or journal receipt.
        """
        from mist.verification import RESOURCES
        result={}
        calls={self.identity_key(call.name,self.canonical(call)):call for call in self._verification_calls.values()
            if self.canonical(call) is not None}
        for key,required in self.required.items():
            proof=self.checks.get(key)
            if required.name not in ('verify_cli','verify_script','verify_file') or proof is None or proof.status!='verified' or proof.input_digest!=current:continue
            criteria=(('expected_text','expected_digest') if required.name=='verify_file'
                      else ('expected_exit','expected_stdout','expected_stderr'))
            expected=self.canonical(required)
            if expected is None:continue
            execution={k:v for k,v in expected.items() if k not in (*criteria,*RESOURCES)}
            for previous,call in calls.items():
                if previous in self.required or previous not in self.checks or call.name!=required.name:continue
                original=self.canonical(call)
                if original is None or {k:v for k,v in original.items() if k not in (*criteria,*RESOURCES)}!=execution:continue
                comparable=all(original.get(k) is None or expected.get(k) is not None for k in criteria)
                conflicting=any(original.get(k) is not None and expected.get(k) is not None and original[k]!=expected[k] for k in criteria)
                if comparable and conflicting:result[previous]=str(proof.call_id)
        # A model's mistaken line terminator is a proposed expectation, not an
        # operator requirement. A NEW exact, successful execution can replace
        # that formatting-only proposal. Never normalize output, waive a
        # mandatory check, drop a criterion, or hide a program/test failure.
        from mist.verification import line_ending_difference
        criteria=('expected_exit','expected_stdout','expected_stderr')
        def line_body(value):
            if not isinstance(value,str):return value
            return value[:-2] if value.endswith('\r\n') else value[:-1] if value.endswith('\n') else value
        def format_key(call,arguments):
            execution={k:v for k,v in arguments.items() if k not in (*criteria,*RESOURCES)}
            return (call.name,json.dumps(execution,sort_keys=True,ensure_ascii=False),
                    *(line_body(arguments.get(name)) for name in criteria))
        # Index witnesses once. Many independent checks in a long task must not
        # cause a quadratic scan at every summary/render/context update.
        candidates={};canonical={}
        for key,call in calls.items():
            proof=self.checks.get(key);expected=self.canonical(call);canonical[key]=expected
            if (call.name in ('verify_script','verify_cli') and proof is not None and proof.status=='verified'
                    and proof.input_digest==current and expected is not None and expected.get('expected_exit')==0):
                identity=format_key(call,expected)
                # A new proof may add an exact stream constraint. Index up to
                # four stronger witnesses; never index removal of an old one.
                for stdout in (identity[3],None) if identity[3] is not None else (None,):
                    for stderr in (identity[4],None) if identity[4] is not None else (None,):
                        candidates[(*identity[:3],stdout,stderr)]=(proof,expected)
        for previous,old_call in calls.items():
            old=self.checks.get(previous);original=canonical[previous]
            if (previous in self.required or previous in result or old_call.name not in ('verify_script','verify_cli')
                    or old is None or old.status!='failed' or old.input_digest!=current
                    or original is None or original.get('expected_exit')!=0
                    or not old.process or old.process.get('status')!='exited' or old.process.get('exit_code')!=0
                    or old.process.get('cleanup_complete') is not True or old.process.get('truncated')
                    or any(not value and name not in ('stdout_matches','stderr_matches') for name,value in old.criteria.items())):continue
            witness=candidates.get(format_key(old_call,original))
            if witness is None:continue
            proof,expected=witness
            changed=[name for name in ('expected_stdout','expected_stderr')
                     if original.get(name) is not None and original.get(name)!=expected.get(name)]
            if changed and all(line_ending_difference(original.get(name),expected.get(name)) for name in changed):
                result[previous]=str(proof.call_id)
        return result

    def summary(self):
        self._refresh_identities()
        current=self.current();verified=failed=partial=stale=0;entries=[]
        superseded=self._superseded_checks(current)
        for key,result in self.checks.items():
            fresh=current is not None and current==result.input_digest
            if key in superseded:
                entries.append({'key':key,'call_id':str(result.call_id),'kind':result.kind,'scope':result.scope,
                    'status':result.status,'current':fresh,'criteria':result.criteria,'required':False,'superseded_by':superseded[key]})
                continue
            if not fresh:stale+=1
            if result.status=='failed':failed+=1
            elif fresh and result.status=='verified':verified+=1
            elif fresh:partial+=1
            entries.append({'key':key,'call_id':str(result.call_id),'kind':result.kind,'scope':result.scope,
                            'status':result.status,'current':fresh,'criteria':result.criteria,
                            'required':key in self.required,
                            'diagnostic':{'category':result.diagnostic.category,'hints':list(result.diagnostic.hints)}})
        package_statuses=[]
        for install_id,item in self.package_installs.items():
            state=item.get('state')
            result_status='verified' if state=='verified' else 'failed' if state in ('failed','cancelled') else 'partial'
            if result_status=='failed':failed+=1
            elif result_status=='partial':partial+=1
            package_statuses.append(result_status)
            entries.append({'key':'package-install:'+install_id,'call_id':install_id,'kind':'package_install',
                'scope':item.get('manager') or 'unknown','status':result_status,'current':True,
                'packages':item.get('packages',[]),'installed':item.get('installed',[]),'required':False})
        pending=sum(1 for key in self.required if key not in self.checks or
                    self.checks[key].status!='verified' or self.checks[key].input_digest!=current)
        unresolved=len(self.failed_operations)
        covered={(r.kind,r.scope) for key,r in self.checks.items() if key not in superseded and r.status=='verified' and r.input_digest==current}
        blocking_partial=any(r.status=='partial' and r.input_digest==current and (r.kind,r.scope) not in covered for key,r in self.checks.items() if key not in superseded)
        package_only_verified=(bool(package_statuses) and all(value=='verified' for value in package_statuses)
            and not self.non_package_effects and not self.required and not unresolved)
        if package_only_verified:
            verified+=len(package_statuses)
        status=('failed' if failed or unresolved else 'partial' if blocking_partial or stale or pending else
                'verified' if verified or package_only_verified else 'unverified')
        text={'verified':('Dependências instaladas e conferidas pelo gerenciador.' if package_only_verified else
                 'Verificações aprovadas nos critérios registrados e na versão atual dos arquivos.'),
              'partial':'Resultado parcial: há verificações incompletas, desatualizadas ou obrigatórias pendentes.',
              'failed':'Resultado não comprovado: há falhas observadas ainda sem resolução.',
              'unverified':'Resultado não verificado por critérios observáveis.'}[status]
        return VerificationSummary(status=status,verified=verified,failed=failed,partial=partial,stale=stale,
            unresolved_operations=unresolved,pending_required=pending,corrections=self.corrections,
            scope='required_checks' if self.required else 'registered_checks' if self.checks else
                'package_installs' if package_only_verified else 'none',text=text,checks=tuple(entries))
