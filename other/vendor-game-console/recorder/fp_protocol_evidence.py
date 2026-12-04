"""同一窗口单次导航的转换采集证据；只读已录到的客户端与协议，不回放或提交投注。"""
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import threading
import time
from urllib.parse import parse_qs, urljoin, urlsplit

LIB = str(Path(__file__).resolve().parents[1] / 'converter/lib')
if LIB not in sys.path:
    sys.path.append(LIB)
from captured_client import PICTURES, _Page, _candidates, _key, _scope
from offline_samples import GAME, VERIFY, GameResponseError, _envelope, _spin, build_samples, game_info_failure
from offline_samples import _gameinfo, _settled_fortune_gods_entry, jurassic_free_counts, mask_free_counts
from pg_capture import BINARY_MIME, capture_codec
from pg_player_selection import SELECTION, SPIN as SHAOLIN_SPIN, check_free_transition, check_monkey_cascade, check_round_action, round_path
from fp_sources import static_key, same_version
import fp_live_revision
from fp_rule_readiness import LiveRuleCheck, rule_result
from fp_saved_panels import SavedPanels, locale
from fp_settled_entry import confirm_settled_entry, warm_free_counts
from ways_engine import CaptureGap

QUEEN_PICK = '/game-api/queen-of-bounty/v2/Spin/Bonus'
ENTRY = re.compile(r'/([1-9]\d{0,8})/index\.html')
KEYS = ('startup','gameInfo','paidRounds','winning','losing','wallet')
PAYOUT_COUNTS = ('winning_rounds','losing_rounds','holdout_paid_steps','holdout_zero_steps')
INVALID = (OSError,KeyError,ValueError,TypeError,ArithmeticError,RecursionError,IndexError)
SHARED_BOOT = re.compile(r'/shared/([0-9a-f]{10})/(index|[0-9a-f]{10}\.[0-9a-f]{5})\.(js|json|css|wasm)')
BOOT_MIME = {'js':{'text/javascript','application/javascript','application/x-javascript'},
             'json':{'application/json'},'css':{'text/css'},'wasm':{'application/wasm'}}


def evidence_hash(data):
    return hashlib.sha256(json.dumps(data,separators=(',',':'),sort_keys=True).encode()).hexdigest()


class ProtocolEvidence:
    def __init__(self, folder, target, window, batch, archive_root=None):
        self.folder, self.target = folder, target
        self.identity = dict(game_id=target['site'], window_id=window, batch_id=batch)
        self.records = {}
        self.static_seen = set()
        self.entry_files = set()
        self.startup_sources = None
        self.earlier_loads = []
        self.navigation = self.revision = 0
        self.report = None
        self.profile_key = self.profile = None
        self.binary_route = None
        self.settled_entry = None
        self.control_cache = None
        self.steps = {}
        self.analysis_lock = threading.Lock()
        self.recheck_window = fp_live_revision.RecheckWindow()
        self.rule_check = LiveRuleCheck(archive_root,target)
        self.rule_manifest = None
        self.pending = {}
        self.unavailable = {}
        self.finished_requests = {}
        self.saved_panels = SavedPanels(archive_root,target)
        self.panel_marks = {}
        self.reused_panels = {}
        self.saved_sample = None
        self.last_static_change = 0

    def reset_navigation(self):
        self.binary_route = None
        entry=self.records.get(self.navigation)
        if entry and entry['status']==200:
            self.earlier_loads.append(((_key(entry['url']),entry['sha']),self._static(self.records.values())))
            if self.panel_marks:
                self.saved_panels.previous.append((self.folder,entry,[r for r in self.records.values() if static_key(r)],
                                                   self.panel_marks,self.report or {}))
        self.panel_marks = {}
        self.records.clear()
        self.static_seen.clear()
        self.entry_files.clear()
        self.pending.clear()
        self.unavailable.clear()
        self.finished_requests.clear()
        self.report=None
        self.navigation=0
        self.revision+=1

    def navigate(self, row):
        if self.target['brand'] != 'PG':
            return
        path=urlsplit(row['url']).path
        if row['type']=='document' and row['method']=='GET' and ENTRY.fullmatch(path):
            self.reset_navigation()
            self.navigation = row['id']
            self.entry_path = path
        if not self.navigation: return
        route=GAME.fullmatch(round_path(path))
        dynamic=row['method']=='POST' and (route or path in VERIFY or path==QUEEN_PICK)
        static=static_key(row)
        root=self.entry_path.rsplit('/',1)[0]
        ext=PurePosixPath(path).suffix.lower()
        # 能改变规则、赔率、协议声明或固定线图的在途请求使旧通过结果立即失效。
        material=static and path.startswith(root+'/') and (ext in {'.js','.mjs','.css','.json'} or path==self.entry_path or
                 path.rsplit('/',1)[0]==root and ext in {'.png','.jpg','.jpeg','.webp'})
        if dynamic or material:
            self.pending[row['id']]=(_key(row['url']),bool(dynamic),bool(route and route[3].lower()=='spin'))

    def finished(self, row, success):
        state=self.pending.pop(row['id'],None)
        if not state: return
        key,dynamic,spin=state
        if row['id'] < self.finished_requests.get(key,0): return
        self.finished_requests[key]=row['id']
        if success: self.unavailable.pop(key,None)
        else: self.unavailable[key]=(row['id'],dynamic,spin)

    def latest_rules(self, report):
        if self.pending:
            return rule_result('checking','本窗仍有规则资料或协议请求等待回包。',entry=self.navigation)
        readiness = report.get('rule_readiness') or {}
        if readiness.get('failure_code') == 'adapter_recheck_unavailable' and readiness.get('entry_row') == self.navigation:
            return readiness
        if self.unavailable:
            old=report.get('rule_readiness') or {}
            if (old.get('status')=='needs_adapter' and old.get('entry_row')==self.navigation
                    and old.get('failure_code')!='unmatched_grouped_ways'):
                return old
            key,item=max(self.unavailable.items(),key=lambda pair:pair[1][0])
            action=('review' if item[2] else 'reload_entry' if item[1] or old.get('action')=='reload_entry' else
                    'open_panels' if old.get('action')=='open_panels' or any(k in key[1].lower() for k in ('paytable','rule')) else 'review')
            label='Spin' if item[2] else '启动协议' if item[1] else '静态资源'
            reason=f'本次导航第 {item[0]} 条{label}请求未取得有效响应。请核对并重试。'
            old=report.get('rule_readiness') or rule_result('needs_capture',reason,entry=self.navigation)
            return {**old,'status':'needs_capture','action':action,
                    'panels':(old.get('panels') or ['rules','paytable']) if action=='open_panels' else [],
                    'current':True,'reason':reason,'gaps':[reason,*old.get('gaps',[])]}
        return report.get('rule_readiness') or rule_result('checking','等待本次启动的规则核对。',entry=self.navigation)

    def response(self, row, raw, form):
        if self.target['brand'] != 'PG' or row['id'] < self.navigation:
            return False
        cached_image=(row['status']==200 and not raw and PurePosixPath(urlsplit(row['url']).path).suffix.lower() in PICTURES and
                      any(r['status']==200 and r['size'] and _key(r['url'])==_key(row['url']) for r in self.records.values()))
        self.finished(row,row['status']==200 and (bool(raw) or cached_image))
        path = urlsplit(row['url']).path
        static = static_key(row) is not None
        if not static and not (row['method']=='POST' and (GAME.fullmatch(round_path(path)) or path in VERIFY or path==QUEEN_PICK)):
            return False
        sha=hashlib.sha256(raw).hexdigest()
        if static:
            fingerprint=(row['url'],sha,row['status'],row['mime'],row['type'])
            if fingerprint in self.static_seen:
                return False
            self.static_seen.add(fingerprint)
        self.records[row['id']] = dict(row, sha=sha, form_request=form)
        self.revision += 1
        if static:
            key=static_key(row)
            if (self.navigation and row['status']==200 and raw and key[1].startswith(self.entry_path.rsplit('/',1)[0]+'/')
                    and PurePosixPath(key[1]).suffix.lower() in {'.js','.mjs','.css','.json','.wasm','.bin','.atlas','.plist','.bundle'}):
                self.entry_files.add(key)
            expected=self.saved_panels.expected.get(key)
            # 同版已校验的文件到达，以及无关图片、音频加载，不会让已确认的帮助资料失效。
            if ((expected is not None and (expected!={sha} or row['status']!=200)) or
                    expected is None and self.navigation and path.startswith(self.entry_path.rsplit('/',1)[0]+'/') and
                    (path.endswith('.json') or '/assets/main/index' in path)):
                self.last_static_change=self.revision
        return True

    @staticmethod
    def _static(rows):
        assets=defaultdict(dict)
        for r in rows:
            if r['status']==200 and r['size'] and (k:=static_key(r)):
                assets[k][r['sha']]=r
        return assets

    def inputs(self):
        rows=[self.records[k] for k in sorted(self.records)]
        entry=self.records.get(self.navigation)
        if self.earlier_loads and entry:
            assets=self._static(rows)
            digests={k:v.keys() for k,v in assets.items()}
            extras=defaultdict(dict)
            for prior,old in self.earlier_loads:
                if same_version((_key(entry['url']),entry['sha']),digests,prior,{k:v.keys() for k,v in old.items()}):
                    for k,variants in old.items():
                        if k not in assets:
                            extras[k].update(variants)
            rows.extend(next(iter(variants.values())) for variants in extras.values() if len(variants)==1)
        return self.navigation,self.revision,tuple(rows)

    def shared_startup_count(self, entry, inputs):
        """共享包只延长当前导航的入场等待，不参与 GameInfo 或旋转达标判断。"""
        navigation=entry['id']
        entry_key=static_key(entry)
        if (not entry_key or not ENTRY.fullmatch(entry_key[1]) or entry.get('type')!='document'
                or entry.get('status')!=200 or not entry.get('size') or 'html' not in entry['mime'].lower()):
            return 0
        observed=defaultdict(set)
        # PG 在原版入口的 or 参数声明资源域名。按入口给出的位移核对域名，不从同域任意请求推定。
        declared=parse_qs(urlsplit(entry['url']).query,keep_blank_values=True).get('or',[])
        cdn=None
        if len(declared)==1 and (encoded:=re.fullmatch(r'(\d{2})([a-z0-9=-]{3,253})',declared[0])) and int(encoded[1])<26:
            shift=int(encoded[1])
            host=''.join(chr((ord(c)-97-shift)%26+97) if 'a'<=c<='z' else '.' if c=='=' else c for c in encoded[2])
            cdn=urlsplit(entry['url']).scheme+'://'+host
        manifests={}
        for row in inputs:
            if row.get('fp_rule_entry_row')!=navigation or row['method']!='GET' or row['status']!=200 or not row['size']:
                continue
            key=static_key(row)
            match=key and SHARED_BOOT.fullmatch(key[1])
            if not match or row.get('state')!='complete' or row['mime'].partition(';')[0].strip().lower() not in BOOT_MIME[match[3]]:
                continue
            observed[key].add(row['sha'])
            if key[0]==cdn and match[2]=='index' and match[3]=='json' and row['size']<=262144:
                manifests[key]=row
        if not observed:
            return 0
        stamp=(navigation,entry_key,entry['sha'],locale(entry['url']))
        if not self.startup_sources or self.startup_sources[0]!=stamp:
            doc=_Page()
            if entry['size']<=12<<20:
                doc.feed((self.folder/entry['body']).read_text('utf-8',errors='replace'))
            required={_key(urljoin(entry['url'],v)) for v in doc.required}
            versions=[]
            for _,old,assets,_,report in self.saved_panels.sources():
                if (not report.get('checks',{}).get('gameInfo') or static_key(old)!=entry_key
                        or old['sha']!=entry['sha'] or locale(old['url'])!=stamp[3]):
                    continue
                known=defaultdict(set)
                for asset in assets:
                    key=static_key(asset)
                    if key and (not cdn or key[0]==cdn) and SHARED_BOOT.fullmatch(key[1]) and asset['status']==200 and asset['size']:
                        known[key].add(asset['sha'])
                versions.append(known)
            self.startup_sources=stamp,required,versions,{}
        _,required,versions,manifest_cache=self.startup_sources
        approved=set(required)
        for key,row in manifests.items():
            if len(observed[key])!=1:
                continue
            sha=row['sha']
            if sha not in manifest_cache:
                try:
                    config=json.loads((self.folder/row['body']).read_bytes())
                except (ValueError,OSError):
                    config=None
                package=SHARED_BOOT.fullmatch(key[1])[1]
                valid=(isinstance(config,dict) and config.get('name')==package and isinstance(config.get('version'),str)
                       and re.fullmatch(r'\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?',config['version'])
                       and re.fullmatch(r'[0-9a-f]{10}\.[0-9a-f]{5}\.js',str(config.get('main',''))))
                manifest_cache[sha]=config['main'] if valid else None
            main=manifest_cache[sha]
            if main:
                approved.update((key,_key(urljoin(row['url'],main))))
        for known in versions:
            if same_version(stamp[1:3],observed,stamp[1:3],known):
                approved.update(known)
        return sum(len(shas)==1 and key in approved for key,shas in observed.items())

    def analyze(self, navigation, revision, inputs, *, force=True, published_check=True):
        with self.analysis_lock:
            checks=dict.fromkeys(KEYS,False)
            report=dict(self.identity, observed_at=datetime.now(timezone.utc).isoformat(),
                source_sha256=evidence_hash([navigation,[(r['id'],r['sha']) for r in inputs]]),
                checks=checks, paid_rounds=0, observed_steps=0, issue='', blocked=False, entry_row=navigation,round_open=None,
                checking=False, open_step_sha256=None, open_response_sha256=None, last_response_sha256=None, **dict.fromkeys(PAYOUT_COUNTS))
            entry=next((r for r in inputs if r['id']==navigation),None)
            if entry:
                report['entry_sha256']=entry['sha']
            stamp = fp_live_revision.published() if published_check else ""
            if fp_live_revision.needs_pinned_check(stamp):
                # 独立进程发布规则验算摘要。本机输入驱动仍需绑定这次导航的二进制解码器。
                if entry and (not self.binary_route or self.binary_route[0]!=navigation):
                    self.restore_control_route(entry,[
                        dict(r,has_body=True,read=(self.folder/r['body']).read_bytes) for r in inputs
                    ])
                return self.recheck_window.assess(self,stamp,navigation,revision,inputs,report,time.monotonic,force=force)
            try:
                rows=self._analyze(navigation, inputs, report)
                report['rule_readiness']=self.rule_check.evaluate(self.folder,self.rule_manifest,rows or (),report,clock=time.monotonic,force=force)
                if self.rule_manifest and self.profile_key and self.profile_key[0]==navigation and report['checks']['startup']:
                    report['reused_panels']=self.reused_panels
                    if report['checks']['gameInfo']:
                        report['saved_sample']=self.saved_sample
                    if report['checks']['gameInfo'] and self.rule_check.materials:
                        refs=self.rule_check.materials[2]
                        report['material_kinds']=[k for k in ('rules','paytable') if any(r.get(k) for r in refs)]
            except INVALID:
                if 'rule_readiness' not in report:
                    report['rule_readiness']=rule_result('needs_adapter','本窗规则或协议结构尚未核实，请保留原件供转换器验算。',entry=navigation,source=report['source_sha256'])
                if not all(report['checks'].values()):
                    report.update(issue='该次原始数据无法按转换器当前的协议解析。请保留归档核对。',blocked=True)
            if entry and not report['checks']['gameInfo']:
                try:
                    report['shared_startup_files']=self.shared_startup_count(entry,inputs)
                except INVALID:
                    report['shared_startup_files']=0
            from fp_targeted_menu import apply_plan
            apply_plan(report,inputs,self.folder)
            if stamp and stamp != fp_live_revision.LOADED:
                return self.recheck_window.assess(self,stamp,navigation,revision,inputs,report,time.monotonic)
            return fp_live_revision.maintenance_wait(self.folder,report) if published_check else report

    def _analyze(self, navigation, inputs, report):
        if self.target['brand'] != 'PG':
            report.update(issue='当前转换器仅支持 PG 回合协议。',issue_kind='needs_adapter',blocked=True)
            return
        rows=[]
        for r in inputs:
            path=self.folder/r['body']
            rows.append(dict(r, has_body=True, read=path.read_bytes, resource_type=r['type'],
                referrer=next((h.get('value','') for h in r['request_headers'] if h.get('name','').lower()=='referer'),'')))
        entries=[r for r in rows if r['id']==navigation and r['status']==200]
        if not entries:
            report['issue']='请从大厅完整打开游戏，等待原版数字入口 HTML。'
            return
        entry=entries[0]
        spins=[r for r in rows if r['method']=='POST' and (route:=GAME.fullmatch(round_path(urlsplit(r['url']).path))) and route[3].lower()=='spin']
        initial=[r for r in rows if not (r['method']=='POST' and round_path(urlsplit(r['url']).path).lower().endswith('/spin'))]
        # 奖励选择单独跟踪，不把它当付费旋转，也不让它改变启动配置。
        initial=[r for r in initial if urlsplit(r['url']).path!=QUEEN_PICK]
        formats=tuple(sorted({(r['mime'].partition(';')[0].lower(),bool(r['form_request'])) for r in spins if r['status']==200}))
        key=(navigation,tuple((r['id'],r['sha']) for r in initial),formats)
        if self.profile_key!=key:
            self.profile=self._profile(entry,initial,formats)
            if not self.binary_route and not self.profile[1]:
                self.restore_control_route(entry,initial)
            self.profile_key=key
            self.steps.clear()
        startup, info, route, codec, issue, blocking_kind=self.profile
        if self.settled_entry:
            report['warm_entry_round']=self.settled_entry
        report['checks'].update(startup=startup,gameInfo=info)
        report.update(issue=issue,blocked=bool(blocking_kind),issue_kind=blocking_kind)
        if not route:
            return
        report['entry_sha256']=entry['sha']
        matching=[r for r in spins if _key(r['url'])[0]==route[0] and GAME.fullmatch(round_path(urlsplit(r['url']).path)).group(1,2)==route[1:]]
        if not info:
            matching=[r for r in matching if urlsplit(r['url']).path!=SELECTION]
            # 身份和路由已核验，只报告末次业务成功正文已到。仍不把这一步计作可解码回合。
            if matching and len({urlsplit(r['url']).path for r in matching})==1:
                last=matching[-1]
                if last['status']==200 and self._received_spin(last,codec):
                    report.update(last_response_sha256=last['sha'],last_spin_row=last['id'])
            if not blocking_kind and issue == _RESUMED_REWARD:
                _track_reentry_reward(initial,matching,route,codec,report)
                return
            if not blocking_kind and route[1:]==('fortune-gods','v2'):
                self._resumed_gods_round(initial,matching,route,report)
            elif not blocking_kind and (route[1:]==('jurassic-kingdom','v4') and codec or route[1:]==('mask-carnival','v2')):
                self._resumed_free_round(initial,matching,route,codec,report)
            elif not blocking_kind and self.settled_entry and self.settled_entry.get('waiting_choice'):
                # 旧录制进程没有把选择请求送入热更新检查器。仅在已收到后续旋转时
                # 从相同录制和导航取回此前的原件，不读取超出当前观测范围的步骤。
                if matching and not any(urlsplit(r['url']).path==QUEEN_PICK for r in rows):
                    from fp_settled_entry import _journal_rows,_body
                    picks=[]
                    for r in _journal_rows(self.folder,self.identity,max(x['id'] for x in matching)):
                        if (r.get('fp_rule_entry_row')!=navigation or r['method']!='POST'
                                or _key(r['url'])!=(route[0],QUEEN_PICK)):
                            continue
                        raw=_body(self.folder,r)
                        picks.append(dict(r,has_body=True,read=lambda b=raw:b,sha=hashlib.sha256(raw).hexdigest()))
                    rows=sorted(rows+picks,key=lambda r:r['id'])
                self._queen_resume(initial,rows,route,report)
            elif not blocking_kind and self.settled_entry and self.settled_entry.get('open_free'):
                witness=None
                if route[1:] in (('monkeys-wild-party','v4'),('wild-bounty-showdown','v4')):
                    from fp_settled_entry import terminal_witness
                    witness=lambda info,steps:terminal_witness(self.folder,self.identity,[info],steps,continuation=True)
                self._resumed_free_round(initial,matching,route,codec,report,witness=witness)
            return
        selected=[r for r in matching if r['status']==200]
        spin_rows=[r for r in selected if urlsplit(r['url']).path!=SELECTION]
        if spin_rows:
            report.update(last_response_sha256=spin_rows[-1]['sha'],last_spin_row=spin_rows[-1]['id'])
        paths={round_path(urlsplit(r['url']).path) for r in selected}
        if len(paths)>1:
            report.update(issue='本次导航中存在多个不同的 Spin 路径。',blocked=True)
            return
        queen=route[1:]==('queen-of-bounty','v2') and self.identity['game_id']=='tes-84' and not codec
        if queen:
            from pg_settled_round import queen_closed_choice,queen_waiting_choice
            # 旧父进程只传普通旋转。仅在实际进入免费局时，读取同导航中已落盘的选择。
            picks={r['id']:r for r in rows if r['method']=='POST' and _key(r['url'])==(route[0],QUEEN_PICK)}
            for r in selected:
                if r['id'] not in self.steps:
                    self.steps[r['id']]=self._step(r,codec)
            free=sum(isinstance(self.steps[r['id']],tuple) and self.steps[r['id']][3]==3 for r in selected)
            if free>len(picks) and selected and (self.folder/'requests.journal').exists():
                from fp_settled_entry import _journal_rows,_body
                for r in _journal_rows(self.folder,self.identity,selected[-1]['id']):
                    if (r.get('fp_rule_entry_row')!=navigation or r['method']!='POST'
                            or _key(r['url'])!=(route[0],QUEEN_PICK) or r['id'] in picks):
                        continue
                    raw=_body(self.folder,r)
                    picks[r['id']]=dict(r,has_body=True,read=lambda b=raw:b,sha=hashlib.sha256(raw).hexdigest())
            selected=sorted(selected+[r for r in picks.values() if r['status']==200],key=lambda r:r['id'])
        seen, rounds, chain = {}, [], []
        latest_response_sha = None
        unreadable = conflict = broken = mismatch = False
        field_issues=[]
        for r in selected:
            if r['id'] not in self.steps:
                self.steps[r['id']]=self._step(r,codec)
            step=self.steps[r['id']]
            if step=='error':
                continue
            if step is None or isinstance(step,str):
                unreadable=True
                if isinstance(step,str) and step not in field_issues and len(field_issues)<8:
                    field_issues.append(step)
                continue
            sid,parent,st,nst,bet,stake,win,wallet,digest,selection_state=step
            if sid in seen:
                conflict |= seen[sid]!=digest
                continue
            selection=urlsplit(r['url']).path==SELECTION
            if route[1:]==('legendary-monkey-king','v4'):
                try:
                    check_monkey_cascade(chain[-1][9] if chain else None,selection_state)
                except INVALID:
                    broken=True
                    chain=[]
                    continue
            if not queen and selection_state is not None and st in (31,32):
                try:
                    check_free_transition(chain[-1][9] if chain else None,selection_state)
                except (ValueError, KeyError, TypeError):
                    broken=True
                    chain=[]
                    continue
            seen[sid]=digest
            mismatch |= not wallet
            if st==1:
                broken |= bool(chain)
                chain=[]
                if parent!=sid or stake<=0:
                    broken=True
                    continue
            elif not chain or chain[-1][3]!=st or chain[0][0]!=parent or chain[0][4]!=bet or stake!=0:
                broken=True
                chain=[]
                continue
            if queen and (st==3 or any(x[2]==3 for x in chain)):
                states=[x[9] for x in chain]+[selection_state]
                cut=next(i for i,x in enumerate(states) if x['st']==3)
                if (not queen_waiting_choice(states[:cut]) or
                        any(abs(b['blb']-a['bl'])>.00001 for a,b in zip(states,states[1:])) or
                        not queen_closed_choice(states,ongoing=nst!=1)):
                    broken=True
                    chain=[]
                    continue
            chain.append(step)
            latest_response_sha = r['sha']
            if selection and r['id']>report.get('last_spin_row',0):
                report.update(last_response_sha256=r['sha'],last_spin_row=r['id'])
            if nst==1:
                rounds.append(chain)
                chain=[]
        report.update(paid_rounds=len(rounds),observed_steps=len(seen),
                      round_open=bool(chain) if seen and not (unreadable or broken or conflict) else None)
        if chain and not (unreadable or broken or conflict):
            report['open_step_sha256']=chain[-1][8]
            report['open_response_sha256']=latest_response_sha
        checks=report['checks']
        checks['paidRounds']=len(rounds)>=8
        # 转换器从末尾按完整局扩展留出集，必须保留至少第一局供建模。
        boundary=max(1,len(rounds)*4//5)
        suffix=[s[6] for rd in rounds[boundary:] for s in rd]
        while boundary>1 and (not any(suffix) or 0 not in suffix):
            boundary-=1
            suffix.extend(s[6] for s in rounds[boundary])
        if rounds and not (unreadable or conflict or broken):
            # 同一父局中任一步有派彩，即为一个有奖回合。离开该局前出现的所有续步均归入同一局。
            winning_rounds = sum(any(step[6] > 0 for step in whole_round) for whole_round in rounds)
            report.update(winning_rounds=winning_rounds, losing_rounds=len(rounds)-winning_rounds,
                          holdout_paid_steps=sum(win > 0 for win in suffix), holdout_zero_steps=suffix.count(0))
        checks.update(winning=any(suffix),losing=0 in suffix,
                      wallet=bool(rounds) and not (unreadable or mismatch or broken or conflict or chain))
        if conflict or broken or unreadable:
            reason=('；'.join(field_issues) or '存在无法按原版字段解码的 Spin') if unreadable else ('同一局号返回冲突' if conflict else '已有回合缺步或状态无法衔接')
            report.update(issue=reason+'。保留归档并核对本次导航。',blocked=True,issue_kind='needs_adapter' if unreadable else 'needs_capture')
        elif chain:
            report['issue']='等待本次回合的全部续局回到普通状态。'
        elif not checks['paidRounds'] or not checks['winning'] or not checks['losing']:
            report['issue']='继续正常旋转，收齐完整付费局和可独立留出的有奖、零奖步骤。'
        elif mismatch:
            report['issue']='原站回包中的余额与扣注、派彩有差异，单独记录在钱包核验中。'

        return rows

    @staticmethod
    def _queen_resume(initial,rows,route,report):
        from pg_settled_round import queen_closed_choice
        origin,slug,version=route
        if (slug,version)!=('queen-of-bounty','v2'):
            return
        prefix='/game-api/queen-of-bounty/v2/'
        try:
            entry=next(r for r in reversed(initial) if _key(r['url'])==(origin,prefix+'GameInfo/Get') and r['status']==200)
            saved=_envelope(entry)['ls']['si']
            chain=[saved]
            seen={saved['sid']:saved}
            report.update(round_open=True,open_step_sha256=evidence_hash(saved),open_response_sha256=entry['sha'],
                          issue='上局已触发奖励，等待原局选择和免费旋转结清。')
            for row in rows:
                host,path=_key(row['url'])
                if (row['id']<=entry['id'] or row['method']!='POST' or host!=origin
                        or path not in (QUEEN_PICK,prefix+'Spin',prefix+'spin')):
                    continue
                if row['status']!=200:
                    raise ValueError
                x=_envelope(row)['si']
                _spin(x,game=route[1:])
                if (path==QUEEN_PICK)!=(x['st']==3):
                    raise ValueError
                if seen.get(x['sid'])==x:
                    continue
                prev=chain[-1]
                if (x['sid'] in seen or x['psid']!=saved['psid'] or x['st']!=prev['nst']
                        or (x['cs'],x['ml'])!=(saved['cs'],saved['ml']) or x['tbb']!=0
                        or abs(x['blb']-prev['bl'])>.00001 or abs(x['blab']-x['blb'])>.00001
                        or abs(x['bl']-x['blab']-x['tw'])>.00001):
                    raise ValueError
                chain.append(x)
                seen[x['sid']]=x
                if not queen_closed_choice(chain,ongoing=x['nst']!=1):
                    raise ValueError
                if x['nst']==1:
                    report.update(round_open=False,open_step_sha256=None,open_response_sha256=None,
                                  issue='已核对选择和免费局结清，等待重新核对初盘。')
                    if report.get('last_response_sha256')==row['sha']:
                        report['settled_reward_sha256']=row['sha']
                    return
                report.update(open_step_sha256=evidence_hash(x),open_response_sha256=row['sha'],
                              issue='原局已选择奖励，等待免费局结清。')
        except INVALID+(StopIteration,GameResponseError):
            report.update(blocked=True,issue_kind='needs_adapter',issue='奖励选择或后续免费局无法连续核对，保留原局。')

    @staticmethod
    def _resumed_free_round(initial, spins, route, codec, report, *, witness=None):
        # 只有完整解码、身份及配置都对上的暖入场才会走这里。旧局只用来判断何时能重新入场。
        origin,game,version=route
        packed=codec is not None
        checked_wallet=game!='jurassic-kingdom'
        if game=='jurassic-kingdom':
            read_counts=jurassic_free_counts
        elif game=='mask-carnival':
            read_counts=mask_free_counts
        else:
            read_counts=lambda si:warm_free_counts(si,(game,version))
        for entry in reversed(initial):
            if entry['status'] != 200 or _key(entry['url'])!=(origin,f'/game-api/{game}/{version}/GameInfo/Get'):
                continue
            try:
                body = (entry.get('_pg_dt') or codec.response(entry['read'](), True)) if packed else _envelope(entry)
                saved = body['ls']['si']
            except GameResponseError:
                continue
            break
        else:
            return
        previous = saved
        hallow=(game,version)==('mr-hallow-win','v2')
        rabbit=(game,version)==('fortune-rabbit','v4')
        monkey=(game,version)==('monkeys-wild-party','v4')
        showdown=(game,version)==('wild-bounty-showdown','v4')
        continuation=[saved]
        bonus='bns' if hallow else 'fs'
        seen = {saved['sid']: evidence_hash(saved)}
        report.update(round_open=True, open_step_sha256=seen[saved['sid']], open_response_sha256=entry['sha'],
                      issue='重新进入时上一局免费奖励仍在进行，等待该局结清后再核对入场。')
        for row in spins:
            if row['id'] <= entry['id'] or row['status'] != 200:
                continue
            try:
                if packed:
                    if row['mime'].partition(';')[0].lower() != BINARY_MIME or row['size'] > 16384:
                        raise ValueError
                    step=codec.response(row['read'](), False)['si']
                else:
                    step=_envelope(row)['si']
                _spin(step, game=route[1:])
                digest = evidence_hash(step)
                if seen.get(step['sid']) == digest:
                    continue
                counts = read_counts(step)
                total, remaining, _ = read_counts(previous)
                if (not counts or step['sid'] in seen or step['psid'] != saved['psid'] or step['st'] != previous['nst']
                        or (step['cs'],step['ml']) != (saved['cs'],saved['ml'])
                        or checked_wallet and (abs(step['blb']-previous['bl'])>.00001 or
                                           abs(step[bonus].get('aw',0)-previous[bonus].get('aw',0)-step['tw'])>.00001)
                        or (game,version) in (('zombie-outbreak','v2'),('gladiators-glory','v2'),
                                              ('spirited-wonders','v2'),('gemstones-gold','v2'))
                           and abs(step['aw']-previous['aw']-step['tw'])>.00001
                        or hallow and (int(step['sid'])<=int(previous['sid'])
                            or abs(step['aw']-previous['aw']-step['tw'])>.00001
                            or abs(step['blab']-step['blb'])>.00001 or abs(step['bl']-step['blab']-step['tw'])>.00001)
                        or (monkey or showdown) and (int(step['sid'])<=int(previous['sid'])
                                       or abs(step['aw']-previous['aw']-step['tw'])>.00001)
                        or rabbit and int(step['sid'])<=int(previous['sid'])
                        or counts[0] != total + counts[2] or counts[1] != remaining + counts[2] - int(step['st'] == (3 if hallow else 2 if rabbit else 21))):
                    report.update(blocked=True, issue_kind='needs_capture', issue='免费局回包与上一笔的局号、投注或剩余次数无法衔接，保留原件核对。')
                    return
            except GameResponseError:
                continue
            except INVALID:
                report.update(blocked=True, issue_kind='needs_adapter', issue='免费局的实际回包无法完整解码或核账，保留原件核对。')
                return
            if monkey or showdown:
                continuation.append(step)
                if not witness or not witness(entry,continuation):
                    report.update(blocked=True,issue_kind='needs_capture',
                                  issue='免费局仍待核对同窗钱包，保留原局，不发起新付费局。')
                    return
            if step['nst'] == 1:
                report.update(round_open=False, open_step_sha256=None, open_response_sha256=None,
                              issue='已核对上局免费奖励结清，重新入场取得已结清的首盘。')
                if row is spins[-1] and report.get('last_response_sha256') == row['sha']:
                    report['settled_reward_sha256'] = row['sha']
                return
            previous = step
            seen[step['sid']] = digest
            report.update(open_step_sha256=digest, open_response_sha256=row['sha'])

    @staticmethod
    def _resumed_gods_round(initial,spins,route,report):
        # 重开时的旧局只用于保护结算与控制重新入场，截断的旧局不计入新窗采集。
        infos=[r for r in initial if r['status']==200 and _key(r['url'])==(route[0],'/game-api/fortune-gods/v2/GameInfo/Get')]
        if not infos:
            return
        entry=infos[-1]
        try:
            body=_envelope(entry)
            _gameinfo(body,route[1:])
            saved=body['ls']['si']
            if (saved['st'] not in (1,4) or saved['nst']!=4 or not isinstance(saved.get('rs'),dict)
                    or saved['rs'].get('ir') is not True or not str(saved['psid']).isdigit()):
                return
            digest=evidence_hash(saved)
            parent=str(saved['psid'])
            report.update(round_open=True,open_step_sha256=digest,open_response_sha256=entry['sha'],
                          issue='重新进入时上一局仍在重转，等待该局结清后再核对入场。')
            for row in spins:
                if row['id']<=entry['id'] or row['status']!=200:
                    continue
                si=_envelope(row)['si']
                _spin(si,game=route[1:])
                if (str(si['psid'])!=parent or si['st']!=4 or si['tb']!=0 or si.get('tbb')!=0
                        or (si['cs'],si['ml'])!=(saved['cs'],saved['ml'])):
                    return
                if _settled_fortune_gods_entry(si):
                    report.update(round_open=False,open_step_sha256=None,open_response_sha256=None,
                                  issue='已核对上局重转结算，重新入场取得已结清的首盘。')
                    return
                if si['nst']!=4 or not isinstance(si.get('rs'),dict) or si['rs'].get('ir') is not True:
                    return
                report.update(open_step_sha256=evidence_hash(si),open_response_sha256=row['sha'])
        except INVALID:
            return

    def _profile(self, entry, rows, spin_formats):
        self.settled_entry = None
        self.rule_manifest = None
        self.reused_panels,self.saved_sample={},None
        self.binary_route = None
        groups=defaultdict(list)
        for r in rows:
            if r['method']=='GET' and r['status']==200:
                groups[_key(r['url'])].append(r)
        chosen=_key(entry['url'])
        if entry['mime'].partition(';')[0].lower() not in ('text/html','application/xhtml+xml'):
            return False,False,None,None,'原版 HTML 响应类型不符。','needs_capture'
        found,pages=_candidates(groups)
        if chosen not in found:
            return False,False,None,None,'等待原版游戏入口和启动脚本的成功正文。',None
        doc,_=found[chosen]
        required={_key(urljoin(entry['url'],v)) for v in doc.required}
        required.discard(None)  # 与转换器一致，内嵌 data 资源没有独立 HTTP 路径。
        scope=dict(_scope(chosen,doc,found,pages,groups))
        scripts=[k for k,items in scope.items() if PurePosixPath(k[1]).suffix in ('.js','.mjs','.cjs') and any(r['size'] for r in items)]
        initializer=[r for r in rows if r['method']=='POST' and (m:=GAME.fullmatch(urlsplit(r['url']).path)) and m[3]=='GameInfo/Get']
        archived_script=None
        if not scripts and not required and doc.canvas and any(code.strip() for code in doc.code):
            # 内联启动页在暖缓存中可能只发出共享 CDN 请求。按本款同版原件核对主脚本。
            prior=self.saved_panels.control_script(entry,rows)
            if prior:
                folder,script=prior
                path=(folder/script['file']).resolve()
                if (path.stat().st_size==script['output_bytes'] and
                        hashlib.sha256(path.read_bytes()).hexdigest()==script['source_sha256']):
                    archived_script={**script,'file':str(path)}
        missing=sorted(k[1] for k in required if k not in scope or not any(r['size'] for r in scope[k]))
        if missing:
            return False,False,None,None,'入口引用资源尚缺成功正文：'+'、'.join(missing)[:600],None
        if not scripts and not archived_script:
            return False,False,None,None,'尚未取得本次启动脚本，也未能核实同版归档主脚本。',None
        for key,items in scope.items():
            if PurePosixPath(key[1]).suffix.lower() in PICTURES:
                scope[key]=[r for r in items if r['size']]  # 浏览器缓存记录的空图与转换器按同一非空原件处理。
        if any(len({r['sha'] for r in items})>1 for items in scope.values()):
            return False,False,None,None,'同一启动路径存在多份不同原件，请单窗重新冷启动抓取。','needs_capture'
        if not initializer:
            # 只报告当前导航最后一次校验的明确错误。不要把厂商原文、地址或账户资料写进消息。
            last=max((r for r in rows if r['method']=='POST' and urlsplit(r['url']).path in VERIFY),
                     key=lambda r:r['id'],default=None)
            if last and last['status']==200 and last.get('has_body') and 0<last.get('size',0)<=262144:
                try:
                    body=json.loads(last['read']())
                    err=body.get('err') if isinstance(body,dict) and body.get('dt') is None else None
                    code=err.get('cd') if isinstance(err,dict) else None
                    if type(code) is int and code==1200:
                        return True,False,None,None,'厂商入场校验返回错误 1200，尚未取得 GameInfo。请核对本次签发、回调和厂商服务。',None
                except (OSError,ValueError,RecursionError):
                    pass
        if len({_key(r['url']) for r in initializer})!=1:
            return True,False,None,None,'等待同一来源和版本的唯一 GameInfo/Get。','needs_capture' if initializer else None
        origin,path=_key(initializer[0]['url'])
        slug,version=GAME.fullmatch(path).group(1,2)
        gid=int(ENTRY.fullmatch(chosen[1])[1])
        normalize=lambda s: re.sub('[^a-z0-9]','',s.lower())
        if str(gid)!=self.target['externalId'] and normalize(slug)!=normalize(self.target.get('name','')):
            return True,False,None,None,'原版数字入口及 API 标识无法与工作台游戏身份对应。','needs_capture'
        codec=None
        schema_source=None
        control_info=False
        info_forms={(r['mime'].partition(';')[0].lower(),r['form_request']) for r in initializer if r['status']==200}
        formats=info_forms|set(spin_formats)
        if any(m==BINARY_MIME for m,_ in formats):
            assets=[dict(path=k[1], file=r['body'], output_bytes=r['size'], source_sha256=r['sha'])
                    for k,items in scope.items() for r in items]
            try:
                forms={form for mime,form in formats if mime==BINARY_MIME}
                manifest=dict(entry=dict(path=chosen[1]),assets=assets)
                if archived_script:
                    assets.append(archived_script)
                try:
                    codec,schema_source,*_=capture_codec(self.folder,manifest,gid,version,forms)
                except CaptureGap:
                    # 独立新窗也可能命中浏览器缓存。只复用同入口、同版且正文摘要可核对的主脚本。
                    prior=self.saved_panels.control_script(entry,rows)
                    if not prior:
                        return True,False,None,None,'本次启动尚缺可核实的同版游戏主脚本，请等待原件或重新入场。',None
                    folder,script=prior
                    archived_script={**script,'file':str((folder/script['file']).resolve())}
                    codec,schema_source,*_=capture_codec(self.folder,{**manifest,'assets':[archived_script]},gid,version,forms)
                for r in initializer:
                    if r['status']==200 and r['mime'].partition(';')[0].lower()==BINARY_MIME:
                        raw=r['read']()
                        if len(raw)>16384:
                            raise ValueError
                        try:
                            r['_pg_dt']=codec.response(raw, True)
                        except GameResponseError:
                            r['_game_error']=True
                        except ValueError:
                            # 专属字段可能尚无声明；只核对界面恢复，完整协议照常保留未通过。
                            if codec.control_state(raw,True):
                                control_info=True
            except (SyntaxError,*INVALID) as exc:
                field = re.fullmatch(r'原版声明未覆盖 ([A-Za-z][A-Za-z0-9_]{0,79}) 字段 ([0-9]{1,9})', str(exc))
                if field and schema_source:
                    return True,False,None,None,(
                        f'已取得本版主脚本，实际回包含有尚不能解释的 {field[1]} 字段 {field[2]}。'
                        '需在本款同版协议资料中核实这个字段的名称、类型及用途。'),'needs_adapter'
                return True,False,None,None,'PG 二进制尚缺可核验的同版主脚本声明或当前传输不能解码。','needs_adapter'
        auth=[r for r in rows if r['method']=='POST' and urlsplit(r['url']).path in VERIFY]
        bundle,summary=build_samples(auth+initializer,chosen[1],chosen[0])
        if bundle.get('bootstrap_game')!=slug:
            return True,False,None,None,'缺少关联本款原版入口与游戏接口的有效会话验证。',None
        # 恢复中的 GameInfo 可能仍停在奖励回合；其传输字段可读，转换验收仍独立检查初始盘面。
        if codec and (control_info or any(isinstance((r.get('_pg_dt') or {}).get('ls'),dict) for r in initializer)):
            self.binary_route=(entry['id'],(origin,slug,version),codec)
        # 已核对游戏身份和版本后，可逐项复用静态页面。该游戏专属回合字段仍单独验算。
        current={k:next((r for r in items if r['id']>=entry['id'] and r['size']),None)
                 for k,items in scope.items()}
        if all(current.get(k) for k in required) and (archived_script or any(current.get(k) for k in scripts)):
            panel_rows=[r for r in rows if r['id']>=entry['id']]
            if schema_source:
                # inputs 已用同一入口和共同静态文件的摘要核实上次导航。正式验算应使用解码本次回包的同一份主脚本。
                for k,items in scope.items():
                    if k[1]==schema_source['path'] and not current[k]:
                        reused=next((r for r in items if r['sha']==schema_source['sha256']),None)
                        if reused:
                            current[k]=reused
                            panel_rows.append(reused)
            assets=[dict(origin=k[0],path=k[1],file=r['body'],source_sha256=r['sha'],output_bytes=r['size'])
                    for k,r in current.items() if r is not None]
            if archived_script:
                assets.append(archived_script)
            self.rule_manifest=dict(entry=dict(origin=chosen[0],path=chosen[1]),assets=assets)
            try:
                extra,self.reused_panels,self.saved_sample=self.saved_panels.resolve(
                    entry,panel_rows,self.rule_manifest,self.folder,verified_main=archived_script)
                self.rule_manifest['assets'].extend(extra)
            except (OSError,ValueError,KeyError,TypeError):
                pass  # 已存资料不能复核时，本次继续从游戏采集。
        if not bundle['game_info']:
            kind,reason=game_info_failure(summary)
            if (kind=='needs_capture' and '缺少已结束的初始盘面' in reason
                    and self.target['externalId']==str(gid) and self.target['site']=='tes-'+str(gid)
                    and all(r['status']==200 and r['mime'].partition(';')[0].lower()==(BINARY_MIME if codec else 'application/json')
                            for r in initializer)):
                route = (origin,slug,version)
                reentry_issues=[]
                self.settled_entry=confirm_settled_entry(self.folder,self.identity,entry,route,initializer,codec,schema_source,reentry_issues)
                if reentry_issues:
                    reason=reentry_issues[0]
                if self.settled_entry:
                    return True,not self.settled_entry['open_free'],route,codec,'',None
                if not reentry_issues and _reward_reentry(self.folder,self.identity,entry,route,initializer,codec):
                    return True,False,route,codec,_RESUMED_REWARD,None
            if kind=='needs_adapter':
                return True,False,(origin,slug,version),codec,reason,kind
            if (slug,version)==('fortune-gods','v2'):
                return True,False,(origin,slug,version),codec,reason,None
            if summary.get('resumed_free_game')=='jurassic-kingdom' and self.target['externalId']=='110':
                return True,False,(origin,slug,version),codec,reason,None
            if summary.get('resumed_free_game')=='mask-carnival' and self.target['externalId']=='118':
                return True,False,(origin,slug,version),codec,reason,None
            return True,False,None,None,reason,None
        return True,True,(origin,slug,version),codec,'',None

    def restore_control_route(self,entry,rows):
        # 单独恢复原版按钮所需的零投注续局识别。转换条件仍按本次原件独立核对。
        chosen=_key(entry['url'])
        gid=ENTRY.fullmatch(chosen[1])[1]
        if gid!=self.target.get('externalId'):
            return
        infos=[r for r in rows if r['method']=='POST' and (m:=GAME.fullmatch(urlsplit(r['url']).path))
               and m[3]=='GameInfo/Get' and r['status']==200]
        if not infos or len({_key(r['url']) for r in infos})!=1 or any(
                r['mime'].partition(';')[0].lower()!=BINARY_MIME for r in infos):
            return
        origin,path=_key(infos[0]['url'])
        slug,version=GAME.fullmatch(path).group(1,2)
        if version!='v4':
            return
        try:
            auth=[r for r in rows if r['method']=='POST' and urlsplit(r['url']).path in VERIFY]
            bundle,_=build_samples(auth+infos,chosen[1],chosen[0])
            if bundle.get('bootstrap_game')!=slug:
                return
            main=re.compile(re.escape(chosen[1].rsplit('/',1)[0])+r'/assets/main/index(?:[.-][\w-]+)?\.js$')
            scripts={(address,r['sha']):r for r in rows if r['method']=='GET' and r['status']==200 and r['size']
                     and (address:=_key(r['url'])) and main.fullmatch(address[1])}
            if len(scripts)>1:
                return
            if scripts:
                (address,digest), row = next(iter(scripts.items()))
                source=self.folder, dict(origin=address[0],path=address[1],file=row['body'],
                                         source_sha256=digest,output_bytes=row['size'])
            else:
                source=self.saved_panels.control_script(entry,rows)
            if not source:
                return
            folder,asset=source
            forms={r['form_request'] for r in infos}
            key=(gid,asset['source_sha256'],frozenset(forms))
            if not self.control_cache or self.control_cache[0]!=key:
                manifest=dict(entry=dict(path=chosen[1]),assets=[asset])
                codec,*_=capture_codec(folder,manifest,int(gid),version,forms)
                self.control_cache=(key,codec)
            codec=self.control_cache[1]
            if all(0<r['size']<=16384 and codec.control_state(r['read'](),True) for r in infos):
                self.binary_route=(entry['id'],(origin,slug,version),codec)
        except (SyntaxError,*INVALID):
            return

    def decoded_binary_reply(self, row, raw, digest, game_info):
        binding=self.binary_route
        if not binding or binding[0]!=self.navigation or row.get('fp_rule_entry_row')!=self.navigation:
            return None
        recorded=self.records.get(row['id'])
        if (not recorded or recorded['status']!=200 or recorded['sha']!=digest or
                recorded['mime'].partition(';')[0].lower()!=BINARY_MIME):
            return None
        origin,path=_key(row['url'])
        route=GAME.fullmatch(path)
        if (not route or (origin,*route.group(1,2))!=binding[1] or
                game_info!=(route.group(3)=='GameInfo/Get')):
            return None
        try:
            return dict(dt=binding[2].control_state(raw,game_info),err=None)
        except GameResponseError as exc:
            return exc.reply or dict(dt=None,err=True)
        except INVALID:
            return None

    @staticmethod
    def _received_spin(row,codec):
        try:
            if row['mime'].partition(';')[0].lower()==BINARY_MIME:
                if not codec or row['size']>16384:
                    return False
                body=codec.response(row['read'](),False)
            else:
                if codec:
                    return False
                body=_envelope(row)
            si=body.get('si') if isinstance(body,dict) else None
            return (isinstance(si,dict) and type(si.get('sid')) in (str,int) and bool(si['sid'])
                    and type(si.get('st')) is int and type(si.get('nst')) is int)
        except INVALID:
            return False

    @staticmethod
    def _step(row,codec):
        try:
            if row['mime'].partition(';')[0].lower()==BINARY_MIME:
                if not codec or row['size']>16384:
                    return None
                si=codec.response(row['read'](),False)['si']
            else:
                si=_envelope(row)['si']
                if codec:  # 二进制协议允许 JSON 业务错误；不能将混杂的成功响应当成同版。
                    return None
            try:
                path = urlsplit(row['url']).path
                if path==SELECTION and not codec:
                    return None
                check_round_action(path,si)
                route = GAME.fullmatch(round_path(path))
                game=('queen-of-bounty','v2') if path==QUEEN_PICK else route.group(1,2) if route else None
                if game==('queen-of-bounty','v2') and (path==QUEEN_PICK)!=(si.get('st')==3):
                    return None
                _spin(si,opening=True,game=game)
            except ValueError as exc:
                if re.fullmatch(r'回合包含(?:未识别的字段(?:结构)?|待适配的钱包扩展字段) [a-zA-Z_]{1,30}',str(exc)):
                    return str(exc)
                return None
            sid,parent=si['sid'],si['psid']
            if any(type(v) not in (str,int) or not v for v in (sid,parent)) or any(type(si[k]) is not int for k in ('st','nst')):
                return None
            wallet=abs(si['blb']-si['tb']-si['blab'])<.00001 and abs(si['blab']+si['tw']-si['bl'])<.00001
            selection_state = si if game in (('queen-of-bounty','v2'),('legendary-monkey-king','v4')) or (round_path(path)==SHAOLIN_SPIN and (si['st'] in (31,32) or si['nst']==31)) else None
            return sid,parent,si['st'],si['nst'],(si['cs'],si['ml']),si['tb'],si['tw'],wallet,evidence_hash(si),selection_state
        except GameResponseError:
            return 'error'
        except ValueError as exc:
            if re.fullmatch(r'原版声明未覆盖 [A-Za-z_][A-Za-z_0-9]{0,79} 字段 [1-9][0-9]{0,8}',str(exc)):
                return str(exc)
            return None
        except INVALID:
            return None

# 仅追踪已核实游戏重入的同一奖励局，不代替冷启动、钱包或转换验收。
_RESUMED_REWARD = '重入盘面与同窗上一笔一致，正在核对未结束的奖励局。'


def _reward_counts(x, state):
    key = {2:'fs', 3:'bns', 4:'rs'}[state]
    fs = x[key]
    left, total, added = fs.get('s', 0), fs['ts'], fs.get('as', 0)
    if (not all(type(n) is int and n >= 0 for n in (left, total, added))
            or not total or left > total or added > total
            or type(x['nst']) is not int or x['nst'] != (state if left else 1)):
        raise ValueError('奖励次数或下一状态不一致')
    return left, total, added


def _full_reward_board(x, state):
    # 仅用于核对已录到的末步。满盘时原包可提前结束，不据此推断新局概率。
    board = x['rl']
    if not isinstance(board,list) or any(type(v) is not int for v in board):
        return False
    if state == 3:
        return x.get('cc') == 15 and board == [12]*15
    if state == 4:
        return (len(board) == 25 and len(set(board)) == 1 and board[0] > 0
                and x.get('sop') == [0]*25 and x.get('wpl') == list(range(25)))
    return False


def _reward_reentry(folder, identity, entry, route, infos, codec):
    from fp_settled_entry import _journal_rows, _body
    origin, slug, version = route
    queen = (identity['game_id'],slug,version)==('tes-84','queen-of-bounty','v2') and not codec
    if len(infos)!=1 or (not queen and (not codec or version != 'v4' or
            {'tes-2061925':'prosperity-lanterns','tes-2118946':'farmstead-fortune'}.get(identity['game_id']) != slug)):
        return False
    try:
        info = infos[0]
        opening = _envelope(info)
        saved = opening['ls']['si']
        state = saved['nst']
        if info.get('fp_rule_entry_row') != entry['id'] or type(saved['st']) is not int:
            return False
        if queen:
            _spin(saved,game=(slug,version))
            if saved['st']==3:
                from fp_settled_entry import queen_pending_choice
                return queen_pending_choice(folder,identity,entry,route,info,opening)
            _queen_free(saved)
            if state == 1:
                return False
        elif (state not in (2, 3 if slug == 'prosperity-lanterns' else 4)
              or saved['st'] not in (1,state) or not _reward_counts(saved,state)[0]):
            return False
        rows = _journal_rows(folder, identity, entry['id'])
        if queen:
            from fp_settled_entry import _queen_rejected_free
            rows=_queen_rejected_free(folder,identity,rows,entry,route,infos)
        prior = next(r for r in reversed(rows) if r.get('method') == 'POST'
                     and urlsplit(r['url']).path.lower().endswith('/spin'))
        old = next(r for r in rows if r['id'] == prior['fp_rule_entry_row'])
        return (all(r.get('fp_window_id', identity['window_id']) == identity['window_id']
                    and r.get('fp_batch_id', identity['batch_id']) == identity['batch_id']
                    for r in (info, prior, old))
                and _key(prior['url'])[0] == origin
                and urlsplit(prior['url']).path.lower() == '/game-api/'+slug+'/'+version+'/spin'
                and _key(old['url']) == _key(entry['url'])
                and hashlib.sha256(_body(folder, old)).hexdigest() == entry['sha']
                and evidence_hash((_envelope(dict(prior,has_body=True,read=lambda:_body(folder,prior)))
                                   if queen else codec.response(_body(folder, prior),False))['si']) == evidence_hash(saved))
    except INVALID + (StopIteration, AttributeError):
        return False


def _reward_amount(x, key):
    from decimal import Decimal
    value = x[key]
    if type(value) not in (int,float) or not Decimal(str(value)).is_finite():
        raise ValueError('金额类型')
    return Decimal(str(value))


def _queen_free(x):
    # 赏金女王 v2 的 21 消耗一次免费机会，22 是同次连消。
    # 剩余为零仍可继续连消。尚未独立核对的再触发留待核对。
    f = x['fs']
    left, total = f['s'], f['ts']
    if (any(type(n) is not int for n in (left,total,f['as'],f['ft'],x['st'],x['nst']))
            or not 0 <= left <= total or total <= 0 or f['as'] or f['ft'] not in (0,1,2)
            or x['st'] not in (21,22) or x['nst'] not in (1,21,22)
            or x['nst']==1 and left or x['nst']==21 and not left):
        raise ValueError('赏金女王免费局状态或次数不符')
    return left,total


def _advance_queen_free(previous,step):
    amount = _reward_amount
    if previous['st']==3:
        # 只有已通过同窗选择、触发盘及钱包核验的二十次免费局能进入此分支。
        if (previous['nst']!=21 or previous['fs']!={'s':20,'ts':20,'ft':0,'aw':0,'as':0}
                or previous['tb'] or previous['tw']):
            raise ValueError('选择结果与已核实的免费档位不符')
        left,total=20,20
    else:
        left,total = _queen_free(previous)
    remaining,count = _queen_free(step)
    win = amount(step,'tw')
    if (step['st'] != previous['nst'] or step['fs']['ft'] != previous['fs']['ft']
            or count != total or remaining != left-int(step['st']==21)
            or step['psid'] != previous['psid'] or int(step['sid']) <= int(previous['sid'])
            or any(amount(step,k)!=amount(previous,k) for k in ('cs','ml'))
            or amount(step,'tb') or amount(step,'tbb') or win < 0 or amount(step,'np') != win
            or amount(step,'aw') != amount(previous,'aw')+win
            or amount(step['fs'],'aw') != amount(previous['fs'],'aw')+win
            or amount(step,'blb') != amount(previous,'bl') or amount(step,'blab') != amount(step,'blb')
            or amount(step,'bl') != amount(previous,'bl')+win):
        raise ValueError('赏金女王重入后局号、次数或金额不连续')
    return remaining


def _advance_reentry_reward(previous, step):
    state = previous['nst']
    left, total, _ = _reward_counts(previous,state)
    remaining, count, added = _reward_counts(step,state)
    amount = _reward_amount
    win = amount(step,'tw')
    expected = left - 1 + added
    if state in (3,4):
        if _full_reward_board(step,state):
            expected = 0
        # 天灯的空盘中间步省略两个累计金额。非空盘、末步或只缺一个字段仍须核对。
        empty = (state == 3 and remaining and step.get('rl') == [-1]*15
                 and not step.get('cc') and 'ctw' not in step and 'ssaw' not in step)
        total_win = 0 if empty else amount(step,'ctw')
        if ((not empty and amount(step,'ssaw') != total_win)
                or win != (0 if remaining else total_win)):
            raise ValueError('奖励末步与累计金额不一致')
    if (not left or type(step['st']) is not int or step['st'] != state
            or step['psid'] != previous['psid'] or int(step['sid']) <= int(previous['sid'])
            or count != total + added or remaining != expected
            or any(amount(step,k) != amount(previous,k) for k in ('cs','ml'))
            or amount(step,'tb') != 0 or amount(step,'tbb') != 0 or win < 0
            or amount(step,'np') != win or amount(step,'aw') != amount(previous,'aw') + win
            or amount(step,'blb') != amount(previous,'bl') or amount(step,'blab') != amount(step,'blb')
            or amount(step,'bl') != amount(previous,'bl') + win):
        raise ValueError('同局状态、次数或金额不连续')
    return remaining


def _track_reentry_reward(initial, spins, route, codec, report):
    # 热检查会复用入场判定，但每次传入的行不保留上一次解码的临时字段。
    try:
        info, = [r for r in initial if r['method']=='POST' and _key(r['url']) ==
                 (route[0], f'/game-api/{route[1]}/{route[2]}/GameInfo/Get')]
        queen = route[1:]==('queen-of-bounty','v2') and not codec
        previous = (_envelope(info) if queen else codec.response(info['read'](),True))['ls']['si']
    except INVALID:
        report.update(blocked=True,issue_kind='needs_capture',issue='无法重读本次奖励入场原件。')
        return
    seen = {previous['sid']: evidence_hash(previous)}
    report.update(round_open=True,open_step_sha256=evidence_hash(previous),open_response_sha256=info['sha'])
    for row in spins:
        try:
            if (row['id'] <= info['id'] or row['status'] != 200 or row['size'] > 16384
                    or row.get('fp_rule_entry_row') != info['fp_rule_entry_row']
                    or row['mime'].partition(';')[0].lower() != ('application/json' if queen else BINARY_MIME)):
                raise ValueError
            if queen and urlsplit(row['url']).path.lower() != '/game-api/queen-of-bounty/v2/spin':
                raise ValueError
            step = (_envelope(row) if queen else codec.response(row['read'](),False))['si']
            _spin(step,game=route[1:])
            digest = evidence_hash(step)
            if seen.get(step['sid']) == digest:
                continue
            if step['sid'] in seen:
                raise ValueError
            remaining = (_advance_queen_free if queen else _advance_reentry_reward)(previous,step)
        except GameResponseError as exc:
            reply=exc.reply or {}
            err=reply.get('err')
            code=str(err.get('cd','')) if isinstance(err,dict) else str(reply.get('code',''))
            label=code if code.isdigit() and len(code)<10 else '未知'
            report.update(blocked=True,issue_kind='needs_capture',
                          issue=f"奖励续局第 {row['id']} 行被厂商拒绝（{label}）。该步未计入，须核对同窗重入盘及钱包后继续。")
            return
        except INVALID + (AttributeError,):
            report.update(blocked=True,issue_kind='needs_capture',issue='重入奖励步骤无法衔接，保留原件核对局号、次数和金额。')
            return
        if step['nst']==1:
            if row is not spins[-1]:
                report.update(blocked=True,issue_kind='needs_capture',issue='奖励末步后还有其他回包，须单独核对。')
                return
            report.update(round_open=False,open_step_sha256=None,open_response_sha256=None,
                          issue='已追踪至本局奖励末步，仍需核对钱包并取得已结清的入场盘面。')
            if row is spins[-1] and report.get('last_response_sha256') == row['sha']:
                report['settled_reward_sha256'] = row['sha']
            return
        seen[step['sid']] = digest
        previous = step
        report.update(open_step_sha256=digest,open_response_sha256=row['sha'],
                      issue=('免费次数已用完，连消尚未结清。' if queen and not remaining else
                             f'同窗重入后奖励仍在推进，剩余 {remaining} 步，等待本局结清。'))
