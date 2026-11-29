import http.client
import hashlib
import json
import re
import ssl
from contextlib import contextmanager
from threading import RLock
from time import monotonic, sleep

from mist.errors import ErrorCode, MistError
from mist.effort import resolve_effort
from mist.schemas import Envelope, Speed

HOST = "integrate.api.nvidia.com"
PATH = "/v1/chat/completions"
DESTINATION = "nvidia-integrate"
MAX_RESPONSE_BYTES = 1_000_000
MIN_REQUEST_INTERVAL = 2.1
MAX_IDLE_SECONDS = 30.0


class NvidiaRequestGate:
    """One in-flight request and spaced starts across this process's adapters."""

    def __init__(self, *, clock=monotonic, wait=sleep):
        self._clock = clock
        self._wait = wait
        self._lock = RLock()
        self._next_start = 0.0
        self._last_start = None
        self._paused = False

    @contextmanager
    def slot(self, execution=None, *, min_interval=MIN_REQUEST_INTERVAL):
        if type(min_interval) not in (int,float) or not MIN_REQUEST_INTERVAL<=min_interval<=120:
            raise ValueError('Invalid request interval')
        # Hold through the response: queued calls must observe a preceding 429.
        if execution is None:
            self._lock.acquire()
        else:
            execution.check()
            while not self._lock.acquire(timeout=.05):execution.check()
        try:
            if execution is not None:execution.check()
            if self._paused:
                raise MistError(ErrorCode.RATE_LIMIT)
            target=max(self._next_start,self._last_start+min_interval if self._last_start is not None else self._next_start)
            while (remaining := target - self._clock()) > 0:
                if execution is not None:execution.check()
                self._wait(min(remaining,.05) if execution is not None else remaining)
            self._last_start=self._clock()
            self._next_start = self._last_start + min_interval
            yield
        finally:self._lock.release()

    @property
    def paused(self):
        # A non-blocking status observation; authorization remains under slot().
        return self._paused

    def pause(self):
        with self._lock:
            self._paused = True

    def mark_start(self, *, min_interval=MIN_REQUEST_INTERVAL):
        with self._lock:
            # TLS/payload preparation can take time after acquiring the slot.
            self._last_start=self._clock()
            self._next_start = self._last_start + min_interval


# Shared by FAST, PRIMARY and every application instance in this process.
NVIDIA_REQUEST_GATE = NvidiaRequestGate()


class NvidiaProvider:
    """Fixed TLS destination; bounded JSON/SSE, without redirects, retries or proxies."""

    def __init__(self, api_key: str, *, timeout: float = 45.0, max_tokens: int = 512, min_interval: float = MIN_REQUEST_INTERVAL):
        if not isinstance(api_key, str) or not re.fullmatch(r"nvapi-[A-Za-z0-9_-]{20,200}", api_key):
            raise MistError(ErrorCode.PROVIDER_AUTH)
        if not 1 <= timeout <= 120 or not 1 <= max_tokens <= 32768:
            raise MistError(ErrorCode.CONFIGURATION)
        if type(min_interval) not in (int,float) or not MIN_REQUEST_INTERVAL<=min_interval<=120:
            raise MistError(ErrorCode.CONFIGURATION)
        self._api_key = api_key
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.min_interval = min_interval
        self.last_usage: dict[str, int] | None = None
        self.last_finish_reason: str | None = None
        self.last_timings: dict[str, float | bool | str] = {}
        self.last_body_sha256: str | None = None
        self.last_http_status: int | None = None
        self._connection = None
        self._ssl_context = None
        self._idle_since = 0.0

    def close(self):
        # The shared gate also serializes closing an in-use pooled transport.
        with NVIDIA_REQUEST_GATE._lock:
            self._discard_connection()
            self._ssl_context = None

    def _discard_connection(self):
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass

    def generate(self, envelope: Envelope) -> str:
        return self._run(envelope)

    def generate_stream(self, envelope, execution):
        return self._run(envelope, execution)

    def _run(self, envelope, execution=None):
        self.last_usage = None
        self.last_finish_reason = None
        self.last_timings = {}
        self.last_body_sha256 = None
        self.last_http_status = None
        start = monotonic()
        model = envelope.model
        if model.provider != "nvidia" or not model.external or model.destination != DESTINATION:
            raise MistError(ErrorCode.GUARD_BLOCKED)
        resolve_effort(model, envelope.request.effort, self.max_tokens)
        with NVIDIA_REQUEST_GATE.slot(execution,min_interval=self.min_interval):
            self.last_timings['gate_wait_ms'] = (monotonic() - start) * 1000
            try:
                return (self._generate(envelope, execution) if execution is not None
                        else self._generate(envelope))
            finally:
                self.last_timings['total_ms'] = (monotonic() - start) * 1000

    def _payload(self, envelope: Envelope) -> dict:
        """Build generation controls without opening transport or changing state."""
        model = envelope.model
        payload = {
            "model": model.model_id,
            "messages": [{"role": message.role.value, "content": message.content}
                         for message in envelope.request.messages],
            "max_tokens": min(self.max_tokens, envelope.request.max_output_tokens or self.max_tokens), "temperature": 0.2, "stream": False,
        }
        # Hosted Super 3.5's published text/tool example uses these controls.
        # Keep other models' existing sampling; this never changes the route.
        if model.model_id=='nvidia/nemotron-3.5-super-vl-120b-a12b':
            payload.update(temperature=1.0,top_p=0.95)
        if envelope.request.native_tools:
            from mist.native_protocol import payload_tools,payload_messages
            payload.update(messages=payload_messages(envelope.request.messages,envelope.request.native_tools),
                tools=payload_tools(envelope.request.native_tools),tool_choice='auto',parallel_tool_calls=False)
        elif envelope.request.output_contract is not None:
            payload["response_format"] = {'type':'json_object'} if model.structured_output=='json_object' else {
                "type": "json_schema",
                "json_schema": {"name": "mist_output", "strict": True,
                                "schema": envelope.request.output_contract.json_schema()},
            }
        plan = resolve_effort(model, envelope.request.effort, payload['max_tokens'])
        if plan is not None and plan.reasoning_effort is not None:
            payload["reasoning_effort"] = plan.reasoning_effort
            if plan.reasoning_budget is not None:
                payload["reasoning_budget"] = plan.reasoning_budget
        elif plan is None and model.enable_thinking is not None:
            payload["chat_template_kwargs"] = {"enable_thinking": model.enable_thinking}
        return payload

    def _generate(self, envelope: Envelope, execution=None) -> str:
        start = monotonic()
        deadline = start + self.timeout
        optimized = envelope.request.speed is Speed.OPTIMIZED
        payload = self._payload(envelope)
        if execution is not None:
            execution.check()
            payload["stream"] = (getattr(execution,'structured_streaming',True) or envelope.request.output_contract is None)
            if not payload['stream'] and envelope.request.output_contract is not None and not envelope.request.native_tools:
                # Compatibility repair after malformed guided output. JSON mode
                # does not enforce schemas remotely; the original local contract
                # and tool validation still apply before any effect is possible.
                payload['response_format']={'type':'json_object'}
                if getattr(execution,'structured_repair',0)>1:
                    # Some deployments also return malformed JSON in JSON mode.
                    # Fall back to the contract's prompt instructions; strict
                    # local validation remains mandatory, with the same budget.
                    payload.pop('response_format')
        self.last_timings['streaming']=payload['stream']
        self.last_timings['output_format']=payload.get('response_format',{}).get('type','text')
        connection = None
        response = None
        keep_connection = False
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            # A hash allows paired evaluations to verify the serialized request
            # without retaining its contents or any authorization header.
            self.last_body_sha256 = hashlib.sha256(body).hexdigest()
            if not optimized:
                self._discard_connection()
                self._ssl_context = None
            elif self._connection is not None and (
                    monotonic() - self._idle_since >= MAX_IDLE_SECONDS or self._connection.sock is None):
                self._discard_connection()
            reused = optimized and self._connection is not None
            if reused:
                connection, self._connection = self._connection, None
            else:
                context = self._ssl_context if optimized else None
                if context is None:
                    context = ssl.create_default_context()
                    if optimized:
                        self._ssl_context = context
                connection = http.client.HTTPSConnection(HOST, timeout=self.timeout, context=context)
            if execution is not None:
                from mist.streaming import interrupt_connection
                execution.interrupt_with(lambda: interrupt_connection(connection))
                execution.check()
            self.last_timings['connection_reused'] = reused
            self.last_timings['prepare_ms'] = (monotonic() - start) * 1000
            self._remaining(connection, deadline)
            NVIDIA_REQUEST_GATE.mark_start(min_interval=self.min_interval)
            send_start = monotonic()
            connection.request("POST", PATH, body=body,
                               headers={"Authorization": "Bearer " + self._api_key,
                                        "Content-Type": "application/json", "Accept": "application/json"})
            self.last_timings['request_ms'] = (monotonic() - send_start) * 1000
            self._remaining(connection, deadline)
            header_start = monotonic()
            if execution is not None:
                active_socket = connection.sock
                execution.interrupt_with(lambda: interrupt_connection(connection, active_socket))
                execution.check()
            response = connection.getresponse()
            self.last_http_status = response.status if type(response.status) is int and 100 <= response.status <= 599 else None
            self._remaining(connection, deadline)
            self.last_timings['headers_ms'] = (monotonic() - header_start) * 1000
            if response.status in (401, 403):
                raise MistError(ErrorCode.PROVIDER_AUTH)
            if response.status == 429:
                NVIDIA_REQUEST_GATE.pause()
                raise MistError(ErrorCode.RATE_LIMIT)
            if response.status in (404, 410, 502, 503, 504):
                raise MistError(ErrorCode.PROVIDER_UNAVAILABLE)
            if response.status != 200:
                # Never read or expose an error body, location or response headers.
                raise MistError(ErrorCode.PROVIDER_FAILURE)
            if payload['stream']:
                if 'text/event-stream' not in response.getheader('Content-Type', '').lower():
                    raise MistError(ErrorCode.INVALID_RESPONSE)
                if envelope.request.native_tools:
                    from mist.native_protocol import stream
                    text=stream(response,execution,lambda:self._remaining(connection,deadline),definitions=envelope.request.native_tools,secret=self._api_key)
                    self.last_finish_reason=execution.native_finish_reason
                else:
                    from mist.streaming import nvidia_text
                    text = nvidia_text(response, execution, lambda: self._remaining(connection, deadline),secret=self._api_key)
                    self.last_finish_reason = 'stop'
                return text
            if "application/json" not in response.getheader("Content-Type", "").lower():
                raise MistError(ErrorCode.INVALID_RESPONSE)
            chunks, size = [], 0
            read_start = monotonic()
            while True:
                self._remaining(connection, deadline)
                chunk = response.read1(min(16384, MAX_RESPONSE_BYTES + 1 - size))
                self._remaining(connection, deadline)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise MistError(ErrorCode.INVALID_RESPONSE)
                chunks.append(chunk)
            self.last_timings['read_ms'] = (monotonic() - read_start) * 1000
            parse_start = monotonic()
            document = json.loads(b"".join(chunks))
            usage = document.get("usage") if isinstance(document, dict) else None
            if isinstance(usage, dict):
                metrics = {name: value for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                           if type(value := usage.get(name)) is int and value >= 0}
                details = usage.get("completion_tokens_details")
                if isinstance(details, dict) and type(details.get("reasoning_tokens")) is int:
                    if details["reasoning_tokens"] >= 0:
                        metrics["reasoning_tokens"] = details["reasoning_tokens"]
                self.last_usage = metrics or None
            choices = document["choices"]
            if not isinstance(choices, list) or len(choices) != 1:
                raise MistError(ErrorCode.INVALID_RESPONSE)
            choice = choices[0]
            reason = choice.get("finish_reason")
            if reason in ("stop", "length", "tool_calls", "content_filter"):
                self.last_finish_reason = reason
            if reason == 'length':
                raise MistError(ErrorCode.RESPONSE_LIMIT)
            message = choice["message"]
            if envelope.request.native_tools:
                from mist.native_protocol import action
                text=action(message,message.get('tool_calls') or [],reason,envelope.request.native_tools,self._api_key)
                if execution is not None:execution.emit('replace',text)
                return text
            text = message["content"]
            if (message.get("role") != "assistant" or message.get("tool_calls")
                    or message.get("function_call") or choice.get("finish_reason") != "stop"
                    or not isinstance(text, str) or not text.strip() or len(text) > 131072
                    or self._api_key in text):
                raise MistError(ErrorCode.INVALID_RESPONSE)
            self.last_timings['parse_ms'] = (monotonic() - parse_start) * 1000
            self._remaining(connection, deadline)
            keep_connection = optimized and not getattr(response, 'will_close', True) and connection.sock is not None
            if execution is not None:execution.emit('replace',text)
            return text
        except MistError:
            raise
        except TimeoutError:
            if execution is not None:
                execution.check()
            raise MistError(ErrorCode.PROVIDER_TIMEOUT) from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise MistError(ErrorCode.INVALID_RESPONSE) from None
        except (OSError, http.client.HTTPException):
            if execution is not None:
                execution.check()
            raise MistError(ErrorCode.PROVIDER_FAILURE) from None
        finally:
            if response is not None:
                close_response = getattr(response, 'close', None)
                if close_response is not None:
                    try:
                        close_response()
                    except OSError:
                        pass
            if execution is not None:
                execution.interrupt_with(None)
            if connection is not None:
                if keep_connection:
                    self._connection = connection
                    self._idle_since = monotonic()
                else:
                    try:
                        connection.close()
                    except OSError:
                        # Cleanup must not replace timeout, cancellation or 429.
                        pass

    @staticmethod
    def _remaining(connection, deadline):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise MistError(ErrorCode.PROVIDER_TIMEOUT)
        connection.timeout = remaining
        if connection.sock is not None:
            connection.sock.settimeout(remaining)
