"""Mist's existing memory domain over the single authoritative NEMOS store.

TEMP VIEWs expose a bounded legacy-shaped read model; no content is copied to a
second database. Mutations go through NEMOS commands/revisions and transactions.
The legacy domain algorithms and behavioral engines remain shared.
"""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from uuid import UUID,uuid5

from nemos import ErrorCode as NemosCode, MemoryRecord, NemosError, Operation, Scope
from nemos.api import Nemos
from mist.errors import ErrorCode, MistError
from mist.memory import MemoryStore
from mist.memory_types import MemoryItem, MemoryStatus, now
from mist.nemos_bridge import MemoryBridge, BridgeError, CONTRACT, BRIDGE_VERSION
from mist.schemas import EmbeddingSettings
from mist.embeddings import EmbeddingStatus,IndexReport


class NemosMemoryStore(MemoryStore):
    _items_table='mist_items'
    _versions_table='mist_versions'
    _relations_table='mist_relations'
    backend='nemos'

    def __init__(self,directory: Path,*,profile: str,namespace: UUID|None=None,owner: UUID|None=None,embeddings=None,embedding_settings: EmbeddingSettings|None=None):
        if not isinstance(profile,str) or not re.fullmatch(r'[a-f0-9]{64}',profile):
            raise MistError(ErrorCode.MEMORY_INVALID)
        self.directory=Path(directory).absolute();self.profile=profile
        self.embedding_settings=EmbeddingSettings.model_validate_json(embedding_settings.model_dump_json()) if embedding_settings is not None else EmbeddingSettings()
        self._embedding_provider=embeddings;self._owns_embeddings=False;self.last_index_report=None;self.last_recall_result=None;self.last_recall_mode=None
        mode=('local' if embeddings.model.local else 'nvidia') if embeddings is not None else self.embedding_settings.mode
        self._embedding_status=EmbeddingStatus(mode=mode,available=embeddings is not None,reason='configured' if embeddings is not None else 'disabled')
        self.api=None;self._db=None;self.owner=None;self.actor=None;self.last_domain_event=None;self._explicit_revalidation=set()
        if (self.directory/'memory.sqlite3').exists() or (self.directory/'memory.lock').exists():
            raise MistError(ErrorCode.MEMORY_INCOMPATIBLE) # Migration/cutover must be explicit.
        try:
            self.api=Nemos(self.directory,authorize=self._authorize,
                           admin=lambda action:action in ('diagnostics','backup','recover'),
                           namespace=namespace,embeddings=embeddings,verifiers={'mist.run-journal.v1':self._verify_agent_attempt},
                           validate_existing=lambda db,ns:self._preflight_existing(db,ns,owner))
            self.api.hybrid.tuning=self.embedding_settings.recall_tuning
            self.owner=UUID(str(owner)) if owner is not None else self.api.storage.namespace
            self.actor=uuid5(self.owner,'mist.memory.runtime')
            self.namespace=str(self.api.storage.namespace)
            self._db=self.api.storage._db;self._lock=self.api.storage._lock
            self.bridge=MemoryBridge(self.api,owner=self.owner,actor=self.actor,profile=profile)
            self._validate_attachments()
            self._configure_views()
        except MistError:
            self.close();raise
        except (NemosError,BridgeError,ValueError,OSError,sqlite3.Error):
            self.close();raise MistError(ErrorCode.MEMORY_UNAVAILABLE) from None
        except BaseException:
            self.close();raise

    def _authorize(self,grant,scope,operation):
        # Ownership of this private local store is the existing host boundary;
        # a recovered memory cannot supply this callback or tool permissions.
        if self.owner is None or grant.actor!=self.actor or scope.owner!=self.owner or scope.session is not None:return False
        if scope.domain is None:return True
        from mist.agent_memory import domain
        return scope.domain==domain(self.owner,self.profile)

    def _mapper(self,record,*,profile=None):
        source=record.application.source_namespace if record.application else self.api.storage.namespace
        mapper=MemoryBridge(self.api,owner=self.owner,actor=self.actor,
                            profile=profile or self.profile,source_namespace=source)
        mapper._scopes.update(self.bridge._scopes)
        return mapper

    def _preflight_existing(self,db,namespace,requested_owner):
        # Called under the opening transaction and lease, before schema commit.
        # The proxy is sufficient for the bridge's pure projection validator.
        from types import SimpleNamespace
        owner=UUID(str(requested_owner)) if requested_owner is not None else namespace
        api=SimpleNamespace(storage=SimpleNamespace(namespace=namespace))
        for row in db.execute('SELECT payload FROM records'):
            record=MemoryRecord.model_validate_json(row['payload'])
            if record.application is not None and record.application.contract=='mist.agent-experience':
                from mist.agent_memory import validate_record
                try:validate_record(record,owner)
                except ValueError:raise MistError(ErrorCode.MEMORY_INVALID) from None
                continue
            if record.scope.owner!=owner or record.scope.session is not None or record.scope.domain is not None:
                raise MistError(ErrorCode.MEMORY_INVALID)
            if record.application is None or record.application.contract!=CONTRACT:continue
            item=MemoryItem.model_validate_json(record.application.payload)
            typed=item.candidate.preference or item.candidate.relationship
            MemoryBridge(api,owner=owner,actor=uuid5(owner,'mist.memory.runtime'),
                         profile=typed.owner if typed else self.profile,
                         source_namespace=record.application.source_namespace).unproject(record)

    def _validate_attachments(self):
        # No partial ownership adoption or opportunistic rewriting of records.
        with self.api.storage._transaction() as db:
            for row in db.execute('SELECT payload FROM records'):
                record=MemoryRecord.model_validate_json(row['payload'])
                if record.application is not None and record.application.contract=='mist.agent-experience':
                    from mist.agent_memory import validate_record
                    validate_record(record,self.owner)
                    continue # Domain scopes are never delegated by the generic bridge.
                if record.scope.owner!=self.owner or record.scope.session is not None or record.scope.domain is not None:
                    raise MistError(ErrorCode.MEMORY_INVALID)
                self.bridge._scopes.add(record.scope)
                if record.application is None or record.application.contract!=CONTRACT:continue
                item=MemoryItem.model_validate_json(record.application.payload)
                typed=item.candidate.preference or item.candidate.relationship
                self._mapper(record,profile=typed.owner if typed else self.profile).unproject(record)

    def _configure_views(self):
        # UUID and profile are validated above; table names and JSON paths are
        # constants. Application lookup keys are verified projections, not truth.
        owner=str(self.owner);profile=self.profile
        host="json_extract(r.payload,'$.application.payload')"
        condition=(f"json_extract(r.payload,'$.application.contract')='{CONTRACT}' AND "
                   f"json_extract(r.payload,'$.application.version')={BRIDGE_VERSION} AND "
                   f"json_extract(r.scope,'$.owner')='{owner}'")
        visible=(f"(json_extract({host},'$.candidate.preference.owner') IS NULL OR json_extract({host},'$.candidate.preference.owner')='{profile}') AND "
                 f"(json_extract({host},'$.candidate.relationship.owner') IS NULL OR json_extract({host},'$.candidate.relationship.owner')='{profile}')")
        with self.api.storage._transaction() as db:
            # Keep indexed expressions directly on records, rather than behind a
            # subquery alias: SQLite does not match that alias to expression indexes.
            db.execute(f'''CREATE TEMP VIEW mist_items AS
              SELECT r.id,r.revision,
                CASE WHEN json_extract(r.payload,'$.assertion.state')='invalidated' THEN 'archived'
                     ELSE json_extract({host},'$.status') END AS status,
                json_extract({host},'$.candidate.project') AS project,
                json_extract({host},'$.candidate.kind') AS kind,
                json_extract({host},'$.candidate.sensitivity') AS sensitivity,
                json_extract({host},'$.candidate.slot') AS slot,
                json_extract(r.payload,'$.application.lookup_keys[0][1]') AS digest,
                CASE WHEN json_extract(r.payload,'$.application.lookup_keys[1][1]')!=''
                     THEN CAST(json_extract(r.payload,'$.application.lookup_keys[1][1]') AS REAL) ELSE NULL END AS expires,
                {host} AS data,r.payload AS native_payload
              FROM records r WHERE {condition} AND {visible}''')
            db.execute(f'''CREATE TEMP VIEW mist_versions AS
              SELECT r.id,r.revision,{host} AS data,r.payload AS native_payload
              FROM revisions r WHERE {condition} AND {visible}''')
            db.execute("CREATE TEMP VIEW mist_relations AS SELECT parent,child FROM links WHERE kind='derived_from'")
            db.execute(f"CREATE INDEX IF NOT EXISTS mist_host_digest ON records(json_extract(payload,'$.application.lookup_keys[0][1]')) WHERE json_extract(payload,'$.application.contract')='{CONTRACT}'")
            db.execute(f"CREATE INDEX IF NOT EXISTS mist_host_slot ON records(json_extract(json_extract(payload,'$.application.payload'),'$.candidate.slot'),scope) WHERE json_extract(payload,'$.application.contract')='{CONTRACT}'")

    @contextmanager
    def transaction(self):
        try:
            with self.api.storage._transaction() as db:
                changes=db.total_changes
                yield
                if db.total_changes!=changes:
                    db.execute('UPDATE registry.operational SET revision=revision+1')
        except MistError:raise
        except NemosError as error:
            self._db=self.api.storage._db
            code={NemosCode.NOT_FOUND:ErrorCode.MEMORY_NOT_FOUND,NemosCode.SCOPE_DENIED:ErrorCode.AUTHORIZATION_DENIED,
                  NemosCode.INVALID_INPUT:ErrorCode.MEMORY_INVALID,NemosCode.INVALID_TRANSITION:ErrorCode.MEMORY_INVALID,
                  NemosCode.REVISION_CONFLICT:ErrorCode.MEMORY_INVALID,NemosCode.ALREADY_EXISTS:ErrorCode.MEMORY_INVALID,
                  NemosCode.REFERENTIAL_CONFLICT:ErrorCode.MEMORY_INVALID}.get(error.code,ErrorCode.MEMORY_UNAVAILABLE)
            raise MistError(code) from None
        except (BridgeError,ValueError,TypeError,sqlite3.Error,OSError):
            raise MistError(ErrorCode.MEMORY_UNAVAILABLE) from None

    @property
    def database_path(self):return self.directory/'nemos.sqlite3'

    @property
    def embedding_status(self):
        provider=self._embedding_provider
        if provider is None:return self._embedding_status
        closed=bool(getattr(provider,'closed',False));failed=bool(getattr(provider,'failed',False))
        loaded=bool(getattr(provider,'loaded',provider.model.local))
        from mist.nvidia import NVIDIA_REQUEST_GATE
        paused=not provider.model.local and (getattr(NVIDIA_REQUEST_GATE,'paused',False) is True or getattr(provider,'last_http_status',None)==429)
        audit_failed=bool(getattr(provider,'suspended',False))
        remote_failed=not provider.model.local and bool(getattr(provider,'last_request_failed',False))
        http_status=getattr(provider,'last_http_status',None)
        if type(http_status) is not int or not 100<=http_status<=599:http_status=None
        reason=('provider_closed' if closed else 'audit_unavailable' if audit_failed else 'rate_limited' if paused else 'optional_provider_unavailable' if failed else 'remote_error' if remote_failed else
                'budget_disabled' if getattr(provider,'remaining_requests',None)==0 else
                'ready' if loaded else 'configured')
        return self._embedding_status.model_copy(update={'available':not(closed or failed or paused or audit_failed or remote_failed or getattr(provider,'remaining_requests',None)==0),'reason':reason,
            'loaded':loaded and not closed,'remaining_requests':getattr(provider,'remaining_requests',None),'last_http_status':http_status})

    def close(self):
        try:
            if self.api is not None:self.api.close()
        finally:
            self._db=None
            if self._owns_embeddings:
                self._owns_embeddings=False
                close=getattr(self._embedding_provider,'close',None)
                if callable(close):close()

    def _item_record(self,row):
        try:
            record=MemoryRecord.model_validate_json(row['native_payload'])
            self.api.storage._allowed(self.bridge.grant(record.scope),record.scope,Operation.READ)
            item=self._mapper(record).unproject(record)
            # Reuse the old read-model integrity checks against the native view.
            projected=dict(row);projected['data']=item.model_dump_json()
            return super()._item_record(projected)
        except (BridgeError,ValueError):raise MistError(ErrorCode.MEMORY_UNAVAILABLE) from None

    def _save(self,item):
        record=None
        try:record=self.api.storage.get(self.bridge.query(item.id,item.candidate.project))
        except NemosError as error:
            if error.code is not NemosCode.NOT_FOUND:raise
        if record is None:
            self.bridge.create(item)
        else:
            with self.api.storage._transaction() as db:
                for related in self.api.storage._dependents(db,record):self.bridge._scopes.add(related.scope)
                revalidate=record.assertion.state.value=='invalidated' and item.id in self._explicit_revalidation
                self._mapper(record).revise(item,expected_revision=record.revision,
                    reason='mist.explicit_correction' if revalidate else self._reason(item,record),revalidate=revalidate)

    def index_pending(self,project=None,*,limit=None,at=None):
        """One bounded pass over the exact scope, using canonical NEMOS indexing.

        No queue, content mirror or implicit remote fallback. Typed/hidden memory
        remains excluded transitively by the same NEMOS eligibility policy.
        """
        from nemos.recall import LexicalQuery
        from nemos.governance import DisclosureQuery
        cfg=self.embedding_settings;limit=cfg.index_batch_size if limit is None else limit
        if type(limit) is not int or not 1<=limit<=100:raise NemosError(NemosCode.INVALID_INPUT)
        provider=self.api.semantic.provider
        if provider is None:
            report=IndexReport(reason=self.embedding_status.reason);self.last_index_report=report;return report
        try:model=self.api.semantic._model()
        except Exception:
            report=IndexReport(reason='provider_unavailable');self.last_index_report=report;return report
        at=datetime.fromisoformat(now()) if at is None else at
        scope=self.bridge.scope(project);grant=self.bridge.grant(scope)
        query=LexicalQuery(scope=scope,grant=grant,text='index',as_of=at)
        refs=[];scanned=skipped=0;partial=False
        with self.api.storage._transaction() as db:
            self.api.storage._allowed(grant,scope,Operation.READ);self.api.storage._allowed(grant,scope,Operation.INDEX)
            existing=db.execute('SELECT dimension FROM vector_models WHERE model=? AND version=?',(model.id,model.version)).fetchone()
            if existing is not None and existing[0]!=model.dimension:
                report=IndexReport(reason='model_mismatch',model=model);self.last_index_report=report;return report
            rows=db.execute('''SELECT r.id,r.revision FROM records r LEFT JOIN vectors v
                ON v.record_id=r.id AND v.model=? AND v.version=? WHERE r.scope=? AND
                (v.record_id IS NULL OR v.revision!=r.revision) ORDER BY r.id LIMIT ?''',
                (model.id,model.version,self.api.storage._scope(scope),cfg.scan_limit+1)).fetchall()
            partial=len(rows)>cfg.scan_limit;cache={}
            for row in rows[:cfg.scan_limit]:
                scanned+=1
                record=self.api.storage._get(db,self.api.storage.namespace,UUID(row['id']),scope)
                if not self.api.lexical._eligible(db,record,query,True,cache):skipped+=1;continue
                if not model.local and not self.api.storage.can_disclose(DisclosureQuery(target=record.ref(),grant=grant,destination=provider.destination,at=query.as_of)):
                    skipped+=1;continue
                refs.append(record.ref())
                if len(refs)>=limit:
                    partial=partial or scanned<len(rows);break
        attempted=indexed=0;errors=[];budget=False
        for ref in refs:
            if getattr(provider,'remaining_requests',None)==0:budget=True;partial=True;break
            attempted+=1
            try:self.api.semantic.index_record(ref,grant,at=query.as_of);indexed+=1
            except NemosError as error:errors.append(error.code.value)
        reason=('budget_exhausted' if budget else 'indexed' if indexed else 'index_failed' if errors else 'no_eligible_pending_records')
        report=IndexReport(scanned=scanned,attempted=attempted,indexed=indexed,skipped=skipped,partial=partial,
            reason=reason,errors=tuple(errors),model=model)
        self.last_index_report=report;return report

    def recall_scope(self,text,project=None,*,mode=None,refresh=True,allow_remote_embedding=False,
                     embedding_sensitivity='local_only',destination=None,limit=5,at=None,profile='balanced'):
        """Configured native recall in one exact scope; Core packaging is Meta04.

        Query disclosure needs both trusted configuration and explicit call flags,
        plus the existing scope consent/budget/audit checks in the provider.
        """
        from nemos import Sensitivity as NativeSensitivity
        from nemos.recall import LexicalQuery
        from nemos.hybrid import Profile
        if type(refresh) is not bool or type(allow_remote_embedding) is not bool:raise NemosError(NemosCode.INVALID_INPUT)
        mode=self.embedding_settings.retrieval if mode is None else mode
        if mode not in ('lexical','semantic','hybrid'):raise NemosError(NemosCode.INVALID_INPUT)
        scope=self.bridge.scope(project);grant=self.bridge.grant(scope)
        query=LexicalQuery(scope=scope,grant=grant,text=text,as_of=at or datetime.fromisoformat(now()),limit=limit,destination=destination,
            allow_remote_embedding=allow_remote_embedding and self.embedding_settings.allow_remote_queries,
            embedding_sensitivity=NativeSensitivity(embedding_sensitivity))
        provider=self.api.semantic.provider
        remote_allowed=(query.allow_remote_embedding and query.embedding_sensitivity is NativeSensitivity.EXTERNAL_ALLOWED)
        use_model=(mode=='semantic' or (mode=='hybrid' and Profile(profile) is not Profile.FAST))
        if refresh and use_model and provider is not None and (provider.model.local or remote_allowed):
            remaining=getattr(provider,'remaining_requests',None)
            batch=self.embedding_settings.index_batch_size if remaining is None else min(self.embedding_settings.index_batch_size,max(0,remaining-1))
            if batch:self.index_pending(project,limit=batch,at=query.as_of)
        if mode=='lexical':result=self.api.lexical.recall(query)
        elif mode=='semantic':result=self.api.semantic.recall(query)
        else:result=self.api.hybrid.recall(query,profile=Profile(profile))
        self.last_recall_result=result;self.last_recall_mode=mode
        return result

    @staticmethod
    def _reason(item,record):
        if item.candidate.preference is not None:
            return 'mist.preference_declare' if item.candidate.state.value=='declared' else 'mist.preference_observe'
        if item.candidate.relationship is not None:return 'mist.relationship_update'
        if item.status.value!=record.lifecycle.value:return 'mist.lifecycle_update'
        return 'mist.memory_update'

    def _disclosure_allowed(self,item,*,external,cutoff,destination='nvidia-integrate'):
        if not external:return True
        from nemos.governance import DisclosureQuery
        record=self.api.storage.get(self.bridge.query(item.id,item.candidate.project))
        return self.api.storage.can_disclose(DisclosureQuery(target=record.ref(),grant=self.bridge.grant(record.scope),
                                                             destination=destination,at=cutoff))

    def set_consent(self,destination,allowed,*,project=None,expected_revision,at=None):
        with self.transaction():
            return self.bridge.consent(destination,allowed,project=project,expected_revision=expected_revision,at=at)

    def _event(self,operation,item=None):
        # Native create/revise/delete/consent already persist the canonical audit.
        # Reads do not advance the registry's privacy/recovery watermark.
        self.last_domain_event=(operation,str(item.id) if item else None,item.revision if item else None)

    def _mark_superseded(self,item):
        # NEMOS history is immutable; the new head/revision records supersession.
        pass

    def _drop_search(self,key):
        # The NEMOS mutation updates the same FTS index atomically.
        pass

    def _archive_children(self,item_id):
        # Native revision/invalidation/delete processes every authorized descendant
        # in that same transaction, including native records outside this view.
        pass

    def _delete(self,item_id,project=None):
        item=self._get(item_id,project)
        record=self.api.storage.get(self.bridge.query(item.id,item.candidate.project))
        with self.api.storage._transaction() as db:
            descendants=self.api.storage._dependents(db,record)
            for child in descendants:self.bridge._scopes.add(child.scope)
            self.bridge.delete(item.id,expected_revision=record.revision,project=item.candidate.project)
        return len(descendants)

    def replace(self,item_id,candidate,project=None):
        candidate=self._candidate(candidate)
        if candidate.source.origin!='user':raise MistError(ErrorCode.MEMORY_INVALID)
        with self.transaction():
            item=self._get(item_id,project)
            self._explicit_revalidation.add(item.id)
            try:return super().replace(item.id,candidate,project)
            finally:self._explicit_revalidation.discard(item.id)

    def restrict_local(self,item_id,project=None):
        with self.transaction():
            item=self._get(item_id,project)
            from mist.schemas import Sensitivity
            candidate=item.candidate.model_copy(update={'sensitivity':Sensitivity.LOCAL_ONLY})
            self._save(item.model_copy(update={'candidate':candidate,'revision':item.revision+1,'updated_at':now()}))
            self._event('restrict_local',item)

    def agent_scope(self,project=None):
        from mist.agent_memory import domain
        return self.bridge.scope(project).model_copy(update={'domain':domain(self.owner,self.profile)})

    def agent_grant(self,scope):
        from nemos import AccessGrant
        from mist.agent_memory import domain
        if scope.owner!=self.owner or scope.session is not None or scope.domain!=domain(self.owner,self.profile):
            raise MistError(ErrorCode.AUTHORIZATION_DENIED)
        return AccessGrant(actor=self.actor,scope=scope,operations=frozenset(Operation))

    def _verify_agent_attempt(self,request,evidence):
        from mist.agent_memory import verify
        return verify(self,request,evidence)

    def capture_agent_run(self,run_id,*,retention_days=30):
        from mist.agent_memory import capture
        if type(retention_days) is not int or not 1<=retention_days<=365:raise MistError(ErrorCode.MEMORY_INVALID)
        try:return capture(self,UUID(str(run_id)),retention_days=retention_days)
        except sqlite3.Error:raise MistError(ErrorCode.MEMORY_UNAVAILABLE) from None

    def agent_context(self,objective,workspace,*,project=None,destination=None,max_chars=2500):
        from mist.agent_memory import context
        return context(self,objective,workspace,project=project,destination=destination,max_chars=max_chars)

    def validate_agent_context(self,snapshot):
        from mist.agent_memory import validate_snapshot
        return validate_snapshot(self,snapshot)

    def preserve_reading(self,run_id,call_id,**kwargs):
        from mist.research_memory import preserve_reading
        return preserve_reading(self,run_id,call_id,**kwargs)

    def preserve_research_conclusion(self,text,references,**kwargs):
        from mist.research_memory import preserve_conclusion
        return preserve_conclusion(self,text,references,**kwargs)

    def context_fingerprint(self,at=None):
        # Heads/policy/temporal eligibility, independent of vector cache writes.
        at=at or datetime.fromisoformat(now())
        with self._lock:
            records=[MemoryRecord.model_validate_json(r[0]) for r in self._db.execute('SELECT payload FROM records ORDER BY id')]
            policy=[tuple(r) for r in self._db.execute('SELECT scope,destination,allowed,revision,at FROM consents ORDER BY scope,destination')]
            retention=[(r[0],r[1],datetime.fromisoformat(r[1])<=at) for r in self._db.execute('SELECT record_id,purge_after FROM retention ORDER BY record_id')]
            verifications=[(row[0],datetime.fromisoformat(json.loads(row[1])['at'])<=at)
                for row in self._db.execute('SELECT id,payload FROM attempt_verifications ORDER BY id')]
            state=[(str(r.id),r.revision,r.temporal.valid_at(at),r.temporal.updated_at<=at,
                r.temporal.observed_at is None or r.temporal.observed_at<=at,
                all(e.observed_at is None or e.observed_at<=at for e in r.evidence),
                r.episode is None or all(e.occurred_at<=at for e in r.episode.events)) for r in records]
            context={'namespace':self.namespace,'heads':state,'consents':policy,'verifications':verifications}
            if retention:context['retention']=retention # Preserve older fingerprints when no policy exists.
            return hashlib.sha256(json.dumps(context).encode()).hexdigest()

    def validate_context_items(self,items,*,destination=None,at=None):
        # Typed projections are excluded from generic recall but their exact
        # revisions and source permissions still bind the outgoing decision.
        from nemos.governance import DisclosureQuery
        at=at or datetime.fromisoformat(now())
        with self.api.storage._transaction():
            seen=set()
            for item in items:
                if item.id in seen:continue
                seen.add(item.id)
                try:record=self.api.storage.get(self.bridge.query(item.id,item.candidate.project))
                except NemosError:raise MistError(ErrorCode.MEMORY_INVALID) from None
                if (record.revision!=item.revision or record.lifecycle.value not in ('active','candidate')
                        or record.temporal.updated_at>at or not record.temporal.valid_at(at)):
                    raise MistError(ErrorCode.MEMORY_INVALID)
                if destination is not None and not self.api.storage.can_disclose(DisclosureQuery(
                        target=record.ref(),grant=self.bridge.grant(record.scope),destination=destination,at=at)):
                    raise MistError(ErrorCode.MEMORY_INVALID)
                current=self.get(item.id,item.candidate.project)
                if any(parent.id!=item.id and not self._current_source(parent,at,destination is not None)
                       for parent in self._lineage(current,item.candidate.project)):
                    raise MistError(ErrorCode.MEMORY_INVALID)

    def style_context_items(self,project=None,*,destination=None):
        # Existing typed style projection, never generic recall/index/packaging.
        styles=tuple(i for i in self.retrieve('',project,external=False) if i.candidate.style is not None)
        if destination is None:return styles
        from nemos.governance import DisclosureQuery
        at=datetime.fromisoformat(now());visible=[]
        for item in styles:
            record=self.api.storage.get(self.bridge.query(item.id,item.candidate.project))
            if self.api.storage.can_disclose(DisclosureQuery(target=record.ref(),grant=self.bridge.grant(record.scope),destination=destination,at=at)):
                visible.append(item)
        return tuple(visible)

    def assemble_context(self,text,project=None,**kwargs):
        from mist.context_assembly import assemble
        return assemble(self,text,project,**kwargs)

    def revision_fingerprint(self):
        with self._lock:
            rows=self._db.execute('SELECT id,revision,scope FROM records ORDER BY id').fetchall()
            policy=self._db.execute('SELECT revision FROM registry.governance').fetchone()[0]
            # Includes native episodic/procedural records, corrections and privacy.
            return hashlib.sha256(json.dumps({'namespace':self.namespace,'heads':[tuple(row) for row in rows],'policy_revision':policy}).encode()).hexdigest()

    def snapshot(self,path):
        self.api.storage.backup(Path(path))

    def restore(self,path):
        # Replacing an open connection would invalidate attached catalogs and
        # active journals. Recovery is an explicit offline operation (Meta 02).
        raise MistError(ErrorCode.MEMORY_INVALID)
