"""验证同窗本局续奖的真实点击、误触保护和上限前后的分流。"""
import asyncio
import hashlib
import unittest
from unittest.mock import AsyncMock

from playwright.async_api import async_playwright

from fp_spin_driver import WindowState
from fp_workspace_browser import WindowMonitor


class RewardContinuation(unittest.IsolatedAsyncioTestCase):
    async def test_current_response_native_input_once_and_manual_boundaries(self):
        origin='http://127.0.0.1:18180'
        game='https://reward.fixture'
        card=dict(id='1'*32,token='2'*32,batch='3'*32,phase='ready',tab='4'*32)
        response_body=b'{"dt":{"si":{"sid":"fixture-only"}}}'
        raw_hash=hashlib.sha256(response_body).hexdigest()
        protocol=dict(roundOpen=True,entryRow=1,openStepSha256='5'*64,openResponseSha256=raw_hash)
        run=dict(phase='ready',target=1,confirmed=1,entered=True,conditions={'activeProtocol':protocol})
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(args=['--site-per-process'])
            self.addAsyncCleanup(browser.close)
            page=await browser.new_page()
            async def route(r):
                if r.request.method=='POST':
                    await r.fulfill(body=response_body,content_type='application/json')
                elif r.request.url.startswith(origin):
                    await r.fulfill(body=f'''<article data-window-id="{card['id']}" data-capture-batch="{card['batch']}">
                        <button class=window-close>关闭</button><span class=window-state data-state=ready></span>
                        <iframe data-frame-token="{card['token']}" width=600 height=350 src="{game}/fixture"></iframe></article>''',
                                    content_type='text/html')
                else:
                    await r.fulfill(body='''<section role=dialog><h2>Free spins won</h2><p>8 free spins remaining</p>
                        <button>Continue</button></section><script>window.presses=[];document.addEventListener('click',
                        e=>presses.push([e.target.textContent,e.isTrusted]));</script>''',content_type='text/html')
            await page.route('**/*',route)
            monitor=WindowMonitor(page,origin)
            page.on('request',monitor.requested)
            page.on('response',monitor.response)
            page.on('framenavigated',monitor.navigated)
            await page.goto(origin)
            await page.frame_locator('iframe').locator('button').wait_for()
            frame=page.frames[-1]
            driver=monitor.spin_driver
            driver.call=AsyncMock(return_value=run)
            state=WindowState(since=0,load_token=card['token'])
            async def step():
                await driver.step(card,state)
                return await frame.evaluate('presses')
            self.assertFalse(await step())  # 仅服务端轮询结果，尚无本窗本次导航的对应回包。
            await frame.evaluate("fetch('/game-api/fixture/v2/Spin',{method:'POST'}).then(r=>r.text())")
            for _ in range(40):
                if getattr(driver.pg_traffic.get(frame),'response_sha',None)==raw_hash:break
                await asyncio.sleep(.05)
            self.assertEqual(driver.pg_traffic[frame].response_sha,raw_hash)
            await frame.evaluate("document.querySelector('section').insertAdjacentHTML('beforeend','<button>Buy bonus</button>')")
            self.assertFalse(await step())
            await frame.evaluate("document.querySelector('button:last-child').textContent='Continue free spins'")
            self.assertFalse(await step())
            await frame.evaluate("document.querySelector('button:last-child').remove()")
            self.assertEqual(await step(),[['Continue',True]])
            # 静态资源变化可以刷新总摘要，不能造成重按。收到不同步骤但属其他帧也不能重按。
            protocol.update(sourceSha256='6'*64)
            self.assertEqual(await step(),[['Continue',True]])
            protocol.update(openStepSha256='7'*64,openResponseSha256='8'*64)
            self.assertEqual(await step(),[['Continue',True]])
            response_body=b'{"dt":{"si":{"sid":"next-fixture-step"}}}'
            next_hash=hashlib.sha256(response_body).hexdigest()
            protocol['openResponseSha256']=next_hash
            await frame.evaluate("document.querySelector('p').textContent='Bonus round completed';document.querySelector('button').textContent='Collect winnings'")
            await frame.evaluate("fetch('/game-api/fixture/v2/Spin',{method:'POST'}).then(r=>r.text())")
            for _ in range(40):
                if driver.pg_traffic[frame].response_sha==next_hash:break
                await asyncio.sleep(.05)
            self.assertEqual(await step(),[['Continue',True],['Collect winnings',True]])
            # 刷新游戏导航后，旧回包不能作为新文档的续奖授权。
            await frame.goto(game+'/reloaded')
            protocol['openResponseSha256']=raw_hash
            self.assertFalse(await step())
            self.assertEqual({call.args[1] for call in driver.call.call_args_list},{'read'})
            await asyncio.gather(*monitor.tasks,return_exceptions=True)

    async def test_no_reward_dialog_keeps_in_cap_watchdog(self):
        from fp_spin_driver import SpinDriver
        driver=SpinDriver(None,'local',None)
        driver.game_frames=AsyncMock(return_value=[])
        driver.display=AsyncMock()
        driver.recover_stall=AsyncMock(return_value=True)
        protocol=dict(roundOpen=True,entryRow=1,openStepSha256='a'*64,openResponseSha256='b'*64)
        run=dict(phase='awaiting',target=2,confirmed=1,conditions={'activeProtocol':protocol})
        driver.call=AsyncMock(return_value=run)
        state=WindowState(since=0)
        card=dict(id='1'*32,batch='2'*32,token='3'*32,phase='ready')
        await driver.step(card,state)
        driver.recover_stall.assert_awaited_once()
        run['confirmed']=2
        await driver.step(card,state)
        self.assertEqual(driver.recover_stall.await_count,1)
        self.assertEqual([c.args[1] for c in driver.call.call_args_list],['read','read'])
