"""在同一个受管工作台中观察各游戏自己的连接，浏览器生命周期归属 工作台的录制进程。"""
import asyncio
import hashlib
import os
from pathlib import Path
import re
from secrets import token_hex
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

from playwright.async_api import Error as PlaywrightError, async_playwright

from capture_runtime import pg_reply
from game_probe import PROBE, PROBE_ARGS
from fp_workspace_welcome import resume_welcome
from fp_frame_input import click_in_game
from fp_workspace_slow_prompt import check_slow_prompt, dismiss_pg_notice
from fp_recovery_prompt import recover_prompt
from fp_workspace_capture import fp_catalog
from fp_spin_driver import HAS_ENTRY_GATE, PG_SID, POT_ROUTE, SpinDriver, pg_game_route
from fp_paid_reward import bonus_route
import fp_window_actions as actions


ORIGIN = os.environ.get('FP_WORKSPACE_ORIGIN', 'http://127.0.0.1:18118')
if not re.fullmatch(r'http://(?:127\.0\.0\.1|localhost):[1-9][0-9]{0,4}', ORIGIN) or urlsplit(ORIGIN).port is None:
    raise ValueError('工作台地址必须是本机端口。')

def is_spin(url):
    parts = urlsplit(url)
    return parts.scheme in ('http', 'https') and re.fullmatch(r'/game-api/[a-z0-9-]+/v[0-9]+/Spin', parts.path, re.I) is not None

async def launch_browser(playwright, *, headless=None):
    if headless is None:
        headless = os.environ.get('FP_CAPTURE_HEADLESS') == '1'
    # 各厂商站点使用独立输入目标，屏幕外的游戏也能收到点击。
    args = ['--site-per-process']
    for channel, path in [('msedge', Path(os.environ.get('PROGRAMFILES(X86)', 'C:/Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe'),
                          ('chrome', Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe')]:
        if not headless and path.is_file():
            return await playwright.chromium.launch(channel=channel, headless=False, args=args)
    return await playwright.chromium.launch(headless=headless,args=args)

COMMAND_ID = re.compile(r'[0-9a-f]{32}')
NETWORK_DIALOG = r"""() => {
    const boxes = document.querySelectorAll('[role=alert],[role=alertdialog],[role=dialog],dialog[open],.modal,.dialog');
    const failure = /^(?:network (?:connection )?(?:error|failed|lost)|connection (?:lost|failed)|lost connection to (?:the )?(?:game )?server|unable to connect to (?:the )?(?:game )?server|网络(?:连接)?(?:失败|已断开|中断|异常)|網絡(?:連接)?(?:失敗|中斷|異常)|網路(?:連線)?(?:失敗|中斷|異常))(?:[.!。！:：,，\n]|$)/i;
    for (const box of boxes) {
        if (!box.getClientRects().length || box.closest('[hidden],[aria-hidden=true]')) continue;
        const text = (box.innerText || '').trim();
        if (!text || text.length > 350 || /retrying|正在重试|正在重試/i.test(text)) continue;
        for (let node = box; node; node = node.parentElement) {
            const style = getComputedStyle(node);
            if (style.visibility === 'hidden' || style.display === 'none' || Number(style.opacity) < 0.02) break;
            if (!node.parentElement && text.split(/\r?\n/).some(line => failure.test(line.trim()))) return true;
        }
    }
    return false;
}"""


def at_workspace(page, origin):
    return page.url.split('#', 1)[0] == origin + '/'


def workspace_command(data):
    """兼容旧面板的仅置前操作；自动开窗只接受游戏编号、窗口数或队列批次编号。"""
    if 'action' not in data:
        game_id = data.get('gameId')
        if set(data) - {'gameId'} or game_id is not None and (
                not isinstance(game_id, str) or game_id not in fp_catalog()):
            raise ValueError('请选择 FP 目录中的游戏。')
        return game_id, None
    operation = data.get('operationId')
    if not isinstance(operation, str) or not COMMAND_ID.fullmatch(operation):
        raise ValueError('开窗操作编号无效。')
    if data['action'] == 'open' and set(data) == {'action', 'operationId', 'gameId', 'quantity'}:
        if not isinstance(data['gameId'], str) or data['gameId'] not in fp_catalog():
            raise ValueError('请选择 FP 目录中的游戏。')
        if type(data['quantity']) is not int or not 1 <= data['quantity'] <= 2**53 - 1:
            raise ValueError('请填写有效的正整数窗数。')
    elif data['action'] == 'next' and set(data) == {'action', 'operationId', 'batchId'}:
        if not isinstance(data['batchId'], str) or not COMMAND_ID.fullmatch(data['batchId']):
            raise ValueError('待处理批次编号无效。')
    else:
        raise ValueError('开窗指令或参数无效。')
    return None, data


async def frame_identity(frame, page, origin):
    if not at_workspace(page, origin) or frame == page.main_frame:
        return None
    while frame.parent_frame and frame.parent_frame != page.main_frame:
        frame = frame.parent_frame
    if frame.parent_frame != page.main_frame or frame.is_detached():
        return None
    element = await frame.frame_element()
    try:
        return await element.evaluate("""e => {
            const card = e.closest('article.game-window');
            if (!card || card.querySelector('iframe') !== e || !/^tes-/.test(card.dataset.gameId)) return null;
            const r=e.getBoundingClientRect();
            return {windowId:card.dataset.windowId,frameToken:e.dataset.frameToken,gameId:card.dataset.gameId,
                    automatic:Number(card.dataset.spinTarget)>0,
                    offscreen:document.hidden || r.bottom<=0 || r.right<=0 || r.top>=innerHeight || r.left>=innerWidth};
        }""")
    finally:
        await element.dispose()


class WindowMonitor:
    def __init__(self, page, origin):
        self.page, self.origin = page, origin
        self.tasks = set()
        self.stopped = False
        self.sent = set()
        self.missing_bootstrap = WeakKeyDictionary()
        self.welcome_steps = WeakKeyDictionary()
        self.slow_prompts = {}
        self.prompt_history = {}
        self.game_info = WeakKeyDictionary()
        self.game_aspects = WeakKeyDictionary()
        self.navigation = WeakKeyDictionary()
        self.info_requests = {}
        self.spin_requests = {}
        self.pot_requests = {}
        self.bonus_requests = {}
        self.input_locks = WeakKeyDictionary()
        self.listening = False
        self.spin_driver = SpinDriver(page,origin,self.input_lock)

    def input_lock(self, frame):
        while frame.parent_frame and frame.parent_frame != self.page.main_frame:
            frame = frame.parent_frame
        if frame not in self.input_locks:
            self.input_locks[frame] = asyncio.Lock()
        return self.input_locks[frame]

    def listen(self, enabled):
        if self.listening == enabled:
            return
        self.listening = enabled
        bind = self.page.on if enabled else self.page.remove_listener
        for event,handler in [('request',self.requested),('requestfailed',self.failed),('response',self.response)]:
            bind(event,handler)

    def start(self, capture=None):
        self.page.on('framenavigated', self.navigated)
        if capture:
            capture.on_listening = self.listen
        self.listen(capture is None or capture.listening)
        self.spawn(self.check_notices())
        self.spawn(self.spin_driver.watch())

    def spawn(self, coro):
        if self.stopped:
            coro.close()
            return
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.done)

    def done(self, task):
        self.tasks.discard(task)
        if not task.cancelled():
            task.exception()

    async def signal(self, frame, kind, *, spin_transport=False):
        identity = await frame_identity(frame, self.page, self.origin)
        if not identity or not re.fullmatch('[0-9a-f]{32}', identity.get('frameToken') or ''):
            return
        # 单笔请求失败时钱包回执仍可能到达。自动窗由同一笔 Spin 的看门狗统一决定是否刷新。
        if spin_transport and kind=='disconnected' and identity['automatic']:
            return
        if kind in ('expired','disconnected'):
            async with self.spin_driver.actions.observe(identity['windowId']):
                latest=await frame_identity(frame,self.page,self.origin)
                if not latest or latest['frameToken']!=identity['frameToken'] or not actions.available():
                    return
                if (identity['frameToken'],kind) in self.sent:
                    return
                actions.reserve()
                await self.emit_signal(identity,kind)
            return
        await self.emit_signal(identity,kind)

    async def emit_signal(self, identity, kind):
        key = identity['frameToken'], kind
        if key in self.sent:
            return
        self.sent.add(key)
        if len(self.sent) > 256:
            self.sent = {key}
        await self.page.evaluate("""d => window.dispatchEvent(
            new CustomEvent('vendor-console:frame-signal', {detail:d}))""", dict(identity, kind=kind))

    def observe_spin(self, request, kind):
        if request.method != 'POST' or not is_spin(request.url):
            return
        try:
            frame = request.frame
        except PlaywrightError:
            return
        self.spawn(self.signal(frame, kind, spin_transport=True))

    def navigated(self, frame):
        self.missing_bootstrap.pop(frame,None)
        self.navigation[frame] = self.navigation.get(frame, 0) + 1
        self.game_info.pop(frame, None)
        self.game_aspects.pop(frame, None)
        self.spin_driver.pg_traffic.pop(frame, None)

    def requested(self, request):
        if request.method != 'POST':
            return
        if urlsplit(request.url).path==POT_ROUTE+'/Spin/SelectPot':
            try:
                traffic=self.spin_driver.pg_traffic.get(request.frame)
                if traffic:
                    traffic.pending.add(request)
                    self.pot_requests[request]=(traffic,traffic.spins)
            except PlaywrightError:
                pass
            return
        spin = is_spin(request.url)
        route = bonus_route(request.url)
        if route:
            try:
                traffic = self.spin_driver.pg_traffic.get(request.frame)
                if traffic and traffic.bonus and traffic.bonus.route==route:
                    traffic.bonus_requested=traffic.bonus.sid
                    if not spin:
                        self.bonus_requests[request]=(traffic,traffic.spins,route)
                        traffic.bonus_pending.add(request)
            except PlaywrightError:
                pass
            if not spin:
                return
        if not spin and not re.fullmatch(r'/game-api/[a-z0-9-]+/v\d+/GameInfo/Get', urlsplit(request.url).path, re.I):
            return
        try:
            frame = request.frame
            watch = self.spin_driver.seen_pg_request(frame, spin)
            if spin:
                traffic = self.spin_driver.pg_traffic[frame]
                self.spin_requests[request] = (watch,traffic,traffic.spins)
            if not spin:
                self.info_requests[request] = self.navigation.get(frame, 0)
                self.spin_driver.pg_traffic[frame].initializing.add(request)
        except PlaywrightError:
            pass

    def failed(self, request):
        bonus=self.bonus_requests.pop(request,None)
        if bonus:bonus[0].bonus_pending.discard(request)
        pot=self.pot_requests.pop(request,None)
        if pot:pot[0].pending.discard(request)
        if self.info_requests.pop(request, None) is not None:
            traffic=self.spin_driver.pg_traffic.get(request.frame)
            if traffic:
                traffic.initializing.discard(request)
        record = self.spin_requests.pop(request, None)
        if record:
            record[1].pending.discard(record[2])
        watch = record[0] if record else None
        if watch:
            watch.response_seen = True
        if request.failure not in ('net::ERR_ABORTED', 'NS_BINDING_ABORTED'):
            self.observe_spin(request, 'disconnected')

    def response(self, response):
        url=urlsplit(response.url)
        path=url.path
        if (response.request.resource_type=='script' and
                re.fullmatch(r'.*/gs2c/common/v[0-9]+/games-html5/games/[^/]+/[^/]+/(desktop|mobile)/bootstrap\.js',path)):
            try:
                frame=response.request.frame
            except PlaywrightError:
                return
            script=(url.netloc,path)
            previous,count=self.missing_bootstrap.get(frame,('',0))
            count=(count+1 if previous==script else 1) if response.status==404 else 0
            self.missing_bootstrap[frame]=(script,count)
            if count==3:
                kind='bootstrap-mobile-missing' if path.endswith('/mobile/bootstrap.js') else 'bootstrap-missing'
                self.spawn(self.signal(frame,kind))
        bonus=self.bonus_requests.pop(response.request,None)
        if bonus:
            if response.ok:
                self.spawn(self.spin_driver.bonus_response(response,*bonus))
            else:
                bonus[0].bonus_pending.discard(response.request)
        pot=self.pot_requests.pop(response.request,None)
        if pot:
            if response.ok:
                self.spawn(self.spin_driver.pot_response(response,*pot))
            else:
                pot[0].pending.discard(response.request)
        generation = self.info_requests.pop(response.request, None)
        if generation is not None and not response.ok:
            traffic=self.spin_driver.pg_traffic.get(response.request.frame)
            if traffic:
                traffic.initializing.discard(response.request)
        record = self.spin_requests.pop(response.request,None)
        if record and response.ok:
            self.spawn(self.spin_driver.spin_response(response,*record))
        elif record:
            record[1].pending.discard(record[2])
            if record[0]:
                record[0].response_seen=True
        if response.status == 401:
            self.observe_spin(response.request, 'expired')
        elif response.status == 408 or 500 <= response.status <= 599:
            self.observe_spin(response.request, 'disconnected')
        elif response.ok and generation is not None:
            self.spawn(self.observe_game_info(response, generation))

    async def observe_game_info(self, response, generation):
        # 原版 PG 有些布局没有可识别的旋转按钮。把业务初始化成功和同一导航显示的游戏画面配对。
        try:
            frame = response.request.frame
            identity = await frame_identity(frame, self.page, self.origin)
            if not identity or fp_catalog().get(identity['gameId'], {}).get('brand') != 'PG':
                return
            raw = await response.body()
            payload = await pg_reply(response,raw,game_info=True)
            detail = payload.get('dt') if isinstance(payload, dict) else None
            if (self.navigation.get(frame, 0) == generation and isinstance(detail, dict)
                    and 'err' in payload and payload['err'] is None
                    and isinstance(detail.get('ls'), dict) and isinstance(detail.get('cc'), str)
                    and type(detail.get('bl')) in (int, float)):
                self.game_info[frame] = identity['frameToken']
                traffic=self.spin_driver.pg_traffic.get(frame)
                last=detail['ls'].get('si')
                if traffic and not traffic.spins and isinstance(last,dict) and type(last.get('nst')) is int:
                    sid=str(last.get('sid',''))
                    route=pg_game_route(response.request.url)
                    digest=hashlib.sha256(raw).hexdigest() if detail.get('bl')==last.get('bl') else ''
                    traffic.note_state(last,route,digest,restored=True)
                    if route and PG_SID.fullmatch(sid):
                        traffic.last_sid=sid
                        traffic.restored=(identity['windowId'],identity['frameToken'],route,sid,detail['bl'])
        except (PlaywrightError, ValueError):
            return
        finally:
            traffic=self.spin_driver.pg_traffic.get(response.request.frame)
            if traffic:
                traffic.initializing.discard(response.request)

    async def inspect_notice(self, frame):
        # 沿用原抓取器的中英文弹窗与 Cocos 可见文本检测。厂商自行重试时等待它处理。
        if frame == self.page.main_frame or not frame.url.startswith(('http://', 'https://')):
            return
        try:
            identity=await frame_identity(frame,self.page,self.origin)
            if identity:
                if identity['automatic']:
                    await frame.evaluate('hidden=>{if(window.__fpRecorderFrameClock)window.__fpRecorderFrameClock(hidden)}',identity['offscreen'])
                async with self.spin_driver.actions.observe(identity['windowId']):
                    # 等本窗上一次操作释放输入锁的时间不占用本次识别欢迎页的时间。
                    async with asyncio.timeout(8):
                        await self.inspect_current_notice(frame)
        except PlaywrightError:
            pass

    async def inspect_current_notice(self, frame):
        try:
            identity = await frame_identity(frame, self.page, self.origin)
            if not identity:
                return
            if identity['automatic'] and fp_catalog().get(identity['gameId'],{}).get('brand')=='PG':
                for wid in list(self.prompt_history):
                    if wid not in self.spin_driver.windows:
                        del self.prompt_history[wid]
                if await recover_prompt(frame,self.spin_driver,identity,self.prompt_history,
                                        lambda: frame_identity(frame,self.page,self.origin)):
                    return
            if await frame.evaluate(NETWORK_DIALOG):
                await self.signal(frame, 'disconnected')
                return
            state = await frame.evaluate(PROBE, PROBE_ARGS)
            kind = {'session_expired': 'expired', 'disconnected': 'disconnected'}.get(state.get('interruption'))
            if kind:
                await self.signal(frame, kind)
            elif not state.get('interruption'):
                controls = state.get('controls') or {}
                aspect = state.get('gameAspect')
                game_surface = state.get('renderedScene') or controls.get('spin') or state.get('autoRunning')
                if game_surface and aspect and 0.25 <= aspect <= 4 and not state.get('busy'):
                    measured = identity['frameToken'], round(aspect, 4)
                    if self.game_aspects.get(frame) != measured:
                        await self.page.evaluate("""d => window.dispatchEvent(new CustomEvent('vendor-console:game-aspect',{detail:d}))""",
                                                 dict(identity, aspect=aspect))
                        self.game_aspects[frame] = measured
                playable = not state.get('busy') and not state.get('blocking') and (
                    (controls.get('spin') or {}).get('enabled') or state.get('autoRunning'))
                automatic = identity['automatic']
                if fp_catalog().get(identity['gameId'], {}).get('brand') == 'PG':
                    token = identity['frameToken']
                    slow = None if automatic else await check_slow_prompt(frame, self.slow_prompts, token)
                    if slow:
                        if slow == 'disconnected':
                            await self.signal(frame, slow)
                        return
                    scope=(token,state.get('documentTime'))
                    entry=self.welcome_steps.get(frame)
                    if not entry or entry[0]!=scope:
                        entry=self.welcome_steps[frame]=(scope,{})
                    attempts=entry[1]
                    now=asyncio.get_running_loop().time()
                    for step in tuple(attempts):
                        visible=state.get('pgNotice') if step=='pgNotice' else (controls.get(step) or {}).get('enabled')
                        if not visible and not state.get('busy'):
                            del attempts[step]
                    waiting={k for k,(count,last) in attempts.items() if count>=3 or now-last<4}
                    if state.get('pgNotice'):
                        if 'pgNotice' not in waiting:
                            await dismiss_pg_notice(frame)
                            if not actions.available():
                                attempts['pgNotice']=(attempts.get('pgNotice',(0,0))[0]+1,now)
                        return
                    if playable and not automatic:
                        await self.signal(frame, 'ready')
                    elif not playable and not state.get('busy'):
                        async with self.input_lock(frame):
                            advanced=await resume_welcome(frame,state,waiting)
                        if advanced:
                            attempts[advanced]=(attempts.get(advanced,(0,0))[0]+1,now)
                            return
                    if (not playable and self.game_info.get(frame) == token and state.get('renderedScene') and state.get('reelsVisible')
                            and not state.get('busy') and not state.get('blocking')
                            and not any((controls.get(k) or {}).get('enabled') for k in ('welcome','device'))
                            and (not automatic or not await frame.evaluate(HAS_ENTRY_GATE))):
                        await self.signal(frame, 'ready')
                elif (fp_catalog().get(identity['gameId'],{}).get('brand')=='PP' and automatic and
                      controls.get('welcome',{}).get('label')=='PlayButtonIntro'):
                    scope=(identity['frameToken'],state.get('documentTime'))
                    last_scope,last_time=self.welcome_steps.get(frame,(None,0))
                    now=asyncio.get_running_loop().time()
                    if last_scope!=scope or now-last_time>=4:
                        async with self.input_lock(frame):
                            plan=await frame.evaluate_handle(PROBE,{**PROBE_ARGS,'want':'welcome'})
                            try:
                                if await plan.evaluate('p=>!!p && !!p.point'):
                                    button=await plan.get_property('element')
                                    try:
                                        async def still_welcome():
                                            fresh=await frame.evaluate_handle(PROBE,{**PROBE_ARGS,'want':'welcome'})
                                            try:
                                                return await plan.evaluate("""(p,n)=>!!n && n.element===p.element && n.point &&
                                                    Math.hypot(n.point.x-p.point.x,n.point.y-p.point.y)<0.5""",fresh)
                                            finally:
                                                await fresh.dispose()
                                        if await click_in_game(frame,button.as_element(),await plan.evaluate('p=>p.point'),before_press=still_welcome):
                                            self.welcome_steps[frame]=(scope,now)
                                    finally:
                                        await button.dispose()
                            finally:
                                await plan.dispose()
                elif playable and not automatic:
                    await self.signal(frame, 'ready')
        except PlaywrightError:
            pass  # 换页期间的旧 frame 已不再代表当前窗格。

    async def check_notices(self):
        running={}
        try:
            while not self.page.is_closed():
                frames=set(self.page.frames) if at_workspace(self.page,self.origin) else set()
                for frame,task in list(running.items()):
                    if task.done():
                        if not task.cancelled():
                            task.exception()
                        del running[frame]
                    elif frame not in frames:
                        task.cancel()
                for frame in frames-running.keys():
                    if frame!=self.page.main_frame and frame.url.startswith(('http://','https://')):
                        running[frame]=asyncio.create_task(self.inspect_notice(frame))
                await asyncio.sleep(2)
        finally:
            for task in running.values():
                task.cancel()
            await asyncio.gather(*running.values(),return_exceptions=True)

    async def close(self):
        if self.stopped:
            return
        self.stopped = True
        self.page.remove_listener('framenavigated', self.navigated)
        self.listen(False)
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


async def attach_monitor(page, origin, *, capture=None):
    await page.add_init_script(path=str(Path(__file__).with_name('fp-pp-mobile.js')))
    await page.add_init_script(path=str(Path(__file__).with_name('fp-animation-frame.js')))
    monitor = WindowMonitor(page, origin)
    monitor.start(capture)
    return monitor


class WorkspaceBrowser:
    def __init__(self, server=None):
        self.server = server
        self.gate = asyncio.Lock()
        self.page = self.browser = self.driver = self.capture = self.monitor = None

    async def release(self, reason='recorder_shutdown'):
        # 页面手动关闭也要等所有窗格的 HAR 和清单落盘后才结束浏览器。
        self.page = None
        try:
            try:
                if self.monitor:
                    await self.monitor.close()
            finally:
                if self.capture:
                    await self.capture.close(reason)
        finally:
            if self.browser and self.browser.is_connected():
                await self.browser.close()
            if self.driver:
                await self.driver.stop()
            self.page = self.browser = self.driver = self.capture = self.monitor = None

    async def closed(self, page, reason):
        async with self.gate:
            if self.page == page:
                if reason=='workspace_closed' and self.browser and not self.browser.is_connected():
                    reason='browser_disconnected'
                await self.release(reason)

    async def refresh(self, command):
        from capture_runtime import window_capture
        async with self.gate:
            page = self.page
            if not page or page.is_closed() or not at_workspace(page, ORIGIN):
                return {'ok': False}
            now = asyncio.get_running_loop().time()
            recent = {k:t for k,t in getattr(self,'recent_refresh',{}).items() if now-t<90}
            for item in command['windows']:
                cap = window_capture(item)
                if not cap or cap.journal_error or cap.archived or (command['scope']!='save-workspace' and item['id'] in recent):
                    return {'ok': False}
            accepted = await asyncio.wait_for(page.evaluate("""cmd =>
                typeof window.__fpRefreshCapture === 'function' && window.__fpRefreshCapture(cmd)""",command),5)
            if accepted is not True:
                return {'ok': False}
            self.recent_refresh = {**recent, **{i['id']:now for i in command['windows']}}
            return {'ok': True}

    async def open(self, game_id=None, command=None, focus_game=None, account=None):
        from fp_workspace_capture import attach_workspace
        async with self.gate:
            reused = self.page is not None and not self.page.is_closed()
            if focus_game is not None and not reused:
                return {'ok': False, 'code': 'window_closed'}
            if reused and not at_workspace(self.page, ORIGIN):
                raise ValueError('原采集窗口已离开工作台，请先关闭该窗口，让现有批次完成保存。')
            if not reused:
                try:
                    if self.driver:
                        await self.release()
                    self.driver = await async_playwright().start()
                    self.browser = await launch_browser(self.driver)
                    context = await self.browser.new_context(service_workers='block', no_viewport=True)
                    page = self.page = await context.new_page()
                    self.capture = await attach_workspace(page, ORIGIN, server=self.server)
                    self.monitor = await attach_monitor(page, ORIGIN, capture=self.capture)
                    page.on('close', lambda _: asyncio.create_task(self.closed(page,'workspace_closed')))
                    page.on('crash', lambda _: asyncio.create_task(self.closed(page,'renderer_crashed')))
                    self.browser.on('disconnected', lambda _: asyncio.create_task(self.closed(page,'browser_disconnected')))
                    await page.goto(ORIGIN + '/', wait_until='domcontentloaded', timeout=12000)
                    await page.locator('#game:not([disabled]), #device-login-form').first.wait_for(timeout=12000)
                except Exception:
                    await self.release()
                    raise
            page = self.page
            if await page.locator('#device-login-form').count():
                if account and os.name != 'nt':
                    await page.locator('#account-name').fill(account)
                    await page.locator('#device-login-form button').click(timeout=12000)
                if command or focus_game:
                    await page.locator('#game:not([disabled])').wait_for(timeout=15000)
            if focus_game is not None:
                found = await page.evaluate("""([origin, id]) => location.origin === origin &&
                    location.pathname === '/' && typeof window.__fpFocusCaptureGame === 'function' &&
                    window.__fpFocusCaptureGame(id)""", [ORIGIN, focus_game])
                if not found:
                    return {'ok': False, 'code': 'window_closed'}
            if command is None:
                await page.bring_to_front()
            if game_id and not reused and command is None:
                command = {'action': 'open', 'gameId': game_id, 'quantity': 1, 'operationId': token_hex(16)}
            if command is not None:
                await page.locator('html[data-fp-recorder="project"][data-windows-restored="true"]').wait_for(
                    state='attached', timeout=12000)
                result = await page.evaluate("""([origin, cmd]) => {
                    if (location.origin !== origin || location.pathname !== '/') throw Error('工作台地址已变化');
                    return window.__fpOpenCaptureCommand(cmd);
                }""", [ORIGIN, command])
                if not isinstance(result, dict) or type(result.get('ok')) is not bool:
                    raise ValueError('受管工作台返回了无效的开窗回执。')
                return {**result, 'reused': reused}
            return {'ok': True, 'reused': reused}
