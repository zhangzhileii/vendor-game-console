"""用真实工作台、录制绑定与隔离的厂商页验证超时、迟到回执和归档。"""
import asyncio
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from playwright.async_api import async_playwright, expect

from automatic_spin import CLIENT
import fp_workspace_capture
from managed_fixture import enqueue_batch, select_spin_mode, wait_for_capture_complete, with_live_recorder
from fp_game_library import game_rows
from fp_workspace_browser import attach_monitor, launch_browser
from fp_workspace_capture import attach_workspace


def playable_page():
    html = CLIENT.replace('LOAD_TIME','10').replace('REPORT_PROGRESS','false').replace('SPEED_MODE','on')
    return html.replace('CANVAS_CONTROL','false').replace('MISS_AT','0').replace('REEL_DELAY','100')


async def paid_round(context, callback, player, round_id):
    data = dict(operator_token='test-merchant',secret_key='test-only-secret',game_id='108',
                player_name=player,bet_id=round_id,parent_bet_id=round_id,
                bet_amount=1,win_amount=0,transfer_amount=-1,updated_time=1800000000000)
    reply = await context.request.post(callback+'/api/v1/callbacks/fp/cashTransferInOut',data=data)
    try:
        assert reply.ok and (await reply.json())['code'] == 0
    finally:
        await reply.dispose()


async def verify(ui, callback):
    archive_root = Path(os.environ['FP_CAPTURE_ROOT'])
    assert archive_root.name.startswith('fp-spin-archives-')
    players, visits, spins = [], Counter(), Counter()
    roles = ('rejected', 'late', 'loading', 'no_retry')
    retry_window_open = asyncio.Event()
    save_attempts = []
    publish = fp_workspace_capture.publish_staged

    def save(root_dir, folder):
        save_attempts.append(folder.name)
        if len(save_attempts) == 1:
            raise OSError('模拟首次归档失败')
        return publish(root_dir, folder)

    async with async_playwright() as pw:
        browser = await launch_browser(pw, headless=True)
        context = await browser.new_context(service_workers='block')
        page = await context.new_page()

        async def route(req):
            url = urlsplit(req.request.url)
            if url.netloc == urlsplit(ui).netloc:
                return await req.continue_()
            if url.hostname != 'game.qa.invalid':
                return await req.abort()
            if url.path == '/play':
                player = parse_qs(url.query)['player'][0]
                if player not in players:
                    players.append(player)
                role = roles[players.index(player)]
                visits[role] += 1
                if role == 'late' and visits[role] == 2:
                    # 第一局在原会话刷新后才收到已签名的钱包回调。
                    await paid_round(context,callback,player,'late-1')
                if role == 'no_retry':
                    retry_window_open.set()
                if role in ('loading','no_retry'):
                    return await req.fulfill(content_type='text/html', body=f'<progress data-role="{role}" max="100" value="73"></progress>')
                return await req.fulfill(content_type='text/html',body=playable_page())
            if url.path.endswith('/spin'):
                player = parse_qs(url.query)['player'][0]
                role = roles[players.index(player)]
                spins[role] += 1
                if role == 'rejected':
                    return await req.fulfill(json={'dt':None,'err':{'cd':'1200','msg':'Internal server error'}})
                return await req.fulfill(json={'dt':{'si':{'tb':1}},'err':None})
            return await req.fulfill(status=200, body='ok')

        await context.route('**/*',route)
        capture = await attach_workspace(page,ui)
        monitor = await attach_monitor(page,ui)
        playable=monitor.spin_driver.playable
        async def observe_game(card,state):
            for frame in await monitor.spin_driver.game_frames(card):
                if await frame.locator('progress[data-role="loading"]').count():
                    # 子帧的一次画面读取一直没有返回。工作台、钱包和另外两个游戏继续真实运行。
                    await frame.evaluate('() => new Promise(() => {})')
            return await playable(card,state)
        monitor.spin_driver.playable=observe_game
        await page.add_init_script("""window.recoveryEvents=[];window.spinLabels=[];
          addEventListener('vendor-console:frame-signal',e=>{
            if(e.detail.kind==='spin-timeout-reload')recoveryEvents.push(e.detail)
          });addEventListener('vendor-console:spin-progress',e=>spinLabels.push(e.detail));""")
        async def save_setting(field,value):
            await page.locator(field).fill(value)
            async with page.expect_response(lambda r: urlsplit(r.url).path=='/api/worklist' and r.request.method=='POST'
                                            and r.request.post_data_json.get('action')=='watchdog'):
                await page.locator(field).press('Enter')
        try:
            with patch.object(fp_workspace_capture,'publish_staged',save):
                await page.goto(ui)
                await save_setting('#entry-seconds','6')
                await save_setting('#no-spin-seconds','6')
                await save_setting('#spin-retries','1')
                await page.reload()
                await expect(page.locator('#no-spin-seconds')).to_have_value('6')
                await expect(page.locator('#spin-retries')).to_have_value('1')
                await select_spin_mode(page,'fixed')
                await page.locator('#game').select_option('tes-108')
                await page.locator('#spin-target').fill('1')
                async with page.expect_response(lambda r:'/api/worklist' in r.url and r.request.method=='POST'):
                    await page.locator('#spin-target').press('Tab')
                await enqueue_batch(page,'tes-108',3)
                cards = page.locator('article.game-window')
                await expect(cards).to_have_count(3,timeout=12000)
                await expect(cards).to_have_count(2,timeout=55000)
                await expect(cards.filter(has_text='已保留窗口')).to_have_count(2,timeout=30000)
                assert visits == {'rejected':2,'late':2,'loading':2}, visits
                assert spins == {'rejected':1,'late':1}, spins
                events = await page.evaluate('recoveryEvents')
                histories = {}
                for event in events:
                    histories.setdefault((event['windowId'],event['batch']),[]).append(event)
                assert [[e['attempt'] for e in items] for items in histories.values()] == [[1],[1],[1]], histories
                assert any(e['reason']=='游戏画面持续未响应' for e in events), events
                assert all(len({e['frameToken'] for e in items}) == len(items) for items in histories.values())
                labels = await page.evaluate('spinLabels')
                assert len({d['windowId'] for d in labels if '已保留窗口' in d['label']})==2
                await save_setting('#spin-retries','0')
                await save_setting('#entry-seconds','2')
                await save_setting('#no-spin-seconds','2')
                await page.locator('#game').select_option('tes-123')
                await enqueue_batch(page,'tes-123',1)
                await asyncio.wait_for(retry_window_open.wait(),12)
                await expect(cards.filter(has_text='已保留窗口')).to_have_count(3,timeout=12000)
                assert visits['no_retry']==1 and not spins['no_retry']
                assert await page.evaluate('recoveryEvents.length')==len(events)
                saved=sum(row['session_count'] for row in game_rows(archive_root))
                assert saved==1 and len(capture.windows)==3
                print(json.dumps(dict(spins=spins,refreshes=len(events),zeroRetryVisits=visits['no_retry'],saved=saved)))
        finally:
            await monitor.close()
            await capture.close()
            await browser.close()


async def verify_rejected_round(ui, callback, declined=False):
    visits=requests=paid=0
    async with async_playwright() as pw:
        browser=await launch_browser(pw,headless=True)
        context=await browser.new_context(service_workers='block')
        page=await context.new_page()
        async def route(req):
            nonlocal visits,requests,paid
            url=urlsplit(req.request.url)
            if url.netloc==urlsplit(ui).netloc:
                return await req.continue_()
            if url.hostname!='game.qa.invalid':
                return await req.abort()
            if url.path=='/play':
                visits+=1
                info="<script>fetch('/game-api/buffalo-win/v2/GameInfo/Get',{method:'POST'})</script>"
                return await req.fulfill(content_type='text/html',body=playable_page()+info)
            if url.path.endswith('/GameInfo/Get'):
                sid='0' if visits==1 or declined else '11'
                data=dict(ls=dict(si=dict(sid=sid,nst=1)),bl=100 if visits==1 else 99,cc='USD')
                return await req.fulfill(json=dict(dt=data,err=None))
            if url.path.endswith('/spin'):
                requests+=1
                if requests==2:
                    if declined:
                        return await req.fulfill(json=dict(dt=None,err=dict(cd=3033,msg='Bet failed')))
                    return await req.fulfill(json=dict(dt=dict(si=dict(sid='12',st=1,nst=4,tb=1)),
                                                      err=dict(cd=1034,msg='Invalid request')))
                sid='11' if requests==1 else '13'
                await paid_round(context,callback,parse_qs(url.query)['player'][0],sid)
                paid+=1
                return await req.fulfill(json=dict(dt=dict(si=dict(sid=sid,st=1,nst=1,tb=1)),err=None))
            return await req.fulfill(body='ok')
        await context.route('**/*',route)
        capture=await attach_workspace(page,ui)
        monitor=await attach_monitor(page,ui)
        try:
            await page.goto(ui)
            await select_spin_mode(page,'fixed')
            await expect(page.locator('#spin-target')).to_be_enabled()
            await page.locator('#spin-target').fill('2')
            await page.locator('#spin-target').press('Tab')
            await page.wait_for_function("async()=> (await (await fetch('/api/worklist')).json()).spinTarget===2")
            await enqueue_batch(page,'tes-108',1)
            await expect(page.locator('article.game-window')).to_have_count(1,timeout=8000)
            await expect(page.locator('article.game-window')).to_have_count(0,timeout=50000)
            await wait_for_capture_complete(page,ui,'tes-108')
            print(json.dumps(dict(visits=visits,requests=requests,paid=paid)))
        finally:
            await monitor.close()
            await capture.close()
            await browser.close()


async def verify_setup_failure(ui, callback):
    initial = asyncio.Event()
    both_queued = asyncio.Event()
    retry_launch = asyncio.Event()
    release_retry = asyncio.Event()
    launches, spin_posts, failure_codes = [], [], []
    async with async_playwright() as pw:
        browser = await launch_browser(pw,headless=True)
        context = await browser.new_context(service_workers='block')
        page = await context.new_page()

        async def route(req):
            url = urlsplit(req.request.url)
            if url.netloc == urlsplit(ui).netloc:
                if url.path.endswith('/launch') and url.path.startswith('/api/windows/'):
                    game = req.request.post_data_json['gameId']
                    launches.append(game)
                    if game == 'tes-123':
                        # 在前一窗等签发结果期间把下一款排在后面；实际拒绝由本机 TES 夹具返回。
                        initial.set()
                        await asyncio.wait_for(both_queued.wait(),12)
                        if launches.count(game) == 2:
                            retry_launch.set()
                            await asyncio.wait_for(release_retry.wait(),12)
                        result = await req.fetch()
                        failure_codes.append((result.status,(await result.json())['code']))
                        return await req.fulfill(response=result)
                return await req.continue_()
            if url.hostname != 'game.qa.invalid':
                return await req.abort()
            if url.path == '/play':
                return await req.fulfill(content_type='text/html',body=playable_page())
            if url.path.endswith('/spin'):
                player = parse_qs(url.query)['player'][0]
                spin_posts.append(player)
                await paid_round(context,callback,player,'next-1')
                return await req.fulfill(json={'dt':{'si':{'tb':1}},'err':None})
            return await req.fulfill(status=200,body='ok')

        await context.route('**/*',route)
        capture = await attach_workspace(page,ui)
        monitor = await attach_monitor(page,ui)
        try:
            await page.goto(ui)
            limit = page.locator('#max-windows')
            await expect(limit).to_have_text('10')
            await select_spin_mode(page,'fixed')
            for value in range(9,0,-1):
                await page.locator('#max-minus').click()
                await expect(limit).to_have_text(str(value))
            await page.locator('#spin-target').fill('1')
            async with page.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST'):
                await page.locator('#spin-target').press('Tab')
            await page.locator('#game').select_option('tes-123')
            await page.locator('#enqueue').click()
            await asyncio.wait_for(initial.wait(),12)
            cards = page.locator('article.game-window')
            await expect(cards).to_have_count(1)
            await expect(cards.first).to_have_attribute('data-game-id','tes-123')
            await page.locator('#game').select_option('tes-108')
            await page.locator('#enqueue').click()
            await expect(page.locator('#next-batch')).to_contain_text('模拟游戏')
            await expect(cards).to_have_count(1)
            both_queued.set()
            await expect(page.locator('#queue-list [data-game-id="tes-123"] .queue-state')).to_have_text('失败',timeout=12000)
            await expect(page.locator('article[data-game-id="tes-108"]')).to_be_visible(timeout=15000)
            await expect(cards).to_have_count(0,timeout=20000)
            book = await wait_for_capture_complete(page,ui,'tes-108')
            blocked = [(row['gameId'],row['phase'],row['confirmed'],row['target']) for row in book['queue']['blocked']]
            assert blocked == [('tes-123','failed',0,1)], blocked
            assert not book['queue']['active'] and not book['queue']['pending'] and book['maxWindows'] == 1
            assert book['games']['tes-123']['openCount'] == 0 and not book['games']['tes-108']['canComplete']
            assert failure_codes == [(422,'TES_REJECTED')] and launches == ['tes-123','tes-108']
            original = book['queue']['blocked'][0]
            row = page.locator('#queue-list [data-batch-id="'+original['id']+'"]')
            await expect(row.locator('.condition-summary')).to_contain_text('API 白名单校验失败')
            panel = page.locator('#condition-panel')
            await expect(panel).to_be_hidden()
            await row.get_by_role('button',name='需满足条件',exact=True).hover()
            await expect(panel.locator('.condition-issue').first).to_have_text(original['failureDetail'])
            await page.keyboard.press('Escape')
            await row.get_by_role('button',name='优先重试',exact=False).click()
            await asyncio.wait_for(retry_launch.wait(),12)
            await expect(row.get_by_role('button',name='开窗中',exact=False)).to_be_disabled()
            release_retry.set()
            await expect(row.get_by_role('button',name='优先重试',exact=False)).to_be_enabled(timeout=12000)
            assert len(failure_codes)==2 and len(spin_posts)==1 and not capture.windows
            archives = game_rows(Path(os.environ['FP_CAPTURE_ROOT']))
            assert len(archives)==1 and archives[0]['game_id']=='tes-108' and archives[0]['session_count']==1
            print(json.dumps(dict(failed=1,archived=1,confirmed=1)))
        finally:
            both_queued.set()
            release_retry.set()
            await monitor.close()
            await capture.close()
            await browser.close()


def fixture_step(number,opening=False):
    stake=0 if opening else 1
    before=100 if opening else 101-number
    return dict(sid=str(number),psid=str(number),st=1,nst=1,cs=1,ml=1,rl=[2,1,2],
                blb=before,tb=stake,tw=0,blab=before-stake,bl=before-stake)


async def fixture_pg_response(req,path):
    """提供可核对的 PG 入口、初始化与结构化原件，页面保留无菜单的测试条件。"""
    if path=='/108/index.html':
        return await req.fulfill(content_type='text/html',body='<canvas width="32" height="32"></canvas><button disabled>Spin</button><script src="/108/assets/main/index.f1d47.js"></script>')
    if path=='/108/assets/main/index.f1d47.js':
        return await req.fulfill(content_type='text/javascript',body="""(async()=>{
          await fetch('/web-api/auth/session/v2/verifyOperatorPlayerSession',{method:'POST'});
          await fetch('/game-api/fixture/v2/GameInfo/Get',{method:'POST'});
          await Promise.all([fetch('/108/rules.json'),fetch('/108/pay.json')]);
          const spin=document.querySelector('button');
          spin.onclick=e=>{if(e.isTrusted)fetch('/game-api/fixture/v2/Spin'+location.search,{method:'POST'})};
          spin.disabled=false;
        })();""")
    if path.endswith('/verifyOperatorPlayerSession'):
        return await req.fulfill(json=dict(err=None,dt=dict(gm=[dict(gid=108,st=1)],geu='game-api/fixture/')))
    if path.endswith('/GameInfo/Get'):
        return await req.fulfill(json=dict(err=None,dt=dict(cs=[1],ml=[1],ls=dict(si=fixture_step(1,True)),cc='USD')))
    if path=='/108/rules.json':
        return await req.fulfill(json={'GameRules':{'features':'Three symbols win on a payline.'}})
    if path=='/108/pay.json':
        return await req.fulfill(json={'data':[{'segment_content':[{'id':'symbol_payout_table','content':[{'value':{'table':[{'3':5}]}}]}]}]})
    return await req.abort()


async def start_fixture_pg(req):
    return await req.fulfill(content_type='text/html',body="<script>location.replace('/108/index.html'+location.search)</script>")


async def verify_evidence_routing(ui,callback):
    """首次入场缺初始盘面，补录同一钱包后遇到新字段，全程不应发起投注。"""
    entries,spins=[],[]
    async with async_playwright() as pw:
        browser=await launch_browser(pw,headless=True)
        context=await browser.new_context(service_workers='block')
        page=await context.new_page()
        async def route(req):
            url=urlsplit(req.request.url)
            if url.netloc==urlsplit(ui).netloc:
                return await req.continue_()
            if url.hostname!='game.qa.invalid':
                return await req.abort()
            if url.path=='/play':
                entries.append(parse_qs(url.query)['player'][0])
                return await start_fixture_pg(req)
            if url.path.endswith('/GameInfo/Get'):
                opening=fixture_step(1,True)
                if len(entries)==1:
                    opening['st']=4
                else:
                    opening['nmk']=1
                return await req.fulfill(json={'err':None,'dt':{'cs':[1],'ml':[1],'ls':{'si':opening},'cc':'USD'}})
            if url.path.endswith('/Spin'):
                spins.append(url.path)
                return await req.abort()
            return await fixture_pg_response(req,url.path)
        await context.route('**/*',route)
        capture=await attach_workspace(page,ui)
        monitor=await attach_monitor(page,ui)
        try:
            await page.goto(ui)
            await select_spin_mode(page,'dynamic')
            for field,value,action in [('#no-spin-seconds','2','watchdog'),('#spin-target','2000','spinTarget')]:
                await page.locator(field).fill(value)
                async with page.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST' and
                                                r.request.post_data_json.get('action')==action):
                    await page.locator(field).press('Tab')
            await page.locator('#game').select_option('tes-108')
            await enqueue_batch(page,'tes-108',1)
            cards=page.locator('article.game-window')
            await expect(cards).to_have_count(1)
            row=page.locator('#queue-list [data-game-id="tes-108"]')
            await expect(cards.first).to_contain_text('nmk',timeout=50000)
            assert len(capture.windows)==1 and len(entries)==2 and not spins
            await cards.first.locator('.window-close').click()
            await expect(cards).to_have_count(0)
            closed = page.locator('#latest-closed-windows [data-game-id="tes-108"]')
            await expect(closed).to_contain_text('待适配')
            await expect(closed.locator('.window-result-reason')).to_contain_text('nmk')
            await expect(closed).to_contain_text('本窗新增 0 次 Spin')
            await expect(closed).to_contain_text('原件已归档')
            await page.locator('#queue-filter').select_option('pending')
            await expect(row).to_have_count(0)
            await expect(closed).to_be_visible()
            await page.reload()
            await expect(closed.locator('.window-result-reason')).to_contain_text('nmk')
            saved=game_rows(Path(os.environ['FP_CAPTURE_ROOT']))
            assert len(saved)==1 and saved[0]['file_count']>0
            assert len(entries)==2 and entries[0]==entries[1] and not spins
        finally:
            await monitor.close()
            await capture.close()
            await browser.close()


async def verify_dynamic_limit(ui,callback,delayed=False,gateway_only=False,late21=False):
    """真实钱包和录制器走同一窗口，验证限额不会因缺菜单继续下注。"""
    spins=[]
    visits=0
    awaiting=asyncio.Event()
    async with async_playwright() as pw:
        browser=await launch_browser(pw,headless=True)
        context=await browser.new_context(service_workers='block')
        page=await context.new_page()
        async def route(req):
            nonlocal visits
            url=urlsplit(req.request.url)
            if url.netloc==urlsplit(ui).netloc:
                return await req.continue_()
            if url.hostname!='game.qa.invalid':
                return await req.abort()
            if url.path=='/play':
                visits+=1
                if gateway_only:
                    return await req.fulfill(content_type='text/html',body='<script>location.replace("/entry.html")</script>')
                if delayed and visits<=2:
                    return await req.fulfill(content_type='text/html',body='<progress value="50" max="100"></progress>')
                return await start_fixture_pg(req)
            if gateway_only and url.path=='/entry.html':
                return await req.fulfill(content_type='text/html',body='<!doctype html><title>Launch</title>')
            if url.path.endswith('/Spin'):
                player=parse_qs(url.query)['player'][0]
                spins.append(player)
                if (delayed or late21) and len(spins)==1:
                    awaiting.set()
                else:
                    await paid_round(context,callback,player,'dynamic-limit-'+str(len(spins)))
                return await req.fulfill(json=dict(dt=dict(si=fixture_step(len(spins)+1)),err=None))
            return await fixture_pg_response(req,url.path)
        await context.route('**/*',route)
        capture=await attach_workspace(page,ui)
        monitor=await attach_monitor(page,ui)
        try:
            await page.goto(ui)
            await select_spin_mode(page,'dynamic')
            target=2 if delayed else 1
            settings=[('#entry-seconds','2' if delayed else '5','watchdog'),('#no-spin-seconds','20' if late21 else '2' if delayed else '5','watchdog'),('#spin-target',str(target),'spinTarget')]
            if delayed:
                # 前两次厂商中转都停在 50%，第二次恢复才返回真实游戏入口。
                settings.append(('#spin-retries','2','watchdog'))
            elif gateway_only:
                settings.append(('#spin-retries','1','watchdog'))
            for field,value,action in settings:
                if await page.locator(field).input_value()==value:
                    continue
                await page.locator(field).fill(value)
                async with page.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST' and
                                                r.request.post_data_json.get('action')==action):
                    await page.locator(field).press('Tab')
            await page.locator('#game').select_option('tes-108')
            await enqueue_batch(page,'tes-108',1)
            cards=page.locator('article.game-window')
            await expect(cards).to_have_count(1)
            if gateway_only:
                await expect(cards.first).to_contain_text('厂商中转页未打开原游戏入口',timeout=35000)
                assert visits==2 and not spins and len(capture.windows)==1
                print(json.dumps(dict(visits=visits,spins=0,retained=1)))
                return
            if late21:
                await asyncio.wait_for(awaiting.wait(),30)
                await asyncio.sleep(21)
                assert len(spins)==1
                await paid_round(context,callback,spins[0],'late-at-21s')
                await page.wait_for_function("async()=> (await (await fetch('/api/worklist')).json()).games['tes-108'].spinCount===1",timeout=10000)
                assert len(spins)==1
                print(json.dumps(dict(requests=1,confirmed=1)))
                return
            if delayed:
                wid=await cards.first.get_attribute('data-window-id')
                await asyncio.wait_for(awaiting.wait(),42)
                assert visits>=3
                # 入场后的迟到扣注仍按一次恢复的预算，超过预算也须核对原钱包。
                await page.locator('#spin-retries').fill('1')
                async with page.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST' and
                                                r.request.post_data_json.get('action')=='watchdog'):
                    await page.locator('#spin-retries').press('Tab')
                row=page.locator('#queue-list [data-game-id="tes-108"]')
                await expect(cards.first).to_contain_text('待对账',timeout=22000)
                assert len(spins)==1 and len(capture.windows)==1
                await paid_round(context,callback,spins[0],'delayed-original')
                await page.wait_for_function("async()=> (await (await fetch('/api/worklist')).json()).games['tes-108'].spinCount>=1",timeout=10000)
                print(json.dumps(dict(retained=1,lateConfirmed=1)))
                return
            await expect(cards).to_have_count(0,timeout=20000)
            row=page.locator('#queue-list [data-game-id="tes-108"]')
            await expect(row.locator('.queue-state')).to_have_text('失败',timeout=12000)
            reply=await page.request.get(ui+'/api/worklist')
            try:
                book=await reply.json()
            finally:
                await reply.dispose()
            blocked=book['queue']['blocked']
            assert len(blocked)==1 and blocked[0]['spinMode']=='dynamic'
            assert blocked[0]['confirmed']==blocked[0]['target']==target and '上限' in blocked[0]['failureDetail']
            assert not book['queue']['active'] and not book['games']['tes-108']['canComplete']
            assert book['games']['tes-108']['openCount']==0
            archives=game_rows(Path(os.environ['FP_CAPTURE_ROOT']))
            assert len(archives)==1 and archives[0]['session_count']==1 and archives[0]['file_count']>0
            assert len(spins)==target and len(set(spins))==1 and not capture.windows
            print(json.dumps(dict(spins=len(spins),archived=1,failed=1)))
        finally:
            await monitor.close()
            await capture.close()
            await browser.close()


async def verify_pp_mobile(ui,callback):
    visits=[]
    paid=asyncio.Event()
    layouts=Counter()
    repaired=False
    async with async_playwright() as pw:
        browser=await launch_browser(pw,headless=True)
        context=await browser.new_context(service_workers='block')
        page=await context.new_page()
        async def route(req):
            url=urlsplit(req.request.url)
            if url.netloc==urlsplit(ui).netloc:
                return await req.continue_()
            if url.hostname!='game.qa.invalid':
                return await req.abort()
            if url.path.endswith('html5Game.do'):
                visits.append(parse_qs(url.query)['player'][0])
                return await req.fulfill(content_type='text/html',body="""<script>
                  function load(){let s=document.createElement('script');
                  s.src='/gs2c/common/v2/games-html5/games/vs/demo/'+(/Mobile/.test(navigator.userAgent)?'mobile':'desktop')+'/bootstrap.js';
                  s.onerror=()=>setTimeout(load,65);document.head.appendChild(s)}load()</script>""")
            if url.path.endswith('/bootstrap.js'):
                layout=url.path.split('/')[-2]
                layouts[layout]+=1
                if layout!='mobile' or not repaired:
                    return await req.fulfill(status=404)
                return await req.fulfill(content_type='text/javascript',body="""let b=document.createElement('button');
                    b.textContent='Spin';document.body.appendChild(b);
                    b.onclick=e=>{if(e.isTrusted)fetch('/game-api/fixture/v2/Spin',{method:'POST'})};""")
            if url.path.endswith('/Spin'):
                await paid_round(context,callback,visits[-1],'pp-mobile-one')
                paid.set()
            return await req.fulfill(json={'dt':{},'err':None})
        await context.route('**/*',route)
        capture=await attach_workspace(page,ui)
        monitor=await attach_monitor(page,ui)
        try:
            await page.goto(ui)
            await select_spin_mode(page,'fixed')
            for field,value,action in [('#spin-target','1','spinTarget'),('#no-spin-seconds','3','watchdog')]:
                await page.locator(field).fill(value)
                async with page.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST' and r.request.post_data_json.get('action')==action):
                    await page.locator(field).press('Tab')
            await page.locator('#game').select_option('tes-108')
            await enqueue_batch(page,'tes-108',1)
            card=page.locator('article.game-window')
            retry=card.get_by_role('button',name='重试移动版')
            await expect(retry).to_be_visible(timeout=12000)
            await expect(card.locator('iframe')).to_have_count(0)
            assert len(visits)==2 and layouts['desktop']>=3 and layouts['mobile']>=3
            await asyncio.sleep(4)
            assert len(visits)==2 and 'Mobile' not in await page.evaluate('navigator.userAgent')
            repaired=True
            await retry.click()
            await asyncio.wait_for(paid.wait(),20)
            if await card.count() and await card.locator('.window-close').is_enabled():
                await card.locator('.window-close').click()
            await expect(card).to_have_count(0,timeout=20000)
            assert len(visits)==3 and len(set(visits))==1
        finally:
            await monitor.close()
            await capture.close()
            await browser.close()


async def verify_load_queue(ui,callback):
    """在途调大、调小首屏名额，慢窗继续，所有原窗最终各结算一次。"""
    visits=[]
    settled=set()
    unblock=asyncio.Event()
    release_extra=asyncio.Event()
    first_pair=asyncio.Event()
    four_loading=asyncio.Event()
    eight_paid=asyncio.Event()
    all_paid=asyncio.Event()
    async with async_playwright() as pw:
        browser=await launch_browser(pw,headless=True)
        context=await browser.new_context(service_workers='block')
        page=await context.new_page()
        async def route(req):
            url=urlsplit(req.request.url)
            if url.netloc==urlsplit(ui).netloc:
                return await req.continue_()
            if url.hostname!='game.qa.invalid':
                return await req.abort()
            if url.path=='/play':
                player=parse_qs(url.query)['player'][0]
                visits.append(player)
                if len(visits)==2:
                    first_pair.set()
                if len(visits)==4:
                    four_loading.set()
                if len(visits)<=2:
                    await unblock.wait()
                elif len(visits)<=4:
                    await release_extra.wait()
                return await start_fixture_pg(req)
            if url.path.endswith('/Spin'):
                player=parse_qs(url.query)['player'][0]
                await paid_round(context,callback,player,player+'-1')
                settled.add(player)
                if len(settled)>=8:
                    eight_paid.set()
                if len(settled)==10:
                    all_paid.set()
                return await req.fulfill(json=dict(dt=dict(si=fixture_step(2)),err=None))
            return await fixture_pg_response(req,url.path)
        await context.route('**/*',route)
        capture=await attach_workspace(page,ui)
        monitor=await attach_monitor(page,ui)
        async def set_load_limit(tab, number):
            field=tab.get_by_label('同时加载窗口',exact=True)
            await field.fill(str(number))
            async with tab.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST'
                                           and r.request.post_data_json.get('action')=='loadConcurrency') as updated:
                await field.press('Tab')
            assert (await (await updated.value).json())['loadConcurrency']==number
        try:
            await page.goto(ui)
            await select_spin_mode(page,'dynamic')
            await expect(page.locator('#load-concurrency')).to_have_value('4')
            await set_load_limit(page,2)
            for field,value,action in [('#spin-target','1','spinTarget'),('#no-spin-seconds','300','watchdog')]:
                await page.locator(field).fill(value)
                async with page.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST' and r.request.post_data_json.get('action')==action):
                    await page.locator(field).press('Tab')
            await enqueue_batch(page,'tes-108',10)
            cards=page.locator('article.game-window')
            await expect(cards).to_have_count(10)
            await expect(page.get_by_text('等待前面的游戏加载',exact=True).filter(visible=True).first).to_be_visible()
            await asyncio.wait_for(first_pair.wait(),8)
            assert len(visits)==2
            settings=await browser.new_page()
            await settings.goto(ui)
            await expect(settings.locator('#load-concurrency')).to_have_value('2')
            await set_load_limit(settings,4)
            await asyncio.wait_for(four_loading.wait(),12)
            await set_load_limit(page,2)
            await expect(page.locator('#load-activity')).to_contain_text('首屏加载 4 / 2')
            assert len(visits)==4
            release_extra.set()
            await settings.reload()
            await expect(settings.locator('#load-concurrency')).to_have_value('2')
            await settings.close()
            await asyncio.wait_for(eight_paid.wait(),70)
            assert len(visits)==10 and not settled.intersection(visits[:2]),(Counter(visits),settled)
            unblock.set()
            # 前两窗的导航放行后仍须等待实际结算，避免把 300 秒入场等待中途改为 5 秒。
            await asyncio.wait_for(all_paid.wait(),20)
            await page.locator('#no-spin-seconds').fill('5')
            async with page.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST' and r.request.post_data_json.get('action')=='watchdog'):
                await page.locator('#no-spin-seconds').press('Tab')
            await expect(cards).to_have_count(0,timeout=25000)
            assert len(set(visits))==len(visits)==len(settled)==10,(Counter(visits),settled)
            print(json.dumps(dict(early=8,finished=len(settled))))
        finally:
            unblock.set()
            release_extra.set()
            await monitor.close()
            await capture.close()
            await browser.close()


if __name__ == '__main__':
    scenarios = {'--setup-failure':verify_setup_failure,'--dynamic-limit':verify_dynamic_limit,'--rejected-round':verify_rejected_round,
                 '--evidence-routing':verify_evidence_routing,
                 '--late21':lambda ui,cb:verify_dynamic_limit(ui,cb,late21=True),
                 '--gateway-only':lambda ui,cb:verify_dynamic_limit(ui,cb,gateway_only=True),
                 '--load-queue':verify_load_queue,'--pp-mobile':verify_pp_mobile,'--retained':lambda ui,cb:verify_dynamic_limit(ui,cb,delayed=True),
                 '--declined':lambda ui,cb:verify_rejected_round(ui,cb,declined=True)}
    scenario = scenarios[sys.argv[3]] if len(sys.argv)>3 else verify
    asyncio.run(with_live_recorder(scenario(*sys.argv[1:3])))
