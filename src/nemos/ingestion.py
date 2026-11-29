"""Explicit, local ingestion with per-item transactions and idempotency."""
import hashlib
import json
import unicodedata
from enum import StrEnum
from uuid import UUID

from pydantic import Field, ValidationError, model_validator
from nemos.contracts import ErrorCode, NemosError
from nemos.models import AccessGrant, MemoryRecord, Model, Operation, Origin, RecordRef
from nemos.serialization import dumps, loads


class IngestStatus(StrEnum):
    CREATED='created'
    DUPLICATE='duplicate'
    REPLAYED='replayed'
    SKIPPED='skipped'
    FAILED='failed'


class IngestCommand(Model):
    key: UUID
    selected: bool = Field(strict=True)
    record: MemoryRecord
    grant: AccessGrant

    @model_validator(mode='after')
    def validate_request(self):
        if self.record.revision!=1 or self.grant.scope!=self.record.scope or Operation.CREATE not in self.grant.operations:
            raise ValueError('invalid creation authority or revision')
        if self.selected and not self.record.evidence: raise ValueError('ingestion requires provenance')
        return self


class IngestResult(Model):
    status: IngestStatus
    ref: RecordRef | None = None
    error: ErrorCode | None = None

    @model_validator(mode='after')
    def consistent(self):
        if self.status in (IngestStatus.CREATED,IngestStatus.DUPLICATE,IngestStatus.REPLAYED):
            if self.ref is None or self.error is not None: raise ValueError('invalid result')
        elif self.status is IngestStatus.FAILED:
            if self.ref is not None or self.error is None: raise ValueError('invalid result')
        elif self.ref is not None or self.error is not None: raise ValueError('invalid result')
        return self


def _normal(record):
    content=unicodedata.normalize('NFC',record.assertion.content.replace('\r\n','\n').replace('\r','\n')).strip()
    data=record.model_dump();data['assertion']['content']=content
    return MemoryRecord.model_validate(data)


def _fingerprint(record, *, request):
    data=record.model_dump(mode='json')
    if not request:
        # Exact semantics, not equivalence. Recording time and generated ID are
        # not facts about the assertion; validity, observation and sources are.
        data.pop('id');data['temporal'].pop('recorded_at');data['temporal'].pop('updated_at')
    encoded=json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


class MemoryIngestor:
    """Use trusted selection and the store's authenticated transaction boundary."""
    def __init__(self, store): self.store=store

    def ingest(self, command: IngestCommand) -> IngestResult:
        command=IngestCommand.model_validate_json(command.model_dump_json())
        if not command.selected:return IngestResult(status=IngestStatus.SKIPPED)
        record=_normal(command.record);store=self.store
        request_hash=_fingerprint(record,request=True);scope=store._scope(record.scope)
        with store._transaction() as db:
            store._allowed(command.grant,record.scope,Operation.CREATE)
            if record.namespace!=store.namespace:raise NemosError(ErrorCode.INVALID_INPUT)
            from datetime import datetime
            for origin in {e.source.origin for e in record.evidence if e.source.origin is not Origin.USER}:
                consent=db.execute('SELECT allowed,at FROM consents WHERE scope=? AND destination=?',(scope,'ingestion.'+origin.value)).fetchone()
                if consent is None or not consent['allowed'] or datetime.fromisoformat(consent['at'])>record.temporal.recorded_at:
                    raise NemosError(ErrorCode.SCOPE_DENIED)
            previous=db.execute('SELECT fingerprint,record_id,revision,status FROM registry.ingestion WHERE key=? AND scope=?',
                                (str(command.key),scope)).fetchone()
            if previous:
                if previous['status']=='deleted':raise NemosError(ErrorCode.ALREADY_EXISTS)
                if previous['fingerprint']!=request_hash:raise NemosError(ErrorCode.REVISION_CONFLICT)
                store._allowed(command.grant,record.scope,Operation.READ)
                value=store._get(db,record.namespace,UUID(previous['record_id']),record.scope)
                ref=RecordRef(namespace=value.namespace,id=value.id,revision=previous['revision'],scope=value.scope)
                return IngestResult(status=IngestStatus.REPLAYED,ref=ref)
            if db.execute('SELECT 1 FROM registry.deleted WHERE id=? UNION SELECT 1 FROM records WHERE id=?',
                          (str(record.id),str(record.id))).fetchone():raise NemosError(ErrorCode.ALREADY_EXISTS)
            semantic_hash=_fingerprint(record,request=False);duplicate=None
            for row in db.execute('SELECT payload FROM records WHERE scope=? ORDER BY id',(scope,)):
                candidate=loads(row['payload'])
                if _fingerprint(candidate,request=False)==semantic_hash:
                    duplicate=candidate;break
            if duplicate is not None:
                store._allowed(command.grant,record.scope,Operation.READ)
                result=IngestResult(status=IngestStatus.DUPLICATE,ref=duplicate.ref())
            else:
                store._refs(db,record,command.grant);store._save(db,record)
                store._event(db,'ingest',record,command.grant,record.temporal.recorded_at)
                result=IngestResult(status=IngestStatus.CREATED,ref=record.ref())
            db.execute('INSERT INTO registry.ingestion VALUES(?,?,?,?,?,?)',
                (str(command.key),scope,request_hash,str(result.ref.id),result.ref.revision,result.status.value))
            return result

    def batch(self, commands) -> tuple[IngestResult,...]:
        """Commit each selected item independently; errors do not expose content."""
        if not isinstance(commands,(tuple,list)) or len(commands)>100:
            raise NemosError(ErrorCode.INVALID_INPUT)
        results=[]
        for raw in commands:
            try:
                command=IngestCommand.model_validate(raw)
                results.append(self.ingest(command))
            except NemosError as exc:
                results.append(IngestResult(status=IngestStatus.FAILED,error=exc.code))
            except (ValueError,TypeError,ValidationError):
                results.append(IngestResult(status=IngestStatus.FAILED,error=ErrorCode.INVALID_INPUT))
        return tuple(results)
