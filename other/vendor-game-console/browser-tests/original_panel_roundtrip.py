"""完全离线加载 FP 原版前端，用隔离钱包检查菜单取证和返场结算。"""
import argparse
import asyncio
from collections import Counter, defaultdict
from contextlib import AsyncExitStack
from decimal import Decimal
import json
import hashlib
from pathlib import Path
import time
import re
import sys
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch
from uuid import uuid4

from playwright.async_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout, async_playwright

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'recorder'))
import capture_runtime
from fp_game_paths import archive_directories, named_archive
from fp_workspace_capture import attach_workspace
from fp_spin_driver import WindowState
from fp_workspace_browser import WindowMonitor
from fp_workspace_welcome import resume_welcome
from fp_workspace_slow_prompt import dismiss_pg_notice
from game_probe import PROBE, PROBE_ARGS
from reader import _entry_row, read_capture

ORIGIN='http://127.0.0.1:18181'
NAMES={'61':'唐伯虎点秋香','1':'夜戏貂蝉','36':'舞狮进宝','3':'横财来啦','108':'美洲野牛','74':'麻将胡了2'}
FIXTURE_TOKEN='local-panel-replay-only'


def shared_sources(roots):
    assets=defaultdict(dict)
    manifests = [game/'manifest.json' for folder in roots for game in archive_directories(folder)
                 if game.name.startswith('PG-') and (game/'manifest.json').is_file()]
    for manifest in manifests:
        for row in json.loads(manifest.read_bytes()).get('rows',[]):
            u=urlsplit(row['url'])
            if (row['method']=='GET' and row['status']==200 and row.get('size') and row.get('body') and
                    u.path.startswith('/shared/') and re.fullmatch(r'bodies/[a-f0-9]{64}\.[a-z0-9]+',row['body']) and
                    re.fullmatch(r'[a-f0-9]{64}',row.get('sha256') or '')):
                assets[u.hostname,u.path][row['sha256']]=(manifest.parent/row['body'],row['mime'])
    return {key:(sha,path,mime) for key,variants in assets.items() if len(variants)==1
            for sha,(path,mime) in variants.items()}

def same_game_settlements(folder,gid,gets,info):
    """只用同一导航且与原版入口、主游戏脚本和共同游戏资源一致的已结算 JSON 样本。"""
    archive=json.loads((folder/'manifest.json').read_bytes())
    assert archive['target_game']['externalId']==gid
    prefix='/'+gid+'/'
    entry=prefix+'index.html'
    versions={key:hashlib.sha256(r['read']()).hexdigest() for key,r in gets.items() if key[1].startswith(prefix)}
    sessions=defaultdict(list)
    for row in archive['rows']:sessions[row['fp_batch_id']].append(row)
    for session in reversed(list(sessions.values())):
        batches=[]
        for row in session:
            u=urlsplit(row['url'])
            if row['method']=='GET' and row['type']=='document' and u.path==entry:batches.append([])
            if batches:batches[-1].append(row)
        for batch in reversed(batches):
            group=defaultdict(set)
            for row in batch:
                u=urlsplit(row['url'])
                if row['method']=='GET' and row['status']==200 and row.get('size') and u.path.startswith(prefix):
                    group[u.hostname,u.path].add(row.get('sha256'))
            common=versions.keys() & group.keys()
            if (not any(k[1]==entry for k in common) or not any(k[1].startswith(prefix+'assets/main/') and k[1].endswith('.js') for k in common)
                    or any(group[k]!={versions[k]} for k in common)):
                continue
            steps=[]
            for row in batch:
                u=urlsplit(row['url'])
                if (row['method']!='POST' or row['status']!=200 or not row.get('body') or not row['mime'].startswith('application/json')
                        or not u.path.lower().endswith('/spin') or (u.hostname,u.path.lower().rsplit('/spin',1)[0])!=info):continue
                item=_entry_row(row,False,folder,Counter(),set())
                if not item['has_body']:continue
                dt=json.loads(item['read']());si=(dt.get('dt') or {}).get('si') or {}
                if not dt.get('err') and si.get('st')==1 and si.get('nst')==1 and si.get('tb',0)>0:
                    steps.append(item)
            if steps:return steps
    return []


class Original:
    def __init__(self,gid,folder,shared,settlement_root):
        self.shared=shared
        meta={}
        rows,_=read_capture(folder,metadata=meta)
        assert meta['target_game']['externalId']==gid
        self.gid=gid
        self.gets={}
        self.posts=defaultdict(list)
        self.hits=Counter()
        self.missing=Counter()
        self.wallet=Decimal('10000')
        self.ledger=[]
        for r in rows:
            if not r['has_body'] or r['status']!=200 or not r['size']:continue
            u=urlsplit(r['url'])
            if r['method']=='GET':
                self.gets[(u.hostname,u.path)]=r
                if u.path=='/'+gid+'/index.html':
                    # 原版入口只使用公开语言/版本选项，生成本次隔离试玩标识。
                    fields=parse_qs(u.query)
                    options={k:fields[k][0] for k in ('l','or','btt','__hv') if k in fields}
                    options.update(ot=FIXTURE_TOKEN,ops=FIXTURE_TOKEN)
                    self.entry=u.scheme+'://'+u.netloc+u.path+'?'+urlencode(options)
            elif r['method']=='POST':
                self.posts[u.path].append(r)
        assert hasattr(self,'entry')
        info_routes={(urlsplit(r['url']).hostname,urlsplit(r['url']).path.lower().rsplit('/gameinfo/get',1)[0]) for r in rows
                     if r['method']=='POST' and r['status']==200 and urlsplit(r['url']).path.lower().endswith('/gameinfo/get')}
        assert len(info_routes)==1,'本次菜单归档缺少唯一的 GameInfo 游戏身份'
        info=info_routes.pop()
        steps=[]
        for source in dict.fromkeys([folder,named_archive(settlement_root,folder.name),named_archive(ROOT/'game/fp',folder.name)]):
            if (source/'manifest.json').is_file():
                steps=same_game_settlements(source,gid,self.gets,info)
                if steps:break
        assert steps,'缺少同一版、可独立结算的原始 Spin 样本'
        self.posts[urlsplit(steps[0]['url']).path]=steps
        auth='/web-api/auth/session/v2/'
        for dest,src in [('verifyOperatorPlayerSession','verifySession'),('verifySession','verifyOperatorPlayerSession')]:
            if not self.posts[auth+dest] and self.posts[auth+src]:
                self.posts[auth+dest]=self.posts[auth+src]

    async def respond(self,route):
        request=route.request
        u=urlsplit(request.url)
        headers={'Access-Control-Allow-Origin':request.headers.get('origin','*'),
                 'Access-Control-Allow-Credentials':'true','Access-Control-Allow-Headers':'*',
                 'Access-Control-Allow-Methods':'GET, POST, OPTIONS'}
        if request.method=='OPTIONS':
            return await route.fulfill(status=204,headers=headers)
        if request.url==ORIGIN+'/':
            return await route.fulfill(content_type='text/html',body='<meta charset="UTF-8"><style>body{margin:0}iframe{width:440px;height:740px;border:0}</style><main></main>')
        if request.method=='GET':
            row=self.gets.get((u.hostname,u.path))
            if not row and (u.hostname,u.path) in self.shared:
                sha,path,mime=self.shared[(u.hostname,u.path)]
                raw=path.read_bytes()
                assert hashlib.sha256(raw).hexdigest()==sha
                return await route.fulfill(content_type=mime,body=raw,headers=headers)
            if row:
                return await route.fulfill(content_type=row['mime'],body=row['read'](),headers=headers)
        elif request.method=='POST' and u.path in self.posts:
            options=self.posts[u.path]
            pos=self.hits[u.path]; self.hits[u.path]+=1
            row=options[min(pos,len(options)-1)]
            raw=row['read']()
            if row['mime'].partition(';')[0]=='application/json':
                data=json.loads(raw)
                dt=data.get('dt') if isinstance(data,dict) else None
                if isinstance(dt,dict) and ('verify' in u.path.lower() or 'session' in u.path.lower()):
                    # 客户端实际看到的身份与启动凭据只属于本次隔离回放。
                    for k in ('tk','eatk','pid','nkn','pcd','ioph'):
                        if dt.get(k):dt[k]=FIXTURE_TOKEN
                if isinstance(dt,dict) and u.path.endswith('/GameInfo/Get'):
                    dt['bl']=float(self.wallet)
                    for k in ('blb','blab','bl'):dt['ls']['si'][k]=float(self.wallet)
                if isinstance(dt,dict) and u.path.lower().endswith('/spin'):
                    si=dt['si']
                    bet,paid=Decimal(str(si['tb'])),Decimal(str(si['tw']))
                    before=self.wallet
                    self.wallet=before-bet+paid
                    identifier=str(10000+len(self.ledger)+1)
                    si.update(sid=identifier,psid=identifier,blb=float(before),blab=float(before-bet),bl=float(self.wallet))
                    self.ledger.append((time.monotonic(),before,bet,paid,self.wallet))
                raw=json.dumps(data,ensure_ascii=False).encode()
            return await route.fulfill(content_type=row['mime'],body=raw,headers=headers)
        self.missing[(request.method,u.path)]+=1
        await route.fulfill(status=404,body='',headers=headers)


async def native_control(frame,key):
    handle=await frame.evaluate_handle(PROBE,{**PROBE_ARGS,'want':key})
    try:
        if not await handle.evaluate('x=>!!x'):return False
        btn=await handle.get_property('element')
        try:
            el=btn.as_element()
            if not el:return False
            point=await handle.evaluate('x=>x.point')
            try:
                await el.click(position=point or None,timeout=750,delay=160)
                return True
            except PlaywrightTimeout:
                return False  # 等待原版浮层、动画收起后重新定位。

        finally:await btn.dispose()
    finally:await handle.dispose()


async def run_one(browser,gid,mode,shared,source_root,settlement_root):
    fixture=Original(gid,named_archive(source_root,'PG-'+NAMES[gid]),shared,settlement_root)
    async with AsyncExitStack() as stack:
        folder=stack.enter_context(TemporaryDirectory())
        stack.enter_context(patch.object(capture_runtime,'DATA',Path(folder)))
        ctx=await browser.new_context(viewport={'width':480,'height':820},service_workers='block',ignore_https_errors=True)
        stack.push_async_callback(ctx.close)
        await ctx.route('**/*',fixture.respond)
        await ctx.route_web_socket('**/*',lambda ws:ws.close())
        page=await ctx.new_page()
        manager=await attach_workspace(page,ORIGIN);stack.push_async_callback(manager.close)
        monitor=WindowMonitor(page,ORIGIN)
        for event,listener in [('framenavigated',monitor.navigated),('request',monitor.requested),
                               ('response',monitor.response),('requestfailed',monitor.failed)]:
            page.on(event,listener)
        stack.push_async_callback(monitor.close)
        await page.goto(ORIGIN)
        wid,token=uuid4().hex,uuid4().hex
        batch=await page.evaluate("""async ([id,token,gid,link])=>{
          const card=document.createElement('article');card.className='game-window';card.dataset.windowId=id;
          card.innerHTML='<button class="window-close">关闭</button><span class="window-state" data-state="ready"></span><iframe></iframe>';
          document.querySelector('main').appendChild(card);const f=card.querySelector('iframe');
          Object.assign(f.dataset,{windowId:id,frameToken:token,gameId:'tes-'+gid});
          const result=await window.__fpCaptureArm(f);card.dataset.captureBatch=result.id;f.src=link;return result.id
        }""",[wid,token,gid,fixture.entry])
        frame=page.frames[-1]
        cap=manager.windows[wid]
        driver=monitor.spin_driver
        card=dict(id=wid,batch=batch,token=token,phase='ready',ready=True,tab='fixture')
        state=WindowState(since=0)
        entered=set(); checked=set(); last_action=''; action_at=0
        baseline=None
        claims=[]
        async def call(_,action,**kw):
            n=len(fixture.ledger)
            if action=='claim':
                assert kw['expected']==n
                claims.append(n)
                return {'granted':True}
            if action in ('entered','ready','release','read'):
                missing=[k for k in ('rules','paytable') if k not in cap.panel_evidence]
                protocol=(cap.snapshot(False).get('protocol_evidence') or {})
                return dict(target=8,confirmed=n,phase='ready',entered=bool(fixture.hits[next((p for p in fixture.posts if p.endswith('/GameInfo/Get')),'')]),
                            conditions=dict(missing=missing,activeProtocol=dict(entryRow=protocol.get('entry_row'),
                               checking=protocol.get('checking'),roundOpen=protocol.get('round_open'),
                               winningRounds=protocol.get('winning_rounds'),losingRounds=protocol.get('losing_rounds'))))
            raise AssertionError('工作台操作超出测试范围 '+str(action))
        driver.call=call
        deadline=time.monotonic()+75
        while time.monotonic()<deadline:
            await asyncio.sleep(.12)
            matches=[f for f in page.frames if urlsplit(f.url).path=='/'+gid+'/index.html']
            if not matches:continue
            frame=matches[-1]
            probe=await frame.evaluate(PROBE,PROBE_ARGS)
            controls=probe.get('controls') or {}; panels=probe.get('panels') or {}
            done=await resume_welcome(frame,probe,entered)
            if done:
                entered.add(done)
                continue
            if probe.get('pgNotice'):
                await dismiss_pg_notice(frame)
                continue
            if probe.get('blocking') and not panels:
                await driver.dismiss_dialog(frame)
            for kind in ('rules','paytable'):
                if kind in panels and panels[kind].get('ready') and kind in cap.panel_evidence:
                    checked.add(kind)
            now=time.monotonic()
            if checked=={'rules','paytable'} and not panels and not probe.get('wallet') and controls.get('spin',{}).get('enabled'):
                if baseline is None:
                    baseline=len(fixture.ledger)
                if len(fixture.ledger)>baseline:break
            if mode=='automatic':
                # 固定复现先菜单后下注。两页沿用工作台正式收尾路径的定位和原生输入，
                # 下注沿用正式 step（含认领）。排队和动态预算另有工作台整体验收。
                if checked!={'rules','paytable'} or panels:
                    run=await call(card,'read')
                    await driver.collect_panels(card,state,run,now)
                elif (probe.get('wallet') or not controls.get('spin',{}).get('enabled')) and controls.get('close',{}).get('enabled'):
                    await native_control(frame,'close')
                elif baseline is not None and len(fixture.ledger)==baseline:
                    await driver.step(card,state)
            elif not probe.get('busy') and (not last_action or now-action_at>.75):
                missing=[k for k in ('rules','paytable') if k not in checked]
                if panels:
                    action='closePanel' if all(k in checked for k in panels) else ''
                elif not missing:
                    action='close' if controls.get('close',{}).get('enabled') and not controls.get('spin',{}).get('enabled') else 'spin'
                else:
                    action=missing[0] if controls.get(missing[0],{}).get('enabled') else 'menu'
                if action and controls.get(action,{}).get('enabled') and (action!='spin' or baseline is not None and len(fixture.ledger)==baseline):
                    if await native_control(frame,action):
                        last_action,action_at=action,now
        state_facts=dict(game=gid,mode=mode,body=sorted(checked),observed=sorted(cap.panel_evidence),
                         spin=len(fixture.ledger),baseline=baseline,controls=sorted(controls),panels=list(panels),
                         missingResources=[k[1] for k in fixture.missing if re.fullmatch(r'[a-zA-Z0-9_./-]{1,150}',k[1])][:8])
        if baseline is None or len(fixture.ledger)<=baseline or checked!={'rules','paytable'}:
            raise AssertionError(json.dumps(state_facts,ensure_ascii=False))
        _,before,bet,win,after=fixture.ledger[baseline]
        assert bet>0 and before-bet+win==after
        await manager.finish(wid)
        manifest=next(Path(folder).glob('PG-*/manifest.json'))
        archive=json.loads(manifest.read_bytes())
        session=archive['fp_archive']['sessions'][batch]
        evidence=session['panel_evidence']
        assert session['fp_window_id']==wid and {e['kind'] for e in evidence}==checked
        assert all(e['window_id']==wid and e['batch_id']==batch and e['game_id']=='tes-'+gid and len(e['content_sha256'])==64 for e in evidence)
        # 从落盘的原版网络请求对应响应重新核对 SID 和钱包，包括扣注后的中间余额。
        identifier=str(10000+baseline+1)
        replies=[]
        for row in archive['rows']:
            if (row['fp_batch_id']!=batch or row['method']!='POST' or row['status']!=200
                    or not urlsplit(row['url']).path.lower().endswith('/spin')):
                continue
            saved=_entry_row(row,False,manifest.parent,Counter(),set())
            si=json.loads(saved['read']())['dt']['si']
            if si['sid']==si['psid']==identifier:
                replies.append(tuple(Decimal(str(si[k])) for k in ('blb','tb','blab','tw','bl')))
        assert replies==[(before,bet,before-bet,win,after)],'返场回执未与本次隔离钱包结算逐项对齐'
        if mode=='automatic':
            assert baseline in claims,'返场下注未通过正常 Spin 认领入口'
        print(json.dumps(dict(game=gid,mode=mode,closedPanels=True,archived=sorted(checked),
                              gameInfo=any(k.endswith('/GameInfo/Get') and n>0 for k,n in fixture.hits.items()),
                              confirmedSpin=len(fixture.ledger),postMenuWallet=dict(before=str(before),stake=str(bet),paid=str(win),after=str(after))),
                         ensure_ascii=False),flush=True)


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--games',nargs='+',default=['61','1','108','74'])
    parser.add_argument('--archive-root',type=Path,default=ROOT/'game/fp')
    parser.add_argument('--settlement-root',type=Path,help='可选的同版真实 Spin 归档父目录')
    parser.add_argument('--mode',choices=['manual','automatic','both'],default='both')
    args=parser.parse_args()
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(args=['--site-per-process','--disable-quic','--no-proxy-server',
            '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost','--enable-unsafe-swiftshader','--autoplay-policy=no-user-gesture-required'])
        shared=shared_sources({(ROOT/'game/fp').resolve(),args.archive_root.resolve()})
        try:
            failures=[]
            for gid in args.games:
                for mode in (['manual','automatic'] if args.mode=='both' else [args.mode]):
                    try:await run_one(browser,gid,mode,shared,args.archive_root,args.settlement_root or args.archive_root)
                    except AssertionError as exc:
                        failures.append((gid,mode))
                        print('未通过',gid,mode,str(exc),flush=True)
                    except PlaywrightError as exc:
                        failures.append((gid,mode))
                        print('浏览器操作未通过',gid,mode,type(exc).__name__,flush=True)
            if failures:raise SystemExit(1)
        finally:await browser.close()


if __name__=='__main__': asyncio.run(main())
