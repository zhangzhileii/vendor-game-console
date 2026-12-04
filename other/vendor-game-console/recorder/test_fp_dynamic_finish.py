"""隔离 Chromium 与本地钱包回执夹具，核实动态模式的停止、保存和失败收尾。"""
import asyncio
import hashlib
import unittest
import json
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from playwright.async_api import async_playwright

import capture_runtime
from fp_spin_driver import POT_ROUTE, PendingInput, PgTraffic, SpinDriver, WindowState
from fp_workspace_browser import WindowMonitor


class DynamicFinish(unittest.IsolatedAsyncioTestCase):
    def test_late_request_during_control_check_prevents_second_press(self):
        driver=SpinDriver(None,'local',None)
        frame=AsyncMock()
        traffic=PgTraffic(spins=3)
        driver.pg_traffic[frame]=traffic
        watch=PendingInput(frame,'nav',traffic,3,3,4,4,'ticket',capture_boundary=('batch',0,0))
        card=dict(token='nav')
        with patch('fp_spin_driver.no_recorded_spin',return_value=True) as clear:
            self.assertTrue(driver.may_repeat_input(card,watch))
            clear.return_value=False
            self.assertFalse(driver.may_repeat_input(card,watch))
            clear.return_value=True
            self.assertFalse(driver.may_repeat_input(dict(token='other'),watch))
            traffic.pending.add('request')
            self.assertFalse(driver.may_repeat_input(card,watch))
            traffic.pending.clear()
            traffic.spins+=1
            self.assertFalse(driver.may_repeat_input(card,watch))
            traffic.spins-=1
            watch.response_seen=True
            self.assertFalse(driver.may_repeat_input(card,watch))
            watch.response_seen=False
            watch.retry_sent=True
            self.assertFalse(driver.may_repeat_input(card,watch))

    async def test_manual_below_cap_and_unsettled_never_request_window_close(self):
        driver=SpinDriver(None,'local',None)
        driver.display=AsyncMock()
        card=dict(id='1'*32,batch='2'*32,phase='ready')
        for target,confirmed,pending in [(0,0,None),(2,1,None),(2,2,'unsettled')]:
            run=dict(phase='failed',reason='game_stalled',confirmed=confirmed,target=target,pendingAttempt=pending)
            await driver.close_saved(card,WindowState(since=0),run,10)
            self.assertIn('保留窗口',driver.display.await_args.args[-1])


    async def test_supplement_requires_server_save_and_settlement(self):
        driver=SpinDriver(None,'local',None)
        driver.display=AsyncMock()
        card=dict(id='1'*32,batch='2'*32,phase='ready')
        for phase,pending,flag,expected in [('failed',None,True,False),('saving','inflight',True,False),
                                           ('saving',None,False,False),('saving',None,True,True)]:
            run=dict(phase=phase,spinMode='dynamic',confirmed=42,target=1000,pendingAttempt=pending,supplementReady=flag)
            state=WindowState(since=0)
            state.save_after=20
            await driver.close_saved(card,state,run,10)
            self.assertEqual('正在保存' in driver.display.await_args.args[-1],expected)

    async def test_terminal_gap_waits_for_wallet_and_raw_response_then_saves(self):
        for kind in ('needs_adapter','review'):
            with self.subTest(kind=kind):
                driver=SpinDriver(None,'local',None)
                card=dict(id='1'*32,token='2'*32,batch='3'*32)
                frame=type('Frame',(),{'is_detached':lambda self:False})()
                traffic=PgTraffic(spins=1,pending={1})
                driver.pg_traffic[frame]=traffic
                state=WindowState(since=0,spin_token=card['token'],spin_frame=frame)
                protocol={'entryRow':4,'roundOpen':False}
                run=dict(phase='awaiting',confirmed=0,entered=True,decision={'action':kind},conditions={'activeProtocol':protocol})
                driver.current=AsyncMock(return_value=True)
                driver.display=AsyncMock()
                driver.wait_for_round=AsyncMock()
                driver.click_once=AsyncMock()
                driver.call=AsyncMock(return_value={'phase':'failed','reason':kind})
                driver.close_saved=AsyncMock()
                with patch('fp_spin_driver.actions.reserve',return_value=True),patch('fp_spin_driver.continue_reward',new_callable=AsyncMock) as reward:
                    self.assertTrue(await driver.follow_gap(card,state,run,1))
                    driver.wait_for_round.assert_awaited_once()
                    run.update(phase='ready',confirmed=1)
                    self.assertTrue(await driver.follow_gap(card,state,run,500))
                    driver.call.assert_not_awaited()
                    traffic.pending.clear()
                    protocol['roundOpen']=True
                    self.assertTrue(await driver.follow_gap(card,state,run,1000))
                    reward.assert_awaited_once_with(driver,card,state,protocol)
                    driver.call.assert_not_awaited()
                    protocol['roundOpen']=False
                    self.assertTrue(await driver.follow_gap(card,state,run,1001))
                    driver.call.assert_awaited_once_with(card,'archive_gap',batch=card['batch'],entry=4,expected=1,kind=kind)
                    driver.close_saved.assert_awaited_once()
                    driver.click_once.assert_not_awaited()

    async def test_panel_recovery_expiry_archives_the_current_gap(self):
        driver=SpinDriver(None,'local',None)
        driver.current=AsyncMock(return_value=True)
        driver.call=AsyncMock(return_value={'phase':'failed','reason':'open_panels'})
        driver.close_saved=AsyncMock()
        card=dict(id='1'*32,token='2'*32,batch='3'*32)
        state=WindowState(since=0,stall_seconds=10)
        run=dict(phase='ready',confirmed=1,entered=True,decision={'action':'open_panels'},conditions={'activeProtocol':{'entryRow':4}})
        with patch('fp_spin_driver.actions.reserve',return_value=True):
            self.assertFalse(await driver.follow_gap(card,state,run,1))
            self.assertTrue(await driver.follow_gap(card,state,run,47))
        driver.call.assert_awaited_once_with(card,'archive_gap',batch=card['batch'],entry=4,expected=1,kind='open_panels')
        driver.close_saved.assert_awaited_once()

    async def test_entry_recovery_waits_for_distinct_files_and_only_reloads_once(self):
        driver=SpinDriver(None,'local',None)
        driver.current=AsyncMock(return_value=True)
        driver.call=AsyncMock(return_value={'phase':'loading'})
        card=dict(id='1'*32,token='2'*32,batch='3'*32)
        run=dict(phase='loading',confirmed=0,entered=False,decision={'action':'reload_entry'},
                 conditions={'activeProtocol':{'entryRow':2}})
        state=WindowState(since=0,stall_seconds=10)
        cap=SimpleNamespace(protocol=SimpleNamespace(navigation=2,entry_files=set()))
        with patch('fp_spin_driver.window_capture',return_value=cap),patch('fp_spin_driver.actions.reserve',return_value=True):
            for now in (1,9,17):
                cap.protocol.entry_files.add(('game.test',f'/106/assets/{now}.js'))
                self.assertFalse(await driver.follow_gap(card,state,run,now))
                self.assertFalse(await driver.recover_stall(card,state,run,now))
            self.assertFalse(await driver.follow_gap(card,state,run,25))
            driver.call.assert_not_awaited()
            self.assertTrue(await driver.follow_gap(card,state,run,28))
            driver.call.assert_awaited_once_with(card,'recover_evidence',batch=card['batch'],expected=0,entry=2,kind='reload_entry')
            driver.call.reset_mock()
            run.update(entryRetried=True,rewardEntryReceipt='4'*64)
            state=WindowState(since=30,stall_seconds=10)
            self.assertFalse(await driver.follow_gap(card,state,run,30))
            self.assertTrue(await driver.follow_gap(card,state,run,41))
            driver.call.assert_awaited_once_with(card,'recover_evidence',batch=card['batch'],expected=0,entry=2,
                                                kind='reload_entry',rewardReceipt='4'*64)

    async def test_reentry_uses_entry_budget_even_after_the_window_has_already_spun(self):
        driver=SpinDriver(None,'local',None)
        driver.current=AsyncMock(return_value=True)
        driver.call=AsyncMock(return_value={'phase':'failed','reason':'reload_entry'})
        driver.close_saved=AsyncMock()
        card=dict(id='1'*32,token='2'*32,batch='3'*32,phase='loading',ready=False)
        state=WindowState(since=100,entry_started=100,entry_seconds=90,stall_seconds=20,recovery_at=110)
        run=dict(phase='ready',confirmed=19,entered=True,entryRetried=True,decision={'action':'reload_entry'},
                 conditions={'activeProtocol':{'entryRow':None}})
        with patch('fp_spin_driver.window_capture',return_value=None),patch('fp_spin_driver.actions.reserve',return_value=True):
            self.assertFalse(await driver.follow_gap(card,state,run,100))
            self.assertFalse(await driver.follow_gap(card,state,run,125))
            # 资源随后出现也不能把这一轮的入场起点挪到更晚。
            run['conditions']['activeProtocol']['entryRow']=32
            self.assertFalse(await driver.follow_gap(card,state,run,140))
            self.assertFalse(await driver.recover_stall(card,state,{**run,'decision':None},175,unresponsive=True))
            self.assertFalse(await driver.follow_gap(card,state,run,189))
            driver.call.assert_not_awaited()
            self.assertTrue(await driver.follow_gap(card,state,run,190))
        driver.call.assert_awaited_once_with(card,'archive_gap',batch=card['batch'],entry=32,expected=19,kind='reload_entry')
        driver.close_saved.assert_awaited_once()

    async def test_saved_reward_survives_frame_change_but_replay_does_not_extend(self):
        driver=SpinDriver(None,'local',None)
        driver.current=AsyncMock(return_value=False)
        card=dict(id='1'*32,token='2'*32,batch='3'*32,ready=True)
        p=dict(entryRow=207,roundOpen=True,lastSpinRow=240,openStepSha256='a'*64,openResponseSha256='b'*64)
        run=dict(phase='ready',confirmed=72,conditions={'activeProtocol':p})
        state=WindowState(since=1,recovery_confirmed=72,stall_seconds=20,entry_seconds=90,recovery_count=2)
        with patch('fp_spin_driver.window_capture',return_value=None):
            await driver.recover_stall(card,state,run,1)
            p.update(lastSpinRow=241,openStepSha256='c'*64,openResponseSha256='d'*64)
            await driver.recover_stall(card,state,run,13)
            self.assertEqual((state.recovery_count,state.reward_grace_until),(0,103))
            card.update(token='4'*32)
            p.update(entryRow=250,lastSpinRow=260,openStepSha256='a'*64)
            await driver.recover_stall(card,state,run,95)
            driver.current.assert_not_awaited()
            await driver.recover_stall(card,state,run,104)
            driver.current.assert_awaited_once()
            p.update(roundOpen=False)
            driver.observe_reward_progress(card,state,run,105)
            self.assertEqual(state.reward_grace_until,0)

    async def test_distinct_zero_stake_steps_extend_timeout_without_new_paid_spin(self):
        driver=SpinDriver(None,'local',None)
        driver.current=AsyncMock(return_value=False)
        card=dict(id='1'*32,token='2'*32,batch='3'*32)
        report=dict(entryRow=1,roundOpen=True,lastSpinRow=8,openStepSha256='a'*64)
        run=dict(phase='ready',confirmed=7,conditions={'activeProtocol':report})
        state=WindowState(since=1,recovery_confirmed=7,stall_seconds=10,recovery_at=5)
        with patch('fp_spin_driver.window_capture',return_value=None):
            await driver.recover_stall(card,state,run,9)
            self.assertEqual(state.recovery_at,19)
            report.update(lastSpinRow=10,openStepSha256='b'*64)
            await driver.recover_stall(card,state,run,17)
            self.assertEqual(state.recovery_at,27)
            report.update(lastSpinRow=9,openStepSha256='a'*64)
            await driver.recover_stall(card,state,run,25)
            driver.current.assert_not_awaited()
            await driver.recover_stall(card,state,run,28)
        driver.current.assert_awaited_once_with(card)

    async def test_decoder_delay_never_reloads_the_window_before_the_arrived_body_can_be_read(self):
        driver=SpinDriver(None,'local',None)
        driver.current=AsyncMock(return_value=False)
        card=dict(id='1'*32,token='2'*32,batch='3'*32,ready=True)
        frame=type('Frame',(),{'is_detached':lambda self:False})()
        driver.pg_traffic[frame]=PgTraffic(spins=1,pending={1},response_at=15,response_sha='4'*64)
        state=WindowState(since=0,spin_frame=frame,spin_token=card['token'],recovery_confirmed=1,recovery_at=20)
        run=dict(phase='ready',confirmed=1,entered=True,conditions={'activeProtocol':{'checking':True}})
        with patch('fp_spin_driver.window_capture',return_value=None):
            await driver.recover_stall(card,state,run,21,unresponsive=True)
            await driver.recover_stall(card,state,run,44,unresponsive=True)
            driver.current.assert_not_awaited()
            await driver.recover_stall(card,state,run,45,unresponsive=True)
        driver.current.assert_awaited_once_with(card)

    async def test_background_downloads_do_not_extend_the_limit_without_round_or_menu_progress(self):
        driver=SpinDriver(None,'local',None)
        driver.call=AsyncMock(return_value={'phase':'failed'})
        driver.close_saved=AsyncMock()
        driver.collect_panels=AsyncMock()
        driver.display=AsyncMock()
        card=dict(id='1'*32,token='2'*32,batch='3'*32)
        run=dict(phase='ready',confirmed=1,target=1,entered=True,conditions={'missing':['rules']})
        state=WindowState(since=0,receipt_seconds=4)
        cap=SimpleNamespace(loaded_assets=set())
        with patch('fp_spin_driver.window_capture',return_value=cap):
            for now in (10,12,14):
                cap.loaded_assets.add(('assets.test',f'background/{now}.jpg'))
                await driver.finish_capture(card,state,run,now,frame_responsive=False)
        driver.call.assert_awaited_once_with(card,'limit',batch=card['batch'],expected=1)

    async def test_bootstrap_404_requires_consecutive_failures_in_the_same_frame(self):
        class Frame: pass
        class Request: resource_type='script'
        first,other=Frame(),Frame()
        monitor=WindowMonitor(None,'http://local')
        monitor.signal=AsyncMock()
        def response(frame,status,revision):
            request=Request()
            request.frame=frame
            url='https://game.test/gs2c/common/v2/games-html5/games/vs/demo/desktop/bootstrap.js?v='+str(revision)
            monitor.response(SimpleNamespace(url=url,status=status,ok=status==200,request=request))
        for frame,status in [(first,404),(other,404),(first,200),(first,404),(first,404)]:
            response(frame,status,1)
        monitor.signal.assert_not_awaited()
        response(first,404,2)
        response(first,404,3)
        await asyncio.gather(*monitor.tasks)
        monitor.signal.assert_awaited_once_with(first,'bootstrap-missing')

    def test_free_terminal_without_transfer_keeps_only_its_own_last_cash_receipt(self):
        traffic=PgTraffic()
        traffic.note_state(dict(sid='12',psid='10',st=3,nst=3,tb=0,tw=4,bl=102),None)
        traffic.note_state(dict(sid='13',psid='10',st=3,nst=1,tb=0,tw=0,bl=102),None)
        self.assertEqual(traffic.last_cash_step,('10','12',102))
        traffic.note_state(dict(sid='14',psid='11',st=3,nst=1,tb=0,tw=0,bl=102),None)
        self.assertFalse(traffic.last_cash_step)

    async def test_busy_game_does_not_delay_another_windows_entry_monitor(self):
        class Frame:
            url='https://game.test/play'
        slow,fast=Frame(),Frame()
        page=SimpleNamespace(url='http://local/',main_frame=Frame(),frames=[slow,fast],is_closed=lambda:False)
        monitor=WindowMonitor(page,'http://local')
        calls=[]
        finished=asyncio.Event()
        async def inspect(frame):
            calls.append(frame)
            if frame is slow:
                await asyncio.Event().wait()
            elif calls.count(fast)==2:
                finished.set()
        monitor.inspect_notice=inspect
        task=asyncio.create_task(monitor.check_notices())
        try:
            await asyncio.wait_for(finished.wait(),5)
            self.assertEqual(calls.count(slow),1)
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

    async def test_first_visible_entry_stage_wins_over_an_expired_deadline(self):
        driver=SpinDriver(None,'local',None)
        card=dict(id='1'*32,batch='2'*32,token='3'*32,phase='unconfirmed',ready=False)
        run=dict(phase='loading',confirmed=0,target=10,entered=False,spinMode='fixed')
        state=WindowState(since=0,load_token=card['token'],recovery_confirmed=0,recovery_at=1)
        driver.call=AsyncMock(return_value=run)
        driver.current=AsyncMock(return_value=True)
        driver.recover_visible_wallet=AsyncMock(return_value=False)
        driver.display=AsyncMock()
        welcome={'controls':{'welcome':{'enabled':True}}}
        async def read_screen(_,window):
            window.observe_screen(welcome)
        driver.playable=read_screen
        await driver.step(card,state)
        self.assertGreater(state.recovery_at,asyncio.get_running_loop().time())
        driver.current.assert_not_awaited()
        driver.display.assert_awaited_once_with(card,state,run,'正在确认欢迎页的进入按钮')
        before=state.recovery_at
        state.observe_screen(welcome)
        self.assertEqual(state.recovery_at,before)
        state.waiting_receipt=True
        state.observe_screen({'reelsVisible':True})
        self.assertEqual(state.recovery_at,before)

    async def test_first_input_release_needs_same_capture_and_no_http_or_websocket_traffic(self):
        frame=object()
        card=dict(id='w',batch='b')
        row=dict(method='POST',url='https://game.test/game-api/fortune/v1/GameInfo/Get',status=200,fp_rule_entry_row=1)
        cap=SimpleNamespace(id='b',accepting=True,target=dict(brand='PG'),fp_window_id='w',rows=[row],
                            ws_count=0,protocol_frame=frame,protocol=SimpleNamespace(navigation=1))
        with patch.dict(capture_runtime.SESSIONS,{'b':cap}):
            self.assertIsNone(capture_runtime.spin_boundary(card,object(),False))
            stamp=capture_runtime.spin_boundary(card,frame,False)
            self.assertTrue(capture_runtime.no_recorded_spin(card,stamp))
            cap.ws_count+=1
            self.assertFalse(capture_runtime.no_recorded_spin(card,stamp))
            cap.ws_count=0
            cap.rows.append(dict(method='POST',url='https://game.test/game-api/fortune/v1/Spin'))
            self.assertFalse(capture_runtime.no_recorded_spin(card,stamp))

    async def test_loading_progress_and_late_receipt_prevent_stale_recovery(self):
        driver=SpinDriver(None,'local',None)
        driver.current=AsyncMock(return_value=True)
        driver.call=AsyncMock(return_value={'phase':'ready','confirmed':1})
        state=WindowState(since=0,stall_seconds=4,receipt_seconds=4,max_reloads=0)
        card=dict(id='w',batch='b',token='f'*32)
        cap=SimpleNamespace(id='b',accepting=True,fp_window_id='w',loaded_assets=set(),panel_evidence={})
        run=dict(phase='ready',confirmed=0)
        with patch.dict(capture_runtime.SESSIONS,{'b':cap}):
            self.assertFalse(await driver.recover_stall(card,state,run,1))
            cap.loaded_assets.add(('game.test','/101/reels.png'))
            self.assertFalse(await driver.recover_stall(card,state,run,6))
            driver.call.assert_not_awaited()
            run['phase']='awaiting'
            self.assertFalse(await driver.recover_stall(card,state,run,7))
            self.assertTrue(await driver.recover_stall(card,state,run,12))
            driver.call.assert_awaited_once_with(card,'read',batch='b')

    async def test_dynamic_zero_retries_requests_archival_with_pending_ticket_without_reloading(self):
        driver=SpinDriver(None,'local',None)
        run=dict(phase='awaiting',confirmed=4,target=5,spinMode='dynamic')
        card=dict(id='w',batch='b',token='f'*32)
        state=WindowState(since=0,stall_seconds=2,receipt_seconds=2,max_reloads=0)
        driver.current=AsyncMock(return_value=True)
        driver.call=AsyncMock(return_value=run)
        driver.display=AsyncMock()
        for now in (0,2,7,30,600):
            await driver.recover_stall(card,state,run,now)
        self.assertTrue(any(c.args==(card,'recovery_exhausted') for c in driver.call.await_args_list))
        self.assertEqual(state.recovery_count,0)
        self.assertTrue(driver.call.await_count>=2)
        self.assertTrue(all(c.args[1] in ('read','recovery_exhausted') for c in driver.call.await_args_list))

    async def test_limit_waits_for_the_native_round_and_pending_body_when_rules_need_adapter(self):
        class Frame:
            def is_detached(self):return False
        frame=Frame()
        card=dict(id='1'*32,batch='3'*32,token='2'*32,phase='ready')
        for fixed,closes in ((False,True),(False,False),(True,True),(True,False)):
            driver=SpinDriver(None,'local',None)
            state=WindowState(since=0,spin_frame=frame,spin_token=card['token'],receipt_seconds=6)
            traffic=driver.pg_traffic[frame]=PgTraffic(spins=12,response_sha='a'*64,round_open=True)
            report=dict(roundOpen=None,lastResponseSha256=traffic.response_sha,ruleReadiness=dict(current=True,status='needs_adapter'))
            run=dict(phase='ready',entered=True,confirmed=12,target=12,captureReady=False,
                     conditions=dict(missing=[],activeProtocol=report))
            driver.call=AsyncMock(return_value={**run,'phase':'failed'})
            driver.close_saved=AsyncMock()
            driver.display=AsyncMock()
            await driver.finish_capture(card,state,run,10,fixed=fixed)
            driver.call.assert_not_awaited()
            traffic.spins+=1
            traffic.pending.add(traffic.spins)
            await driver.finish_capture(card,state,run,13,fixed=fixed)
            driver.call.assert_not_awaited()
            if closes:
                traffic.round_open=False
                await driver.finish_capture(card,state,run,14,fixed=fixed)
                driver.call.assert_not_awaited()
                traffic.pending.clear()
                traffic.response_sha=report['lastResponseSha256']='b'*64
            await driver.finish_capture(card,state,run,20,fixed=fixed)
            self.assertEqual(driver.call.await_args.args,(card,'save' if closes and fixed else 'limit'))
            self.assertEqual(driver.call.await_args.kwargs.get('cause'),None if closes else 'round_timeout')
            self.assertEqual(driver.call.await_count,1)

    async def test_medusa_pot_result_only_closes_the_matching_awarded_round(self):
        class Frame: pass
        class Request: pass
        frame=Frame()
        route=('https','pg.test',POT_ROUTE)
        driver=SpinDriver(None,'local',None)
        traffic=driver.pg_traffic[frame]=PgTraffic(spins=4)
        for parent,origin,balance,payout,closed in [('7','pg.test',109,9,True),('7','pg.test',100,0,True),
                ('8','pg.test',109,9,False),('7','elsewhere.test',109,9,False),('7','pg.test',106,9,False)]:
            traffic.note_state(dict(sid='7',psid='7',nst=3,bl=100),route)
            req=Request()
            req.frame,req.url=frame,'https://'+origin+POT_ROUTE+'/Spin/SelectPot'
            si=dict(sid='9',psid=parent,st=3,nst=1,tb=0,tw=payout,blb=100,blab=100,bl=balance)
            response=SimpleNamespace(request=req,body=AsyncMock(return_value=json.dumps(dict(err=None,dt=dict(si=si))).encode()))
            await driver.pot_response(response,traffic,4)
            self.assertEqual(driver.menu_idle(frame),closed)
            self.assertEqual(traffic.spins,4)
            self.assertEqual(traffic.last_sid,'9' if closed else '7')

    async def test_reconnect_checks_rejected_request_and_the_recovered_game_before_releasing(self):
        class Frame:
            def is_detached(self):
                return True
        old,new=Frame(),Frame()
        card=dict(id='w',batch='b',token='new')
        run=dict(confirmed=1,phase='awaiting')
        monitor=WindowMonitor(None,'local')
        driver=monitor.spin_driver
        driver.display=AsyncMock()
        def response(frame,route,data):
            req=type('Request',(),{})()
            req.frame=frame
            req.url='https://pg.example/game-api/gem-saviour/v2/'+route
            return SimpleNamespace(request=req,body=AsyncMock(return_value=json.dumps(data).encode()))
        # 恢复后的 GameInfo 必须对应原成功局，失败回包里的候选盘面不作恢复依据。
        for code,restored,phase,expected in [(1034,'11','ready',True),(1034,'11','awaiting',True),
                                            (1034,'12','ready',False),(1200,'11','ready',False)]:
            with self.subTest(code=code,restored=restored,phase=phase):
                old_traffic=driver.pg_traffic[old]=PgTraffic(spins=2,last_sid='11')
                driver.pg_traffic[new]=PgTraffic()
                watch=PendingInput(old,'old',old_traffic,1,1,0,1,'ticket',previous_sid='11')
                state=WindowState(since=0,recovery_count=1,input_watch=watch)
                failed=response(old,'Spin',{'dt':{'si':{'sid':'12','tb':3}},'err':{'cd':code,'msg':'Invalid request'}})
                await driver.spin_response(failed,watch,old_traffic,2)
                self.assertEqual(old_traffic.last_sid,'11')
                info=response(new,'GameInfo/Get',{'dt':{'ls':{'si':{'sid':restored,'nst':1}},'cc':'USD','bl':9997},'err':None})
                with patch('fp_workspace_browser.frame_identity',AsyncMock(return_value=dict(gameId='tes-2',frameToken='new',windowId='w'))):
                    await monitor.observe_game_info(info,0)
                driver.call=AsyncMock(return_value={'phase':phase})
                await driver.wait_for_round(card,state,run,20)
                self.assertEqual(bool(driver.call.await_count),expected)
                self.assertEqual(state.input_watch is None,expected and phase=='ready')
                if expected:
                    driver.call.assert_awaited_with(card,'release_rejected',attempt='ticket',expected=1,
                                                   rejectedSid='12',recoveredBalance=9997)

    async def test_reload_can_release_only_a_destroyed_document_with_no_recorded_spin(self):
        card=dict(id='w',batch='b',token='new')
        run=dict(confirmed=6,phase='awaiting')
        driver=SpinDriver(None,'local',None)
        driver.display=AsyncMock()
        for detached,rows,boundary,wid,releases in [
                (True,[],0,'w',True),(False,[],0,'w',False),(True,[],None,'w',False),
                (True,[dict(method='POST',url='https://game.test/Spin')],0,'w',False),
                (True,[],0,'other',False)]:
            with self.subTest(detached=detached,rows=rows,boundary=boundary,wid=wid):
                state=WindowState(since=0,recovery_count=1)
                frame=SimpleNamespace(is_detached=lambda:detached)
                stamp=None if boundary is None else ('b',boundary,0)
                state.input_watch=PendingInput(frame,'old',PgTraffic(spins=6),6,6,1,1,'ticket',capture_boundary=stamp)
                cap=SimpleNamespace(id='b',ws_count=0,accepting=True,target=dict(brand='PG'),fp_window_id=wid,rows=rows)
                driver.call=AsyncMock()
                with patch.dict(capture_runtime.SESSIONS,{'b':cap}):
                    await driver.wait_for_round(card,state,run,100)
                self.assertEqual(driver.call.await_count,int(releases))
                if releases:
                    driver.call.assert_awaited_with(card,'release',attempt='ticket')

    async def test_native_paid_input_and_last_response_before_or_at_cap(self):
        for cap in (1,10):
            with self.subTest(cap=cap):
                await self.check_capture(cap)

    async def check_capture(self, cap):
        origin,game = 'http://127.0.0.1:18180','https://dynamic.fixture'
        card = dict(id='1'*32,token='2'*32,batch='3'*32,phase='ready',ready=True,tab='4'*32)
        raw = b'{"dt":{"si":{"tb":1,"sid":"fixture"}},"err":null}'
        digest = hashlib.sha256(raw).hexdigest()
        protocol = dict(checking=False,blocked=False,roundOpen=None,entryRow=8,lastResponseSha256=None,
                        ruleReadiness=dict(status='needs_capture',current=True))
        run = dict(spinMode='dynamic',phase='ready',target=cap,confirmed=0,entered=True,captureReady=False,
                   conditions=dict(missing=[],activeProtocol=protocol))
        issued,release = asyncio.Event(),asyncio.Event()
        calls=[]
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(args=['--site-per-process'])
            try:
                page=await browser.new_page()
                monitor=WindowMonitor(page,origin)
                for name,handler in [('request',monitor.requested),('response',monitor.response),('framenavigated',monitor.navigated)]:
                    page.on(name,handler)
                async def route(r):
                    if r.request.url.startswith(origin):
                        content=f'''<article data-window-id="{card['id']}" data-capture-batch="{card['batch']}">
                        <button class=window-close>关闭</button><span class=window-state data-state=ready></span>
                        <iframe width=600 height=350 data-frame-token="{card['token']}" src="{game}/fixture"></iframe></article>
                        <script>window.closes=0;document.querySelector('button').onclick=()=>closes++</script>'''
                    elif r.request.url.endswith('/Spin'):
                        run.update(confirmed=1,phase='ready')
                        issued.set()
                        await release.wait()
                        return await r.fulfill(body=raw,content_type='application/json')
                    elif r.request.url.endswith('/GameInfo/Get'):
                        return await r.fulfill(json={'dt':{}})
                    else:
                        content='''<button id="spin-button">Spin</button><script>window.inputs=[];
                        fetch('/game-api/fixture/v2/GameInfo/Get',{method:'POST'});
                        document.querySelector('button').onclick=e=>{inputs.push(e.isTrusted);
                          fetch('/game-api/fixture/v2/Spin',{method:'POST'});};</script>'''
                    await r.fulfill(body=content,content_type='text/html')
                await page.route('**/*',route)
                await page.goto(origin)
                await page.frame_locator('iframe').locator('button').wait_for()
                driver=monitor.spin_driver
                async def call(card,action,**values):
                    if action=='claim':
                        self.assertEqual(run['confirmed'],0,'已达采集条件后不再申领下注')
                        calls.append(action)
                        run['phase']='awaiting'
                        return {**run,'granted':True}
                    if action=='save':
                        self.assertEqual(values.get('responseSha256'),digest)
                        self.assertTrue(run['captureReady'])
                        calls.append(action)
                        return {**run,'phase':'saving'}
                    self.assertEqual(action,'read')
                    return run
                driver.call=call
                state=WindowState(since=0)
                for _ in range(45):
                    await driver.step(card,state)
                    if issued.is_set():break
                    await asyncio.sleep(.08)
                await asyncio.wait_for(issued.wait(),2)
                for _ in range(3):
                    await driver.step(card,state)
                self.assertEqual(calls,['claim'])
                release.set()
                frame=page.frames[-1]
                for _ in range(40):
                    if driver.pg_traffic[frame].response_sha==digest:break
                    await asyncio.sleep(.04)
                protocol.update(roundOpen=False,lastResponseSha256='a'*64)
                await driver.step(card,state)
                self.assertEqual(calls,['claim'])
                protocol['lastResponseSha256']=digest
                protocol['ruleReadiness'].update(status='ready')
                run['captureReady']=True
                await driver.step(card,state)
                if cap==1:
                    self.assertEqual(calls,['claim','save'])
                    self.assertEqual(await frame.evaluate('inputs'),[True])
                    self.assertEqual(await page.evaluate('closes'),1)
                else:
                    self.assertNotIn('save',calls)
                    self.assertEqual(await page.evaluate('closes'),0)
                await asyncio.gather(*monitor.tasks,return_exceptions=True)
            finally:
                release.set()
                await browser.close()

    async def test_missing_menu_timeout_open_round_and_racing_pass(self):
        class Frame:
            def is_detached(self):
                return False
        frame=Frame()
        for confirmed,missing,open_round,result in [(1,['rules'],False,'failed'),(2,['paytable'],False,'saving'),
                                                    (2,[],True,'failed')]:
            with self.subTest(confirmed=confirmed,missing=missing,result=result):
                driver=SpinDriver(None,'local',None)
                state=WindowState(since=0,spin_frame=frame,spin_token='2'*32,receipt_seconds=4)
                driver.pg_traffic[frame]=PgTraffic(spins=confirmed,response_sha='a'*64)
                card=dict(id='1'*32,token='2'*32,batch='3'*32,phase='ready')
                protocol=dict(lastResponseSha256='a'*64,roundOpen=open_round,entryRow=1,ruleReadiness={'current':True})
                run=dict(phase='ready',entered=True,confirmed=confirmed,target=2,captureReady=not open_round,
                         conditions={'missing':missing,'activeProtocol':protocol})
                driver.call=AsyncMock(return_value={**run,'phase':result})
                driver.close_saved=AsyncMock()
                driver.collect_panels=AsyncMock()
                driver.display=AsyncMock()
                driver.game_frames=AsyncMock(return_value=[])
                for now in (10,12.1,14.1):
                    self.assertEqual(await driver.finish_capture(card,state,run,now),confirmed>=2)
                if confirmed<2:
                    driver.call.assert_not_awaited()
                    driver.close_saved.assert_not_awaited()
                    driver.collect_panels.assert_not_awaited()
                    continue
                self.assertEqual([c.args[1] for c in driver.call.await_args_list],['limit'])
                args=driver.call.await_args
                self.assertEqual(args.kwargs.get('cause'),'round_timeout' if open_round else None)
                self.assertEqual(args.kwargs.get('responseSha256'),'a'*64)
                self.assertEqual(driver.close_saved.await_args.args[2]['phase'],result)
                self.assertEqual(driver.collect_panels.await_count,int(bool(missing)))
