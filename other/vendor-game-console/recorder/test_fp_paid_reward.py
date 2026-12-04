"""原队列三款的零投注奖励续步，既不计为下注，也不能无限占窗。"""
import hashlib
import json
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from playwright.async_api import async_playwright
from fp_game_paths import named_archive
from fp_paid_reward import GAME_ROUTES, RewardActivity, advance, bonus_route
from fp_spin_driver import PgTraffic, SpinDriver, WindowState
from fp_workspace_browser import WindowMonitor


def response_step(sid, parent, st, nst, before, bet, win):
    return dict(sid=str(sid),psid=str(parent),st=st,nst=nst,blb=before,tb=bet,tw=win,
                blab=before-bet,bl=before-bet+win,bns={'s':1})


class PaidRewardTests(IsolatedAsyncioTestCase):
    async def test_final_close_rechecks_the_living_recorder_after_the_timeout_command(self):
        from unittest.mock import Mock
        close=SimpleNamespace(evaluate=AsyncMock())
        driver=SpinDriver(SimpleNamespace(locator=Mock(return_value=close)),'local',None)
        driver.display=AsyncMock();driver.call=AsyncMock(return_value={'phase':'ready'})
        card=dict(id='1'*32,batch='2'*32,phase='ready')
        state=WindowState(since=0)
        run=dict(phase='failed',reason='reward_timeout',rewardTimeoutRevision=5,confirmed=9,target=10)
        cap=SimpleNamespace(reward_activity=SimpleNamespace(revision=6))
        with patch('fp_spin_driver.window_capture',return_value=cap), patch('fp_spin_driver.actions.reserve',return_value=True):
            await driver.close_saved(card,state,run,10)
            driver.call.assert_awaited_once_with(card,'reward_recheck',batch=card['batch'])
            close.evaluate.assert_not_awaited()
            await driver.close_saved(card,state,{**run,'rewardTimeoutRevision':6},20)
            close.evaluate.assert_not_awaited()
            await driver.close_saved(card,state,{**run,'rewardTimeoutRevision':6,'confirmed':10},30)
            close.evaluate.assert_awaited_once()

    async def test_blocked_bns_with_visible_reward_only_releases_one_native_input_per_step(self):
        origin='http://127.0.0.1:18180'
        host='https://reward.fixture'
        card=dict(gameId='tes-26',id='1'*32,token='2'*32,batch='3'*32,phase='ready',tab='4'*32)
        run=dict(phase='ready',target=1000,confirmed=7,entered=True,conditions={'activeProtocol':{'blocked':True}})
        game_route=GAME_ROUTES[card['gameId']]
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(args=['--site-per-process'])
            try:
                page=await browser.new_page()
                async def serve(r):
                    if r.request.method=='POST':
                        si=response_step(10,10,1,3,10,1,0) if r.request.url.endswith('/Spin') else response_step(11,10,3,3,9,0,1)
                        return await r.fulfill(json={'dt':{'si':si},'err':None})
                    if r.request.url.startswith(origin):
                        return await r.fulfill(content_type='text/html',body=f'''<article data-window-id="{card['id']}" data-capture-batch="{card['batch']}">
                            <span class=window-state data-state=ready></span><button class=window-close>关闭</button>
                            <iframe data-frame-token="{card['token']}" src="{host}/game" width=500 height=400></iframe></article>''')
                    await r.fulfill(content_type='text/html',body='''<section role=dialog><p>8 free spins remaining</p><button>Continue</button>
                        <button id=buy>Buy bonus</button></section><script>window.clicks=[];document.onclick=e=>clicks.push([e.target.innerText,e.isTrusted])</script>''')
                await page.route('**/*',serve)
                monitor=WindowMonitor(page,origin)
                page.on('request',monitor.requested);page.on('response',monitor.response)
                page.on('framenavigated',monitor.navigated)
                await page.goto(origin);await page.frame_locator('iframe').get_by_text('Continue').wait_for()
                frame=page.frames[-1];driver=monitor.spin_driver
                driver.call=AsyncMock(return_value=run);driver.click_once=AsyncMock()
                state=WindowState(since=0,load_token=card['token'])
                async def request_and_wait(path,sid):
                    await frame.evaluate("url=>fetch(url,{method:'POST'}).then(r=>r.text())",game_route+path)
                    for _ in range(50):
                        traffic=driver.pg_traffic.get(frame)
                        if traffic and traffic.bonus and traffic.bonus.sid==sid:return traffic
                        await asyncio.sleep(.02)
                    self.fail('本窗回包未被核实')
                async def poll():
                    state.bonus_probe_at=0
                    await driver.step(card,state)
                    return await frame.evaluate('clicks')
                t=await request_and_wait('/Spin','10')
                self.assertEqual(await poll(),[])
                await frame.locator('#buy').evaluate("b=>b.remove()")
                self.assertEqual(await poll(),[['Continue',True]])
                self.assertEqual(await poll(),[['Continue',True]])
                await request_and_wait('/Spin/Bonus','11')
                self.assertEqual(await poll(),[['Continue',True],['Continue',True]])
                self.assertEqual(t.spins,1);driver.click_once.assert_not_awaited()
                await asyncio.gather(*monitor.tasks,return_exceptions=True)
            finally:
                await browser.close()

    def test_three_families_reject_other_routes_parents_sids_amounts_and_replays(self):
        for game,state,suffix in (('tes-18',32,'/Gesture/Select'),('tes-26',3,'/Spin/Bonus'),('tes-29',3,'/spin')):
            route=('https','fixture.test',GAME_ROUTES[game])
            self.assertEqual(bonus_route('https://fixture.test'+route[2]+suffix),route)
            self.assertIsNone(bonus_route('https://fixture.test'+route[2]+'/Other'))
            first=advance(None,response_step(10,10,1,state,100,2,0),route,'a')
            zero=response_step(11,10,state,state,98,0,3)
            for edit in (dict(psid='8'),dict(sid='9'),dict(st=1),dict(tb=2),dict(bl=9999),dict(bns=None)):
                self.assertEqual(advance(first,{**zero,**edit},route,'b'),first)
            self.assertEqual(advance(first,zero,('https','other.test',route[2]),'b'),first)
            second=advance(first,zero,route,'b')
            self.assertEqual(second.sid,'11')
            self.assertEqual(advance(second,zero,route,'new body but same step'),second)
            self.assertEqual(advance(second,response_step(12,10,state,99,101,0,0),route,'c'),second)
            self.assertIsNone(advance(second,response_step(12,10,state,1,101,0,0),route,'c'))
            self.assertIsNone(advance(None,zero,route,'b'))
            self.assertEqual(advance(None,zero,route,'b',restored=True),second)

    def test_exact_archived_responses_when_present(self):
        root=Path(__file__).resolve().parents[1]/'game'/'fp'
        samples=(
            ('tes-18','逆袭的小红帽','f0553f24cd3a44a6842a8d0b7fd02cfc',[307,432,433]),
            ('tes-26','摇钱树','fb7253d5f5f84d668d15a8f8e7f8726a',[299,300,301]),
            ('tes-29','鱼跃龙门','d9079ee2ce804e6c8a4cbb1916da78a2',[274,354,374]))
        if any(not (named_archive(root,'PG-'+name)/'manifest.json').is_file() for _,name,_,_ in samples):
            self.skipTest('本机未装这三款的记录；精简协议回归仍会独立运行')
        for gid,name,batch,numbers in samples:
            dr=named_archive(root,'PG-'+name)
            rows={r.get('fp_row_id'):r for r in json.loads((dr/'manifest.json').read_bytes())['rows']
                  if r.get('fp_batch_id')==batch}
            previous=None
            guard=RewardActivity(gid)
            for number in numbers:
                row=rows[number]; url=urlsplit(row['url'])
                raw=(dr/row['body']).read_bytes(); data=json.loads(raw)
                self.assertEqual(row['status'],200);self.assertIsNone(data['err'])
                si=(data['dt'].get('ls') or data['dt'])['si']
                route=(url.scheme,url.netloc.lower(),GAME_ROUTES[gid])
                old=previous
                previous=advance(previous,si,route,hashlib.sha256(raw).hexdigest())
                self.assertIsNotNone(previous)
                self.assertEqual(previous.sid,str(si['sid']))
                if number==374:self.assertEqual(previous,old)
                elif old:
                    self.assertEqual(bonus_route(row['url']),route)
                    self.assertEqual(si['tb'],0)
                    self.assertNotEqual(previous,old)
                revision=guard.revision
                guard.request(row,row['fp_rule_entry_row'])
                guard.request(row,row['fp_rule_entry_row'])
                sent=guard.revision
                guard.response(row,raw)
                guard.response(row,raw)
                self.assertEqual(guard.last_stamp,previous.stamp())
                self.assertEqual(guard.revision,sent+(0 if number==374 else 1))
                self.assertEqual(sent,revision+(1 if old and number!=374 else 0))

    async def test_late_side_reply_must_belong_to_live_frame_and_current_parent(self):
        driver=SpinDriver(None,'local',None)
        frame=type('Frame',(),{})()
        route=('https','fixture.test',GAME_ROUTES['tes-26'])
        traffic=PgTraffic(spins=7);driver.pg_traffic[frame]=traffic
        traffic.note_state(response_step(10,10,1,3,100,2,0),route,'paid')
        class Request: pass
        req=Request();req.frame=frame
        def answer(sid,parent,status=None):
            raw=json.dumps({'err':status,'dt':{'si':response_step(sid,parent,3,3,98,0,0)}}).encode()
            return SimpleNamespace(request=req,body=AsyncMock(return_value=raw))
        await driver.bonus_response(answer(11,9),traffic,7,route)
        await driver.bonus_response(answer(11,10,{'cd':'error'}),traffic,7,route)
        await driver.bonus_response(answer(11,10),traffic,6,route)
        self.assertEqual(traffic.bonus.sid,'10')
        await driver.bonus_response(answer(11,10),traffic,7,route)
        self.assertEqual((traffic.bonus.sid,traffic.spins),('11',7))
        driver.pg_traffic[frame]=PgTraffic()
        await driver.bonus_response(answer(12,10),traffic,7,route)
        self.assertEqual(traffic.bonus.sid,'11')

    async def test_bounded_reloads_survive_reentry_and_only_new_reward_steps_reset_idle(self):
        driver=SpinDriver(SimpleNamespace(evaluate=AsyncMock()),'local',None)
        frame=type('Frame',(),{'is_detached':lambda self:False})()
        card=dict(gameId='tes-29',id='1'*32,token='2'*32,batch='3'*32)
        route=('https','fixture.test',GAME_ROUTES[card['gameId']])
        run=dict(phase='ready',confirmed=8,conditions={'activeProtocol':{'entryRow':2,'lastSpinRow':354}})
        driver.current=AsyncMock(return_value=True);driver.display=AsyncMock()
        driver.call=AsyncMock(side_effect=lambda card,action,**kwargs: run if action=='read' else {'phase':'failed'})
        driver.close_saved=AsyncMock();driver.click_once=AsyncMock()
        state=WindowState(since=0,stall_seconds=10,receipt_seconds=10,max_reloads=2,spin_token=card['token'],spin_frame=frame)
        t=PgTraffic();driver.pg_traffic[frame]=t
        first=response_step(10,10,1,3,100,2,0)
        t.note_state(first,route,'trigger')
        run['conditions']['activeProtocol'].update(rewardActivity=1,rewardStepSha256=t.bonus.stamp())
        async def poll(n): self.assertTrue(await driver.follow_known_reward(card,state,run,n))
        with patch('fp_spin_driver.actions.available',return_value=True), patch('fp_spin_driver.actions.reserve',return_value=True), patch('fp_spin_driver.continue_reward',new_callable=AsyncMock) as control:
            await poll(1)
            control.assert_awaited_once()
            t.bonus_requested='10'
            await poll(10)
            self.assertEqual(state.bonus_deadline,20)
            await poll(19);await poll(20)
            self.assertEqual(state.bonus_reloads,1)
            t.note_state(response_step(11,10,3,3,98,0,3),route,'new')
            run['conditions']['activeProtocol'].update(rewardActivity=3,rewardStepSha256=t.bonus.stamp())
            await poll(26);self.assertEqual(state.bonus_reloads,0)
            await poll(36);self.assertEqual(state.bonus_reloads,1)
            card['token']='5'*32
            fresh=PgTraffic();driver.pg_traffic[frame]=fresh
            fresh.note_state(response_step(11,10,3,3,98,0,3),route,'restored',restored=True)
            driver.game_frames=AsyncMock(return_value=[frame])
            await poll(45);self.assertEqual(state.bonus_reloads,1)
            await poll(46);await poll(56)
            driver.call.assert_awaited_with(card,'reward_timeout',batch=card['batch'],phase='ready',expected=8,
                entry=2,row=354,retries=2,seconds=10,activity=3,step=t.bonus.stamp())
            driver.close_saved.assert_awaited_once()
            driver.click_once.assert_not_awaited()


    async def test_galactic_awaits_inflight_and_recovers_only_same_session_without_paid_input(self):
        gid='tes-86'
        route=('https','fixture.test',GAME_ROUTES[gid])
        card=dict(gameId=gid,id='1'*32,token='2'*32,batch='3'*32)
        page=SimpleNamespace(evaluate=AsyncMock())
        driver=SpinDriver(page,'fixture',None)
        driver.current=AsyncMock(return_value=True)
        run=dict(phase='ready',confirmed=10,conditions={'activeProtocol':{'entryRow':232,'lastSpinRow':267}})
        driver.call=AsyncMock(side_effect=lambda card,action,**kwargs: run if action=='read' else {'phase':'failed'})
        driver.close_saved=AsyncMock();driver.click_once=AsyncMock();driver.display=AsyncMock()
        class Frame:
            def is_detached(self):return False
        frame=Frame();t=PgTraffic()
        state=WindowState(since=0,stall_seconds=10,receipt_seconds=10,max_reloads=1,spin_token=card['token'],spin_frame=frame)
        driver.pg_traffic[frame]=t
        for sid,st,nst,blb,bet,win in [(10,1,4,100,2,2),(11,4,21,100,0,4),(12,21,22,104,0,5),(13,22,22,109,0,3)]:
            t.note_state(response_step(sid,10,st,nst,blb,bet,win),route,str(sid))
        original=t.bonus
        run['conditions']['activeProtocol'].update(rewardActivity=4,rewardStepSha256=original.stamp())
        async def poll(n):self.assertTrue(await driver.follow_known_reward(card,state,run,n))
        with patch('fp_spin_driver.actions.available',return_value=True), patch('fp_spin_driver.actions.reserve',return_value=True), patch('fp_spin_driver.continue_reward',new_callable=AsyncMock):
            await poll(0)
            run['phase']='awaiting';await poll(12);page.evaluate.assert_not_awaited()
            run['phase']='ready';t.pending.add(9);await poll(13);page.evaluate.assert_not_awaited()
            t.pending.clear();await poll(14)
            self.assertTrue(page.evaluate.await_args.args[1]['sameRewardSession'])
            await poll(25)
            driver.call.assert_awaited_with(card,'reward_timeout',batch=card['batch'],phase='ready',expected=10,entry=232,row=267,retries=1,seconds=10,activity=4,step=original.stamp())
            driver.close_saved.assert_awaited_once()
            driver.click_once.assert_not_awaited()

    async def test_reward_session_unlock_requires_the_current_parent_on_the_current_frame(self):
        route=('https','fixture.test',GAME_ROUTES['tes-86'])
        card=dict(gameId='tes-86',id='1'*32,token='2'*32,batch='3'*32,rewardSession='')
        page=SimpleNamespace(evaluate=AsyncMock())
        driver=SpinDriver(page,'fixture',None)
        driver.display=AsyncMock()
        run={'phase':'ready','confirmed':2}
        class Frame:
            def is_detached(self):return False
        frame=Frame()
        original=PgTraffic()
        driver.pg_traffic[frame]=original
        state=WindowState(since=0,spin_frame=frame,spin_token=card['token'])
        driver.game_frames=AsyncMock(return_value=[frame])
        original.note_state(response_step(10,10,1,4,100,2,2),route,'paid')
        with patch('fp_spin_driver.actions.available',return_value=False):
            self.assertTrue(await driver.follow_known_reward(card,state,run,1))
            signal=page.evaluate.await_args.args[1]
            self.assertEqual(signal['kind'],'reward-session-pending')
            card['rewardSession']=signal['rewardKey']
            new=PgTraffic()
            driver.pg_traffic[frame]=new
            card['token']='4'*32
            new.restored=(card['id'],card['token'],route,'18',100)
            page.evaluate.reset_mock()
            for si in (response_step(18,17,4,1,100,0,0),
                       {**response_step(18,10,4,1,100,0,0),'bl':110},
                       response_step(19,19,1,1,100,2,2)):
                new.note_state(si,route,'gameinfo',restored=True)
                self.assertTrue(await driver.follow_known_reward(card,state,run,2))
                page.evaluate.assert_not_awaited()
            new.note_state(response_step(18,10,4,1,100,0,0),route,'closed',restored=True)
            self.assertTrue(await driver.follow_known_reward(card,state,run,3))
            self.assertEqual(page.evaluate.await_args.args[1],{
                'kind':'reward-session-settled','rewardKey':card['rewardSession'],'windowId':card['id'],
                'batch':card['batch'],'frameToken':card['token']})
            card['rewardSession']=''
            self.assertFalse(await driver.follow_known_reward(card,state,run,4))
