"""Strict JSON round trip of a single versioned record."""
import json
from pydantic import ValidationError
from nemos.contracts import ErrorCode, NemosError
from nemos.models import MemoryRecord


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('duplicate key')
        result[key] = value
    return result


def dumps(record: MemoryRecord) -> str:
    return record.model_dump_json()


def loads(payload: str | bytes) -> MemoryRecord:
    try:
        obj = json.loads(payload, object_pairs_hook=_object, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid constant')))
        if not isinstance(obj, dict): raise ValueError('object required')
        version = obj.get('schema_version')
        if type(version) is not int or version not in (1,2,3):
            raise NemosError(ErrorCode.UNSUPPORTED_VERSION)
        return MemoryRecord.model_validate(obj)
    except NemosError:
        raise
    except (ValueError, TypeError, RecursionError, UnicodeError, ValidationError):
        raise NemosError(ErrorCode.INVALID_INPUT) from None
