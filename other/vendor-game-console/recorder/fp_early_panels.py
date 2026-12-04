"""游戏界面可操作时，在同一游戏文档打开帮助并返回。"""
import asyncio
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field

from playwright.async_api import Error as PlaywrightError

from fp_frame_input import click_in_game
import fp_window_actions as actions
from game_probe import PROBE, PROBE_ARGS


def settled(run):
    protocol = run.get('conditions', {}).get('activeProtocol') or {}
    panel_gap=(run.get('decision') or {}).get('action')=='open_panels'
    return (run.get('entered') and run['phase'] == 'ready' and (0 <= run['confirmed'] < run['target'] or panel_gap and run['confirmed']==run['target'])
            and protocol.get('roundOpen') is not True)


@dataclass
class ReturnAttempts:
    count: int = 0
    last: float = 0

    def allowed(self, now):
        return self.count < 3 and (not self.count or now-self.last >= 1.5)

    def pressed(self, now):
        self.count += 1
        self.last = now


@dataclass
class Opened:
    kind: str
    plan: object
    opened_at: float
    seen: bool = False
    closing: ReturnAttempts = field(default_factory=ReturnAttempts)
    hidden_since: float | None = None
    exit_position: tuple | None = None
    entrance_progress: int = 0
    exit_progress: int = 0


class EarlyPanels:
    def __init__(self, frame, scope, goal):
        self.frame, self.scope = frame, scope
        self.opened = []
        self.attempted = set()
        self.open_counts = {}
        self.finished = False
        self.goal = goal
        self.returning = False
        self.return_menu = None
        self.message = '提前采集帮助正文，等待返回游戏'
        self.wait_until = 0

    def progress(self):
        return (self.returning, tuple((p.kind,p.seen,p.closing.count,p.entrance_progress,p.exit_progress) for p in self.opened))

    async def dispose(self):
        if self.return_menu:
            self.opened.append(self.return_menu)
            self.return_menu = None
        while self.opened:
            with suppress(PlaywrightError):
                await self.opened.pop().plan.dispose()

    async def current_document(self, driver, card):
        return (self.scope[:2] == (card.get('token'), card.get('batch')) and not self.frame.is_detached()
                and await driver.current(card) and await self.frame.evaluate('t=>t===performance.timeOrigin',self.scope[2]))

    async def try_open(self, driver, card, run, kind, now):
        frame = self.frame
        query = {**PROBE_ARGS, 'want':'early:'+kind}
        async with driver.input_lock(frame), AsyncExitStack() as stack:
            plan = await frame.evaluate_handle(PROBE,query)
            opened = False
            try:
                if not await plan.evaluate('p=>!!p'):
                    return False
                if self.opened:
                    # 钱包内只操作自己打开的那一层所拥有的入口。
                    if not await self.opened[-1].plan.evaluate('''(parent,p)=>parent.cocos
                            ? p.cocos && parent.menuRoot===p.menuRoot : (parent.profile || parent.layer).contains(p.element) && p.pg===true''',plan):
                        return False
                elif kind != 'menu' and await plan.evaluate('p=>!!(p.pg || p.cocos)'):
                    return False
                button = await plan.get_property('element')
                stack.push_async_callback(button.dispose)
                async def permitted():
                    if not await self.current_document(driver,card) or not driver.menu_idle(frame):
                        return False
                    current = await driver.call(card,'read',batch=card['batch'])
                    if (not settled(current) or current['confirmed'] != run['confirmed']
                            or (self.scope[3] is not None and
                                (current['conditions'].get('activeProtocol') or {}).get('entryRow') != self.scope[3])
                            or self.goal not in driver.missing_panels(card,current)):
                        return False
                    fresh = await frame.evaluate_handle(PROBE,query)
                    try:
                        return await plan.evaluate("""(p,v)=>!!v && p.element===v.element && p.layer===v.layer &&
                            p.exit===v.exit && (!p.point && !v.point || p.point && v.point &&
                            Math.hypot(p.point.x-v.point.x,p.point.y-v.point.y)<.5)""",fresh)
                    finally:
                        await fresh.dispose()
                if await click_in_game(frame,button.as_element(),await plan.evaluate('p=>p.point'),before_press=permitted):
                    opened_at=asyncio.get_running_loop().time()
                    self.opened.append(Opened(kind,plan,opened_at))
                    self.attempted.add(kind)
                    self.open_counts[kind]=self.open_counts.get(kind,0)+1
                    self.wait_until = opened_at + 15
                    opened = True
                return opened
            finally:
                if not opened:
                    await plan.dispose()

    async def start(self, driver, card, run, now):
        missing = run['conditions'].get('missing') or []
        if self.goal not in missing or self.goal in self.attempted:
            return False
        if await self.try_open(driver,card,run,self.goal,now):
            return True
        return 'menu' not in self.attempted and await self.try_open(driver,card,run,'menu',now)

    async def advance(self, driver, card, run, now):
        """按实际可见层逐层返回，仅在原窗口和同一文档内重试退出。"""
        if not await self.current_document(driver,card):
            await self.dispose()
            self.finished = True
            self.returning = False
            return False
        if self.returning:
            snap = await self.frame.evaluate(PROBE,PROBE_ARGS)
            if self.return_menu and snap.get('wallet'):
                self.opened.append(self.return_menu)
                self.return_menu = None
                self.returning = False
                return True
            self.returning = (not (snap.get('nativeGameMenu') or snap.get('controls',{}).get('spin',{}).get('enabled'))
                              or any(snap.get(k) for k in ('wallet','panels','blocking','pgNotice','interruption','busy','autoRunning','autoPanel')))
            if not self.returning:
                await self.dispose()
                self.finished = True
            return self.returning
        top = self.opened[-1]
        query = {**PROBE_ARGS, 'ownedKind':top.kind,'ownedPlan':top.plan,'includePanelElement':True}
        if await top.plan.evaluate('p=>!!(p.cocos || p.pgMount || p.pgTab || p.pg && p.layer.id==="user-profile")'):
            visible=await self.frame.evaluate(PROBE,{**query,'want':'ownedVisible'})
        else:
            visible = await top.plan.evaluate("""p=>{
                const el=p.layer, r=el.getBoundingClientRect();
                if(!el.isConnected || el.closest('[hidden],[aria-hidden=true]') || r.width<=1 || r.height<=1 ||
                   r.right<=0 || r.bottom<=0 || r.left>=innerWidth || r.top>=innerHeight)return false;
                for(let n=el;n;n=n.parentElement){
                    const s=getComputedStyle(n);
                    if(s.display==='none'||s.visibility==='hidden'||Number(s.opacity)<=.02)return false;
                }
                return true;
            }""")
        if not visible:
            if (not top.seen and top.kind in ('rules','paytable') and top.kind in run.get('conditions',{}).get('missing',[]) and
                    await top.plan.evaluate('p=>!!(p.cocos && !p.panelNode && p.element.isConnected)')):
                # PG 的菜单点击和面板挂载之间可能还有下载。保留本次打开的归属，超时由本窗统一处理。
                if now-top.opened_at>=8 and self.open_counts.get(top.kind,0)<3 and len(self.opened)>1:
                    has_sheet=await self.frame.evaluate("""()=>!!document.querySelector(
                        '#game-shell #game-overlay .rules > #rules-container,#game-shell #game-overlay .paytable > #paytable-container')""")
                    if not has_sheet:
                        source=await self.frame.evaluate_handle(PROBE,{**PROBE_ARGS,'want':'early:'+top.kind})
                        try:
                            same_menu=await top.plan.evaluate('(p,s)=>!!s && s.cocos && s.element===p.element && s.menuRoot===p.menuRoot',source)
                        finally:
                            await source.dispose()
                        if same_menu:
                            self.opened.pop()
                            self.attempted.discard(top.kind)
                            await top.plan.dispose()
                            self.message='原版菜单仍停在同一入口，重新定位未打开的帮助页'
                            return True
                self.message = '等待本次打开的原版帮助页进入画面'
                return True
            if not top.seen and now-top.opened_at < 10:
                return True
            if top.hidden_since is None:
                top.hidden_since = now
            if now-top.hidden_since < .5:
                return True
            self.opened.pop()
            if top.kind=='menu':
                self.return_menu = top
            else:
                await top.plan.dispose()
            if self.opened:
                return True
            if not top.seen:
                self.finished = True
            self.returning = True
            return True
        top.seen = True
        top.hidden_since = None
        if top.kind in ('rules','paytable'):
            from capture_runtime import window_capture
            cap=window_capture(card)
            report=(cap.protocol.report or {}) if cap else {}
            if (report.get('targeted_menu',{}).get('matched_version') and
                    cap.protocol.navigation==self.scope[3] and
                    cap.targeted_visits.get(top.kind,{}).get('entry')!=self.scope[3]):
                from fp_targeted_menu import SCROLL_PANEL
                panel=await self.frame.evaluate_handle(PROBE,{**PROBE_ARGS,'want':'panelContent','includePanelElement':True})
                try:
                    visited=await panel.evaluate(SCROLL_PANEL,top.kind)
                finally:
                    await panel.dispose()
                if visited and await self.current_document(driver,card) and cap.protocol.navigation==self.scope[3]:
                    with cap.lock:
                        cap.targeted_visits[top.kind]=dict(visited,entry=self.scope[3])
            offset=await top.plan.evaluate('''p=>{const s=p.cocos && p.panelNode;
                if(!s || !s.parentElement || !s.style.transform.startsWith('translateY('))return null;
                const r=s.getBoundingClientRect();if(!r.height)return null;
                return Math.max(0,Math.min(10,Math.round(10*(r.top-s.parentElement.getBoundingClientRect().top)/r.height)))}''')
            if offset is not None:
                if top.closing.count:
                    top.exit_progress=max(top.exit_progress,offset)
                else:
                    top.entrance_progress=max(top.entrance_progress,10-offset)
        if top.closing.count >= 3:
            self.message = '原版面板三次关闭后仍可见，等待本窗超时恢复'
            return True
        if not top.closing.allowed(now):
            return True
        if top.kind == 'menu':
            if settled(run) and await self.start(driver,card,run,now):
                return True
            # 菜单展开动画中坐标会移动，子按钮还可能未挂载。保留本次入口，等可复核的按钮就位。
            if (self.goal in run.get('conditions',{}).get('missing',[]) and self.goal not in self.attempted
                    and now-top.opened_at < 8):
                return True
        elif top.kind in run.get('conditions',{}).get('missing',[]):
            # 结构化赔付文件还缺失时，已采到正文的页面仍可退出，给另一入口和再次加载留出机会。
            body_seen = top.kind in (run.get('conditions',{}).get('currentPagePanels') or ())
            if not body_seen or now - top.opened_at < 12:
                self.message = '等待'+('规则页' if top.kind=='rules' else '赔付表')+'正文采集确认'
                return True
        query['want']='ownedExit'
        label = {'menu':'菜单','rules':'规则页','paytable':'赔付表'}[top.kind]
        self.message = '等待识别原版'+label+'的返回按钮'
        async with driver.input_lock(self.frame), AsyncExitStack() as stack:
            hit = await self.frame.evaluate_handle(PROBE,query)
            stack.push_async_callback(hit.dispose)
            if not await hit.evaluate('c=>!!c'):
                return True
            button = await hit.get_property('element')
            stack.push_async_callback(button.dispose)
            position=await hit.evaluate('''h=>{const r=h.element.getBoundingClientRect();
                return [r.x+(h.point?h.point.x:r.width/2),r.y+(h.point?h.point.y:r.height/2)]}''')
            if (top.exit_position is None or abs(position[0]-top.exit_position[0])>.5 or abs(position[1]-top.exit_position[1])>.5):
                top.exit_position=tuple(position)
                self.message='等待原版'+label+'的返回按钮停稳'
                return True
            async def permitted():
                if not await self.current_document(driver,card):
                    return False
                fresh = await self.frame.evaluate_handle(PROBE,query)
                try:
                    if not await hit.evaluate('''(a,b)=>!!b && a.element===b.element && (!a.point && !b.point ||
                        a.point && b.point && Math.hypot(a.point.x-b.point.x,a.point.y-b.point.y)<.5)''',fresh):
                        return False
                    return await fresh.evaluate('''(h,p)=>{const r=h.element.getBoundingClientRect();
                        return Math.hypot(r.x+(h.point?h.point.x:r.width/2)-p[0],r.y+(h.point?h.point.y:r.height/2)-p[1])<1}''',position)
                finally:
                    await fresh.dispose()
            point=await hit.evaluate('c=>c.point')
            if top.closing.count==2 and point is None and await top.plan.evaluate('p=>!!(p.pg || p.pgMount || p.pgTab || p.panelNode && p.cocos)'):
                # 屏幕外的 PG 钱包仍可能忽略鼠标。仅对已核实的本层返回或叉号使用原生 DOM 激活。
                clicked=False
                if actions.available() and await permitted():
                    clicked=await button.evaluate("""e=>{
                        if(!e.matches('#user-profile-header > :first-child, #user-profile-content-container .c1egbkgl, .paytable-rules-dismiss-button') ||
                           e.closest('form,a[href],[inert],[aria-disabled=true],:disabled'))return false;
                        const r=e.getBoundingClientRect();
                        if(!e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)))return false;
                        HTMLElement.prototype.click.call(e);return true;
                    }""")
                    if clicked: actions.reserve()
                if not clicked:
                    clicked=await click_in_game(self.frame,button.as_element(),point,before_press=permitted)
            else:
                clicked=await click_in_game(self.frame,button.as_element(),point,before_press=permitted)
            if clicked:
                top.closing.pressed(now)
                self.message = f'已点击原版{label}的返回按钮（{top.closing.count}/3），等待关闭'
                self.wait_until = now + 2
        return True
