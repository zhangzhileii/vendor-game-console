"""单个 FP 窗口的原始响应、WebSocket 和回合记录；每个实例拥有独立暂存区。"""
import asyncio
import base64
import copy
from datetime import datetime, timezone
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary
import uuid

from fp_game_library import staged_folder
import fp_capture_journal
import fp_live_revision
from fp_game_paths import DEFAULT_FP_ROOT
from fp_protocol_evidence import ENTRY, KEYS, PAYOUT_COUNTS, ProtocolEvidence, evidence_hash
from fp_paid_reward import GAME_ROUTES, RewardActivity
from fp_rule_readiness import rule_result
from manual_har import safe_headers, safe_url
from round_protocol import decode, round_schema


DATA = Path(os.environ.get('FP_CAPTURE_ROOT') or DEFAULT_FP_ROOT).absolute()
SESSIONS = {}
MANAGER_LOCK = threading.RLock()
GAME_TRAFFIC = re.compile(r'^https?://(?!sdstest\.ink(?::443)?/api/(?!v1/games/))', re.I)


def now():
    return datetime.now(timezone.utc).isoformat()


def window_capture(card):
    with MANAGER_LOCK:
        cap=SESSIONS.get(card.get('batch'))
    if cap and cap.accepting and cap.fp_window_id==card.get('id'):
        return cap
    return None


def input_capture(card):
    cap=window_capture(card)
    return cap if cap and cap.target.get('brand')=='PG' else None


def no_recorded_spin(card, boundary):
    cap=input_capture(card)
    if cap is None or boundary is None:
        return False
    batch,start,websockets=boundary
    if cap.id!=batch or cap.ws_count!=websockets or start>len(cap.rows):
        return False
    return not any(row['method']=='POST' and urlsplit(row['url']).path.lower().endswith('/spin')
                   for row in cap.rows[start:])


def spin_boundary(card,frame,has_confirmed_input):
    cap=input_capture(card)
    if not cap:
        return None
    # 首转也能核对，但必须是导航前已绑定的本窗，且同一游戏帧确实收到了 PG 初始化。
    if not has_confirmed_input and not (cap.protocol_frame is frame and cap.protocol.navigation and
            any(r.get('fp_rule_entry_row')==cap.protocol.navigation and r['method']=='POST' and r.get('status')==200
                and re.fullmatch(r'/game-api/[a-z0-9-]+/v[0-9]+/GameInfo/Get',urlsplit(r['url']).path,re.I)
                for r in reversed(cap.rows))):
        return None
    return cap.id,len(cap.rows),cap.ws_count


PG_REPLY_DECODE_SECONDS = 30


async def pg_reply(response, raw, *, game_info=False):
    """自动输入只使用本窗本次导航的已验证解码器；普通 JSON 回包沿用原格式。"""
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        if (response.headers.get('content-type','').partition(';')[0].lower()!='application/octet-stream'
                or not raw or len(raw)>16384):
            return None
    req=response.request
    with MANAGER_LOCK:
        cap=next((c for c in SESSIONS.values() if req in c.requests),None)
    if not cap:
        return None
    row=cap.requests[req]
    entry=row.get('fp_rule_entry_row')
    digest=hashlib.sha256(raw).hexdigest()
    # 录制器保存正文和后台核对启动脚本都可能晚于浏览器响应事件。
    timeout=asyncio.get_running_loop().time()+PG_REPLY_DECODE_SECONDS
    while cap.accepting and entry and entry==cap.protocol.navigation:
        result=cap.protocol.decoded_binary_reply(row,raw,digest,game_info)
        if result is not None:
            return result
        if (cap.protocol_job is None and row['id'] in cap.protocol.records or
                asyncio.get_running_loop().time()>=timeout):
            return None
        await asyncio.sleep(.1)
    return None


class Capture:
    def __init__(self, url, *, target, site_origin, fp_window_id):
        self.id = uuid.uuid4().hex
        self.url = url
        self.target = target
        self.site_origin = site_origin
        self.fp_window_id = fp_window_id
        self.fp_publishing = False
        self.display_name = f"{target['brand']}-{target['externalId']}-{target.get('zh') or target['name']} · 窗口 {fp_window_id[:8]}"
        self.game_stage = '正在准备游戏窗口'
        self.entered_game = False
        self.end_reason = None
        self.folder = staged_folder(DATA, self.id)
        self.folder.mkdir()
        (self.folder / 'bodies').mkdir()
        self.archived = False
        self.journal = None
        self.journal_error = ''
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.rows = []
        self.loaded_assets = set()
        # 在途请求由工作台持有。回包解码仍可按原请求找到行，已完成的浏览器对象不随整批常驻。
        self.requests = WeakKeyDictionary()
        self.tasks = set()
        self.state = 'starting'
        self.error = ''
        self.created = now()
        self.ws_count = 0
        self.accepting = True
        self.decoded = dict(ready=False, spins=0, scatter_wins=0, errors=0)
        self.panel_evidence = {}
        self.targeted_visits = {}
        self.prior_panel_evidence = []
        self.protocol = ProtocolEvidence(self.folder,self.target,self.fp_window_id,self.id,DATA)
        self.reward_activity=RewardActivity(self.target['site']) if self.target.get('site') in GAME_ROUTES else None
        self.protocol_frame = None
        self.launch_gate_row=0
        self.return_gate_row=0
        self.had_game_document=False
        self.protocol_job = None
        self.checked_release = fp_live_revision.published()
        self.protocol_report_revision = -1
        if self.target['brand']!='PG':
            self.protocol.report=self.protocol.analyze(*self.protocol.inputs())
            self.protocol_report_revision=self.protocol.revision

    def record_panel(self, kind, text):
        with self.lock:
            if self.accepting and not self.archived and kind not in self.panel_evidence:
                self.panel_evidence[kind] = dict(kind=kind, game_id=self.target['site'], batch_id=self.id,
                    window_id=self.fp_window_id, observed_at=now(),entry_row=self.protocol.navigation,
                    content_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest())
                self.protocol.panel_marks[kind]=self.panel_evidence[kind]

    def snapshot(self, include_rows=True):
        with self.lock:
            if include_rows and self.archived:
                return json.loads((self.folder / 'manifest.json').read_bytes())
            state = 'stopping' if self.fp_publishing and not include_rows else self.state
            protocol=self.protocol.report
            stale=self.protocol_report_revision!=self.protocol.revision
            if not self.archived and (self.protocol_job is not None or self.protocol.navigation) and stale:
                if protocol is None:
                    protocol=dict(self.protocol.identity,observed_at=self.created,
                        source_sha256=evidence_hash([self.id,self.protocol.navigation]),entry_row=self.protocol.navigation,
                        checks=dict.fromkeys(KEYS,False),paid_rounds=0,observed_steps=0,
                        blocked=False,issue='正在核对本次启动的原始响应。',round_open=None,
                        open_step_sha256=None, open_response_sha256=None, **dict.fromkeys(PAYOUT_COUNTS))
                protocol={**protocol,'checking':True,'last_response_sha256':None,
                          'rule_readiness':rule_result('checking','等待核对本次最新原件。',entry=self.protocol.navigation)}
            elif protocol:
                protocol={**protocol,'rule_readiness':self.protocol.latest_rules(protocol)}
            if self.launch_gate_row and not self.had_game_document:
                if not protocol:
                    protocol=dict(self.protocol.identity,observed_at=self.created,entry_row=0,
                        source_sha256=evidence_hash([self.id,'gateway',self.launch_gate_row]),checks=dict.fromkeys(KEYS,False),
                        blocked=False,checking=False,round_open=None)
                protocol={**protocol,'launch_gateway_row':self.launch_gate_row}
            if protocol and protocol.get('targeted_menu'):
                from fp_targeted_menu import apply_visible_visits
                protocol=apply_visible_visits(protocol,self.targeted_visits)
            if protocol and self.reward_activity:
                protocol={**protocol,'reward_activity':self.reward_activity.revision,
                          'reward_step_sha256':self.reward_activity.last_stamp}
            panels=dict(self.panel_evidence)
            if protocol and self.protocol_report_revision<self.protocol.last_static_change:
                protocol={**protocol,'material_kinds':[],'saved_sample':None}
            if (protocol and protocol.get('entry_row')==self.protocol.navigation and
                    self.protocol_report_revision>=self.protocol.last_static_change):
                for kind,source in (protocol.get('reused_panels') or {}).items():
                    panels.setdefault(kind,dict(source,game_id=self.target['site'],batch_id=self.id,
                                                window_id=self.fp_window_id,entry_row=self.protocol.navigation))
            item = dict(id=self.id, url=self.url, created=self.created, state=state, error=self.error,
                        ws_count=self.ws_count, decoded=self.decoded, display_name=self.display_name,
                        capture_site=self.site_origin, fp_window_id=self.fp_window_id, target_game=self.target,
                        game_stage=self.game_stage, entered_game=self.entered_game,
                        panel_evidence=list(panels.values()),protocol_evidence=protocol)
            if self.prior_panel_evidence:
                item['previous_panel_kinds']=sorted({event['kind'] for event in self.prior_panel_evidence})
            if include_rows:
                if self.end_reason:
                    item['end_reason']=self.end_reason
                item['prior_panel_evidence'] = list(self.prior_panel_evidence)
                item['rows'] = self.rows
            return copy.deepcopy(item)

    def update(self, row, **values):
        with self.lock:
            row.update(values)
            if row['state']!='pending':
                self.index_row(row)

    def index_row(self, row):
        if self.journal and not self.journal_error:
            try:
                fp_capture_journal.append(self.journal,row)
            except OSError as exc:
                self.journal_error=str(exc)
                self.error='暂存索引写入失败，仍会在收窗时保存完整清单。'

    def retire_panels(self):
        self.prior_panel_evidence.extend(self.panel_evidence.values())
        self.panel_evidence.clear()

    def leave_document(self):
        self.retire_panels()
        if self.protocol_frame is not None:
            self.protocol.reset_navigation()
            self.protocol_frame=None

    def accept_protocol_frame(self, frame, row):
        if self.target['brand']!='PG': return False
        path=urlsplit(row['url']).path
        document=row['type']=='document' and row['method']=='GET'
        if document and ENTRY.fullmatch(path):
            self.had_game_document=True
            self.launch_gate_row=0
            self.return_gate_row=0
            self.protocol_frame=frame
        elif document and frame==self.protocol_frame:
            self.leave_document()
        while frame is not None:
            if frame==self.protocol_frame: return True
            frame=frame.parent_frame
        return False

    def request(self, req, protocol_frame=None):
        if not GAME_TRAFFIC.match(req.url):
            return None
        if req in self.requests:
            return self.requests[req]
        if not self.accepting:
            return None
        with self.lock:
            row = dict(id=len(self.rows) + 1, url=safe_url(req.url), method=req.method,
                type=req.resource_type, started=now(), status=None, mime='', size=0,
                state='pending', body=None, error='', request_headers=[], response_headers=[])
            self.rows.append(row)
            if protocol_frame is not None and self.accept_protocol_frame(protocol_frame,row):
                self.protocol.navigate(row)
                if self.protocol.navigation == row['id'] and self.panel_evidence:
                    self.retire_panels()
                if self.protocol.navigation:
                    row['fp_rule_entry_row']=self.protocol.navigation
                    if self.reward_activity:
                        self.reward_activity.request(row,self.protocol.navigation)
            self.requests[req] = row
        try:
            body = req.post_data_buffer
            if body is not None:
                name = f'bodies/{row["id"]:06d}.request.bin'
                (self.folder / name).write_bytes(body)
                self.update(row, request_body=name)
        except Exception as exc:
            self.update(row, request_body_error=str(exc))
        self.index_row(row)
        self.schedule(self.request_headers(req, row))
        return row

    async def request_headers(self, req, row):
        try:
            headers = await req.headers_array()
            self.update(row, request_headers=safe_headers(headers))
        except Exception as exc:
            self.update(row, request_headers_error=str(exc))

    def schedule(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def response(self, res):
        # 新模式中，开始监听前发出的请求可能在登录之后才返回。
        row = self.requests.get(res.request)
        if row is None:
            return
        try:
            headers = await res.headers_array()
            mime = res.headers.get('content-type', '')
            self.update(row, status=res.status, mime=mime, response_headers=safe_headers(headers),
                from_service_worker=res.from_service_worker)
            raw = await res.body()
            ext = mimetypes.guess_extension(mime.split(';')[0].strip()) or '.bin'
            name = f'bodies/{row["id"]:06d}{ext}'
            (self.folder / name).write_bytes(raw)
            self.update(row, size=len(raw), body=name, state='complete')
            if raw and res.status==200 and row['method']=='GET' and row['type'] in ('document','script','stylesheet','font','image','media','xhr','fetch'):
                url=urlsplit(row['url'])
                if row['type'] in ('document','script','stylesheet','font','image','media') or (
                        re.match(r'^/(?:shared|[0-9]+)/',url.path) and
                        re.search(r'\.(?:bin|json|atlas|plist|wasm|bundle|zip)$',url.path,re.I)):
                    self.loaded_assets.add((url.netloc,url.path))
        except Exception as exc:
            self.update(row, state='unavailable', error=str(exc))
            self.protocol.finished(row,False)
            return
        content_type=res.request.headers.get('content-type','').partition(';')[0].lower().strip()
        if row.get('fp_rule_entry_row')!=self.protocol.navigation: return
        if self.reward_activity:
            with self.lock:
                self.reward_activity.response(row,raw)
        if self.protocol.response(row,raw,content_type=='application/x-www-form-urlencoded') and self.protocol_job is None:
            self.protocol_job=asyncio.create_task(self.refresh_protocol())

    def failed(self, req):
        row = self.requests.get(req)
        if row:
            self.update(row, state='failed', error=req.failure or 'Request failed')
            self.protocol.finished(row,False)

    def check_published_rules(self, stamp):
        # 停在校验错误时没有新回包。发布后只重验本窗已有原件，不发游戏请求。
        if (stamp and stamp != self.checked_release and self.accepting and not self.archived
                and self.target['brand'] == 'PG' and self.protocol.navigation and self.protocol_job is None):
            self.protocol_job = asyncio.create_task(self.refresh_protocol())

    async def refresh_protocol(self):
        # 首屏有大量并发资源。合并短时间内的更新，协议解析放在后台，不阻塞录制与实际输入。
        try:
            while self.accepting and not self.archived:
                await asyncio.sleep(.4)
                args=self.protocol.inputs()
                stamp=fp_live_revision.published()
                result=await asyncio.to_thread(self.protocol.analyze,*args,force=False)
                if self.accepting and self.protocol.navigation==args[0] and not self.archived:
                    self.protocol.report=result
                    self.protocol_report_revision=args[1]
                    self.checked_release=stamp
                if self.protocol.revision==args[1]:
                    if result['rule_readiness']['status']!='checking': break
                    await asyncio.sleep(min(1.,max(0.,self.protocol.rule_check.next_check-time.monotonic())))
        finally:
            self.protocol_job=None

    def websocket_frame(self, url, direction, payload):
        if not self.accepting:
            return
        binary = isinstance(payload, bytes)
        event = dict(time=now(), url=safe_url(url), direction=direction,
            encoding='base64' if binary else 'text',
            data=base64.b64encode(payload).decode() if binary else payload)
        with (self.folder / 'websockets.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(event, ensure_ascii=False) + '\n')
        with self.lock:
            self.ws_count += 1

    def decoded_event(self, source, event):
        # 已支持的游戏将回合事件保存在本窗口的原始记录中。
        path = urlsplit(source['frame'].url).path
        if not path.startswith(('/sss-jf2/', '/sss-tbv/', '/mpt2/', '/rx10000/')) or not isinstance(event, dict):
            return
        kind = event.get('kind')
        if kind not in ('ready', 'spin', 'spin-error'):
            return
        record = dict(time=now(), path=path, **event)
        with self.lock:
            if kind == 'ready':
                self.decoded['ready'] = True
                self.decoded['game'] = ('Roma X 10000' if path.startswith('/rx10000/')
                                        else 'Money Pot DELUXE' if path.startswith('/mpt2/')
                                        else '3 Billion Vaults' if path.startswith('/sss-tbv/') else 'Joker')
            elif kind == 'spin':
                try:
                    schemas = round_schema(path.split('/')[1])
                    response = event['response']
                    if response['ret'] != 0:
                        raise ValueError('Game response ret=' + str(response['ret']))
                    outer = decode(schemas['SpinResponse'], response['data'], schemas)
                    spin = decode(schemas['SpinAck'], outer['data'], schemas)
                    record['spin'] = spin
                    record['request_decoded'] = decode(schemas['SpinReq'], event['request'], schemas)
                    record['scatter_win'] = sum(r.get('ScatterWin', 0) for r in spin['RoundQueue'])
                    if path.startswith('/sss-tbv/'):
                        self.decoded['feature_spins'] = self.decoded.get('feature_spins', 0) + int(any(r.get('FreeTotalRound', 0) > 0 for r in spin['RoundQueue']))
                        self.decoded['jackpot_wins'] = self.decoded.get('jackpot_wins', 0) + int(any(r.get('JPPlate', {}).get('Win', 0) > 0 for r in spin['RoundQueue']))
                    if path.startswith('/mpt2/'):
                        self.decoded['feature_spins'] = self.decoded.get('feature_spins', 0) + int(any(r.get('GetReSpin', False) for r in spin['RoundQueue']))
                    if path.startswith('/rx10000/'):
                        self.decoded['feature_spins'] = self.decoded.get('feature_spins', 0) + int(
                            any(r.get('FreeTotalRound', 0) > 0 for r in spin['RoundQueue']) or bool(spin.get('BonusInfo')) or bool(spin.get('BonusWheelMult')))
                    self.decoded['spins'] += 1
                    self.decoded['scatter_wins'] += int(record['scatter_win'] > 0)
                except Exception as exc:
                    record['decode_error'] = str(exc)
                    self.decoded['errors'] += 1
            else:
                self.decoded['errors'] += 1
            with (self.folder / 'decoded-rounds.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')

    def record_error(self, error):
        with self.lock:
            self.error = str(error)
            self.state = 'error'

    def save_manifest(self):
        with self.lock:
            if (self.protocol_report_revision!=self.protocol.revision or
                    (self.protocol.report or {}).get('rule_readiness',{}).get('status')=='checking'):
                self.protocol.report=self.protocol.analyze(*self.protocol.inputs())
                self.protocol_report_revision=self.protocol.revision
            for row in self.rows:
                if row['state'] == 'pending':
                    row.update(state='unavailable', error='停止时请求未完成，未能取得完整响应。')
                    self.protocol.finished(row,False)
            if self.state != 'error':
                self.state = 'completed'
                self.game_stage = '抓取已结束'
            pending = self.folder / 'manifest.pending'
            pending.write_text(json.dumps(self.snapshot(), ensure_ascii=False, indent=2), encoding='utf-8')
            pending.replace(self.folder / 'manifest.json')
            if self.journal:
                self.journal.close()
                self.journal=None
            self.archived = True
            self.requests.clear()
            self.rows.clear()
