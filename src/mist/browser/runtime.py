"""A single asyncio actor owns Playwright and its processes across caller threads.

No model JavaScript, CDP endpoint, profile path, arbitrary launch flags or cookies
are exposed. Network scope is host-approved, pinned at launch and fail-closed.
"""
import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import shutil
import socket
import traceback
from threading import Thread, Event, RLock
from urllib.parse import urlsplit
from uuid import uuid4

from mist.errors import ErrorCode, MistError


def denied():
    raise MistError(ErrorCode.AUTHORIZATION_DENIED)


def origin(url):
    if not isinstance(url, str) or any(ord(c) < 33 or ord(c) == 127 for c in url) or '\\' in url:
        denied()
    try:
        p = urlsplit(url)
        if p.scheme not in ('http','https') or not p.hostname or p.username is not None or p.password is not None:
            denied()
        host = p.hostname.encode('idna').decode().lower().rstrip('.')
        if '%' in host: denied()
        port = p.port or (443 if p.scheme == 'https' else 80)
        host = f'[{host}]' if ':' in host else host
        return f'{p.scheme}://{host}:{port}'
    except (ValueError, UnicodeError):
        denied()


@dataclass
class Session:
    context: object
    browser: object
    profile: Path
    persistent: bool
    mode: str
    origins: frozenset
    pins: dict
    tabs: dict = field(default_factory=dict)
    paused: bool = False
    active: bool = False
    methods: bool = False
    download: bool = False
    blocked: int = 0
    inflight: object = None
    redirect_limit: int = 3
    proxy: object = None


class BrowserRuntime:
    def __init__(self, *, root=None, executable='/usr/bin/chromium',
                 allow_loopback=False, max_sessions=3, max_tabs=8):
        self.root = Path(root or os.environ.get('MIST_BROWSER_STORAGE') or Path('/mnt/hd/Mist/browser')).resolve()
        self.executable = executable
        self.allow_loopback = allow_loopback  # Trusted fixture host only, never tool arguments.
        self.max_sessions, self.max_tabs = max_sessions, max_tabs
        self.sessions = {}
        self._thread = None
        self._loop = None
        self._ready = Event()
        self._closed = False
        self._pw = None
        self._group = None
        self._group_record = None
        self._driver = None
        self._driver_watch = None
        self._driver_failed = False
        self._stopping = False
        self._start_lock = RLock()

    def _start(self):
        with self._start_lock:self._start_locked()

    def _start_locked(self):
        if self._closed: raise RuntimeError('Browser runtime closed')
        if self._thread is not None: return
        # Refuse silently falling back to the SSD or using a preexisting profile.
        if not Path('/mnt/hd').is_mount(): raise RuntimeError('HD mount required')
        if not self.root.is_relative_to(Path('/mnt/hd')): raise ValueError('Browser storage must be on HD')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name in ('profiles','artifacts','cache'):
            path=self.root/name
            if path.is_symlink():raise ValueError('Browser storage symlinks forbidden')
            path.mkdir(exist_ok=True, mode=0o700)
        self._thread = Thread(target=self._worker, name='mist-browser', daemon=True)
        self._thread.start()
        if not self._ready.wait(10): raise RuntimeError('Browser worker failed')

    def _worker(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        def task_factory(loop,coro,**kwargs):
            task=asyncio.Task(coro,loop=loop,**kwargs)
            # Playwright's supported-in-this-pinned-version diagnostic hook.
            # Capture real frames once, without linecache/stat I/O on every
            # protocol message from the dependency files stored on the HD.
            summary=traceback.StackSummary()
            for index,(frame,lineno) in enumerate(traceback.walk_stack(None)):
                if index==10:break
                summary.append(traceback.FrameSummary(frame.f_code.co_filename,lineno,
                    frame.f_code.co_name,lookup_line=False,line=''))
            task.__pw_stack_trace__=summary
            return task
        self._loop.set_task_factory(task_factory)
        self._op_lock = asyncio.Lock()
        self._cleanup_lock = asyncio.Lock()
        self._ready.set()
        self._loop.run_forever()
        pending=asyncio.all_tasks(self._loop)
        for task in pending:task.cancel()
        if pending:self._loop.run_until_complete(asyncio.gather(*pending,return_exceptions=True))
        self._loop.run_until_complete(self._loop.shutdown_asyncgens())
        self._loop.run_until_complete(self._loop.shutdown_default_executor())
        self._loop.close()

    async def _dispatch(self, name, arguments, execution):
        execution.check()
        task = asyncio.current_task()
        def cancel(): self._loop.call_soon_threadsafe(task.cancel)
        execution.interrupt_with(cancel)
        try:
            async with self._op_lock:
                execution.check()
                if self._driver_failed and name not in ('list','close_session'):
                    raise RuntimeError('Browser driver failed; close the runtime before opening a new one')
                if name=='open':result=await self._open(arguments,execution)
                elif name=='visit':result=await self._visit(arguments,execution)
                else:result = await getattr(self, '_'+name)(arguments)
            self._event(execution, name, result)
            return result
        except asyncio.CancelledError:
            # A cancelled page operation may already have had effects. ToolSystem
            # keeps that state indeterminate and the journal forbids replay.
            for s in self.sessions.values(): s.paused = True
            raise MistError(ErrorCode.CANCELLED) from None
        finally:
            execution.interrupt_with(None)

    def _event(self, execution, name, result):
        data = {'operation':name,'session':result.get('session'),'tab':result.get('tab'),
                'mode':result.get('mode'),'paused':result.get('paused')}
        if execution.journal is not None:
            execution.journal.event('browser_event', data)
        execution.publish('browser_event', json.dumps(data))

    def call(self, name, arguments, execution):
        execution.check()
        self._start()
        future = asyncio.run_coroutine_threadsafe(self._dispatch(name, arguments, execution), self._loop)
        try: return future.result(timeout=65)
        except FutureTimeout:
            if future.done():raise  # Preserve a timeout raised by the handler.
            future.cancel()
            raise TimeoutError('Browser operation deadline exceeded') from None

    def _session(self, a):
        s = self.sessions.get(a.session)
        if s is None: raise ValueError('Unknown browser session')
        return s

    def _tab(self, a):
        s = self._session(a)
        p = s.tabs.get(a.tab)
        if p is None or p.is_closed(): raise ValueError('Closed or unknown tab')
        return s, p

    def _automation(self, s):
        if s.mode == 'manual' or s.paused: denied()

    def _scope(self, s, url):
        if origin(url) not in s.origins: denied()

    def _pins(self, origins):
        pins = {}
        for url in origins:
            p = urlsplit(url)
            addresses = tuple(dict.fromkeys(row[4][0] for row in socket.getaddrinfo(p.hostname,p.port,type=socket.SOCK_STREAM)))
            if not addresses: denied()
            for address in addresses:
                ip = ipaddress.ip_address(address)
                if not ip.is_global and not (self.allow_loopback and ip.is_loopback): denied()
                if ip.is_multicast or ip.is_unspecified: denied()
            pins[p.hostname] = addresses[0]
        return pins

    async def _start_driver(self,execution):
        # Reuse Mist's delegated cgroup implementation and recovery record format.
        # The only library-private detail is the version-pinned driver Process
        # handle; no PID search or attachment to a personal browser is allowed.
        from mist.runtime_linux import LinuxBackend
        from mist.browser.contracts import BrowserResources
        from playwright.async_api import async_playwright
        group=LinuxBackend().create_cgroup(BrowserResources())
        info=group.path.stat()
        record={'kind':'linux_cgroup','path':str(group.path),'identity':[info.st_dev,info.st_ino,info.st_uid]}
        pw=None
        try:
            if execution.journal is not None:execution.journal.event('runtime_resource',record)
            pw=await async_playwright().start()
            transport=pw._impl_obj._connection._transport
            driver=transport._proc
            # Observe the transport failure as well as the Process status.
            # Retrieving its exception does not hide it from API awaiters.
            transport.on_error_future.add_done_callback(
                lambda future: None if future.cancelled() else future.exception())
            if driver is None or driver.returncode is not None:raise RuntimeError('Driver unavailable')
            (group.path/'cgroup.procs').write_text(str(driver.pid))
            self._pw,self._driver,self._group=pw,driver,group
            self._group_record=record
            self._driver_watch=asyncio.create_task(self._watch_driver())
        except BaseException:
            if pw is not None:
                try:await asyncio.wait_for(pw.stop(),5)
                except Exception:pass
            if not await asyncio.to_thread(LinuxBackend.recover_resource,record):raise RuntimeError('Driver launch cleanup unconfirmed')
            raise

    async def _watch_driver(self):
        # Process.wait can await inherited pipe EOF after the parent has died.
        # returncode is updated by asyncio's child watcher independently.
        while self._driver.returncode is None:await asyncio.sleep(.05)
        if not self._stopping:
            self._driver_failed=True
            for session in self.sessions.values():self._takeover(session)
            await self._clean_group()

    async def _clean_group(self):
        async with self._cleanup_lock:
            if self._group is not None:
                from mist.runtime_linux import LinuxBackend
                if not await asyncio.to_thread(LinuxBackend.recover_resource,self._group_record):
                    raise RuntimeError('Browser cgroup cleanup unconfirmed')
                self._group=None
                self._group_record=None

    async def _visit(self,a,execution):
        from mist.browser.contracts import OpenBrowser,Navigate,Observe
        target=origin(a.url)
        selected=None
        for sid,session in self.sessions.items():
            if target in session.origins:
                if session.paused or session.mode=='manual':denied()
                tabs=[tab for tab,page in session.tabs.items() if not page.is_closed()]
                if tabs:selected=(sid,tabs[0]);break
        if selected is None:
            allowed=tuple(dict.fromkeys((target,*(origin(value) for value in a.origins))))
            opened=await self._open(OpenBrowser(origins=allowed,headless=a.headless),execution)
            self._event(execution,'open',opened)
            selected=(opened['session'],opened['tabs'][0])
        sid,tab=selected
        visited=await self._navigate(Navigate(session=sid,tab=tab,url=a.url,timeout_ms=a.timeout_ms))
        self._event(execution,'navigate',visited)
        observation=Observe(session=sid,tab=tab,screenshot=False,max_chars=a.max_chars)
        result=await self._observe(observation)
        deadline=asyncio.get_running_loop().time()+min(5.,a.timeout_ms/1000)
        stable=0;previous=''
        while asyncio.get_running_loop().time()<deadline:
            signature=result.get('text','')
            stable=stable+1 if signature==previous and signature.strip() else 0
            if stable>=2:break
            previous=signature
            await asyncio.sleep(.25)
            result=await self._observe(observation)
        if a.screenshot:result=await self._observe(Observe(session=sid,tab=tab,screenshot=True,max_chars=a.max_chars))
        result['readiness']='readable' if result.get('text','').strip() else 'incomplete'
        result['navigation_status']=visited.get('status')
        result['visible']=not a.headless
        return result

    async def _open(self, a, execution):
        if len(self.sessions) >= self.max_sessions: raise ValueError('Session quota')
        origins = frozenset(origin(v) for v in a.origins)
        pins = await asyncio.to_thread(self._pins, origins)
        if self._pw is None:await self._start_driver(execution)
        sid = uuid4().hex
        profile = self.root/'profiles'/(a.profile or sid)
        if a.profile:
            marker = profile/'mist-profile.json'
            if profile.is_symlink() or not marker.is_file(): denied()
            if json.loads(marker.read_text()) != {'version':1,'origins':sorted(origins)}: denied()
            if any(s.profile == profile for s in self.sessions.values()):raise ValueError('Profile already in use')
        else:
            profile.mkdir(mode=0o700)
            (profile/'mist-profile.json').write_text(json.dumps({'version':1,'origins':sorted(origins)}))
        download_dir=self.root/'artifacts'/('pending-'+sid)
        download_dir.mkdir(mode=0o700)
        from mist.browser.network import ScopedProxy
        holder=[None]
        proxy=await ScopedProxy(origins,pins,can_write=lambda: bool(holder[0] and holder[0].active and holder[0].methods and not holder[0].paused)).start()
        browser = context = None
        try:
            # Chromium sandbox stays enabled. No remote-debugging TCP listener.
            context = await self._pw.chromium.launch_persistent_context(
                str(profile), executable_path=self.executable, headless=a.headless,
                downloads_path=str(download_dir),proxy=proxy.settings,
                chromium_sandbox=True, accept_downloads=True, service_workers='block',
                permissions=[], viewport={'width':1180,'height':780} if a.headless else None,
                no_viewport=not a.headless,
                args=['--disable-background-networking','--disable-quic','--disable-http2','--dns-prefetch-disable',
                      '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
                      '--disk-cache-dir='+str(self.root/'cache'/sid)],
                timeout=20000)
            s = Session(context,context.browser,profile,a.persistent,a.mode,origins,pins)
            s.proxy=proxy;holder[0]=s
            context.on('close',lambda:self._takeover(s))
            if context.browser is not None:context.browser.on('disconnected',lambda:self._takeover(s))
            self.sessions[sid] = s
            await context.route('**/*', lambda route: self._route(s,route))
            await context.route_web_socket('**/*', lambda ws: ws.close())
            await context.expose_binding('__mist_takeover',lambda source: self._takeover(s))
            await context.add_init_script(script='''(() => {
              const add=()=>{if(!document.documentElement)return;
                const host=document.createElement('div');const shadow=host.attachShadow({mode:'closed'});
                const button=document.createElement('button');button.textContent='Mist: assumir controle / pausar';
                button.style='position:fixed;top:0;right:0;z-index:2147483647;background:#17243b;color:white;padding:12px;font:14px sans-serif';
                button.onclick=()=>{window.__mist_takeover();button.textContent='Mist pausada — retome pelo console';};
                shadow.append(button);document.documentElement.append(host);};
              document.addEventListener('DOMContentLoaded',add,{once:true});
            })();''')
            for page in context.pages: self._track(s,page)
            context.on('page',lambda page:self._track(s,page))
            return {'session':sid,'tabs':list(s.tabs),'mode':s.mode,'paused':s.paused,
                    'visible':not a.headless,'persistent':a.persistent,'profile':profile.name if a.persistent else None}
        except BaseException:
            self.sessions.pop(sid,None)
            await proxy.close()
            if context is not None:
                try:await asyncio.wait_for(context.close(),5)
                except Exception:pass
            if not a.profile:shutil.rmtree(profile,ignore_errors=True)
            shutil.rmtree(download_dir,ignore_errors=True)
            raise

    def _track(self,s,page):
        if page in s.tabs.values(): return
        if len(s.tabs) >= self.max_tabs:
            asyncio.create_task(page.close());return
        key = uuid4().hex
        s.tabs[key] = page
        page.set_default_timeout(5000)
        page.on('close',lambda: s.tabs.pop(key,None))
        page.on('crash',lambda: self._takeover(s))
        page.on('dialog',lambda dialog: asyncio.create_task(dialog.dismiss()))
        page.on('download',lambda download: None if s.download else asyncio.create_task(download.cancel()))

    def _takeover(self,s):
        s.paused = True
        if s.inflight is not None and not s.inflight.done():s.inflight.cancel()

    async def _route(self,s,route):
        request = route.request
        try:
            self._scope(s,request.url)
            if request.is_navigation_request():
                previous=request.redirected_from;count=0
                while previous is not None:
                    count+=1;previous=previous.redirected_from
                    if count>s.redirect_limit:denied()
            if request.method not in ('GET','HEAD') and not (s.active and s.methods and not s.paused): denied()
            if request.is_navigation_request() and not s.active and s.mode != 'manual' and not s.paused:
                denied()
            await route.continue_()
        except MistError:
            s.blocked += 1
            await route.abort('blockedbyclient')

    async def _new_tab(self,a):
        s = self._session(a);self._automation(s)
        if len(s.tabs) >= self.max_tabs: raise ValueError('Tab quota')
        if a.url != 'about:blank': self._scope(s,a.url)
        p = await s.context.new_page()
        if a.url != 'about:blank':
            s.active = True
            s.inflight = asyncio.current_task()
            try: await p.goto(a.url,wait_until='domcontentloaded',timeout=30000)
            finally: s.active = False;s.inflight = None
        return {'session':a.session,'tab':next(k for k,v in s.tabs.items() if v is p),'url':p.url}

    async def _navigate(self,a):
        s,p = self._tab(a);self._automation(s);self._scope(s,a.url)
        s.redirect_limit=a.max_redirects
        s.active = True
        s.inflight = asyncio.current_task()
        try:
            r = await p.goto(a.url,wait_until='domcontentloaded',timeout=a.timeout_ms)
            self._scope(s,p.url)
            previous=r.request.redirected_from if r else None;redirects=0
            while previous is not None:
                redirects+=1;previous=previous.redirected_from
            if redirects>a.max_redirects:raise ValueError('Browser redirect budget exceeded')
            return {'session':a.session,'tab':a.tab,'url':p.url,'status':r.status if r else None,'redirects':redirects}
        except Exception:
            # A denied redirect can leave Chromium's error document committing.
            # Stop that provisional navigation before returning the failed call;
            # resetting to an internal blank page creates no external request.
            channel=None
            try:
                channel=await s.context.new_cdp_session(p)
                await channel.send('Page.stopLoading')
                await p.goto('about:blank',wait_until='commit',timeout=3000)
            except Exception:pass
            finally:
                if channel is not None:
                    try:await channel.detach()
                    except Exception:pass
            raise
        finally: s.active = False;s.inflight = None

    async def _observe(self,a):
        s,p = self._tab(a)
        # Read rendered text and structural controls, never input values, cookies,
        # local storage or raw HTML. Closed overlays and hidden nodes are excluded.
        result = await p.evaluate(r'''limit => {
          let text='';let visited=0;
          if(document.body){const walk=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
          while(walk.nextNode() && text.length<limit && ++visited<50000){
            const n=walk.currentNode;const el=n.parentElement;
            if(!el || el.closest('script,style,noscript,template,input,textarea,[contenteditable],[hidden],[aria-hidden="true"]'))continue;
            const style=getComputedStyle(el);
            if(style.display==='none'||style.visibility==='hidden'||!el.getClientRects().length)continue;
            const value=n.textContent.trim();if(value)text+=value+'\n';}}
          text=text.slice(0,limit);
          const controls=Array.from(document.querySelectorAll('a,button,input,select,textarea,[role]')).slice(0,100).map(n=>({
            tag:n.tagName.toLowerCase(),role:n.getAttribute('role')||({A:'link',BUTTON:'button',SELECT:'combobox',TEXTAREA:'textbox',INPUT:n.type==='password'?'protected':n.type==='checkbox'?'checkbox':'textbox'}[n.tagName]||''),type:n.getAttribute('type')||'',
            name:(n.getAttribute('aria-label')||n.getAttribute('name')||'').slice(0,100),
            text:n.matches('input,textarea')?'':(n.innerText||'').slice(0,120),
            href:n.tagName==='A'?n.href.slice(0,4096):''}));
          return {text,controls,title:document.title.slice(0,200),url:location.href};
        }''',a.max_chars)
        from mist.safety import OutputGuard
        patterns=OutputGuard()._secret_patterns
        def redact(value):
            if isinstance(value,str):
                for pattern in patterns:value=pattern.sub('[REDACTED]',value)
                return value
            if isinstance(value,list):return [redact(v) for v in value]
            if isinstance(value,dict):return {k:redact(v) for k,v in value.items()}
            return value
        result['text']=redact(result['text'])
        result['controls']=redact(result['controls'])
        result['title']=redact(result['title'])
        result.update(session=a.session,tab=a.tab,mode=s.mode,paused=s.paused,blocked_requests=s.blocked+s.proxy.blocked,network_bytes=s.proxy.bytes)
        # Accessibility roles/names are structural; do not serialize an ARIA
        # snapshot that may contain current input/password values.
        result['forms'] = await p.locator('form').evaluate_all("nodes=>nodes.slice(0,30).map(n=>({method:n.method,action:n.action.slice(0,4096),fields:n.elements.length}))")
        if a.screenshot:
            # Mask all editable values and credential fields in saved screenshots.
            path = self.root/'artifacts'/(uuid4().hex+'.png')
            await p.screenshot(path=str(path),mask=[p.locator('input,textarea,[contenteditable]')],timeout=5000)
            result['screenshot'] = str(path)
            result['screenshot_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        result['digest'] = hashlib.sha256(result['text'].encode()).hexdigest()
        return result

    async def _control(self,a):
        s = self._session(a)
        s.mode = a.mode
        if a.resume: s.paused = False
        if a.mode == 'manual': s.paused = True
        return {'session':a.session,'mode':s.mode,'paused':s.paused}

    async def _list(self,a):
        s = self._session(a)
        return {'session':a.session,'mode':s.mode,'paused':s.paused,
                'tabs':[{'tab':k,'url':p.url} for k,p in s.tabs.items() if not p.is_closed()]}

    async def _action(self,a):
        s,p = self._tab(a);self._automation(s)
        self._scope(s,p.url)
        loc = p.locator(a.selector) if a.selector else None
        if a.kind not in ('scroll',) and loc is None: raise ValueError('Selector required')
        if loc is not None and a.kind in ('fill','upload'):
            if await loc.get_attribute('type') == 'password': denied()
        s.active = True;s.methods = True;s.download = a.kind == 'download'
        s.inflight = asyncio.current_task()
        try:
            if a.kind == 'click': await loc.click(timeout=a.timeout_ms)
            elif a.kind == 'fill': await loc.fill(a.value,timeout=a.timeout_ms)
            elif a.kind == 'select': await loc.select_option(a.value,timeout=a.timeout_ms)
            elif a.kind == 'scroll': await p.mouse.wheel(0,max(-5000,min(5000,int(a.value or '600'))))
            elif a.kind == 'wait': await loc.wait_for(state='visible',timeout=a.timeout_ms)
            elif a.kind == 'upload':
                if not hasattr(a,'_upload'): raise ValueError('Upload bytes required')
                await loc.set_input_files(a._upload,timeout=a.timeout_ms)
            elif a.kind == 'download':
                async with p.expect_download(timeout=a.timeout_ms) as pending:
                    await loc.click(timeout=a.timeout_ms)
                download = await pending.value
                path = self.root/'artifacts'/(uuid4().hex+'.download')
                task=asyncio.create_task(download.save_as(path))
                pending=self.root/'artifacts'/('pending-'+a.session)
                try:
                    while not task.done():
                        await asyncio.sleep(.05)
                        size=sum(f.stat().st_size for f in pending.iterdir() if f.is_file())
                        if size>10*1024*1024:
                            await download.cancel()
                            raise ValueError('Download quota exceeded')
                    await task
                except BaseException:
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
                    await download.cancel()
                    path.unlink(missing_ok=True)
                    raise
                if path.stat().st_size > 10*1024*1024:
                    path.unlink();raise ValueError('Download quota exceeded')
                return {'session':a.session,'tab':a.tab,'path':str(path),
                        'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
            if a.expected_text:
                await p.get_by_text(a.expected_text,exact=False).first.wait_for(timeout=a.timeout_ms)
            self._scope(s,p.url)
            return {'session':a.session,'tab':a.tab,'url':p.url,'verified':bool(a.expected_text) or a.kind=='wait',
                    'kind':a.kind}
        finally: s.active=False;s.methods=False;s.download=False;s.inflight=None

    async def _close_tab(self,a):
        s,p=self._tab(a);await p.close()
        return {'session':a.session,'tab':a.tab,'closed':True}

    async def _close_session(self,a):
        s=self._session(a)
        await s.proxy.close()
        if self._driver_failed:
            await self._clean_group()
        else:
            await asyncio.wait_for(s.context.close(),30)
        self.sessions.pop(a.session,None)
        shutil.rmtree(self.root/'cache'/a.session,ignore_errors=True)
        shutil.rmtree(self.root/'artifacts'/('pending-'+a.session),ignore_errors=True)
        if not s.persistent: shutil.rmtree(s.profile,ignore_errors=True)
        return {'session':a.session,'closed':True,'retained_profile':str(s.profile) if s.persistent else None}

    async def _shutdown(self):
        from types import SimpleNamespace
        self._stopping=True
        try:
            for sid in list(self.sessions):
                try:await self._close_session(SimpleNamespace(session=sid))
                except Exception:pass  # The owned cgroup below verifies cleanup.
            if self._pw is not None:
                try:await asyncio.wait_for(self._pw.stop(),5)
                except Exception:pass
            # Even if the driver died without emitting browser/context close,
            # cleanup kills only this runtime's same-owner group and confirms it
            # is empty. RunManager can recover the identical resource record.
            await self._clean_group()
            for sid,s in list(self.sessions.items()):
                await s.proxy.close()
                shutil.rmtree(self.root/'cache'/sid,ignore_errors=True)
                shutil.rmtree(self.root/'artifacts'/('pending-'+sid),ignore_errors=True)
                if not s.persistent:shutil.rmtree(s.profile,ignore_errors=True)
            self.sessions.clear()
        finally:
            self._pw=None
            if self._driver_watch is not None:
                self._driver_watch.cancel()
                await asyncio.gather(self._driver_watch,return_exceptions=True)


    def close(self):
        if self._closed:return
        try:
            if self._thread is not None:
                asyncio.run_coroutine_threadsafe(self._shutdown(),self._loop).result(30*self.max_sessions+15)
        finally:
            self._closed=True
            if self._loop is not None: self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread is not None: self._thread.join(5)
