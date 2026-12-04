"""由 Python 发出原生输入，按各窗口独立钱包的已确认回合推进采集。"""
import asyncio
import hashlib
import json
import logging
import math
import re
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
from secrets import token_hex
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

from playwright.async_api import Error as PlaywrightError

from capture_runtime import PG_REPLY_DECODE_SECONDS, no_recorded_spin, pg_reply, spin_boundary, window_capture
from fp_early_panels import EarlyPanels, Opened, ReturnAttempts, settled
from fp_frame_input import HIT_POINT, click_in_game
from fp_paid_reward import GAME_ROUTES, advance as advance_bonus
from fp_reward_continuation import continue_reward
import fp_live_revision
from fp_turbo import SPEED_PANEL, TurboSetup
import fp_window_actions as actions
from fp_recovery_prompt import observe_progress
from game_probe import PROBE, PROBE_ARGS


ENTRY_TIMEOUT = 75
RECEIPT_TIMEOUT = 20
GAME_STALL_TIMEOUT = 20
MAX_STALL_RELOADS = 2
# 钱包入账可能早于收奖动画结束。仅对没有发出请求的输入延后唯一一次补点。
INPUT_GRACE = 4.0
POLL_INTERVAL = 0.25
ID = re.compile(r'[0-9a-f]{32}')
PG_SID = re.compile(r'[0-9]{1,24}')
POT_ROUTE = '/game-api/medusa-2-the-quest-of-perseus/v2'
SETTLED_RECOVERY = {'game_stalled','awaiting_reconciliation','receipt_arrived','reload_entry','reward_unsettled'}


def pg_game_route(url):
    if not isinstance(url,str):return None
    parsed=urlsplit(url)
    path=re.fullmatch(r'(/game-api/[a-z0-9-]+/v[0-9]+)/(?:spin|gameinfo/get)',parsed.path,re.I)
    return (parsed.scheme,parsed.netloc.lower(),path[1].lower()) if path else None


def reward_session_key(card, route, parent):
    fields=(card['id'],card['batch'],*route,parent)
    return hashlib.sha256(json.dumps(fields,separators=(',',':')).encode()).hexdigest()


CARDS = """() => Array.from(document.querySelectorAll('article.game-window[data-spin-target]'))
  .filter(c => Number(c.dataset.spinTarget)>0 && c.dataset.captureEnding!=='true').map(c => ({
    id:c.dataset.windowId, batch:c.dataset.captureBatch, token:(c.querySelector('iframe')||{dataset:{}}).dataset.frameToken,
    tab:document.documentElement.dataset.workspaceTab, phase:c.querySelector('.window-state').dataset.state,
    gameId:(c.querySelector('iframe')||{dataset:{}}).dataset.gameId, ready:c.dataset.gameReady==='true',
    rewardSession:c.dataset.rewardSession||''
  }))"""
# 只匹配当前可见弹窗的无副作用退出控件。购买、许可及需要确认交易的弹窗留在原画面。
DIALOG = """() => {
  const shown=e=>{
    const r=e.getBoundingClientRect();
    if(r.width<=1 || r.height<=1 || r.right<=0 || r.left>=innerWidth || r.bottom<=0 || r.top>=innerHeight ||
       e.closest('[hidden],[aria-hidden=true]'))return false;
    for(let n=e;n;n=n.parentElement){
      const s=getComputedStyle(n);
      if(s.display==='none'||s.visibility==='hidden'||Number(s.opacity)<=.02)return false;
    }
    return true;
  };
  const boxes=Array.from(document.querySelectorAll('dialog[open],[role=dialog],[aria-modal=true],.modal,.popup,.game-popup,.tutorial-overlay')).filter(shown);
  const box=boxes.find(b=>!boxes.some(c=>c!==b && b.contains(c)));
  if(!box) {
    const entries=Array.from(document.querySelectorAll('[class*="welcome"] button,[class*="splash"] button,[class*="intro-screen"] button'))
      .filter(e=>shown(e)&&!e.disabled&&!e.closest('form')&&/^(get started|start game|enter game|进入游戏|開始遊戲|开始游戏)$/i.test((e.innerText||'').trim()));
    return entries.length===1?{blocked:true,element:entries[0]}:{blocked:false};
  }
  const sensitive=/network|disconnect|connection|timeout|session expired|purchase|buy|confirm bet|deposit|withdraw|terms|responsible gaming|连接|連接|网络|網絡|购买|購買|投注确认|条款|條款|责任博彩/i;
  if(sensitive.test(box.innerText||''))return {blocked:true};
  if(/would you like to enable turbo spin|是否(?:开启|開啟)(?:极速|極速|加速)模式/i.test(box.innerText||'')){
    const enable=Array.from(box.querySelectorAll('button,[role=button]')).filter(e=>shown(e)&&!e.disabled&&/^(enable|开启|開啟)$/i.test(e.innerText.trim()));
    if(enable.length===1)return {blocked:true,element:enable[0]};
  }
  const close=/^(?:close|dismiss|got it|skip(?: tutorial)?|not now|back to game|cerrar|fechar|关闭|關閉|跳过|跳過|知道了|稍后|稍後|返回游戏|返回遊戲|×|✕|✖)$/i;
  const matches=Array.from(box.querySelectorAll('button,[role=button],input[type=button],a[aria-label],.close,[data-dismiss]'))
    .filter(e=>shown(e)&&!e.disabled&&e.getAttribute('aria-disabled')!=='true'&&
      [e.getAttribute('aria-label'),e.getAttribute('title'),e.innerText,e.value].some(t=>t&&close.test(t.trim())));
  return {blocked:true,element:matches.length===1?matches[0]:null};
}"""
PROGRESS = """d => window.dispatchEvent(new CustomEvent('vendor-console:spin-progress',{detail:d}))"""
HAS_ENTRY_GATE = '() => ('+DIALOG+')().blocked'
SIGNAL = """d => window.dispatchEvent(new CustomEvent('vendor-console:frame-signal',{detail:d}))"""


@dataclass
class PgTraffic:
    spins: int = 0
    next_input: object = None
    response_sha: str = ''
    response_at: float = 0
    settled_sha: str = ''
    pending: set = field(default_factory=set)
    initializing: set = field(default_factory=set)
    last_sid: str = ''
    last_cash_step: tuple = ()
    restored: tuple = ()
    open_pot: tuple = ()
    round_open: bool = False
    reward_sid: str = ''
    bonus: object = None
    bonus_requested: str = ''
    bonus_pending: set = field(default_factory=set)
    bonus_ended: tuple = ()

    def note_state(self, si, route, digest='', *, restored=False):
        previous=self.bonus
        self.bonus=advance_bonus(self.bonus,si,route,digest,restored=restored)
        if previous and self.bonus is None:
            self.bonus_ended=(previous.route,previous.parent)
        last_states = {GAME_ROUTES['tes-35']:(3,), GAME_ROUTES['tes-86']:(4,21,22)}
        if (restored and not previous and digest and route and si.get('st') in last_states.get(route[2],())
                and si.get('nst') == 1 and si.get('tb') == 0
                and all(type(si.get(k)) in (int,float) and math.isfinite(si[k]) and si[k] >= 0
                        for k in ('blb','blab','bl','tw'))
                and abs(si['blb']-si['blab']) < 1e-5 and abs(si['blab']+si['tw']-si['bl']) < 1e-5
                and all(re.fullmatch(r'[1-9][0-9]{0,23}',str(si.get(k))) for k in ('sid','psid'))
                and int(si['sid']) > int(si['psid'])):
            self.bonus_ended=(route,str(si['psid']))
        was_open=self.round_open
        self.round_open=si['nst']!=1
        sid=str(si.get('sid',''))
        self.last_sid=sid if PG_SID.fullmatch(sid) else ''
        if self.last_sid and (self.round_open or was_open) and type(si.get('st')) is int:
            self.reward_sid=self.last_sid
        parent=str(si.get('psid',''))
        balance=si.get('bl')
        if (self.last_sid and PG_SID.fullmatch(parent) and type(balance) in (int,float) and math.isfinite(balance)
                and (type(si.get('tb')) in (int,float) and si['tb']>0 or type(si.get('tw')) in (int,float) and si['tw']>0)):
            self.last_cash_step=(parent,self.last_sid,balance)
        elif not (self.last_cash_step and self.last_cash_step[0]==parent and self.last_cash_step[2]==balance
                  and type(si.get('st')) is int and si['st']>1 and si.get('tb')==0 and si.get('tw')==0):
            self.last_cash_step=()
        self.open_pot=((route,parent,balance,self.spins) if route and route[2]==POT_ROUTE and si['nst']==3
                       and PG_SID.fullmatch(parent) and type(balance) in (int,float) and math.isfinite(balance) else ())


@dataclass
class PendingInput:
    frame: object
    token: str
    traffic: PgTraffic
    prior_requests: int
    confirmed: int
    retry_at: float
    delay: float
    attempt: str
    retry_sent: bool = False
    recovery_at_press: int = 0
    idle_samples: int = 0
    free_step: str = ''
    business_error: bool = False
    invalid_request: bool = False
    bet_declined: bool = False
    settled_sid: str = ''
    error_balance: float | None = None
    response_seen: bool = False
    capture_boundary: tuple | None = None
    previous_sid: str = ''
    rejected_sid: str = ''
    rejected_route: tuple | None = None
    checked_token: str = ''


@dataclass
class CaptureFinish:
    started: float
    changed: float
    signature: tuple = ()


@dataclass
class WindowState:
    since: float
    recovery_at: float = 0
    recovery_count: int = 0
    entered: bool = False
    entry_seconds: int = 90
    stall_seconds: int = GAME_STALL_TIMEOUT
    receipt_seconds: int = RECEIPT_TIMEOUT
    max_reloads: int = MAX_STALL_RELOADS
    recovery_confirmed: int = -1
    waiting_receipt: bool = False
    recovery_probe_at: float = 0
    settlement_scope: tuple = ()
    settlement_proof: dict | None = None
    failed_before: bool = False
    capture_progress: tuple = ()
    entry_stages: set = field(default_factory=set)
    screen_status: str = ''
    last_free_step: str = ''
    idle_samples: int = 0
    previous_count: int = -1
    release_attempt: str = ''
    input_watch: PendingInput | None = None
    last_display: tuple = ()
    save_after: float = 0
    save_delay: int = 1
    load_token: str = ''
    entry_started: float | None = None
    load_value: float = -1
    load_peaks: dict = field(default_factory=dict)
    loading: bool = False
    queued_batch: str = ''
    queued_since: float | None = None
    turbo: TurboSetup | None = None
    panel_action: tuple = ()
    panel_returns: ReturnAttempts = field(default_factory=ReturnAttempts)
    classic_scope: tuple = ()
    classic_pages: set = field(default_factory=set)
    reward_inputs: set = field(default_factory=set)
    panel_check_at: float = 0
    early_panels: EarlyPanels | None = None
    finish: CaptureFinish | None = None
    spin_frame: object = None
    spin_token: str = ''
    source_check_at: float = 0
    menu_idle: tuple = ()
    menu_attempted_at_spin: int = -1
    menu_retry_at: float = 0
    menu_visits: dict = field(default_factory=dict)
    menu_due: dict = field(default_factory=dict)
    panel_version_scope: tuple = ()
    panel_version_until: float = 0
    visible_wallet: tuple = ()
    wallet_since: float = 0
    gap_scope: tuple = ()
    gap_since: float = 0
    entry_files_seen: int = 0
    entry_progress_at: float = 0
    launch_loading_batch: str = ''
    launch_deadline: float = 0
    launch_reloads: int = 0
    return_batch: str = ''
    return_deadline: float = 0
    return_reloads: int = 0
    return_reported: bool = False
    panel_milestones: set = field(default_factory=set)
    last_panel_progress: float = 0
    reward_evidence: tuple = ()
    reward_frame_step: tuple = ()
    reward_changed: float = 0
    reward_seen: set = field(default_factory=set)
    reward_grace_until: float = 0
    bonus_scope: tuple = ()
    bonus_step: str = ''
    bonus_request: str = ''
    bonus_deadline: float = 0
    bonus_reloads: int = 0
    bonus_probe_at: float = 0
    bonus_activity: int = 0
    bonus_stamp: str = ''

    def panel_goals(self, missing, now):
        return sorted((kind for kind in missing if now>=self.menu_due.get(kind,0)),
                      key=lambda kind:self.menu_visits.get(kind,0))

    def visited_panel(self, kind, now):
        count=self.menu_visits.get(kind,0)+1
        self.menu_visits[kind]=count
        # 打开入口只是尝试。正文仍然缺失时按项退避，成功的项目由证据检查排除。
        self.menu_due[kind]=now+min(300,max(12,self.stall_seconds)*2**min(4,count-1))

    def panel_gap_expired(self, run, card, now):
        # 原版欢迎页、钱包页和帮助正文可能先后出现。只给首次出现的阶段续时。
        observed = {('body', k) for k in run.get('conditions', {}).get('observed', []) if k in ('rules','paytable')}
        if card.get('ready'):
            observed.add(('game','ready'))
        if self.early_panels:
            for panel in self.early_panels.opened:
                if panel.seen:
                    observed.add((self.early_panels.goal, panel.kind))
        if observed - self.panel_milestones:
            self.panel_milestones.update(observed)
            self.last_panel_progress = now
        idle_limit = max(45, self.stall_seconds * 2)
        return now - max(self.gap_since, self.last_panel_progress) >= idle_limit or now - self.gap_since >= 4 * idle_limit

    def observe_screen(self, screen):
        controls=screen.get('controls') or {}
        self.screen_status=next((label for visible,label in (
            ((controls.get('device') or {}).get('enabled'),'正在确认设备检测页'),
            ((controls.get('welcome') or {}).get('enabled'),'正在确认欢迎页的进入按钮'),
            (screen.get('pgNotice'),'正在处理原版验证提示'),
            (screen.get('interruption'),'原游戏显示连接或会话提示'),
            (screen.get('wallet'),'钱包菜单仍在画面上'),
            (screen.get('panels'),'帮助内页仍在画面上'),
            (screen.get('blocking'),'游戏弹层尚未收起'),
            (can_spin(screen),'单转控件已就绪'),
            (screen.get('reelsVisible'),'转轴已出现，等待单转控件'),
            (screen.get('renderedScene'),'游戏画面已出现，等待转轴')
        ) if visible),'')
        if self.screen_status and self.screen_status not in self.entry_stages:
            self.entry_stages.add(self.screen_status)
            self.since=asyncio.get_running_loop().time()
            if not self.waiting_receipt:
                self.recovery_at=self.since+self.stall_seconds

    def update_watchdog(self, policy):
        previous_entry = self.entry_seconds
        entry = policy.get('entrySeconds',90)
        self.entry_seconds = entry if type(entry) is int and entry>0 else 90
        seconds = policy.get('timeoutSeconds')
        override = type(seconds) is int and seconds > 0
        stall = (seconds if override else GAME_STALL_TIMEOUT) if self.entered else self.entry_seconds
        receipt = seconds if override else RECEIPT_TIMEOUT
        retries = policy.get('maxRetries')
        self.max_reloads = retries if type(retries) is int and retries >= 0 else MAX_STALL_RELOADS
        if self.recovery_at:
            # 改秒数时把已等待的时间算进去，多次轮询同一个设置不会推迟刷新。
            adjustment = receipt - self.receipt_seconds if self.waiting_receipt else stall - self.stall_seconds
            self.recovery_at += adjustment
        if self.launch_deadline:
            self.launch_deadline+=self.entry_seconds-previous_entry
        if self.bonus_deadline:
            self.bonus_deadline+=stall-self.stall_seconds
        self.stall_seconds, self.receipt_seconds = stall, receipt

    def observe_run(self, run, now):
        failed = run['phase']=='failed'
        if self.failed_before and run['phase']=='ready':
            self.resume_input(now)
        self.failed_before = failed

    def resume_input(self, now):
        self.input_watch = None
        self.recovery_count = 0
        self.recovery_at = now+self.stall_seconds
        self.waiting_receipt = False
        self.idle_samples = 0


def can_spin(state):
    return (not any(state.get(k) for k in ('wallet','panels','busy','blocking','interruption','pgNotice','autoRunning','autoPanel'))
            and (state.get('controls', {}).get('spin') or {}).get('enabled') is True)


class SpinDriver:
    def __init__(self, page, origin, input_lock):
        self.actions = actions.WindowActions()
        self.page, self.origin, self.input_lock = page, origin, input_lock
        self.windows = {}
        self.pg_traffic = WeakKeyDictionary()
        self.recovery_dialogs = WeakKeyDictionary()
        self.prompt_checks = {}

    def seen_pg_request(self, frame, spin):
        traffic = self.pg_traffic.setdefault(frame, PgTraffic())
        if spin:
            traffic.spins += 1
            traffic.response_sha = ''
            traffic.response_at = 0
            traffic.pending.add(traffic.spins)
            watch, traffic.next_input = traffic.next_input, None
            if watch and traffic.spins == watch.prior_requests + 1:
                return watch

    async def spin_response(self, response, watch, traffic=None, sequence=None):
        # 只认本次点击发出的第一条 Spin。PG 的零投注续局有回包，但可能没有钱包回调。
        try:
            raw = await response.body()
            latest = traffic is not None and traffic.spins==sequence and self.pg_traffic.get(response.request.frame) is traffic
            if latest:
                traffic.response_sha = hashlib.sha256(raw).hexdigest()
                traffic.response_at = asyncio.get_running_loop().time()
            data = await pg_reply(response,raw)
            if not isinstance(data,dict):
                return
            if data.get('err'):
                if watch:
                    watch.business_error = True
                    err=data['err']
                    failed=(data.get('dt') or {}).get('si') or {}
                    sid=str(failed.get('sid',''))
                    watch.invalid_request=isinstance(err,dict) and str(err.get('cd'))=='1034' and err.get('msg')=='Invalid request'
                    declined=isinstance(err,dict) and str(err.get('cd'))=='3033' and err.get('msg')=='Bet failed'
                    if ((declined or watch.invalid_request)
                            and data.get('dt') is None and watch.confirmed>0 and watch.previous_sid
                            and watch.previous_sid!='0' and not watch.traffic.round_open):
                        watch.bet_declined=declined
                        cash=watch.traffic.last_cash_step
                        watch.settled_sid=cash[1] if cash else watch.previous_sid
                        watch.rejected_route=pg_game_route(response.request.url)
                    if watch.invalid_request and PG_SID.fullmatch(sid) and watch.previous_sid and sid!=watch.previous_sid:
                        bal=failed.get('bl')
                        if type(bal) in (int,float) and math.isfinite(bal) and failed.get('nst')==1:
                            watch.error_balance=bal
                        watch.rejected_sid=sid
                        watch.rejected_route=pg_game_route(response.request.url)
                return
            latest = latest and traffic.spins==sequence and self.pg_traffic.get(response.request.frame) is traffic
            si = data['dt']['si']
            if latest and data.get('err') is None and type(si.get('nst')) is int and si['nst']>=1:
                traffic.note_state(si,pg_game_route(getattr(response.request,'url','')),traffic.response_sha)
                traffic.settled_sha = traffic.response_sha if si['nst']==1 and traffic.last_sid else ''
            if watch is None:
                return
            if (data.get('err') is None and type(si.get('tb')) in (int,float) and si['tb'] == 0
                    and type(si.get('st')) is int and si['st'] > 1 and type(si.get('nst')) is int
                    and si['nst'] >= 1 and si.get('sid') and si.get('psid')):
                watch.free_step = str(si['sid'])
        except (PlaywrightError, KeyError, TypeError, ValueError, AttributeError):
            return
        finally:
            if traffic is not None:
                traffic.pending.discard(sequence)
            if watch is not None:
                watch.response_seen = True

    async def bonus_response(self, response, traffic, sequence, route):
        req=response.request
        try:
            raw=await response.body()
            if len(raw)>16384:return
            data=json.loads(raw)
            if not isinstance(data,dict) or 'err' not in data or data['err'] is not None:return
            si=data['dt']['si']
            if (isinstance(si,dict) and self.pg_traffic.get(req.frame) is traffic and traffic.spins==sequence
                    and traffic.bonus and traffic.bonus.route==route):
                digest=hashlib.sha256(raw).hexdigest()
                if advance_bonus(traffic.bonus,si,route,digest)!=traffic.bonus:
                    traffic.note_state(si,route,digest)
        except (PlaywrightError, KeyError, TypeError, ValueError):
            return
        finally:
            traffic.bonus_pending.discard(req)

    async def pot_response(self, response, traffic, sequence):
        # 美杜莎2的已付费选壶续步另走此接口；只跟踪返场，操作与付费票据均由原来路径处理。
        req=response.request
        try:
            raw=await response.body()
            if len(raw)>16384:return
            data=json.loads(raw)
            parsed=urlsplit(req.url)
            route=(parsed.scheme,parsed.netloc.lower(),POT_ROUTE)
            if data.get('err') is not None or parsed.path!=POT_ROUTE+'/Spin/SelectPot':return
            si=data['dt']['si']
            sid=str(si.get('sid',''))
            if (not PG_SID.fullmatch(sid) or si.get('st')!=3 or si.get('nst')!=1 or si.get('tb')!=0 or
                    not all(type(si.get(k)) in (int,float) and math.isfinite(si[k]) for k in ('blb','blab','bl','tw')) or
                    si['tw']<0 or abs(si['blb']-si['blab'])>0.00001 or abs(si['blab']+si['tw']-si['bl'])>0.00001):
                return
            # 浏览器回包事件按时到达，读取上一笔正文的任务可能稍晚。
            while sequence in traffic.pending and self.pg_traffic.get(req.frame) is traffic and traffic.spins==sequence:
                await asyncio.sleep(.05)
            if (self.pg_traffic.get(req.frame) is traffic and traffic.spins==sequence and
                    traffic.open_pot==(route,str(si.get('psid')),si['blb'],sequence)):
                traffic.note_state(si,route)
        except (PlaywrightError, KeyError, TypeError, ValueError, AttributeError):
            return
        finally:
            traffic.pending.discard(req)

    def menu_idle(self, frame):
        traffic = self.pg_traffic.get(frame)
        return not traffic or not (traffic.initializing or traffic.pending or traffic.round_open)

    def no_spin_request(self, watch):
        return self.pg_traffic.get(watch.frame) is watch.traffic and watch.traffic.spins == watch.prior_requests

    async def call(self, card, action, **args):
        response = await self.page.request.post(self.origin+'/api/windows/'+card['id']+'/spin',
            headers={'Origin':self.origin, 'X-Workspace-Tab':card['tab']}, data=dict(action=action, **args),
            timeout=8500 if action=='recover_settled' else 3500, max_redirects=0)
        try:
            if not response.ok:
                raise ValueError('本机回合进度暂不可用')
            return await response.json()
        finally:
            await response.dispose()

    async def display(self, card, state, run, label):
        if state.recovery_count:
            label = f'恢复 {state.recovery_count}/{state.max_reloads} · '+label
        if state.turbo and state.turbo.label:
            label = state.turbo.label+' · '+label
        key = (run['confirmed'],label,card.get('token'))
        if key != state.last_display:
            await self.page.evaluate(PROGRESS, dict(windowId=card['id'],frameToken=card.get('token'),
                                     loadProgress=state.load_value if state.loading else None,
                                     confirmed=run['confirmed'],label=label))
            state.last_display = key

    async def current(self, card):
        return await self.page.locator('article[data-window-id="'+card['id']+'"]').evaluate("""(c, d) => {
            const f=c.querySelector('iframe'), phase=c.querySelector('.window-state').dataset.state;
            return c.dataset.captureEnding!=='true' && !c.querySelector('.window-close').disabled && f && f.dataset.frameToken===d.token &&
              c.dataset.captureBatch===d.batch && ['unconfirmed','waiting','loading','ready'].includes(phase);
        }""", card, timeout=800)

    async def game_frames(self, card):
        element = await self.page.locator('iframe[data-frame-token="'+card['token']+'"]').element_handle(timeout=800)
        try:
            top = await element.content_frame()
        finally:
            await element.dispose()
        frames, pending = [], [top] if top else []
        while pending:
            frame = pending.pop()
            if frame.is_detached() or not frame.url.startswith(('https://','http://')):
                continue
            host = await frame.frame_element()
            try:
                if not await host.is_visible():
                    continue
            finally:
                await host.dispose()
            frames.append(frame)
            pending.extend(frame.child_frames)
        return frames

    async def dismiss_dialog(self, frame):
        async with AsyncExitStack() as stack:
            result = await frame.evaluate_handle(DIALOG)
            stack.push_async_callback(result.dispose)
            if not await result.evaluate('r=>r.blocked'):
                await frame.evaluate("delete document[Symbol.for('fp.workspace.dismissedDialog')]")
                return False
            handle = await result.get_property('element')
            stack.push_async_callback(handle.dispose)
            button = handle.as_element()
            if button:
                async with self.input_lock(frame):
                    async def still_open():
                        return await button.evaluate("""e=>{
                            const live=("""+DIALOG+""")(), key=Symbol.for('fp.workspace.dismissedDialog');
                            if(live.element!==e)return false;
                            const box=e.closest('dialog,[role=dialog],[aria-modal=true],.modal,.popup,.game-popup,.tutorial-overlay') || e;
                            const text=box.innerText, old=document[key];
                            const same=old && old.element===e && old.text===text && old.box===box, now=performance.now();
                            if(same && (old.count>=3 || now-old.last<4000))return false;
                            document[key]={element:e,text,box,count:same?old.count+1:1,last:now};
                            return true;
                        }""")
                    await click_in_game(frame,button,before_press=still_open)
            return True

    async def playable(self, card, window):
        candidates = []
        window.loading = False
        window.screen_status = ''
        for frame in await self.game_frames(card):
            traffic=self.pg_traffic.get(frame)
            state = await frame.evaluate(PROBE, PROBE_ARGS)
            window.observe_screen(state)
            if state['busy']:
                window.loading = True
                value = state.get('loadProgress')
                if value is not None and 0 <= value <= 1:
                    window.load_value = value
                    phase = state.get('loadPhase','loading')
                    # 每个加载阶段只为首次越过的百分比续时。重载时重复走过的区间不会延长看门狗期限。
                    if value > window.load_peaks.get(phase,-1):
                        window.load_peaks[phase] = value
                        window.since = asyncio.get_running_loop().time()
                        if not window.waiting_receipt:
                            window.recovery_at = window.since + window.stall_seconds
                return None
            if traffic and traffic.initializing:
                return None
            if state['interruption'] or state.get('pgNotice'):
                return None
            if state.get('blocking') and await frame.evaluate('()=>('+SPEED_PANEL+')().found'):
                document=(card['token'],state['documentTime'])
                if not window.turbo or window.turbo.frame is not frame or window.turbo.document!=document:
                    window.turbo=TurboSetup(frame,document,asyncio.get_running_loop().time())
                window.turbo.settings=True
                return None
            if await self.dismiss_dialog(frame) or state.get('blocking'):
                return None
            if can_spin(state):
                candidates.append((frame,state))
        return candidates[0] if len(candidates) == 1 else None

    async def click_once(self, frame, card, state, run, retry=None):
        async with self.input_lock(frame), AsyncExitStack() as stack:
            query = {**PROBE_ARGS,'want':'spin','requirePlayable':True}
            candidate = await frame.evaluate_handle(PROBE, query)
            stack.push_async_callback(candidate.dispose)
            if not await candidate.evaluate('c=>!!c'):
                return
            handle = await candidate.get_property('element')
            stack.push_async_callback(handle.dispose)
            target, point = handle.as_element(), await candidate.evaluate('c=>c.point')
            if not await target.evaluate(HIT_POINT,point) or not await self.current(card):
                return
            traffic = self.pg_traffic.get(frame)
            before = traffic.spins if traffic else 0
            if retry:
                # 沿用同一笔待确认操作，重试前先读取钱包，再次排除迟到的原版请求。
                current = await self.call(card,'read')
                action = (current.get('decision') or {}).get('action')
                if (current['phase'] != 'awaiting' or current['confirmed'] != retry.confirmed
                        or action not in (None,'collect_samples') or not self.no_spin_request(retry)):
                    return
            else:
                state.release_attempt = token_hex(16)
                claim = await self.call(card,'claim',attempt=state.release_attempt,expected=run['confirmed'])
                if not claim['granted']:
                    state.release_attempt = ''
                    if claim['phase']=='ready' and claim['confirmed']==run['confirmed']:
                        await self.display(card,state,run,'等待本窗测试钱包就绪')
                    return
            latest = await frame.evaluate_handle(PROBE, query)
            stack.push_async_callback(latest.dispose)
            same = await latest.evaluate("""(v,old)=>!!v && v.element===old.element &&
              (!v.point && !old.point || v.point && old.point &&
               Math.abs(v.point.x-old.point.x)<0.5 && Math.abs(v.point.y-old.point.y)<0.5)""", candidate)
            if not same or not await self.current(card):
                return
            def register_input():
                if traffic is not self.pg_traffic.get(frame) or (traffic and traffic.spins != before):
                    return False
                now = asyncio.get_running_loop().time()
                state.spin_frame, state.spin_token = frame, card['token']
                if retry:
                    # 检查控件和读取钱包期间仍可能收到迟到的请求，按下前再核对本窗日志。
                    if not self.may_repeat_input(card, retry):
                        return False
                    retry.retry_sent = True
                    retry.delay = min(2.5, retry.delay*1.5)
                    retry.retry_at, retry.idle_samples = now + retry.delay, 0
                elif traffic:
                    state.input_watch = PendingInput(frame,card['token'],traffic,before,run['confirmed'],
                                                    now+INPUT_GRACE,INPUT_GRACE,state.release_attempt,
                                                    recovery_at_press=state.recovery_count,previous_sid=traffic.last_sid)
                    state.input_watch.capture_boundary=spin_boundary(card,frame,before>0 and run['confirmed']>0)
                    traffic.next_input = state.input_watch
                state.release_attempt = ''
                return True

            if not await click_in_game(frame,target,point,before_press=register_input):
                await self.display(card,state,run,'等待游戏帧内的旋转按钮就绪')

    def may_repeat_input(self, card, watch):
        return (not watch.retry_sent and not watch.response_seen and not watch.traffic.pending
                and watch.token == card.get('token') and self.no_spin_request(watch)
                and no_recorded_spin(card, watch.capture_boundary))

    async def wait_for_round(self, card, state, run, now):
        watch = state.input_watch
        recovered_after_press = watch and state.recovery_count > watch.recovery_at_press
        if (watch and (watch.rejected_sid or watch.settled_sid) and watch.rejected_route and recovered_after_press and
                watch.confirmed==run['confirmed'] and watch.token!=card.get('token') and watch.frame.is_detached()
                and watch.checked_token!=card.get('token') and watch.traffic.spins==watch.prior_requests+1):
            matches=[t.restored for t in self.pg_traffic.values() if not t.spins and not t.initializing and t.restored
                     and t.restored[:3]==(card['id'],card.get('token'),watch.rejected_route)
                     and (t.restored[3]==watch.previous_sid or watch.bet_declined and t.restored[3]=='0')
                     and (not watch.settled_sid or not t.round_open)]
            if len(matches)==1:
                proof=({'lastSettledSid':watch.settled_sid} if watch.settled_sid else {'rejectedSid':watch.rejected_sid})
                result=await self.call(card,'release_rejected',attempt=watch.attempt,expected=watch.confirmed,
                                       recoveredBalance=matches[0][4],**proof)
                watch.checked_token=card['token']
                if result['phase']!='awaiting':
                    state.input_watch=None
                    return
        if watch and watch.free_step and watch.confirmed == run['confirmed']:
            await self.call(card,'release',attempt=watch.attempt)
            if state.last_free_step != watch.free_step:
                state.last_free_step = watch.free_step
                state.recovery_at = now + state.stall_seconds
            state.input_watch = None
            await self.display(card,state,run,'免费续局已返回，继续旋转')
            return
        if (watch and watch.token != card.get('token') and watch.traffic.spins == watch.prior_requests
                and now >= watch.retry_at and watch.confirmed == run['confirmed']
                and watch.frame.is_detached() and no_recorded_spin(card,watch.capture_boundary)):
            await self.call(card,'release',attempt=watch.attempt)
            state.input_watch = None
            return
        if recovered_after_press or not watch or watch.token != card.get('token') or watch.confirmed != run['confirmed'] or not self.no_spin_request(watch):
            elapsed=max(0,min(state.receipt_seconds,int(state.receipt_seconds-(state.recovery_at-now))))
            label=f'核对本局钱包 · {elapsed}/{state.receipt_seconds} 秒'
            if watch and (watch.invalid_request or watch.bet_declined):
                label=f"厂商拒绝了本次 Spin（{'3033' if watch.bet_declined else '1034'}），等待重连核对"
            await self.display(card,state,run,label)
            return
        await self.display(card,state,run,'Spin 未发出 · 已补点 1 次' if watch.retry_sent else '等待游戏发出 Spin 请求')
        if (run.get('decision') or {}).get('action') not in (None,'collect_samples') or now < watch.retry_at or not await self.current(card):
            return
        playable = await self.playable(card,state)
        frame = playable[0] if playable else None
        watch.idle_samples = watch.idle_samples + 1 if frame is watch.frame else 0
        if watch.idle_samples >= 2 and self.may_repeat_input(card, watch):
            await self.click_once(frame,card,state,run,retry=watch)

    def observe_reward_progress(self,card,state,run,now):
        # 奖励续步可由游戏自行发出，零投注既不增加付费 Spin 也可能没有钱包回调。
        protocol=(run.get('conditions') or {}).get('activeProtocol') or {}
        window=(card.get('batch'),card.get('token'))
        live=None
        if state.spin_frame and state.spin_token==window[1] and not state.spin_frame.is_detached():
            live=self.pg_traffic.get(state.spin_frame)
        changed=False
        if live and live.reward_sid:
            frame_step=(card.get('batch'),live.reward_sid)
            if frame_step not in state.reward_seen:
                state.reward_seen.add(frame_step)
                state.reward_frame_step=frame_step
                changed=True
        row,digest=protocol.get('lastSpinRow'),protocol.get('openStepSha256')
        if (not protocol.get('checking') and not protocol.get('blocked') and protocol.get('roundOpen') is True
                and type(row) is int and row>0 and type(digest) is str and re.fullmatch('[0-9a-f]{64}',digest)):
            scope=(*window,protocol.get('entryRow'))
            old=state.reward_evidence
            key=(window[0], '原包', digest)
            if key not in state.reward_seen and (not old or old[0]!=window[0] or row>old[3]):
                state.reward_seen.add(key)
                state.reward_evidence=(*scope,row,digest)
                changed=True
                # 重入后的免费局可能没有可用画面句柄。已落盘的新步骤也应得到完整等待时间。
                raw=protocol.get('openResponseSha256')
                if type(raw) is str and re.fullmatch('[0-9a-f]{64}',raw):
                    state.reward_grace_until=now+max(state.entry_seconds,state.stall_seconds)
                    if old and old[0]==window[0] and run['phase']=='ready' and not run.get('pendingAttempt'):
                        state.recovery_count=0
        if protocol.get('roundOpen') is False and not protocol.get('checking') and not protocol.get('blocked'):
            state.reward_grace_until=0
        if changed:
            state.reward_changed=now
            state.recovery_at=now+(state.receipt_seconds if run['phase']=='awaiting' else state.stall_seconds)
        return bool(live and live.round_open)

    async def recover_stall(self, card, state, run, now, *, unresponsive=False, disputed=False):
        awaiting = run['phase'] == 'awaiting'
        # 入场证据恢复由 follow_gap 在原任务上登记；两个计时器不能分别刷新同一窗。
        if not disputed and not awaiting and (run.get('decision') or {}).get('action')=='reload_entry':
            return False
        if ((not awaiting and not disputed or state.recovery_count>0) and state.entry_started is not None and
                (not card.get('ready') or state.loading) and now-state.entry_started<state.entry_seconds):
            return False
        timeout = state.receipt_seconds if awaiting else state.stall_seconds
        reward_open=self.observe_reward_progress(card,state,run,now)
        protocol=(run.get('conditions') or {}).get('activeProtocol') or {}
        live=(self.pg_traffic.get(state.spin_frame) if state.spin_frame and state.spin_token==card.get('token')
              and not state.spin_frame.is_detached() else None)
        if live and live.pending and live.response_at and now-live.response_at<PG_REPLY_DECODE_SECONDS:
            return False
        if not awaiting and not disputed and now<state.reward_grace_until:
            return False
        if (not awaiting and not disputed and reward_open and state.reward_changed and
                now-state.reward_changed<state.entry_seconds):
            return False
        if protocol.get('checking') or (run.get('decision') or {}).get('action')=='wait':
            if not awaiting and not disputed and live and live.settled_sha and live.settled_sha==live.response_sha and not live.pending:
                # 当前文档既已收到闭局响应，转换器正在核对数据时不重新载入厂商入口。
                return False
        cap=window_capture(card)
        if cap and not awaiting and not run.get('entered'):
            progress=(cap.id,len(cap.loaded_assets),frozenset(cap.panel_evidence))
            if progress!=state.capture_progress:
                state.capture_progress=progress
                state.recovery_at=now+timeout
        if run['confirmed'] != state.recovery_confirmed:
            state.recovery_confirmed = run['confirmed']
            state.recovery_count = 0
            state.load_peaks.clear()
            state.entry_stages.clear()
            state.recovery_at = now + timeout
            state.waiting_receipt = awaiting
        elif awaiting != state.waiting_receipt:
            # 对账释放奖励续步时付费次数不变，给原窗一段完整操作时间，避免刚恢复就再次超时。
            state.recovery_at = now + timeout
        state.waiting_receipt = awaiting
        watch = state.input_watch
        if awaiting and watch and watch.confirmed == run['confirmed'] and watch.free_step:
            return False
        rejected = awaiting and watch and watch.confirmed == run['confirmed'] and watch.business_error
        if now < state.recovery_at and not (rejected and state.recovery_count == 0):
            return False
        # 重新读取本窗的回执和页面代号，旧观察不能触发刷新或失败归档。
        if not await self.current(card):
            return False
        recovery=(state.recovery_at,state.recovery_count)
        latest=await self.call(card,'read',batch=card['batch'])
        self.observe_reward_progress(card,state,latest,now)
        if (latest['confirmed']!=run['confirmed'] or latest['phase']!=run['phase'] or latest.get('pendingAttempt')!=run.get('pendingAttempt') or
                recovery!=(state.recovery_at,state.recovery_count)):
            return True
        if awaiting and await self.recover_settled(card,state,latest,now):
            return True
        exhausted = state.recovery_count >= state.max_reloads
        if exhausted:
            protocol=(latest.get('conditions') or {}).get('activeProtocol') or {}
            result=await self.call(card,'recovery_exhausted',batch=card['batch'],expected=run['confirmed'],
                                   phase=run['phase'],attempt=latest.get('pendingAttempt'),seconds=timeout,
                                   retries=state.recovery_count,activity=protocol.get('rewardActivity'),
                                   lastRow=protocol.get('lastSpinRow'),disputed=disputed)
            if result['phase']=='failed':
                await self.close_saved(card,state,result,now)
            return True
        if awaiting or disputed:
            permit=await self.call(card,'recover_connection',batch=card['batch'],phase=run['phase'],
                                   expected=run['confirmed'],disputed=disputed)
            if not permit.get('allowRecovery'):
                await self.display(card,state,run,'钱包恢复中 · 等待先行窗口核验')
                return True
        if not actions.reserve():
            return True
        state.recovery_count += 1
        state.recovery_at = now + timeout
        label = ('厂商拒绝了本次 Spin（1034）' if rejected and watch.invalid_request else 'Spin 接口返回错误'
                 if rejected else '游戏尚未发出 Spin 请求' if awaiting and watch and self.no_spin_request(watch)
                 else '钱包回执超时' if awaiting else '游戏画面持续未响应' if unresponsive else '游戏长时间没有进展')
        if ID.fullmatch(card.get('token') or ''):
            protocol=(latest.get('conditions') or {}).get('activeProtocol') or {}
            live=(self.pg_traffic.get(state.spin_frame) if state.spin_frame and state.spin_token==card['token']
                  and not state.spin_frame.is_detached() else None)
            settled_entry=(not awaiting and not disputed and protocol.get('roundOpen') is False and
                           not protocol.get('checking') and protocol.get('lastResponseSha256') and live and
                           live.settled_sha==protocol['lastResponseSha256'] and not (live.pending or live.initializing))
            await self.page.evaluate(SIGNAL,dict(windowId=card['id'],frameToken=card['token'],
                                     batch=card['batch'],kind='spin-timeout-reload',reason=label,attempt=state.recovery_count,
                                     settledEntry=bool(settled_entry),preserveRound=bool(run.get('entered') and not settled_entry)))
        await self.display(card,state,run,label+'，等待同一会话恢复')
        return True

    async def close_saved(self, card, state, run, now):
        target=run.get('target',0)
        reached=target>0 and run['confirmed']>=target and not run.get('pendingAttempt')
        if (run.get('supplementReady') and run['phase']=='saving' and run.get('spinMode')=='dynamic'
                and 0<run['confirmed']<target and not run.get('pendingAttempt')):
            reached=True
        label='正在保存已有采集' if reached else '保留窗口，等待处理'
        if run['phase']=='failed':
            outcome = {'awaiting_reconciliation':'待对账','settlement_mismatch':'待对账','reward_unsettled':'奖励待核对','needs_adapter':'待适配', 'review':'待核对'}.get(run.get('reason'), '采集失败')
            label = outcome + ('，正在保存已有原件' if reached else '，已保留窗口和录制')
            if run.get('failureDetail'):
                label += ' · ' + run['failureDetail']
        await self.display(card,state,run,label)
        if card['phase']=='closing' or now < state.save_after or (not reached and run.get('reason')!='reward_timeout'):
            return
        if not actions.reserve():
            return
        if run.get('reason')=='reward_timeout':
            revision=run.get('rewardTimeoutRevision')
            cap=window_capture(card)
            if not cap or not cap.reward_activity or type(revision) is not int:
                return
            if cap.reward_activity.revision>revision:
                await self.call(card,'reward_recheck',batch=card['batch'])
                return
        if not reached:
            return
        state.save_after = now + state.save_delay
        state.save_delay = min(30,state.save_delay*2)
        close = self.page.locator('article[data-window-id="'+card['id']+'"] .window-close')
        await close.evaluate("""(button,batch) => {
            if (!button.disabled && button.closest('article').dataset.captureBatch===batch) button.click();
        }""",card['batch'],timeout=800)

    async def recover_settled(self, card, state, run, now):
        if ((run['phase']!='awaiting' and run.get('reason') not in SETTLED_RECOVERY) or run['confirmed']>=run['target'] or
                now<state.recovery_probe_at or not await self.current(card)):
            return False
        state.recovery_probe_at = now+2
        cap = window_capture(card)
        if not cap or cap.target.get('brand')!='PG' or cap.journal_error:
            return False
        entry = cap.protocol.navigation
        frame = cap.protocol_frame
        if not entry or not frame or frame.is_detached():
            return False
        traffic = self.pg_traffic.get(frame)
        if not traffic or traffic.round_open or traffic.pending or traffic.initializing or traffic.bonus_pending:
            return False
        wallet_rounds = run.get('walletRounds')
        if type(wallet_rounds) is not int:
            return False
        count = max(1, wallet_rounds-run['confirmed'])
        identity = dict(game_id=card['gameId'],window_id=card['id'],batch_id=card['batch'])
        stamp = fp_live_revision.published()
        scope = (card['batch'],card['token'],entry,count,traffic.last_sid,traffic.spins,stamp)
        if scope!=state.settlement_scope or state.settlement_proof is None:
            state.settlement_scope = scope
            state.settlement_proof = await asyncio.to_thread(fp_live_revision.settlement_check,cap.folder,identity,entry,count,stamp)
        proof = state.settlement_proof
        if proof and proof.get('paidTail'):
            if (run.get('reason') != 'game_stalled' or run.get('pendingAttempt')
                    or wallet_rounds != run['confirmed'] or run['phase'] != 'failed'):
                return False
            # 不缓存缺响应的末笔，迟到响应或新导航必须重新核对。
            state.settlement_proof = None
        if not proof or proof['terminalSid']!=traffic.last_sid or fp_live_revision.published()!=stamp:
            return False
        async with self.input_lock(frame):
            if (not self.pg_traffic.get(frame) is traffic or frame.is_detached() or not cap.accepting or
                    cap.protocol.navigation!=entry or traffic.round_open or traffic.pending or traffic.initializing or
                    traffic.bonus_pending or (traffic.last_sid,traffic.spins)!=scope[-2:] or not await self.current(card)):
                return False
            if fp_live_revision.published()!=stamp:
                return False
            resumed = await self.call(card,'recover_settled',batch=card['batch'],expected=run['confirmed'],
                                      attempt=run.get('pendingAttempt'),proof=proof)
        if resumed.get('walletMatched'):
            state.resume_input(asyncio.get_running_loop().time())
            state.failed_before = False
            await self.display(card,state,resumed,'已核对原回合与钱包，恢复自动 Spin')
            return True
        return False

    async def finish_capture(self, card, state, run, now, *, fixed=False, frame_responsive=True):
        conditions = run.get('conditions') or {}
        protocol = conditions.get('activeProtocol') or {}
        report = protocol.get('ruleReadiness') or {}
        at_limit = run['confirmed'] >= run['target']
        waiting = protocol.get('checking') or report.get('status')=='checking'
        missing = conditions.get('missing') or []
        traffic = (self.pg_traffic.get(state.spin_frame) if state.spin_token==card.get('token') and
                   state.spin_frame and not state.spin_frame.is_detached() else None)
        watch = state.input_watch
        awaiting_body = (watch and watch.token==card.get('token') and watch.confirmed<run['confirmed'] and
                         watch.traffic.spins>watch.prior_requests and not watch.response_seen)
        stale = (traffic and traffic.response_sha and protocol.get('roundOpen') is not None and
                 not protocol.get('blocked') and report.get('status') not in ('needs_adapter','failed') and
                 traffic.response_sha!=protocol.get('lastResponseSha256'))
        # 钱包回执可能先于最后一个 Spin 的正文。保留该次输入，直到可以判别是否还需下一局。
        if not at_limit:
            state.finish = None
            if run['phase']=='ready' and run['confirmed'] and (awaiting_body or waiting or stale):
                if (not awaiting_body and traffic and traffic.settled_sha and
                        traffic.settled_sha==traffic.response_sha and not traffic.pending):
                    # 回包与钱包已经结清。规则验算另有超时，重载游戏只会丢掉当前导航的原件上下文。
                    state.recovery_at = now+state.stall_seconds
                    await self.display(card,state,run,'本局已结清，等待规则验算')
                    return True
                if not await self.recover_stall(card,state,run,now):
                    await self.display(card,state,run,'等候本局回包与采集条件核对')
                return True
            return False
        if not ID.fullmatch(card.get('batch') or ''):
            return True
        # 重新打开工作台后可能没有本进程的输入记录；只接受当前卡片内唯一实际收到 Spin 的帧。
        if frame_responsive and not traffic and now>=state.source_check_at:
            state.source_check_at = now + 1
            frames = []
            if ID.fullmatch(card.get('token') or ''):
                with suppress(PlaywrightError):
                    frames = await self.game_frames(card)
            sources = [(frame,self.pg_traffic[frame]) for frame in frames if frame in self.pg_traffic and self.pg_traffic[frame].spins]
            if len(sources)==1:
                state.spin_frame,traffic = sources[0]
                state.spin_token=card['token']
        digest = traffic.response_sha if traffic else ''
        fresh = bool(digest and digest==protocol.get('lastResponseSha256') and not awaiting_body)
        if not state.finish:
            state.finish = CaptureFinish(now,now)
        finish = state.finish
        settling=bool(awaiting_body or protocol.get('roundOpen') is True or traffic and (traffic.round_open or traffic.pending))
        signature = (run['confirmed'],tuple(missing),digest,protocol.get('openStepSha256'),
                     traffic.spins if traffic else None,traffic.last_sid if traffic else None)
        if signature != finish.signature:
            finish.signature,finish.changed = signature,now
        # 缺菜单时保留人工打开和延迟资源到达的时间；只有真实局面、回包或菜单进度才能展期。
        grace = max(3,state.receipt_seconds)
        expired = now-finish.changed>=grace
        action = None
        if settling:
            # 上限约束新付费输入。即使玩法未适配，已开始的同一局仍应等到原版的结束回包。
            if expired and at_limit:
                action='limit'
            else:
                if frame_responsive and protocol.get('roundOpen') is True and not (traffic and traffic.pending):
                    await continue_reward(self,card,state,protocol)
                await self.display(card,state,run,'已停止新投注，等待最后一局奖励步骤及回包归档')
        elif fixed:
            if now-finish.started<2 or protocol.get('checking'):
                await self.display(card,state,run,'已到固定局数，等候最后一局回包与归档')
            elif missing and expired:
                action='limit'
            elif missing:
                if frame_responsive:
                    await self.collect_panels(card,state,run,now)
            else:
                action='save'
        elif run['phase']=='ready' and run.get('captureReady') and fresh and not missing and protocol.get('roundOpen') is False and not waiting:
            action = 'save'
        elif (at_limit and run['phase']=='ready' and fresh and report.get('current') and not waiting and not missing
              and (protocol.get('roundOpen') is False or report.get('status')=='needs_adapter')
              and report.get('status') in ('needs_capture','needs_adapter','failed')):
            action = 'limit'
        elif expired and at_limit:
            action = 'limit'
        elif run['phase']=='ready' and missing and not awaiting_body and now-finish.started>=2:
            if frame_responsive:
                await self.collect_panels(card,state,run,now)
        else:
            await self.display(card,state,run,'已停止新投注，等候本局回包和采集条件核对')
        if action:
            params = dict(batch=card['batch'],expected=run['confirmed'])
            if digest:
                params['responseSha256'] = digest
            if at_limit and action=='limit' and settling:
                params['cause']='round_timeout'
            result = await self.call(card,action,**params)
            if result['phase'] in ('saving','failed','completed'):
                await self.close_saved(card,state,result,now)
            elif not at_limit and expired and await self.recover_stall(card,state,run,now):
                return True
        return True

    async def collect_panels(self, card, state, run, now):
        missing = self.missing_panels(card,run)
        labels = {'rules': '游戏规则', 'paytable': '赔付表'}
        if not missing and not state.panel_action:
            return
        await self.display(card,state,run,'待采集：'+'、'.join(labels.get(k,k) for k in missing)
                           if missing else '两项帮助正文已采集，等待归档确认')
        if now < state.panel_check_at or not ID.fullmatch(card.get('token') or ''):
            return
        state.panel_check_at = now + 0.8
        candidates = []
        for frame in await self.game_frames(card):
            snapshot = await frame.evaluate(PROBE, {**PROBE_ARGS,'classicMenu':True})
            if snapshot.get('busy') or snapshot.get('interruption') or snapshot.get('pgNotice'):
                return
            classic = snapshot.get('classic')
            if classic:
                if not missing:
                    continue
                page = classic['page']
                if classic['opened']:
                    if not page or classic['kind'] in missing or not classic['canTurn']:
                        return
                    action = 'classicNext'
                elif classic['canOpen']:
                    action = 'classicOpen'
                else:
                    return
                candidates.append((frame,snapshot.get('documentTime'),action,(page,)))
                continue
            controls, panels = snapshot['controls'], snapshot['panels']
            visible = [k for k in labels if k in panels]
            if not missing:
                previous=state.panel_action
                if (previous[:2]!=(card['token'],snapshot.get('documentTime')) or
                        not (previous[2] in visible or previous[2]=='closePanel' and previous[3]==tuple(visible)) or not visible):
                    continue
            if visible:
                # 正在看的页面先保持打开，等录制器独立确认正文；仅用该面板自己的返回按钮。
                if any(k in missing for k in visible) or not controls.get('closePanel',{}).get('enabled'):
                    return
                action = 'closePanel'
            else:
                action = next((k for k in missing if k in labels and controls.get(k,{}).get('enabled')), None)
                if not action:
                    menu = controls.get('menu') or {}
                    if snapshot.get('blocking') or not menu.get('enabled'):
                        continue
                    action = 'menu'
            candidates.append((frame, snapshot.get('documentTime'), action, tuple(visible)))
        if len(candidates) != 1:
            return
        frame, document, action, visible = candidates[0]
        goal = action if action in labels else next(iter(missing),None)
        key = (card['token'], document, action, visible, tuple(missing))
        if state.panel_action != key:
            state.panel_returns = ReturnAttempts()
        elif action=='closePanel':
            if not state.panel_returns.allowed(now):
                return
        elif action in labels or action=='menu':
            if state.panel_returns.count>=2 or now-state.panel_returns.last<12:
                if state.panel_returns.count>=2:
                    await self.display(card,state,run,'仍缺'+labels[goal]+'正文，已保留窗口，可手动打开该页')
                return
        else:
            return
        is_classic = action in ('classicOpen','classicNext')
        if is_classic:
            scope = (card['token'],card['batch'],frame,document,tuple(missing))
            if state.classic_scope != scope:
                state.classic_scope = scope
                state.classic_pages.clear()
            if visible in state.classic_pages or len(state.classic_pages) >= 16:
                return
        async with self.input_lock(frame), AsyncExitStack() as stack:
            if not await self.current(card):
                return
            candidate = await frame.evaluate_handle(PROBE, {**PROBE_ARGS, 'want': action})
            stack.push_async_callback(candidate.dispose)
            if not await candidate.evaluate('v=>!!v'):
                return
            handle = await candidate.get_property('element')
            stack.push_async_callback(handle.dispose)
            point = await candidate.evaluate('v=>v.point')
            async def still_target():
                if not await self.current(card) or not await frame.evaluate('t=>performance.timeOrigin===t',document):
                    return False
                current = await self.call(card,'read',batch=card['batch'])
                pending = self.missing_panels(card,current)
                if current['phase']!='ready' or current['confirmed']!=run['confirmed']:
                    return False
                if action=='closePanel' and any(k in pending for k in visible):
                    return False
                if action!='closePanel' and goal not in pending:
                    return False
                fresh = await frame.evaluate_handle(PROBE,{**PROBE_ARGS,'want':action})
                try:
                    return await candidate.evaluate("""(a,b)=>!!b && a.element===b.element &&
                        (!a.point && !b.point || a.point && b.point &&
                        Math.hypot(a.point.x-b.point.x,a.point.y-b.point.y)<0.5)""",fresh)
                finally:
                    await fresh.dispose()
            if await click_in_game(frame, handle.as_element(), point,before_press=still_target,hold_seconds=.09 if is_classic else 0):
                state.panel_action = key
                state.panel_returns.pressed(now)
                if is_classic:
                    state.classic_pages.add(visible)

    def missing_panels(self, card, run):
        missing=run.get('conditions',{}).get('missing') or []
        decision=run.get('decision') or {}
        required=decision.get('panels',[]) if decision.get('action')=='open_panels' else []
        cap=window_capture(card)
        known={event['kind'] for event in cap.snapshot(False)['panel_evidence']} if cap and missing else set()
        return list(dict.fromkeys([*required,*(kind for kind in missing if kind not in known)]))

    async def early_menu(self, card, state, run, now):
        missing=self.missing_panels(card,run)
        if not card.get('ready') or not ID.fullmatch(card.get('token') or '') or not settled(run) or not missing:
            state.menu_idle = ()
            return False
        cap=window_capture(card)
        if cap:
            scope=(cap.id,cap.protocol.navigation)
            if scope!=state.panel_version_scope:
                state.panel_version_scope,state.panel_version_until=scope,now+10
            proof=cap.snapshot(False)
            report=proof.get('protocol_evidence') or {}
            if (run['conditions'].get('historical') or cap.prior_panel_evidence) and now<state.panel_version_until and ('reused_panels' not in report or report.get('checking')):
                return False
        missing=state.panel_goals(missing,now)
        if not missing:
            return False
        run={**run,'conditions':{**run['conditions'],'missing':missing}}
        early = state.early_panels
        goal=min(missing,key=lambda k:state.menu_visits.get(k,0))
        if early and early.goal==goal and early.finished and early.scope[:2]==(card['token'],card['batch']) and not early.frame.is_detached():
            if await early.frame.evaluate('t=>performance.timeOrigin===t',early.scope[2]):
                advanced=run['confirmed']-state.menu_attempted_at_spin
                if now<state.menu_retry_at and not (not state.menu_visits and state.menu_attempted_at_spin==0 and advanced>0):
                    return False
                early=state.early_panels=None
        watch = state.input_watch
        if watch and watch.token==card['token'] and watch.traffic.spins>watch.prior_requests and not watch.response_seen:
            state.menu_idle = ()
            return False
        choices=[]
        for frame in await self.game_frames(card):
            snapshot=await frame.evaluate(PROBE,PROBE_ARGS)
            if (not self.menu_idle(frame) or any(snapshot.get(k) for k in
                    ('wallet','panels','busy','blocking','interruption','pgNotice','autoRunning','autoPanel')) or
                    await frame.evaluate(HAS_ENTRY_GATE)):
                state.menu_idle=()
                return False
            if can_spin(snapshot) or snapshot.get('nativeGameMenu'):
                choices.append((frame,snapshot))
        if len(choices)!=1:
            state.menu_idle=()
            return False
        frame,snapshot=choices[0]
        protocol=run['conditions'].get('activeProtocol') or {}
        scope=(card['token'],card['batch'],snapshot['documentTime'],protocol.get('entryRow'))
        traffic=self.pg_traffic.get(frame)
        idle=(frame,scope,run['confirmed'],traffic.spins if traffic else 0)
        if state.menu_idle!=idle:
            state.menu_idle=idle
            return True
        state.menu_attempted_at_spin=run['confirmed']
        state.menu_retry_at=now+max(12,state.stall_seconds)
        # 一个入口不可用时仍可查找另一缺项，本轮最多实际打开一个。
        for kind in sorted(missing,key=lambda k:state.menu_visits.get(k,0)):
            task=EarlyPanels(frame,scope,kind)
            if await task.start(self,card,run,now):
                state.early_panels=task
                state.visited_panel(kind,now)
                state.idle_samples=0
                await self.display(card,state,run,'正在采集'+('规则页' if kind=='rules' else '赔付表'))
                return True
            if kind==goal:
                task.finished=True
                state.early_panels=task
        return False

    async def recover_visible_wallet(self,card,state,run,now):
        if not settled(run) or not card.get('ready'):
            state.visible_wallet=()
            return False
        frames=await self.game_frames(card)
        query={**PROBE_ARGS,'want':'visibleWallet'}
        matches=[]
        for frame in frames:
            if self.menu_idle(frame):
                candidate=await frame.evaluate_handle(PROBE,query)
                try:
                    doc=await candidate.evaluate('p=>p ? performance.timeOrigin : null')
                    if doc is not None:
                        matches.append((frame,doc))
                finally:
                    await candidate.dispose()
        if len(matches)!=1:
            state.visible_wallet=()
            return False
        frame,doc=matches[0]
        scope=(card['token'],card['batch'],doc,(run['conditions'].get('activeProtocol') or {}).get('entryRow'))
        key=(frame,scope,run['confirmed'])
        if key!=state.visible_wallet:
            state.visible_wallet,state.wallet_since=key,now
        if now-state.wallet_since<4:
            return False
        plan=await frame.evaluate_handle(PROBE,query)
        if not await plan.evaluate('p=>!!p'):
            await plan.dispose()
            return False
        missing=state.panel_goals(self.missing_panels(card,run),now)
        goal=min(missing,key=lambda k:state.menu_visits.get(k,0),default=None)
        early=EarlyPanels(frame,scope,goal)
        if goal:
            state.visited_panel(goal,now)
        early.opened.append(Opened('menu',plan,now,seen=True))
        early.attempted.add('menu')
        state.early_panels=early
        state.visible_wallet=()
        await self.display(card,state,run,'检测到停留的钱包菜单，正在恢复')
        return True

    async def step(self, card, state):
        async with self.actions.observe(card['id']):
            await self.step_window(card,state)

    async def follow_known_reward(self, card, state, run, now):
        path=GAME_ROUTES.get(card.get('gameId'))
        if not path or not ID.fullmatch(card.get('token') or '') or not ID.fullmatch(card.get('batch') or ''):
            return False
        frame=state.spin_frame
        traffic=self.pg_traffic.get(frame) if frame and state.spin_token==card['token'] and not frame.is_detached() else None
        recovering=bool(state.bonus_scope and state.bonus_scope[0]==card['batch'])
        locked=card.get('rewardSession')
        if traffic is None and (locked or recovering or any(t.bonus and t.bonus.route[2]==path for t in self.pg_traffic.values())):
            frames=[(f,self.pg_traffic.get(f)) for f in await self.game_frames(card)]
            found=[(f,t) for f,t in frames if t and (t.bonus and t.bonus.route[2]==path or
                    t.restored and t.restored[2][2]==path or locked and t.bonus_ended and t.bonus_ended[0][2]==path)]
            if len(found)==1:
                frame,traffic=found[0]
                state.spin_frame,state.spin_token=frame,card['token']
        step=traffic.bonus if traffic else None
        signal=dict(windowId=card['id'],frameToken=card['token'],batch=card['batch'])
        if (locked and traffic and traffic.bonus_ended and traffic.bonus_ended[0][2]==path and
                reward_session_key(card,*traffic.bonus_ended)==locked):
            await self.page.evaluate(SIGNAL,dict(signal,kind='reward-session-settled',rewardKey=locked))
            state.bonus_scope,state.bonus_reloads=(),0
            return True
        key=reward_session_key(card,step.route,step.parent) if step and step.route[2]==path else ''
        if locked and ((key and key!=locked) or (not key and not recovering)):
            await self.display(card,state,run,'等待原奖励回合的结算凭据')
            return True
        if key and not locked and 'rewardSession' in card:
            await self.page.evaluate(SIGNAL,dict(signal,kind='reward-session-pending',rewardKey=key))
        if not step and recovering and traffic and (traffic.bonus_ended==state.bonus_scope[1:] or
                not locked and traffic.restored and not traffic.round_open and not traffic.initializing and path != GAME_ROUTES['tes-86']):
            # 当前入场确有该款 GameInfo，且本次已恢复到其他正常状态。
            recovering=False
            state.bonus_scope,state.bonus_reloads=(),0
        if (recovering and path == GAME_ROUTES['tes-86'] and step
                and (step.route,step.parent)!=state.bonus_scope[1:]):
            await self.display(card,state,run,'恢复后的奖励标识与原局不同，保留原局待核对')
            return True
        if (not step and not recovering) or (step and step.route[2]!=path):
            return False
        scope=(card['batch'],step.route,step.parent) if step else state.bonus_scope
        if step and scope==state.bonus_scope and state.bonus_step and int(step.sid)<int(state.bonus_step):
            step=None
        if step and (state.bonus_scope!=scope or state.bonus_step!=step.sid):
            state.bonus_scope,state.bonus_step=scope,step.sid
            state.bonus_stamp=step.stamp()
            state.bonus_deadline,state.bonus_reloads=now+state.stall_seconds,0
        # 同一步相同请求重发只延长一次；恢复 GameInfo 返回旧回包也不能给重试续期。
        if step and traffic.bonus_requested==step.sid and state.bonus_request!=step.sid:
            state.bonus_request=step.sid
            state.bonus_deadline=max(state.bonus_deadline,now+state.receipt_seconds)
        protocol=(run.get('conditions') or {}).get('activeProtocol') or {}
        revision=protocol.get('rewardActivity')
        if type(revision) is int and revision>state.bonus_activity:
            state.bonus_activity=revision
            state.bonus_deadline=max(state.bonus_deadline,now+state.receipt_seconds)
        if now<state.bonus_deadline:
            if (step and not (traffic.bonus_pending or traffic.pending or traffic.initializing) and
                    now>=state.bonus_probe_at and actions.available()):
                state.bonus_probe_at=now+1
                await continue_reward(self,card,state,protocol,tracked=(frame,traffic,step))
            await self.display(card,state,run,'本局已进入奖励，等待当前奖励操作或下一步回包')
            return True
        if state.entry_started is not None and not card.get('ready') and now-state.entry_started<state.entry_seconds:
            await self.display(card,state,run,'正在恢复原奖励的游戏页面')
            return True
        if not await self.current(card) or not actions.reserve():
            return True
        latest=await self.call(card,'read',batch=card['batch'])
        if (latest['confirmed']!=run['confirmed'] or latest['phase']!=run['phase'] or latest.get('pendingAttempt')!=run.get('pendingAttempt') or
                step and (frame.is_detached() or self.pg_traffic.get(frame) is not traffic or traffic.bonus!=step or
                traffic.bonus_requested==step.sid and state.bonus_request!=step.sid)):
            return True
        if path == GAME_ROUTES['tes-86'] and (latest['phase'] != 'ready' or traffic and (
                traffic.pending or traffic.initializing or traffic.bonus_pending)):
            await self.display(card,state,latest,'同一奖励回合仍有请求或钱包回执待核对')
            return True
        if state.bonus_reloads<state.max_reloads:
            state.bonus_reloads+=1
            state.bonus_deadline=now+state.stall_seconds
            await self.page.evaluate(SIGNAL,dict(signal,kind='spin-timeout-reload',sameRewardSession=True,
                rewardKey=reward_session_key(card,*state.bonus_scope[1:]),reason='奖励局长时间没有新回包，恢复同一会话',attempt=state.bonus_reloads))
        else:
            current=(latest.get('conditions') or {}).get('activeProtocol') or {}
            if (current.get('rewardStepSha256')!=state.bonus_stamp or state.bonus_activity<=0 or
                    any(protocol.get(k)!=current.get(k) for k in ('entryRow','lastSpinRow','lastResponseSha256','rewardActivity'))):
                state.bonus_deadline=now+min(state.receipt_seconds,5)
                return True
            # 对同一批的入场与最近 Spin 快照做乐观校验；归档时保留尚未结算标记。
            result=await self.call(card,'reward_timeout',batch=card['batch'],phase=latest['phase'],expected=latest['confirmed'],
                                   entry=current.get('entryRow'),row=current.get('lastSpinRow'),
                                   activity=state.bonus_activity,step=state.bonus_stamp,
                                   retries=state.bonus_reloads,seconds=state.stall_seconds)
            if result['phase']=='failed':
                await self.close_saved(card,state,result,now)
            else:
                state.bonus_deadline=now+min(state.receipt_seconds,5)
        return True

    async def follow_return_gateway(self, card, state, run, now):
        # 重新入场时可能还有奖励或钱包回执。只恢复原窗口，不补点、不换钱包。
        cap=window_capture(card)
        gate=getattr(cap,'return_gate_row',0)
        if not gate or not card.get('batch'):
            state.return_batch=''
            return False
        if state.return_batch!=card['batch']:
            state.return_batch=card['batch']
            state.return_deadline=now+state.entry_seconds
            state.return_reloads=0
            state.return_reported=False
        label='重新入场停在厂商中转页，等待原游戏入口'
        if now>=state.return_deadline and not state.return_reported:
            if not await self.current(card) or window_capture(card) is not cap or cap.return_gate_row!=gate:
                return True
            if state.return_reloads>=state.max_reloads:
                await self.call(card,'report_issue',batch=card['batch'],code='return_gateway_timeout',
                    detail=f'已入场后再次加载中转页，原请求行 {gate}，恢复 {state.return_reloads} 次仍未收到数字入口。核对中转页响应、原钱包及奖励末步，保留本窗。')
                state.return_reported=True
            elif actions.reserve():
                state.return_reloads+=1
                state.return_deadline=now+state.entry_seconds
                await self.page.evaluate(SIGNAL,dict(windowId=card['id'],frameToken=card['token'],
                    batch=card['batch'],kind='spin-timeout-reload',reason=label,
                    attempt=state.return_reloads,preserveRound=True))
        if state.return_reported:
            label='中转页恢复超时，已登记问题并保留原窗及待结回合'
        await self.display(card,state,run,label)
        return True

    async def follow_launch_gateway(self, card, state, run, now):
        if (run.get('spinMode')!='dynamic' or run.get('entered') or run.get('confirmed') or
                not ID.fullmatch(card.get('batch') or '') or not ID.fullmatch(card.get('token') or '')):
            return False
        cap=window_capture(card)
        if not cap or not getattr(cap,'launch_gate_row',0) or cap.had_game_document or cap.protocol.navigation:
            return False
        if state.launch_loading_batch!=card['batch']:
            state.launch_loading_batch=card['batch']
            state.launch_deadline=now+state.entry_seconds
            state.launch_reloads=0
        if now<state.launch_deadline:
            await self.display(card,state,run,'正在等待厂商中转页打开原游戏入口')
            return True
        if not await self.current(card) or not actions.reserve():
            return True
        latest=await self.call(card,'read',batch=card['batch'])
        if (latest.get('entered') or latest['confirmed'] or window_capture(card) is not cap or
                cap.had_game_document or cap.protocol.navigation):
            return False
        state.launch_deadline=now+state.entry_seconds
        if state.launch_reloads<state.max_reloads:
            state.launch_reloads+=1
            await self.page.evaluate(SIGNAL,dict(windowId=card['id'],frameToken=card['token'],batch=card['batch'],
                kind='spin-timeout-reload',reason='厂商中转页仍未打开游戏入口',attempt=state.launch_reloads))
        else:
            result=await self.call(card,'launch_timeout',batch=card['batch'],gateway=cap.launch_gate_row,
                                   retries=state.launch_reloads,seconds=state.entry_seconds)
            if result['phase']=='failed':
                await self.close_saved(card,state,result,now)
        return True

    async def follow_gap(self, card, state, run, now):
        if await self.follow_launch_gateway(card,state,run,now):
            return True
        decision=run.get('decision') or {}
        kind=decision.get('action')
        terminal=kind in ('needs_adapter','review')
        if not terminal and kind not in ('reload_entry','open_panels'):
            if kind!='wait':
                state.gap_scope=()
            return False
        protocol=run.get('conditions',{}).get('activeProtocol') or {}
        if not ID.fullmatch(card.get('token') or ''):
            return False
        live_reward=self.observe_reward_progress(card,state,run,now)
        traffic=(self.pg_traffic.get(state.spin_frame) if state.spin_token==card['token'] and
                 state.spin_frame and not state.spin_frame.is_detached() else None)
        watch=state.input_watch
        awaiting_body=watch and watch.token==card['token'] and watch.traffic.spins>watch.prior_requests and not watch.response_seen
        if run['phase']=='awaiting' or protocol.get('roundOpen') is True or live_reward or awaiting_body or traffic and traffic.pending:
            await self.display(card,state,run,'已停止新 Spin，等待本局结算及回包')
            if protocol.get('roundOpen') is True and not (traffic and traffic.pending):
                await continue_reward(self,card,state,protocol)
            if run['phase']=='awaiting':
                await self.wait_for_round(card,state,run,now)
                if not (live_reward or protocol.get('roundOpen') or awaiting_body or traffic and traffic.pending):
                    await self.recover_stall(card,state,run,now)
            return True
        if terminal and not run['entered'] and not protocol.get('entryRow'):
            return False
        entry_used = bool(run.get('entryRetried')) and not run.get('rewardEntryReceipt')
        scope=(card.get('batch'),card.get('token'),protocol.get('entryRow'),kind,
               entry_used if kind=='reload_entry' else False)
        if scope!=state.gap_scope:
            state.gap_scope,state.gap_since=scope,now
            state.entry_files_seen,state.entry_progress_at=0,now
            state.panel_milestones.clear()
            state.last_panel_progress=now
        elapsed=now-state.gap_since
        # 先让该次入场或已打开的面板取得延迟正文；原版界面尚在加载时也不能无限等待。
        if terminal:
            action='archive_gap'
        elif kind=='open_panels':
            if not state.panel_gap_expired(run,card,now):
                return False
            action='archive_gap'
        else:
            idle_limit=max(8,state.stall_seconds if entry_used or not run['entered'] else min(15,state.stall_seconds))
            cap=window_capture(card)
            received_info=False
            if cap and cap.protocol.navigation and cap.protocol.navigation==protocol.get('entryRow'):
                count=len(cap.protocol.entry_files)
                evidence=getattr(cap.protocol,'report',None) or {}
                if evidence.get('entry_row')==cap.protocol.navigation:
                    count+=evidence.get('shared_startup_files',0)
                if count>state.entry_files_seen:
                    state.entry_files_seen,state.entry_progress_at=count,now
                received_info=any(r['method']=='POST' and r['status']==200 and r['size']>0 and
                                  urlsplit(r['url']).path.endswith('/GameInfo/Get')
                                  for r in getattr(cap.protocol,'records',{}).values())
            # 进入过的旧窗也要给新导航完整的入场时间。资源请求或卡片状态不能重复开启这段时间。
            if not received_info and state.entry_started is not None and now-state.entry_started<state.entry_seconds:
                return False
            if elapsed<max(ENTRY_TIMEOUT,4*idle_limit) and now-state.entry_progress_at<idle_limit:
                return False
            action='archive_gap' if entry_used else 'recover_evidence'
        if not await self.current(card) or not actions.reserve():
            return True
        params={}
        if action=='recover_evidence' and run.get('rewardEntryReceipt'):
            params['rewardReceipt']=run['rewardEntryReceipt']
        result=await self.call(card,action,batch=card['batch'],expected=run['confirmed'],entry=protocol.get('entryRow'),kind=kind,**params)
        if result.get('recoverEntry'):
            await self.page.evaluate(SIGNAL,dict(windowId=card['id'],frameToken=card['token'],batch=card['batch'],
                kind='capture-entry-reload',reason='补录原版入口与初始化'))
            await self.display(card,state,result,'重新进入游戏，补录原版初始化')
        elif result['phase']=='failed':
            await self.close_saved(card,state,result,now)
        return True

    async def step_window(self, card, state):
        now = asyncio.get_running_loop().time()
        if card['phase'] in ('queued','arming','requesting','retry','offline'):
            state.load_token = ''
            if state.queued_since is None:
                state.queued_since = now
            if card.get('batch') and card['batch'] != state.queued_batch:
                await self.call(card,'read',batch=card['batch'])
                state.queued_batch = card['batch']
            return
        if state.queued_since is not None:
            state.recovery_at += now - state.queued_since
            state.queued_since = None
        if card.get('token') and state.load_token != card['token']:
            state.load_token, state.load_value, state.loading = card['token'], -1, False
            state.since = state.entry_started = now
            # 保留同一批已经观测的奖励步，重入不重复续时。
            state.reward_changed=0
        if state.release_attempt:
            await self.call(card,'release',attempt=state.release_attempt)
            state.release_attempt = ''
        run = await self.call(card,'read',batch=card.get('batch'))
        state.entered = bool(run.get('entered'))
        state.update_watchdog(run.get('watchdog') or {})
        state.observe_run(run,now)
        observe_progress(self,card,run)
        # 弹窗期间仍读取钱包进度，避免底层 Spin 和重入计时器同时操作同一窗。
        if card['phase']!='closing' and run['phase'] not in ('saving','completed'):
            for wid,token,batch,until,label in list(self.recovery_dialogs.values()):
                if (wid,token,batch)==(card['id'],card.get('token'),card.get('batch')) and now<until:
                    await self.display(card,state,run,label)
                    return
        if (card['phase']!='closing' and run.get('target') and run['phase'] not in ('saving','completed')
                and await self.follow_return_gateway(card,state,run,now)):
            return
        if run['phase'] in ('saving','completed','failed'):
            if run['phase']=='failed' and await self.recover_settled(card,state,run,now):
                return
            await self.close_saved(card,state,run,now)
            return
        if card['phase']=='closing' or not run['target']:
            return
        watch=state.input_watch
        if watch and run['confirmed']>watch.confirmed and watch.business_error:
            match=next((t.restored for t in self.pg_traffic.values() if t.restored and not t.round_open and
                        not t.spins and t.restored==(card['id'],card.get('token'),watch.rejected_route,
                                                     watch.rejected_sid,watch.error_balance)),None)
            if match:
                verified=await self.call(card,'verify_settled',batch=card['batch'],expected=run['confirmed'],
                                         sid=match[3],balance=match[4])
                if verified.get('walletMatched'):
                    state.input_watch=None
                    return
            if not await self.recover_stall(card,state,run,now,disputed=True):
                await self.display(card,state,run,'钱包已扣注 · 正在核对游戏末盘')
            return
        if await self.follow_known_reward(card,state,run,now):
            return
        if await self.follow_gap(card,state,run,now):
            return
        if (run.get('decision') or {}).get('action')=='reload_entry':
            playable = await self.playable(card,state)
            if not run.get('entered') and (card.get('ready') or playable is not None):
                run = await self.call(card,'ready')
            if playable is not None and not card.get('ready'):
                await self.page.evaluate(SIGNAL,dict(windowId=card['id'],frameToken=card['token'],kind='ready'))
            await self.display(card,state,run,state.screen_status or '等待本次入场的初始化正文')
            return
        early = state.early_panels
        if early and (early.opened or early.returning):
            remaining=self.missing_panels(card,run)
            cap=window_capture(card)
            current_panels=tuple(cap.panel_evidence) if cap and cap.id==card['batch'] and cap.protocol.navigation==early.scope[3] else ()
            run={**run,'conditions':{**run['conditions'],'missing':remaining,'currentPagePanels':current_panels}}
            before=early.progress()
            if await early.advance(self,card,run,now):
                if run['phase']=='ready' and before!=early.progress():
                    state.recovery_at=now+state.stall_seconds
                if (run.get('decision') or {}).get('action')=='open_panels' or now < early.wait_until or not await self.recover_stall(card,state,run,now):
                    await self.display(card,state,run,early.message)
                return
            if run['phase']=='ready':
                state.recovery_at = now + state.stall_seconds
        if await self.early_menu(card,state,run,now):
            return
        if (run.get('decision') or {}).get('action')=='open_panels' and settled(run):
            # 入场回包可能早于欢迎页关闭。补录菜单也要推进原有的入场、弹窗和钱包菜单恢复。
            if ID.fullmatch(card.get('token') or '') and ID.fullmatch(card.get('batch') or ''):
                playable = await self.playable(card,state)
                if playable is not None and not card.get('ready'):
                    await self.page.evaluate(SIGNAL,dict(windowId=card['id'],frameToken=card['token'],kind='ready'))
                elif playable is None and await self.recover_visible_wallet(card,state,run,now):
                    return
            await self.display(card,state,run,'正在补录原版规则或赔付表正文')
            return
        fixed=run.get('spinMode')!='dynamic'
        if not fixed or run['confirmed']>=run['target']:
            if await self.finish_capture(card,state,run,now,fixed=fixed):
                return
        protocol = run.get('conditions',{}).get('activeProtocol') or {}
        if protocol.get('roundOpen') is True:
            action = await continue_reward(self,card,state,protocol)
            if action:
                if action=='clicked':
                    await self.display(card,state,run,'已操作本局奖励按钮，等待续步回包')
                    return
                if run['phase']=='awaiting' and run['confirmed'] < run['target']:
                    if state.input_watch and state.input_watch.free_step:
                        await self.wait_for_round(card,state,run,now)
                        return
                    if await self.recover_stall(card,state,run,now):
                        return
                await self.display(card,state,run,'已操作本局奖励按钮，等待续步回包' if action in ('clicked','waiting') else
                                   '本局尚未结算，等待续步回包或在游戏内确认')
                return
            # 上限以内、没有奖励弹层的普通 PG 续步，继续沿用钱包票据与超时恢复流程。
        if run['phase']=='awaiting':
            state.idle_samples = 0
            await self.wait_for_round(card,state,run,now)
            if actions.available() and ID.fullmatch(card.get('batch') or ''):
                await self.recover_stall(card,state,run,now)
            return
        state.input_watch = None
        active = (ID.fullmatch(card.get('token') or '') and ID.fullmatch(card.get('batch') or '') and
                  card['phase'] in ('loading','waiting','unconfirmed','ready'))
        if active and state.turbo and state.turbo.settings:
            setup = state.turbo
            if not setup.frame.is_detached() and setup.document[0] == card['token']:
                await setup.handle_settings(now,self.input_lock(setup.frame))
                if actions.available() and await self.recover_stall(card,state,run,now):
                    return
                await self.display(card,state,run,'正在处理旋转速度设置')
                return
            state.turbo = None
        playable = await self.playable(card,state) if active else None
        # 先读本次最新画面，再核对超时。刚出现的欢迎页、转轴和加载百分比都属于实际进展。
        if active and actions.available() and await self.recover_stall(card,state,run,now):
            return
        if playable is None:
            state.idle_samples = 0
            if not actions.available():
                return
            if active and await self.recover_visible_wallet(card,state,run,now):
                return
            label = '等候游戏加载或弹窗关闭'
            if state.loading and now-state.since < ENTRY_TIMEOUT:
                label = '正在加载游戏资源'
                if state.load_value >= 0:
                    label += f'（{state.load_value:.0%}）'
            elif not state.loading and (card['ready'] or run['entered']):
                if card['ready'] and not run['entered']:
                    run = await self.call(card,'ready')
                label = '已进入游戏，等待旋转控件就绪'
            elif now-state.since >= ENTRY_TIMEOUT:
                if run['phase'] != 'not_entered':
                    run = await self.call(card,'not_entered')
                label = '未进入游戏，正在重试'
            if state.screen_status and not state.loading:
                label=state.screen_status
            await self.display(card,state,run,label)
            return
        frame, snapshot = playable
        if not run['entered']:
            run = await self.call(card,'ready')
        state.visible_wallet=()
        if not card['ready']:
            await self.page.evaluate(SIGNAL,dict(windowId=card['id'],frameToken=card['token'],kind='ready'))
        if run['confirmed'] < run['target']:
            document = (card['token'],snapshot['documentTime'])
            if not state.turbo or state.turbo.frame is not frame or state.turbo.document != document:
                state.turbo = TurboSetup(frame,document,now)
            if not await state.turbo.prepare(snapshot,now,self.input_lock(frame)):
                await self.display(card,state,run,'正在开启并确认 Turbo')
                return
        if run['confirmed'] != state.previous_count:
            state.previous_count, state.idle_samples = run['confirmed'], 0
        state.idle_samples += 1
        await self.display(card,state,run,'等待转轴就绪' if state.idle_samples < 2 else '转轴已就绪')
        if state.idle_samples < 2:
            return
        await self.click_once(frame,card,state,run)

    async def supervise_step(self, card, state):
        # 厂商子帧可能一直无法返回画面。超时复核只读本机钱包和工作台顶层，不依赖该子帧。
        started=asyncio.get_running_loop().time()
        task=asyncio.create_task(self.step(card,state))
        try:
            while True:
                interval=max(1,min(8,state.stall_seconds,state.receipt_seconds))
                done,_=await asyncio.wait({task},timeout=interval)
                if done:
                    return task.result()
                if not ID.fullmatch(card.get('batch') or '') or not await self.current(card):
                    return
                run=await self.call(card,'read',batch=card['batch'])
                state.entered = bool(run.get('entered'))
                state.update_watchdog(run.get('watchdog') or {})
                if task.done():
                    return task.result()
                now=asyncio.get_running_loop().time()
                if run['phase'] in ('failed','saving','completed'):
                    task.cancel()
                    await self.close_saved(card,state,run,now)
                    return
                if (run.get('decision') or {}).get('action') in ('needs_adapter','review','reload_entry','open_panels') and run['phase']!='awaiting':
                    if await self.follow_gap(card,state,run,now):
                        return
                    continue
                if run['target']>0 and run['confirmed']>=run['target']:
                    await self.finish_capture(card,state,run,now,fixed=run.get('spinMode')!='dynamic',frame_responsive=False)
                    continue
                if now-started<(state.receipt_seconds if run['phase']=='awaiting' else state.stall_seconds):
                    continue
                if await self.recover_stall(card,state,run,now,unresponsive=True):
                    return
        finally:
            if not task.done():
                task.cancel()
                # 清理鼠标和旧帧句柄时也可能等待渲染进程。该任务仍持有本窗输入锁，不能再发新输入。
                task.add_done_callback(lambda t: None if t.cancelled() else t.exception())

    async def drive(self, wid):
        now = asyncio.get_running_loop().time()
        state = WindowState(now)
        error_scope=None
        failures=0
        report_after=0
        while wid in self.windows and not self.page.is_closed():
            card=self.windows[wid][0]
            try:
                await self.supervise_step(card,state)
                failures=0
            except Exception as exc:
                detail=type(exc).__name__
                scope=(card.get('batch'),card.get('token'),card.get('phase'),detail)
                if scope!=error_scope:
                    error_scope,failures,report_after=scope,0,0
                failures+=1
                now=asyncio.get_running_loop().time()
                if failures>=3 and now>=report_after and ID.fullmatch(card.get('batch') or ''):
                    report_after=now+30
                    with suppress(PlaywrightError,ValueError,asyncio.TimeoutError):
                        await self.call(card,'report_issue',batch=card['batch'],code='recorder_stalled',
                            detail=f'录制器在 {card.get("phase")} 阶段连续执行失败（{detail}）。请核对同窗当前导航、原包和钱包票据，并从录制器日志定位出错步骤。')
                if not isinstance(exc,(PlaywrightError,ValueError,asyncio.TimeoutError)):
                    logging.warning('自动 Spin 将重试（%s）',detail)
            # 正在下载首屏时无需按回合频率遍历场景或读取钱包；排队时间不计入进场超时。
            card = self.windows.get(wid)
            waiting = card and card[0]['phase'] in ('queued','arming','requesting')
            await asyncio.sleep(max(1, POLL_INTERVAL) if waiting or state.loading else POLL_INTERVAL)

    async def watch(self):
        import fp_live_revision
        try:
            while not self.page.is_closed():
                if self.page.url.split('#',1)[0] == self.origin+'/':
                    try:
                        cards = await self.page.evaluate(CARDS)
                    except PlaywrightError:
                        await asyncio.sleep(1)
                        continue
                else:
                    cards = []
                live = set()
                stamp = fp_live_revision.published()
                for card in cards:
                    wid = card['id']
                    if not ID.fullmatch(wid) or not ID.fullmatch(card.get('tab') or ''):
                        continue
                    live.add(wid)
                    cap = window_capture(card)
                    if cap:
                        cap.check_published_rules(stamp)
                    if wid in self.windows:
                        self.windows[wid][0] = card
                    else:
                        self.windows[wid] = [card,asyncio.create_task(self.drive(wid))]
                for wid in self.windows.keys()-live:
                    self.prompt_checks.pop(wid,None)
                    task = self.windows.pop(wid)[1]
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
                await asyncio.sleep(1)
        finally:
            tasks = [pair[1] for pair in self.windows.values()]
            self.windows.clear()
            self.recovery_dialogs.clear()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
