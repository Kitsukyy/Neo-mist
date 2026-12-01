"""Explicit local operator commands; never registered as model tools."""
import json

from mist.errors import ErrorCode, MistError
from mist.output import strict_json
from mist.schemas import IdentityCore, Sensitivity

HELP = ('/identity show | history | events\n'
        '/identity update {"expected_revision":1,"core":{"purpose":"...","role":"..."},"sensitivity":"local_only"}\n'
        '/identity rollback REVISAO REVISAO_ATUAL\n'
        'Alterações exigem autorização por operação; não alteram permissões. Envio externo do núcleo exige sensitivity="external_allowed" explícito.')


def identity_command(app, line, *, authorizer, execution):
    _, _, rest = line.partition(' ')
    operation, _, argument = rest.strip().partition(' ')
    if not operation:
        return HELP
    identity = app.identity
    if operation == 'show' and not argument:
        return identity.refresh().model_dump_json(indent=2)
    if operation in ('history', 'events') and not argument:
        if identity.store is None:
            raise MistError(ErrorCode.IDENTITY_UNAVAILABLE)
        values = (identity.store.events() if operation == 'events' else
                  [{'revision': s.revision, 'sensitivity': s.sensitivity.value}
                   for s in identity.store.history()])
        return json.dumps(values, ensure_ascii=False, indent=2)
    if not app._agent_task_lock.acquire(blocking=False):
        raise MistError(ErrorCode.AGENT_BUSY)
    try:
        if operation == 'update':
            try:
                if len(argument.encode('utf-8')) > 4096:
                    raise ValueError('Oversized identity command')
                data = strict_json(argument)
                if (type(data) is not dict or set(data) - {'expected_revision', 'core', 'sensitivity'}
                        or 'expected_revision' not in data or type(data.get('core')) is not dict
                        or not data['core'] or set(data['core']) - {'purpose', 'role'}):
                    raise ValueError('Invalid identity change')
                current = identity.refresh()
                core = IdentityCore.model_validate_json(json.dumps({**current.core.model_dump(mode='json'), **data['core']}))
                sensitivity = Sensitivity(data.get('sensitivity', 'local_only'))
            except (ValueError, TypeError, RecursionError, UnicodeError):
                raise MistError(ErrorCode.IDENTITY_INVALID) from None
            result = identity.update(core, expected_revision=data['expected_revision'],
                sensitivity=sensitivity, authorizer=authorizer, execution=execution)
        elif operation == 'rollback':
            try:
                target, expected = map(int, argument.split())
            except (ValueError, TypeError):
                raise MistError(ErrorCode.IDENTITY_INVALID) from None
            result = identity.rollback(target, expected_revision=expected, authorizer=authorizer, execution=execution)
        else:
            raise MistError(ErrorCode.IDENTITY_INVALID)
        app._refresh_identity()
        execution.publish('notice', 'Núcleo persistente atualizado; contexto anterior limpo. Permissões preservadas.')
        return result.model_dump_json(indent=2)
    finally:
        app._agent_task_lock.release()
