"""把 FP 专属工作台的每个游戏窗格绑定到 工作台的录制和归档流程。"""
import asyncio
import base64
import binascii
import json
import re
from secrets import token_hex
from sqlite3 import Error as StorageError
from pathlib import Path
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

from playwright.async_api import Error as PlaywrightError

import capture_runtime
from fp_capture_journal import start as start_journal
from fp_game_library import publish_staged
from fp_game_paths import fp_catalog
from fp_payline_art import payline_signature
from game_probe import PROBE, PROBE_ARGS
from manual_har import safe_url


ROOT = Path(__file__).resolve().parent
HEX_ID = re.compile(r'[a-f0-9]{32}')

def _origin(url):
    parts = urlsplit(url)
    return parts.scheme + '://' + parts.netloc


def launch_gateway(row, is_bound_navigation):
    return (is_bound_navigation and row['method']=='GET' and row['type']=='document' and
            urlsplit(row['url']).path in ('/play','/entry.html'))


class WorkspaceCapture:
    def __init__(self, page, origin, server):
        self.page = page
        self.origin = origin
        self.server = server
        self.app = capture_runtime
        self.windows = {}
        self.frames = {}
        self.current_frames = {}
        self.requests = {}
        self.image_rows = WeakKeyDictionary()
        self.stopped = set()
        self.saving = {}
        self.closed = False
        self.poll = None
        self.panel_token = token_hex(32)
        self.listening = False
        self.on_listening = None

    def listen(self, enabled):
        if enabled == self.listening:
            return
        self.listening = enabled
        bind = self.page.on if enabled else self.page.remove_listener
        # Playwright 在长驻页保留已订阅的网络对象；空窗时不用收取工作台自身的轮询。
        for event, handler in [('request',self.request), ('response',self.response), ('requestfailed',self.failed)]:
            bind(event,handler)
        if self.on_listening:
            self.on_listening(enabled)

    def trusted_top(self, source):
        return (not self.closed and source['page'] == self.page and source['frame'] == self.page.main_frame and
                _origin(self.page.url) == self.origin)

    def owner(self, frame):
        while frame is not None:
            cap = self.frames.get(frame)
            if cap is not None:
                return cap
            frame = frame.parent_frame
        return None

    async def arm(self, source, wid, game, token):
        if (not self.trusted_top(source) or not isinstance(wid, str) or not HEX_ID.fullmatch(wid) or
                not isinstance(token, str) or not HEX_ID.fullmatch(token)):
            raise ValueError('只有本机工作台可以绑定游戏窗格。')
        target = fp_catalog().get(game) if isinstance(game, str) else None
        if not target:
            raise ValueError('该游戏未列入 FP 目录。')
        locator = self.page.locator(f'iframe[data-frame-token="{token}"][data-window-id="{wid}"]')
        if await locator.count() != 1:
            raise ValueError('无法唯一确认 FP 游戏窗格。')
        element = await locator.element_handle(timeout=1500)
        try:
            valid = await element.evaluate("""(el,game) => el.isConnected && el.dataset.gameId === game &&
                (!el.getAttribute('src') || el.getAttribute('src') === 'about:blank')""", game)
            frame = await element.content_frame()
        finally:
            await element.dispose()
        if (not valid or not frame or frame.parent_frame != self.page.main_frame or
                frame.url not in ('', 'about:blank') or not self.trusted_top(source)):
            raise ValueError('FP 游戏窗格必须在导航前完成绑定。')
        if wid in self.stopped:
            return {'status': 'stopped'}
        cap = self.windows.get(wid)
        if cap is not None and cap.target != target:
            raise ValueError('原窗口与所选游戏不匹配。')
        if frame in self.frames and self.frames[frame] is not cap:
            raise ValueError('游戏窗格已绑定其他批次。')
        with self.app.MANAGER_LOCK:
            if cap is None:
                if getattr(self.server, 'capture_paused', False) or getattr(self.server, 'stopping', False):
                    raise ValueError('录制器已暂停接收新的抓取批次。')
                cap = self.app.Capture(self.origin + '/', target=target,
                                       site_origin=self.origin, fp_window_id=wid)
                cap.game_stage = '已绑定 FP 工作台游戏窗口，正在抓取'
                cap.state = 'recording'
                cap.journal = start_journal(cap.folder, cap.snapshot(False))
                self.app.SESSIONS[cap.id] = cap
                self.windows[wid] = cap
            elif cap.stop.is_set():
                return {'status': 'stopped'}
            if wid in self.current_frames and self.current_frames[wid]!=frame:
                cap.leave_document()
            self.frames[frame] = cap
            self.current_frames[wid] = frame
        self.listen(True)
        return {'status': 'recording', 'id': cap.id}

    def request(self, req):
        if self.closed:
            return
        try:
            frame = req.frame
            cap = self.owner(frame)
            url = urlsplit(req.url)
            if (not cap or not cap.accepting or url.scheme not in ('http', 'https') or
                    (_origin(req.url) == self.origin and url.path.startswith('/api/'))):
                return
            bound=self.current_frames.get(cap.fp_window_id)
            ancestor=frame
            while ancestor is not None and ancestor!=bound:
                ancestor=ancestor.parent_frame
            row = cap.request(req,frame if bound and ancestor==bound else None)
            if row is not None:
                if (cap.target.get('brand')=='PG' and
                        launch_gateway(row,bound and frame==bound and req.is_navigation_request())):
                    if cap.had_game_document:
                        cap.return_gate_row=row['id']
                    else:
                        cap.launch_gate_row=row['id']
                self.requests[req] = cap
                if req.is_navigation_request():
                    self.image_rows.pop(frame,None)
                elif req.resource_type == 'image':
                    self.image_rows.setdefault(frame,{})[row['url']] = row
        except PlaywrightError:
            # 无 frame 的 Service Worker 流量不能归给任何一个游戏窗格。
            return

    def response(self, response):
        cap = self.requests.get(response.request)
        if cap and not cap.archived:
            async def store():
                try:
                    await cap.response(response)
                finally:
                    self.requests.pop(response.request,None)
            cap.schedule(store())

    def failed(self, request):
        cap = self.requests.pop(request,None)
        if cap and not cap.archived:
            cap.failed(request)

    def decoded(self, source, event):
        cap = self.owner(source['frame'])
        if cap and cap.accepting:
            cap.decoded_event(source, event)

    async def panel_observed(self, source, token, kind, content, atlas, document_time):
        frame = source['frame']
        cap = self.owner(frame)
        if (source['page'] != self.page or frame.is_detached() or not cap or not cap.accepting or self.closed
                or token != self.panel_token or kind not in ('paytable','rules')
                or not isinstance(content,str) or len(content)>32768 or type(document_time) not in (float,int)):
            return False
        bound = self.current_frames.get(cap.fp_window_id)
        entry = cap.protocol.navigation
        child = frame
        try:
            while child and child != self.page.main_frame:
                host = await child.frame_element()
                try:
                    # 队列可把整个游戏窗格放在工作台视口外；嵌在游戏里的内页仍须确实展示在游戏内。
                    shown = await host.evaluate("""(el,top)=>{
                      const r=el.getBoundingClientRect();
                      if(!el.isConnected || !r.width || !r.height || el.closest('[hidden],[aria-hidden=true],[inert]'))return false;
                      const card=top && el.closest('article.recording-slot');
                      const background=card && Number(card.dataset.spinTarget)>0 && card.querySelector('iframe')===el &&
                        el.classList.contains('offscreen-recording');
                      for(let e=el;e;e=e.parentElement){const s=getComputedStyle(e);
                        if(s.visibility!=='visible'||s.display==='none'||(Number(s.opacity)<=.02 && !(e===el && background)))return false}
                      if(top)return true;
                      const x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2, y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;
                      return el===document.elementFromPoint(x,y);
                    }""", child == bound)
                    if not shown:
                        return False
                finally:
                    await host.dispose()
                if child == bound:
                    break
                child = child.parent_frame
            if child != bound or not bound:
                return False
            if atlas is not None and kind == 'paytable':
                if not isinstance(atlas,dict) or not isinstance(atlas.get('url'),str):
                    return False
                row = self.image_rows.get(frame,{}).get(safe_url(atlas['url']))
                signature = await asyncio.to_thread(payline_signature,cap,row,atlas,bool(content))
                if not signature:
                    return False
                content = content + '\n' + signature
            if (not content or not await frame.evaluate('t=>performance.timeOrigin===t',document_time)
                    or self.current_frames.get(cap.fp_window_id) != bound or entry != cap.protocol.navigation or not cap.accepting):
                return False
            if kind not in cap.panel_evidence:
                cap.record_panel(kind,content)
                if kind not in cap.panel_evidence:
                    return False
                try:
                    await self.page.evaluate("() => document.dispatchEvent(new Event('fp-panel-evidence'))")
                except PlaywrightError:
                    pass  # 视图关闭或换页时，原件和本窗已保存的证据仍然有效。
            return True
        except PlaywrightError:
            return False

    def entered(self, source, wid, batch):
        cap = self.windows.get(wid) if isinstance(wid, str) else None
        if self.trusted_top(source) and cap and cap.id == batch and cap.accepting:
            cap.entered_game = True

    def wire(self, source, url, direction, encoding, data):
        cap = self.owner(source['frame'])
        if (not cap or not cap.accepting or not isinstance(url, str) or not url.startswith(('ws://', 'wss://')) or
                direction not in ('sent', 'received') or encoding not in ('text', 'base64') or not isinstance(data, str)):
            return
        if encoding == 'base64':
            try:
                data = base64.b64decode(data, validate=True)
            except (ValueError, binascii.Error):
                return
        cap.websocket_frame(url, direction, data)

    async def close_card(self, source, wid):
        if not self.trusted_top(source) or not isinstance(wid, str) or not HEX_ID.fullmatch(wid):
            raise ValueError('关闭请求来源或窗口编号无效。')
        await self.finish(wid)
        return {'status': 'stopped'}

    async def flush(self, wid, cap):
        cap.state = 'stopping'
        cap.fp_publishing = True
        # 本窗的子页保留到绑定回执结束，异步 Blob 帧及已发请求都可以完成落盘。
        async def drain(frame):
            try:
                await asyncio.wait_for(frame.evaluate('() => window.__fpCaptureDrainWire?.()'), timeout=2)
            except (PlaywrightError, asyncio.TimeoutError):
                pass
        try:
            await asyncio.gather(*(drain(frame) for frame in self.page.frames if self.owner(frame) is cap))
            cap.accepting = False
            deadline = asyncio.get_running_loop().time() + 6
            while (not self.page.is_closed() and any(row['state'] == 'pending' for row in cap.rows) and
                   asyncio.get_running_loop().time() < deadline):
                await asyncio.sleep(.05)
            for req in [req for req, owner in self.requests.items() if owner is cap]:
                self.requests.pop(req, None)
            if cap.tasks:
                _, pending = await asyncio.wait(tuple(cap.tasks), timeout=3)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
        except Exception:
            cap.record_error(ValueError('FP 窗口部分响应未收齐，已保留取得的原始内容。'))
        finally:
            cap.accepting = False
            for frame in [frame for frame, owner in self.frames.items() if owner is cap]:
                self.frames.pop(frame, None)
            try:
                if not cap.archived:
                    await asyncio.to_thread(cap.save_manifest)
                await asyncio.to_thread(publish_staged, self.app.DATA, cap.folder)
                with self.app.MANAGER_LOCK:
                    self.app.SESSIONS.pop(cap.id, None)
                self.windows.pop(wid, None)
                self.current_frames.pop(wid, None)
                if not self.windows:
                    self.listen(False)
            except (OSError, ValueError, KeyError, TypeError, StorageError) as exc:
                with cap.lock:
                    cap.state = 'error'
                    cap.error = '游戏归集失败，原始暂存已保留：' + str(exc)
                raise ValueError('此窗原文件尚未归集，暂存已保留。') from exc
            finally:
                cap.fp_publishing = False

    async def finish(self, wid):
        self.stopped.add(wid)
        task = self.saving.get(wid)
        if task is None:
            cap = self.windows.get(wid)
            if cap is None:
                return
            task = asyncio.create_task(self.flush(wid, cap))
            self.saving[wid] = task
        try:
            await asyncio.shield(task)
        finally:
            if task.done():
                self.saving.pop(wid, None)

    async def watch_stops(self):
        while not self.closed:
            await asyncio.sleep(.15)
            to_stop = [wid for wid, cap in self.windows.items() if cap.stop.is_set() and wid not in self.stopped]
            if to_stop:
                await asyncio.gather(*(self.finish(wid) for wid in to_stop), return_exceptions=True)

    async def close(self, reason='recorder_shutdown'):
        self.closed = True
        for wid,cap in self.windows.items():
            if wid not in self.stopped and not cap.archived:
                cap.end_reason=reason
        if self.poll:
            self.poll.cancel()
            await asyncio.gather(self.poll, return_exceptions=True)
        outcomes = await asyncio.gather(*(self.finish(wid) for wid in list(self.windows)), return_exceptions=True)
        self.listen(False)
        self.on_listening = None
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome


async def attach_workspace(page, origin, *, server=None):
    """在专属工作台首次导航前调用；窗格随后通过顶层绑定确认所属批次。"""
    if _origin(origin) != origin or urlsplit(origin).hostname not in ('127.0.0.1', 'localhost'):
        raise ValueError('FP 工作台必须是指定的本机来源。')
    manager = WorkspaceCapture(page, origin, server)
    await page.expose_binding('__fpCaptureArmIdentity', manager.arm)
    # Playwright 的公开绑定只传可序列化参数；顶层 DOM 中的唯一标识仍须由 Python 重新反查。
    arm_script = """(origin => {
      if (window.top !== window || location.origin !== origin) return;
      const mark = () => {
        if (document.documentElement) {
          document.documentElement.dataset.fpCapture = 'active';
          document.documentElement.dataset.fpRecorder = 'project';
        }
      };
      mark();
      document.addEventListener('DOMContentLoaded', mark, {once:true});
      window.__fpCaptureArm = el => {
        if (!(el instanceof HTMLIFrameElement) || el.ownerDocument !== document || !el.isConnected)
          return Promise.reject(new Error('FP 游戏窗格尚未插入文档。'));
        return window.__fpCaptureArmIdentity(el.dataset.windowId, el.dataset.gameId, el.dataset.frameToken);
      };
    })(ORIGIN)""".replace('ORIGIN', json.dumps(origin))
    await page.add_init_script(script=arm_script)
    await page.add_init_script(path=str(ROOT / 'fp-game-focus.js'))
    await page.evaluate(arm_script)
    await page.expose_binding('__fpCaptureClose', manager.close_card)
    await page.expose_binding('__fpCaptureEntered', manager.entered)
    await page.expose_binding('__fpCapturePanelObserved', manager.panel_observed)
    observer = (ROOT / 'fp-panel-observer.js').read_text(encoding='utf-8')
    await page.add_init_script(script=f'({observer})(({PROBE}),{json.dumps(PROBE_ARGS)},'
        f'(...args)=>window.__fpCapturePanelObserved({json.dumps(manager.panel_token)},...args).catch(()=>false))')
    await page.expose_binding('__captureDecoded', manager.decoded)
    await page.expose_binding('__fpCaptureWire', manager.wire)
    await page.add_init_script(path=str(ROOT / 'decoded-hook.js'))
    await page.add_init_script(path=str(ROOT / 'fp-workspace-websocket.js'))
    # 通过网络事件录制。注册通配路由会让每个素材请求都暂停，并关闭 Chromium 的 HTTP 缓存。
    page.on('framedetached', lambda frame: manager.frames.pop(frame, None))
    manager.poll = asyncio.create_task(manager.watch_stops())
    return manager
