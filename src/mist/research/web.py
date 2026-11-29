"""Public document GETs with pinned public addresses, no cookies/proxies/credentials.

Network authorization belongs to ToolSystem, not URL text. DNS uses the OS resolver;
its blocking call cannot be interrupted until it returns. All socket I/O is bounded.
"""
import hashlib
import http.client
import ipaddress
import json
import socket
import ssl
from datetime import datetime, timezone
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import urlsplit, urlunsplit, urljoin, urlencode, quote
from mist.errors import MistError, ErrorCode
from mist.research.sources import (Document, FetchResult, Limits, SearchResults, SearchHit,
                                  Source, SourceFailure)


def canonical_url(value):
    try:
        if not isinstance(value,str) or any(ord(c)<33 or ord(c)==127 for c in value) or '\\' in value:
            raise ValueError()
        p=urlsplit(value)
        if p.scheme not in ('http','https') or not p.hostname or p.username is not None or p.password is not None:
            raise ValueError()
        port=p.port or (443 if p.scheme=='https' else 80)
        if port != (443 if p.scheme=='https' else 80): raise ValueError()
        host=p.hostname.encode('idna').decode('ascii').lower().rstrip('.')
        if '%' in host: raise ValueError()
        if host in ('localhost',) or host.endswith(('.localhost','.local','.internal')):
            raise SourceFailure('forbidden_address')
        authority='['+host+']' if ':' in host else host
        return urlunsplit((p.scheme,authority,quote(p.path or '/',safe="/%:@!$&'()*+,;=-._~"),quote(p.query,safe="%:@!$&'()*+,;=/?-._~"),''))
    except SourceFailure: raise
    except (ValueError,UnicodeError): raise SourceFailure('invalid_url') from None


def public_addresses(host,port):
    try: addresses=tuple(dict.fromkeys(row[4][0] for row in socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)))
    except OSError: raise SourceFailure('unavailable',retryable=True) from None
    if not addresses or any(not ipaddress.ip_address(v).is_global or ipaddress.ip_address(v).is_multicast
                            or ipaddress.ip_address(v).is_unspecified or ipaddress.ip_address(v).is_reserved for v in addresses):
        raise SourceFailure('forbidden_address')
    return addresses


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True);self.parts=[];self.title=[];self.hidden=0;self.in_title=False
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript','template'): self.hidden+=1
        if tag=='title': self.in_title=True
        if tag in ('p','br','div','li','tr','h1','h2','h3'): self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript','template'): self.hidden=max(0,self.hidden-1)
        if tag=='title': self.in_title=False
        if tag in ('p','div','li','tr','h1','h2','h3'): self.parts.append('\n')
    def handle_data(self,data):
        if self.in_title:self.title.append(data)
        if not self.hidden:self.parts.append(data)


def document(raw, *, url, requested_url, mime, charset='utf-8', provider='http', simulated=False):
    try:
        text=raw.decode(charset,errors='strict')
        title=''
        if mime in ('text/html','application/xhtml+xml'):
            parser=_Text();parser.feed(text);parser.close()
            title=' '.join(''.join(parser.title).split())[:1000]
            text='\n'.join(line.strip() for line in ''.join(parser.parts).splitlines() if line.strip())
        text=text.replace('\x00','')
        return Document(source=Source(provider=provider,requested_url=requested_url,url=url,
            fetched_at=datetime.now(timezone.utc),mime=mime,raw_sha256=hashlib.sha256(raw).hexdigest(),
            text_sha256=hashlib.sha256(text.encode()).hexdigest(),byte_count=len(raw),simulated=simulated),title=title,text=text)
    except (UnicodeError,LookupError,ValueError):raise SourceFailure('invalid_content') from None


class PublicHTTP:
    def _request(self,url,limits,execution,deadline):
        from threading import Timer,Event
        from mist.streaming import interrupt_connection
        p=urlsplit(url);port=443 if p.scheme=='https' else 80
        expired=Event();holder=[None]
        connection=http.client.HTTPConnection(p.hostname,port,timeout=max(.001,deadline-monotonic()))
        def abort():
            expired.set()
            try:interrupt_connection(connection,holder[0])
            except OSError:pass
        watchdog=Timer(max(.001,deadline-monotonic()),abort);watchdog.daemon=True;watchdog.start()
        sock=None
        try:
            addresses=public_addresses(p.hostname,port)
            execution.check()
            remaining=deadline-monotonic()
            if expired.is_set() or remaining<=0:raise SourceFailure('timeout',retryable=True)
            sock=socket.create_connection((addresses[0],port),timeout=remaining);holder[0]=sock
            if expired.is_set():raise SourceFailure('timeout',retryable=True)
            if p.scheme=='https':
                sock=ssl.create_default_context().wrap_socket(sock,server_hostname=p.hostname,do_handshake_on_connect=False)
                holder[0]=sock;sock.settimeout(max(.001,deadline-monotonic()));sock.do_handshake()
            connection.sock=sock
            sock.settimeout(max(.001,deadline-monotonic()))
            connection.request('GET',urlunsplit(('','',p.path,p.query,'')),headers={
                'User-Agent':'Mist-Research/1.0 (+bounded-public-document-reader)',
                'Accept':'text/html,text/plain,application/json,application/xhtml+xml','Accept-Encoding':'identity'})
            response=connection.getresponse();headers={k.lower():v for k,v in response.getheaders()}
            status=response.status
            if status in (301,302,303,307,308):return status,headers,b''
            if status!=200:return status,headers,b''
            if headers.get('content-encoding','identity').lower()!='identity':raise SourceFailure('unsupported_content')
            size=headers.get('content-length')
            if size is not None and (not size.isdecimal() or int(size)>limits.max_bytes):raise SourceFailure('size_limit')
            chunks=[];total=0
            while True:
                execution.check();remaining=deadline-monotonic()
                if remaining<=0:raise SourceFailure('timeout',retryable=True)
                sock.settimeout(remaining)
                chunk=response.read1(min(8192,limits.max_bytes+1-total))
                execution.check()
                if not chunk:break
                chunks.append(chunk);total+=len(chunk)
                if total>limits.max_bytes:raise SourceFailure('size_limit')
            return status,headers,b''.join(chunks)
        finally:
            watchdog.cancel();watchdog.join()
            connection.close()
            if sock is not None:sock.close()

    def fetch(self,request,execution):
        try:
            limits=Limits.model_validate_json(request.limits.model_dump_json())
            initial=canonical_url(request.url);url=initial;deadline=monotonic()+limits.timeout_seconds
            for redirect in range(limits.max_redirects+1):
                execution.check()
                status,headers,raw=self._request(url,limits,execution,deadline)
                execution.check()
                if monotonic()>deadline:raise SourceFailure('timeout',retryable=True)
                if status in (301,302,303,307,308):
                    if redirect==limits.max_redirects:raise SourceFailure('redirect_limit')
                    target=canonical_url(urljoin(url,headers.get('location','')))
                    if urlsplit(url).scheme=='https' and urlsplit(target).scheme!='https':raise SourceFailure('invalid_url')
                    url=target;continue
                if status==429:
                    retry=None;value=headers.get('retry-after','')
                    if value.isdecimal():retry=float(min(3600,int(value)))
                    elif value:
                        from email.utils import parsedate_to_datetime
                        try:retry=float(max(0,min(3600,(parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds())))
                        except (ValueError,TypeError,OverflowError):pass
                    raise SourceFailure('rate_limit',retryable=True,http_status=status,retry_after_seconds=retry)
                if status!=200:raise SourceFailure('http_error',retryable=status>=500,http_status=status)
                if len(raw)>limits.max_bytes:raise SourceFailure('size_limit')
                from email.message import Message
                message=Message();message['content-type']=headers.get('content-type','')
                mime=message.get_content_type()
                if mime not in ('text/plain','text/html','application/xhtml+xml','application/json','text/xml','application/xml','application/rss+xml'):
                    raise SourceFailure('unsupported_content')
                return FetchResult(document=document(raw,url=url,requested_url=initial,mime=mime,
                    charset=message.get_content_charset() or 'utf-8'))
            raise SourceFailure('redirect_limit')
        except SourceFailure as error:return FetchResult(error=error.error)
        except MistError as error:
            if error.code is ErrorCode.CANCELLED:raise
            raise
        except (TimeoutError,socket.timeout):return FetchResult(error=SourceFailure('timeout',retryable=True).error)
        except (OSError,http.client.HTTPException):
            return FetchResult(error=SourceFailure('timeout' if monotonic()>deadline else 'unavailable',retryable=True).error)


class WikipediaSearch:
    """Optional public MediaWiki adapter. No key, cost assumption or fallback scraping."""
    def __init__(self,http=None):self.http=http or PublicHTTP()
    def search(self,request,execution):
        from mist.research.sources import FetchInput
        url='https://en.wikipedia.org/w/api.php?'+urlencode({'action':'query','list':'search','srsearch':request.query,
            'srlimit':request.limits.max_results,'format':'json','utf8':1})
        result=self.http.fetch(FetchInput(url=url,limits=request.limits),execution)
        if result.error:return SearchResults(query=request.query,error=result.error)
        try:
            data=json.loads(result.document.text);rows=data['query']['search']
            if not isinstance(rows,list):raise ValueError()
            hits=[];seen=set()
            for row in rows[:request.limits.max_results]:
                title=row['title']
                if type(row['pageid']) is not int or row['pageid']<=0:raise ValueError()
                target='https://en.wikipedia.org/?curid='+str(row['pageid'])
                if target in seen:continue
                seen.add(target);parser=_Text();parser.feed(row.get('snippet',''))
                hits.append(SearchHit(url=target,title=title,snippet=''.join(parser.parts)[:4000],provider='wikipedia',
                    rank=len(hits)+1,simulated=result.document.source.simulated))
            return SearchResults(query=request.query,provider='wikipedia',scope='encyclopedia_only',hits=tuple(hits))
        except (ValueError,TypeError,KeyError):return SearchResults(query=request.query,error=SourceFailure('invalid_provider_result').error)


class PublicWebSearch:
    """Public Bing RSS adapter; no keys, private endpoint or hidden fallback."""
    def __init__(self,http=None):self.http=http or PublicHTTP()
    def search(self,request,execution):
        from mist.research.sources import FetchInput
        from xml.etree import ElementTree
        url='https://www.bing.com/search?'+urlencode({'q':request.query,'format':'rss'})
        result=self.http.fetch(FetchInput(url=url,limits=request.limits),execution)
        if result.error:return SearchResults(query=request.query,provider='bing-rss',scope='public_web',error=result.error)
        try:
            root=ElementTree.fromstring(result.document.text)
            if root.tag!='rss':raise ValueError('Not an RSS search response')
            hits=[];seen=set()
            for row in root.findall('./channel/item'):
                if len(hits)>=request.limits.max_results:break
                target=canonical_url(row.findtext('link',''))
                if target in seen:continue
                seen.add(target);parser=_Text();parser.feed(row.findtext('description',''))
                hits.append(SearchHit(url=target,title=row.findtext('title','')[:1000],snippet=''.join(parser.parts)[:4000],
                    provider='bing-rss',rank=len(hits)+1,simulated=result.document.source.simulated))
            return SearchResults(query=request.query,provider='bing-rss',scope='public_web',hits=tuple(hits))
        except (ElementTree.ParseError,ValueError,TypeError,SourceFailure):
            return SearchResults(query=request.query,provider='bing-rss',scope='public_web',error=SourceFailure('invalid_provider_result').error)


def register_web_tools(registry, *, http=None, search=None, browser=None):
    """Host opt-in; network goes through the existing PolicyGate and audit/journal."""
    from mist.tool_contracts import ToolSpec
    from mist.research.sources import FetchInput,SearchInput
    http=http or PublicHTTP()
    registry.register(ToolSpec(name='web_fetch',description='Read a bounded public URL as untrusted data; no browser.',
        capability='network'),FetchInput,FetchResult,lambda a,c:http.fetch(a,c.execution))
    if search is not None:
        registry.register(ToolSpec(name='web_search',description='Pesquisar a web pública (Bing RSS), incluindo links externos. Resultados não comprovam recência; abra as fontes para verificar datas. Se vazio/indisponível, reformule ou use browser, sem concluir que o canal não existe.',
            capability='network'),SearchInput,SearchResults,lambda a,c:search.search(a,c.execution))
    if browser is not None:
        registry.register(ToolSpec(name='web_browser_read',description='Read with the explicitly installed browser adapter.',
            capability='network',effects='external'),FetchInput,FetchResult,lambda a,c:browser.read(a,c.execution))
