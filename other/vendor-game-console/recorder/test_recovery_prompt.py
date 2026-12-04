"""在本地 Chromium 验证两种弹窗，不发起厂商请求或投注。"""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from playwright.async_api import async_playwright
import fp_recovery_prompt as prompt


SLOW = """<section role="dialog">Your Internet seems a bit slow,
 would you like to Refresh or continue Waiting?
 <div><button><span>Refresh</span></button><button>Wait</button></div></section>"""
ERROR = """<section role="dialog"><strong>Transaction Failed</strong>
 An unknown error has occurred, please try again. (Error code: C1013)
 <div><button>Reload</button><button>Quit</button></div></section>"""


class Recovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log=patch.object(prompt,'LOG',Path(tmp.name)/'events.jsonl')
        log.start()
        self.addCleanup(log.stop)
        pw=await async_playwright().start()
        self.addAsyncCleanup(pw.stop)
        browser=await pw.chromium.launch(args=['--site-per-process'])
        self.addAsyncCleanup(browser.close)
        self.page=await browser.new_page()
        await self.page.set_content('<input autofocus><div style="height:2000px"></div><iframe height="600"></iframe>')
        await self.page.focus('input')
        self.frame=self.page.frames[1]
        self.identity=dict(windowId='w',frameToken='f',gameId='g')
        self.card=dict(id='w',token='f',batch='b',gameId='g')
        self.run_info=dict(confirmed=8,phase='failed',target=100)
        self.driver=SimpleNamespace(windows={'w':[self.card]},current=AsyncMock(return_value=True),
            pg_traffic={},recovery_dialogs={},prompt_checks={},call=AsyncMock(return_value=self.run_info),
            input_lock=lambda _:asyncio.Lock())
        self.history={}
        self.live=AsyncMock(return_value=self.identity)

    async def show(self,html):
        await self.frame.set_content(html+"""<script>window.presses=[];
        document.onclick=e=>presses.push(e.target.innerText)</script>""")

    async def inspect(self):
        return await prompt.recover_prompt(self.frame,self.driver,self.identity,self.history,self.live)

    async def test_offscreen_refresh_and_cooldown(self):
        await self.show(SLOW)
        self.assertTrue(await self.inspect())
        self.card['token']=self.identity['frameToken']='new'
        await self.inspect()
        self.assertEqual(await self.frame.evaluate('presses'),['Refresh'])
        self.assertEqual(await self.page.evaluate('[scrollY,document.activeElement.tagName]'),[0,'INPUT'])
        self.run_info['confirmed']+=1
        prompt.observe_progress(self.driver,self.card,self.run_info)
        self.assertIn('同窗确认数从 8 增长',prompt.LOG.read_text(encoding='utf8'))
        await self.inspect()
        self.assertEqual(await self.frame.evaluate('presses'),['Refresh','Refresh'])
        await self.show('ready')
        self.assertFalse(await self.inspect())
        self.assertFalse(self.driver.recovery_dialogs)

    async def test_reload_preserves_pending_and_waits_for_quiet(self):
        await self.show(ERROR)
        self.run_info['pendingAttempt']='same'
        traffic=self.driver.pg_traffic[self.frame]=SimpleNamespace(response_at=0,spins=8,
            response_sha='a',pending=set(),round_open=True,bonus_pending=False)
        await self.inspect()
        self.history['w']['since']-=21
        traffic.response_sha='b'
        await self.inspect()
        self.assertEqual(await self.frame.evaluate('presses'),[])
        self.history['w']['since']-=21
        await self.inspect()
        self.assertEqual(await self.frame.evaluate('presses'),['Reload'])
        self.assertTrue(json.loads(prompt.LOG.read_text(encoding='utf8'))['pending'])
        self.assertEqual(self.run_info['pendingAttempt'],'same')
        self.assertTrue(all(call.args[1]=='read' for call in self.driver.call.await_args_list))

    async def test_wrong_dialog_or_hidden(self):
        for html in (ERROR.replace('Quit','Deposit'),ERROR.replace('Reload','Retry'),
                     ERROR.replace('unknown error','insufficient balance'),
                     ERROR.replace('<strong>','<strong style="opacity:0">'),
                     ERROR.replace('<button>Reload','<button disabled>Reload'),ERROR+ERROR,
                     '<button>Refresh</button><button>Wait</button>',
                     ERROR+'<aside style="position:fixed;inset:0;background:white"></aside>'):
            await self.show(html)
            self.assertFalse(await self.inspect(),html)
            self.assertEqual(await self.frame.evaluate('presses'),[])

    async def test_stale_and_saving(self):
        await self.show(ERROR)
        self.live.return_value=dict(self.identity,frameToken='other')
        await self.inspect()
        self.live.return_value=self.identity
        self.run_info['phase']='saving'
        await self.inspect()
        self.run_info['phase']='ready'
        self.driver.call.side_effect=[self.run_info,dict(self.run_info,pendingAttempt='late')]
        await self.inspect()
        self.assertEqual(await self.frame.evaluate('presses'),[])

    async def test_canvas_projection_and_disabled(self):
        await self.page.route('**/*',lambda r:r.fulfill(content_type='text/html',
            body='ready' if 'game.invalid' in r.request.url else
            '<div style="height:1800px"></div><iframe src="https://game.invalid/start"></iframe>'))
        await self.page.goto('http://127.0.0.1:18180/')
        self.frame=self.page.frames[1]
        await self.show('<canvas width="200" height="100"></canvas>')
        await self.frame.evaluate("""() => {
          const scene={children:[]}, box={parent:scene,children:[]};scene.children.push(box);
          const add=s=>box.children.push({parent:box,_components:[{string:s}]});
          add('Transaction Failed');add('Quit');add('Reload');
          const button=box.children[2];Object.assign(button,{width:20,height:10,anchorX:.5,anchorY:.5,
            convertToWorldSpaceAR:()=>({x:50,y:30})});
          window.ctrl={__classname__:'cc.Button',interactable:true};button._components.push(ctrl);
          window.cc={director:{getScene:()=>scene},game:{canvas:document.querySelector('canvas')},
            v2:(x,y)=>({x,y}),Camera:{findCamera:()=>({getWorldToScreenPoint:p=>p})},
            view:{getViewportRect:()=>({x:0,y:0}),getScaleX:()=>1,getScaleY:()=>1}};
        }""")
        await self.frame.evaluate('()=>{document.onclick=e=>presses.push([e.offsetX,e.offsetY,e.isTrusted])}')
        self.assertTrue(await self.inspect())
        self.assertEqual(await self.frame.evaluate('presses'),[[50,70,True]])
        self.assertEqual(await self.page.evaluate('scrollY'),0)
        await self.frame.evaluate('ctrl.interactable=false')
        self.assertFalse(await self.inspect())

    async def test_monitor_reloads_only_affected_frame(self):
        from fp_workspace_browser import WindowMonitor
        from fp_spin_driver import CARDS
        origin='http://127.0.0.1:18180'
        host="""<html data-workspace-tab="tab"><input><div style="height:1800px"></div>
          <article class="game-window" data-game-id="tes-119" data-window-id="w"
            data-spin-target="100" data-capture-batch="b">
            <button class="window-close">关闭</button><div class="window-state" data-state="unconfirmed"></div>
            <iframe data-game-id="tes-119" data-frame-token="f" src="https://game.invalid/start"></iframe>
          </article><iframe src="https://other.invalid/"></iframe></html>"""
        visits=[]
        async def route(req):
            url=req.request.url
            visits.append(url)
            html=host if url==origin+'/' else '<div>ready</div>'
            if url=='https://game.invalid/start' and visits.count(url)==1:
                html=ERROR.replace('<button>Reload','<button onclick="location.reload()">Reload')
            await req.fulfill(content_type='text/html',body=html)
        await self.page.route('**/*',route)
        await self.page.goto(origin+'/')
        await self.page.focus('input')
        monitor=WindowMonitor(self.page,origin)
        card,=await self.page.evaluate(CARDS)
        monitor.spin_driver.windows['w']=[card]
        monitor.spin_driver.call=AsyncMock(return_value=self.run_info)
        frame=next(f for f in self.page.frames if f.url.startswith('https://game.invalid/'))
        await monitor.inspect_notice(frame)
        await frame.get_by_text('ready').wait_for(timeout=3000)
        self.assertEqual(visits.count('https://game.invalid/start'),2)
        self.assertEqual(visits.count('https://other.invalid/'),1)
        self.assertEqual(visits.count(origin+'/'),1)
        self.assertEqual(await self.page.evaluate('[scrollY,document.activeElement.tagName]'),[0,'INPUT'])
        self.assertEqual(monitor.prompt_history['w']['attempts'],1)

    async def test_repeated_failure_reports_once(self):
        await self.show(SLOW)
        for _ in range(4):
            await self.inspect()
            self.history['w']['next']=0
        reports=[c for c in self.driver.call.await_args_list if c.args[1]=='report_issue']
        self.assertEqual(len(reports),1)

    async def test_hidden_host_and_late_reward(self):
        await self.show(ERROR)
        await self.page.evaluate("document.querySelector('iframe').hidden=true")
        self.assertFalse(await self.inspect())
        await self.page.evaluate("document.querySelector('iframe').hidden=false")
        self.run_info['conditions']=dict(activeProtocol=dict(roundOpen=True,rewardActivity=1))
        await self.inspect()
        self.history['w']['since']-=21
        self.run_info['conditions']['activeProtocol']['rewardActivity']=2
        await self.inspect()
        self.assertEqual(await self.frame.evaluate('presses'),[])
