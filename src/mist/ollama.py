"""Ollama on a fixed loopback destination; never falls back to a remote API."""
import http.client
import json
from time import monotonic

from mist.errors import ErrorCode, MistError
from mist.execution import Execution
from mist.streaming import documents, interrupt_connection


class OllamaProvider:
    def __init__(self, *, timeout=45, max_tokens=512, port=11434):
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.port = port

    def generate(self, envelope):
        return self.generate_stream(envelope, Execution())

    def generate_stream(self, envelope, execution):
        if (envelope.model.external or envelope.model.provider != 'ollama'
                or envelope.model.destination != 'ollama-local'):
            raise MistError(ErrorCode.GUARD_BLOCKED)
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=self.timeout)
        response = None
        deadline = monotonic() + self.timeout
        def remaining():
            execution.check()
            seconds = deadline - monotonic()
            if seconds <= 0:
                raise MistError(ErrorCode.PROVIDER_TIMEOUT)
            connection.timeout = seconds
            if connection.sock is not None:
                connection.sock.settimeout(seconds)
        execution.interrupt_with(lambda: interrupt_connection(connection))
        try:
            remaining()
            payload = {'model': envelope.model.model_id,
                       'messages': [{'role': m.role.value, 'content': m.content}
                                    for m in envelope.request.messages],
                       'stream': True, 'options': {'num_predict': min(self.max_tokens, envelope.request.max_output_tokens or self.max_tokens)}}
            if envelope.request.output_contract is not None:
                payload['format'] = envelope.request.output_contract.json_schema()
            body = json.dumps(payload)
            connection.request('POST', '/api/chat', body=body.encode(),
                               headers={'Content-Type': 'application/json'})
            remaining()
            active_socket = connection.sock
            execution.interrupt_with(lambda: interrupt_connection(connection, active_socket))
            execution.check()
            response = connection.getresponse()
            if response.status != 200:
                raise MistError(ErrorCode.PROVIDER_UNAVAILABLE)
            text, finished = '', False
            for doc in documents(response, execution, remaining, sse=False):
                if finished or 'error' in doc:
                    raise MistError(ErrorCode.INVALID_RESPONSE)
                message = doc.get('message', {})
                fragment = message.get('content', '')
                if (message.get('role', 'assistant') != 'assistant' or message.get('tool_calls')
                        or not isinstance(fragment, str)):
                    raise MistError(ErrorCode.INVALID_RESPONSE)
                text += fragment
                if len(text) > 32000:
                    raise MistError(ErrorCode.INVALID_RESPONSE)
                if fragment:
                    execution.emit('delta', fragment)
                if doc.get('done') is True:
                    if doc.get('done_reason', 'stop') != 'stop':
                        raise MistError(ErrorCode.INVALID_RESPONSE)
                    finished = True
            if not finished or not text.strip():
                raise MistError(ErrorCode.INVALID_RESPONSE)
            return text
        except TimeoutError:
            execution.check()
            raise MistError(ErrorCode.PROVIDER_TIMEOUT) from None
        except (OSError, http.client.HTTPException):
            execution.check()
            raise MistError(ErrorCode.PROVIDER_UNAVAILABLE) from None
        except (ValueError, AttributeError, TypeError):
            raise MistError(ErrorCode.INVALID_RESPONSE) from None
        finally:
            if response is not None:
                response.close()
            execution.interrupt_with(None)
            connection.close()
