"""llama.cpp's existing model runtime on a host-selected loopback port.

The caller starts a pinned local model; this adapter never downloads or launches
models, creates agents, switches providers, or falls back to the network.
"""
import http.client
import json
import os
import re
import stat
from pathlib import Path
from time import monotonic
from mist.errors import ErrorCode, MistError
from mist.execution import Execution
from mist.streaming import interrupt_connection


def runtime_key() -> str:
    path=Path('/run/user')/str(os.getuid())/'mist-llamacpp.key'
    fd=None
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077
                or info.st_nlink!=1 or info.st_size>256):
            raise ValueError('unsafe runtime key')
        key=os.read(fd,257).decode().strip()
        if not re.fullmatch(r'[a-f0-9]{64}',key):raise ValueError('invalid runtime key')
        return key
    except (OSError,ValueError,UnicodeError):
        raise MistError(ErrorCode.PROVIDER_UNAVAILABLE) from None
    finally:
        if fd is not None:os.close(fd)


class LlamaCppProvider:
    def __init__(self, *, timeout=120, max_tokens=512, port=18080):
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError("Local runtime port must be an unprivileged TCP port")
        self.port = port
        self.timeout=timeout
        self.max_tokens=max_tokens

    def generate(self,envelope):
        return self.generate_stream(envelope,Execution())

    def generate_stream(self,envelope,execution):
        if envelope.model.external or envelope.model.provider!='llamacpp' or envelope.model.destination!='llamacpp-local':
            raise MistError(ErrorCode.GUARD_BLOCKED)
        key=runtime_key()
        headers={'Authorization':'Bearer '+key}
        connection=http.client.HTTPConnection('127.0.0.1',self.port,timeout=self.timeout)
        deadline=monotonic()+self.timeout
        execution.interrupt_with(lambda:interrupt_connection(connection))
        def remaining():
            execution.check()
            left=deadline-monotonic()
            if left<=0:raise MistError(ErrorCode.PROVIDER_TIMEOUT)
            connection.timeout=left
            if connection.sock is not None:connection.sock.settimeout(left)
        try:
            remaining()
            # Verify the running runtime's model alias; never accept an implicit
            # response from whichever different model happens to occupy the port.
            connection.request('GET','/v1/models',headers=headers)
            response=connection.getresponse();raw=response.read(65537)
            if response.status!=200 or len(raw)>65536:raise MistError(ErrorCode.PROVIDER_UNAVAILABLE)
            catalogue=json.loads(raw)
            if envelope.model.model_id not in {m.get('id') for m in catalogue.get('data',[]) if isinstance(m,dict)}:
                raise MistError(ErrorCode.UNKNOWN_MODEL)
            payload={'model':envelope.model.model_id,'messages':[{'role':m.role.value,'content':m.content} for m in envelope.request.messages],
                     'stream':True,'max_tokens':min(self.max_tokens,envelope.request.max_output_tokens or self.max_tokens),
                     'temperature':0,'chat_template_kwargs':{'enable_thinking':False}}
            if envelope.request.native_tools:
                from mist.native_protocol import payload_tools,payload_messages
                payload.update(messages=payload_messages(envelope.request.messages,envelope.request.native_tools),
                    tools=payload_tools(envelope.request.native_tools),tool_choice='auto',parallel_tool_calls=False)
            elif envelope.request.output_contract is not None:
                payload['response_format']={'type':'json_schema','json_schema':{'name':'mist_response','strict':True,'schema':envelope.request.output_contract.json_schema()}}
            # Query the actual running tokenizer/template and server context.
            # Fixed loopback, authenticated, no inference or external disclosure.
            def local_json(method,path,body=None):
                remaining();connection.request(method,path,json.dumps(body).encode() if body is not None else None,
                    {**headers,'Content-Type':'application/json'})
                response=connection.getresponse();raw=response.read(2*1024*1024+1)
                if response.status!=200 or len(raw)>2*1024*1024:raise MistError(ErrorCode.PROVIDER_UNAVAILABLE)
                return json.loads(raw)
            props=local_json('GET','/props')
            context=props.get('default_generation_settings',{}).get('n_ctx')
            if type(context) is not int or context<1:raise MistError(ErrorCode.INVALID_RESPONSE)
            rendered=local_json('POST','/apply-template',{'messages':payload['messages'],'chat_template_kwargs':payload['chat_template_kwargs'],
                **({'tools':payload['tools']} if 'tools' in payload else {})})
            prompt=rendered.get('prompt')
            if not isinstance(prompt,str):raise MistError(ErrorCode.INVALID_RESPONSE)
            tokens=local_json('POST','/tokenize',{'content':prompt,'add_special':True,'parse_special':True}).get('tokens')
            if not isinstance(tokens,list) or any(type(t) is not int or t<0 for t in tokens):raise MistError(ErrorCode.INVALID_RESPONSE)
            # Additional reserve covers template variants/prefills; the actual
            # server limit wins even if configuration overstates its context.
            self.last_context_budget={'tokenizer_tokens':len(tokens),'template_reserve':256,
                'output_tokens':payload['max_tokens'],'server_context':context,'configured_context':envelope.model.context_tokens}
            if len(tokens)+256+payload['max_tokens']>min(context,envelope.model.context_tokens):raise MistError(ErrorCode.INVALID_INPUT)
            remaining()
            connection.request('POST','/v1/chat/completions',json.dumps(payload).encode(),{**headers,'Content-Type':'application/json'})
            remaining();response=connection.getresponse()
            if response.status!=200:raise MistError(ErrorCode.PROVIDER_UNAVAILABLE)
            if getattr(response,'getheader',lambda *a:'')('Content-Type','').split(';')[0].strip()=='text/event-stream':
                if envelope.request.native_tools:
                    from mist.native_protocol import stream
                    return stream(response,execution,remaining,definitions=envelope.request.native_tools,secret=key)
                from mist.streaming import chat_completion_text
                return chat_completion_text(response,execution,remaining,secret=key)
            remaining();raw=response.read(256*1024+1);remaining()
            if len(raw)>256*1024:raise MistError(ErrorCode.INVALID_RESPONSE)
            data=json.loads(raw);choices=data.get('choices')
            if not isinstance(choices,list) or len(choices)!=1:raise MistError(ErrorCode.INVALID_RESPONSE)
            choice=choices[0];message=choice.get('message',{});text=message.get('content')
            if envelope.request.native_tools:
                from mist.native_protocol import action
                result=action(message,message.get('tool_calls') or [],choice.get('finish_reason'),envelope.request.native_tools,key)
                execution.emit('replace',result)
                return result
            if (choice.get('finish_reason')!='stop' or message.get('role')!='assistant' or message.get('tool_calls')
                    or not isinstance(text,str) or not text.strip() or len(text)>131072 or key in text):
                raise MistError(ErrorCode.INVALID_RESPONSE)
            execution.emit('delta',text)
            return text
        except MistError:raise
        except (TimeoutError,):
            execution.check()
            raise MistError(ErrorCode.PROVIDER_TIMEOUT) from None
        except (OSError,http.client.HTTPException):
            execution.check()
            raise MistError(ErrorCode.PROVIDER_UNAVAILABLE) from None
        except (ValueError,TypeError,KeyError,AttributeError):raise MistError(ErrorCode.INVALID_RESPONSE) from None
        finally:
            connection.close()
            execution.interrupt_with(None)
