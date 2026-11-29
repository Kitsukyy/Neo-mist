"""Local personality administration through the existing authorization path."""
import json
from mist.errors import ErrorCode, MistError
from mist.output import strict_json
from mist.personality import TRAITS
from mist.schemas import PersonalityTraits

HELP = ('/personality show | effective | history | events\n'
        '/personality update {"expected_revision":1,"traits":{"formality":"marked"}}\n'
        '/personality rollback REVISAO REVISAO_ATUAL\n'
        '/personality reset REVISAO_ATUAL\n'
        'Níveis: restrained, balanced, marked. Ajustam expressão, sem conceder permissões.')


def personality_command(app, line, *, authorizer, execution):
    _, _, rest = line.partition(' ')
    operation, _, argument = rest.strip().partition(' ')
    engine = app.personality
    if not operation:
        return HELP
    if operation in ('show', 'effective', 'history', 'events') and not argument:
        app._refresh_identity()
        if operation == 'show':
            return engine.profile.model_dump_json(indent=2)
        if operation == 'effective':
            return engine.resolve().model_dump_json(indent=2)
        values = engine.events() if operation == 'events' else [p.model_dump(mode='json') for p in engine.history()]
        return json.dumps(values, ensure_ascii=False, indent=2)
    if not app._agent_task_lock.acquire(blocking=False):
        raise MistError(ErrorCode.AGENT_BUSY)
    try:
        kwargs = {}
        try:
            if operation == 'update':
                if len(argument.encode('utf-8')) > 4096:
                    raise ValueError('Oversized command')
                data = strict_json(argument)
                if (type(data) is not dict or set(data) != {'expected_revision', 'traits'}
                        or type(data['traits']) is not dict or not data['traits'] or set(data['traits']) - set(TRAITS)):
                    raise ValueError('Invalid change')
                current = engine.refresh()
                kwargs['traits'] = PersonalityTraits.model_validate_json(json.dumps({**current.traits.model_dump(), **data['traits']}))
                expected = data['expected_revision']
            elif operation == 'rollback':
                target, expected = map(int, argument.split())
                kwargs['target'] = target
            elif operation == 'reset':
                expected = int(argument)
                kwargs['reset'] = True
            else:
                raise ValueError('Invalid command')
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise MistError(ErrorCode.IDENTITY_INVALID) from None
        result = engine.change(expected_revision=expected, authorizer=authorizer, execution=execution, **kwargs)
        app._refresh_identity()
        execution.publish('notice', 'Personalidade persistente atualizada; contexto anterior limpo. Permissões preservadas.')
        return result.model_dump_json(indent=2)
    finally:
        app._agent_task_lock.release()
