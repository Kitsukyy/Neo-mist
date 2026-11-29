"""Bounded SSE and NDJSON decoding shared by real provider adapters."""
import socket

from mist.errors import ErrorCode, MistError
from mist.output import strict_json

# Bound a single frame, not the total transport overhead of a valid generation.
# The decoder discards each frame as it yields it. Provider deadlines, output
# contracts and cancellation remain responsible for the generation as a whole.
MAX_STREAM_BYTES = 1_000_000


def interrupt_connection(connection, sock=None):
    sock = sock if sock is not None else connection.sock
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    connection.close()


def documents(response, execution, remaining, *, sse):
    pending = b''
    while True:
        execution.check()
        remaining()
        chunk = response.read1(4096)
        execution.check()
        remaining()
        if not chunk:
            break
        pending += chunk
        while b'\n' in pending:
            line, pending = pending.split(b'\n', 1)
            if len(line)>MAX_STREAM_BYTES:raise MistError(ErrorCode.INVALID_RESPONSE)
            yield from _line(line.rstrip(b'\r'), sse)
        if len(pending)>MAX_STREAM_BYTES:raise MistError(ErrorCode.INVALID_RESPONSE)
    if pending.strip():
        yield from _line(pending.rstrip(b'\r'), sse)


def _line(line, sse):
    if not line or (sse and not line.startswith(b'data:')):
        return
    data = line[5:].strip() if sse else line
    if data == b'[DONE]':
        return
    try:
        doc = strict_json(data.decode('utf-8'))
        if not isinstance(doc, dict):
            raise ValueError()
        yield doc
    except (ValueError, UnicodeError, RecursionError):
        raise MistError(ErrorCode.INVALID_RESPONSE) from None


def chat_completion_text(response, execution, remaining, *, secret):
    text, finished = '', False
    for doc in documents(response, execution, remaining, sse=True):
        try:
            choices = doc['choices']
            if not choices and 'usage' in doc:
                continue
            if len(choices) != 1:
                raise ValueError()
            choice = choices[0]
            delta = choice['delta']
            if finished:
                # NIM JSON mode can repeat an empty terminal marker. It conveys
                # no additional content or authority and is safe to normalize.
                if (choice.get('finish_reason') == 'stop' and delta.get('content') in (None, '')
                        and not delta.get('tool_calls') and not delta.get('function_call')
                        and delta.get('role', 'assistant') == 'assistant'):
                    continue
                raise ValueError()
            if delta.get('tool_calls') or delta.get('function_call'):
                raise ValueError()
            if delta.get('role', 'assistant') != 'assistant':
                raise ValueError()
            fragment = delta.get('content') or ''
            if not isinstance(fragment, str):
                raise ValueError()
            text += fragment
            if len(text) > 131072 or secret in text:
                raise ValueError()
            # Hold a possible split credential until subsequent bytes disambiguate it.
            safe_end = len(text)
            for size in range(1, min(len(secret), len(text)) + 1):
                if text.endswith(secret[:size]):
                    safe_end = len(text) - size
            reason = choice.get('finish_reason')
            if reason is not None:
                if reason == 'length':
                    raise MistError(ErrorCode.RESPONSE_LIMIT)
                if reason != 'stop':
                    raise ValueError()
                finished = True
                safe_end = len(text)
            if fragment or finished:
                execution.emit('replace', text[:safe_end])
        except (KeyError, TypeError, ValueError, AttributeError):
            raise MistError(ErrorCode.INVALID_RESPONSE) from None
    if not finished or not text.strip():
        raise MistError(ErrorCode.INVALID_RESPONSE)
    return text

# Compatibility for existing provider imports and clients.
nvidia_text = chat_completion_text
