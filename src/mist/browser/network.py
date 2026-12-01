"""Per-session HTTP/CONNECT transport with exact origins and pinned upstream IPs.

No TLS interception, source interpretation, authorization callback, DNS fallback
or personal proxy configuration. ToolSystem remains the permission authority.
All sockets belong to the browser actor; credentials are ephemeral in memory.
"""
import asyncio
import base64
import secrets
from urllib.parse import urlsplit,urlunsplit


class ScopedProxy:
    def __init__(self,origins,pins,*,can_write,max_bytes=64*1024*1024,max_connections=32,header_timeout=10):
        self.origins,self.pins=frozenset(origins),dict(pins)
        self.can_write=can_write
        self.max_bytes,self.max_connections=max_bytes,max_connections
        self.header_timeout=header_timeout
        self.username='mist'
        self.password=secrets.token_urlsafe(32)
        self._auth='Basic '+base64.b64encode((self.username+':'+self.password).encode()).decode()
        self.server=None
        self.tasks=set()
        self.bytes=0
        self.blocked=0
        self.requests=0
        self.failures=[]  # Bounded diagnostics; never retain headers, URLs or credentials.

    async def start(self):
        self.server=await asyncio.start_server(self._handle,'127.0.0.1',0,limit=32768)
        self.port=self.server.sockets[0].getsockname()[1]
        return self

    @property
    def settings(self):
        # Chromium otherwise implicitly bypasses proxies for loopback URLs.
        return {'server':f'http://127.0.0.1:{self.port}','username':self.username,
                'password':self.password,'bypass':'<-loopback>'}

    async def close(self):
        if self.server is not None:
            self.server.close();await self.server.wait_closed();self.server=None
        pending=list(self.tasks)
        for task in pending:task.cancel()
        if pending:await asyncio.gather(*pending,return_exceptions=True)

    async def _reply(self,writer,code):
        labels={403:'Forbidden',407:'Proxy Authentication Required',502:'Bad Gateway',503:'Unavailable'}
        header=f'HTTP/1.1 {code} {labels[code]}\r\nContent-Length: 0\r\nConnection: close\r\n'
        if code==407:header+='Proxy-Authenticate: Basic realm="Mist scoped browser"\r\n'
        writer.write((header+'\r\n').encode());await writer.drain()

    async def _copy(self,reader,writer):
        while True:
            data=await asyncio.wait_for(reader.read(65536),30)
            if not data:return
            if self.bytes+len(data)>self.max_bytes:
                self.blocked+=1;return
            self.bytes+=len(data)
            writer.write(data);await writer.drain()

    async def _handle(self,reader,writer):
        task=asyncio.current_task();upstream=None;relays=[];request_received=False
        if len(self.tasks)>=self.max_connections:
            self.blocked+=1
            try:await self._reply(writer,503)
            finally:writer.close()
            return
        self.tasks.add(task)
        try:
            head=await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'),self.header_timeout)
            request_received=True
            if len(head)>32768:raise ValueError('header quota')
            lines=head.decode('iso-8859-1').split('\r\n')
            method,target,version=lines[0].split(' ')
            if version not in ('HTTP/1.0','HTTP/1.1'):raise ValueError('proxy protocol')
            headers={}
            for line in lines[1:]:
                if not line:continue
                key,value=line.split(':',1);key=key.strip().lower()
                if key in headers:raise ValueError('ambiguous proxy header')
                headers[key]=value.strip()
            if not secrets.compare_digest(headers.get('proxy-authorization',''),self._auth):
                await self._reply(writer,407);return
            self.requests+=1
            if self.requests>512:
                self.blocked+=1;await self._reply(writer,403);return
            from mist.browser.runtime import origin
            url='https://'+target if method=='CONNECT' else target
            scope=origin(url)
            if scope not in self.origins or self.bytes>=self.max_bytes:
                self.blocked+=1;await self._reply(writer,403);return
            p=urlsplit(scope);pin=self.pins.get(p.hostname)
            if pin is None:raise ValueError('missing pinned address')
            if method!='CONNECT' and p.scheme!='http':raise ValueError('absolute HTTP URL required')
            if method!='CONNECT' and method not in ('GET','HEAD') and not self.can_write():
                self.blocked+=1;await self._reply(writer,403);return
            remote,upstream=await asyncio.wait_for(asyncio.open_connection(pin,p.port),10)
            if method=='CONNECT':
                writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n');await writer.drain()
            else:
                parsed=urlsplit(target)
                path=urlunsplit(('','',parsed.path or '/',parsed.query,''))
                # One request per plaintext connection; prevent proxy credential
                # forwarding and HTTP request smuggling to a second upstream.
                if 'transfer-encoding' in headers:raise ValueError('streaming HTTP request unsupported')
                length=int(headers.get('content-length','0'))
                if not 0<=length<=1024*1024:raise ValueError('request body quota')
                filtered={k:v for k,v in headers.items() if k not in ('proxy-authorization','proxy-connection','connection','host')}
                filtered['host']=urlsplit(scope).netloc
                filtered['connection']='close'
                request=f'{method} {path} HTTP/1.1\r\n'+''.join(k+': '+v+'\r\n' for k,v in filtered.items())+'\r\n'
                upstream.write(request.encode('iso-8859-1'))
                if length:
                    body=await asyncio.wait_for(reader.readexactly(length),10)
                    if self.bytes+len(body)>self.max_bytes:raise ValueError('session byte quota')
                    self.bytes+=len(body);upstream.write(body)
                await upstream.drain()
                await self._copy(remote,writer)
                return
            relays=[asyncio.create_task(self._copy(reader,upstream)),asyncio.create_task(self._copy(remote,writer))]
            await asyncio.wait(relays,return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:raise
        except Exception as error:
            self.blocked+=1
            self.failures.append(type(error).__name__)
            del self.failures[:-16]
            # A Chromium speculative connection may remain idle. Sending an
            # unsolicited 502 before a request poisons that pooled connection.
            # Close silently until a complete request has actually arrived.
            if upstream is None and request_received:
                try:await self._reply(writer,502)
                except (OSError,ConnectionError):pass
        finally:
            for relay in relays:relay.cancel()
            if relays:await asyncio.gather(*relays,return_exceptions=True)
            if upstream is not None:upstream.close()
            writer.close()
            try:await asyncio.wait_for(writer.wait_closed(),2)
            except (OSError,ConnectionError,TimeoutError):pass
            self.tasks.discard(task)
