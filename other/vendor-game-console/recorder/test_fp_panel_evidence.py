"""在隔离 Chromium 中核对用户实际打开菜单、正文就绪和录制批次归属。"""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from playwright.async_api import async_playwright

import capture_runtime
from fp_game_library import game_rows
from fp_workspace_capture import attach_workspace
from fp_workspace_browser import WorkspaceBrowser, attach_monitor
from game_probe import PROBE, PROBE_ARGS


CLIENT = """<meta charset=utf-8><button id=show-rules>Game rules</button>
<button id=show-pay>Paytable</button><button id=reset>Reset</button>
<div role=dialog id=rules hidden><h2>Game rules</h2><p>Loading...</p><button>Close</button></div>
<div role=dialog id=pay hidden><h2>Paytable</h2><p>Loading...</p><button>Close</button></div>
<script>
const rules=document.getElementById('rules'), pay=document.getElementById('pay');
document.getElementById('show-rules').onclick=()=>{pay.hidden=true;rules.hidden=false};
document.getElementById('show-pay').onclick=()=>{rules.hidden=true;pay.hidden=false};
document.getElementById('reset').onclick=()=>{rules.hidden=pay.hidden=true};
</script>"""


class PanelEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_idle_polling_does_not_retain_http_objects_and_next_game_captures_its_first_document(self):
        async def serve(reader, writer):
            try:
                await reader.readuntil(b'\r\n\r\n')
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\noriginal')
                await writer.drain()
            finally:
                writer.close()
        server = await asyncio.start_server(serve,'127.0.0.1',0)
        origin = 'http://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
        async with server, async_playwright() as pw:
            browser = await pw.chromium.launch()
            with tempfile.TemporaryDirectory() as tmp, patch.object(capture_runtime,'DATA',Path(tmp)):
                page = await browser.new_page()
                cap = await attach_workspace(page,origin)
                monitor = await attach_monitor(page,origin,capture=cap)
                async def idle():
                    def retained():
                        return sum(x._type in ('Request','Response') for x in pw._impl_obj._connection._objects.values())
                    before = retained()
                    await page.evaluate("""async ()=>{for(let i=0;i<25;i++)await (await fetch('/poll?'+i)).text()}""")
                    self.assertEqual(retained(),before)
                try:
                    await page.goto(origin)
                    await idle()
                    for digit in ('1','2'):
                        wid = digit*32
                        await page.evaluate("""async wid=>{
                            const f=document.createElement('iframe'); Object.assign(f.dataset,{windowId:wid,frameToken:wid,gameId:'tes-1'});
                            document.body.append(f);await window.__fpCaptureArm(f);
                            const loaded=new Promise(resolve=>f.onload=resolve);f.src='/1/index.html';await loaded;
                        }""",wid)
                        session = cap.windows[wid]
                        await asyncio.gather(*tuple(session.tasks))
                        doc = next(row for row in session.rows if row['url'].endswith('/1/index.html'))
                        self.assertEqual((session.folder/doc['body']).read_bytes(),b'original')
                        await cap.finish(wid)
                        await page.locator('iframe').evaluate('f=>f.remove()')
                        await idle()
                finally:
                    await monitor.close()
                    await cap.close()
                    await browser.close()

    async def test_renderer_crash_and_page_close_publish_their_own_reason_for_every_card(self):
        async def serve(reader,writer):
            try:
                await reader.readuntil(b'\r\n\r\n')
                body=b'<select id="game"></select><p>original page</p>'
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n'+body)
                await writer.drain()
            finally:
                writer.close()
        server=await asyncio.start_server(serve,'127.0.0.1',0)
        origin='http://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
        async def headless(pw):
            return await pw.chromium.launch()
        async with server:
            for reason in ('workspace_closed','renderer_crashed'):
                with self.subTest(reason=reason),tempfile.TemporaryDirectory() as tmp,patch.object(capture_runtime,'DATA',Path(tmp)),patch('fp_workspace_browser.ORIGIN',origin),patch('fp_workspace_browser.launch_browser',headless):
                    workspace=WorkspaceBrowser()
                    try:
                        await workspace.open()
                        page=workspace.page
                        for digit,game in [('1','tes-1'),('2','tes-61')]:
                            await page.evaluate("""async ([wid,game])=>{
                                const f=document.createElement('iframe');
                                Object.assign(f.dataset,{windowId:wid,frameToken:wid,gameId:game});
                                document.body.append(f);await window.__fpCaptureArm(f);
                                const loaded=new Promise(resolve=>f.onload=resolve);
                                f.src='/original/'+game;await loaded;
                            }""",[digit*32,game])
                        for cap in workspace.capture.windows.values():
                            await asyncio.gather(*tuple(cap.tasks))
                        if reason=='workspace_closed':
                            await page.close()
                        else:
                            cdp=await page.context.new_cdp_session(page)
                            crash=asyncio.create_task(cdp.send('Page.crash'))
                        try:
                            async with asyncio.timeout(20):
                                while workspace.driver is not None:
                                    await asyncio.sleep(.05)
                        finally:
                            if reason=='renderer_crashed':
                                crash.cancel()
                                await asyncio.gather(crash,return_exceptions=True)
                        games=game_rows(Path(tmp))
                        self.assertEqual({r['game_id'] for r in games},{'tes-1','tes-61'})
                        for row in games:
                            self.assertEqual(len(row['archived_windows']),1)
                            self.assertEqual(row['archived_windows'][0]['end_reason'],reason)
                    finally:
                        async with workspace.gate:
                            await workspace.release()

    async def test_finished_requests_release_browser_handles_and_keep_bodies(self):
        origin='http://127.0.0.1:18180'
        with tempfile.TemporaryDirectory() as tmp,patch.object(capture_runtime,'DATA',Path(tmp)):
            async with async_playwright() as pw:
                browser=await pw.chromium.launch()
                page=await browser.new_page()
                manager=await attach_workspace(page,origin)
                try:
                    async def serve(route):
                        if route.request.url.endswith('/broken'):
                            await route.abort()
                        else:
                            await route.fulfill(body='original',content_type='text/html')
                    await page.route('**/*',serve)
                    await page.goto(origin)
                    wid='4'*32
                    await page.evaluate("""async wid=>{
                      const f=document.createElement('iframe');
                      Object.assign(f.dataset,{windowId:wid,frameToken:wid,gameId:'tes-61'});
                      document.body.append(f);await window.__fpCaptureArm(f);f.src='https://game.test/';
                    }""",wid)
                    game=page.frame_locator('iframe')
                    await game.get_by_text('original').wait_for()
                    await game.locator('body').evaluate("""async ()=>{
                        for(let i=0;i<20;i++)await (await fetch('/data?step='+i)).text();
                        await fetch('/broken').catch(()=>{});
                    }""")
                    cap=manager.windows[wid]
                    await asyncio.gather(*tuple(cap.tasks))
                    self.assertFalse(manager.requests)
                    self.assertGreaterEqual(sum(row['state']=='complete' for row in cap.rows),21)
                    self.assertEqual(cap.rows[-1]['state'],'failed')
                    self.assertEqual((cap.folder/cap.rows[-2]['body']).read_bytes(),b'original')
                finally:
                    await manager.close()
                    await browser.close()

    async def test_pg_column_table_needs_actual_symbol_payout_values(self):
        async with async_playwright() as pw:
            browser=await pw.chromium.launch()
            try:
                page=await browser.new_page()
                await page.set_content('''<div id=game-shell><div id=game-overlay><div class=paytable><div id=paytable-container>
                  <div id=payout_symbol>Symbol Payout Values<table id=payout_table_01 class=column_table>
                  <tr><th>Count</th><th>Payout</th></tr></table></div></div></div></div></div>''')
                args={**PROBE_ARGS,'want':'panelContent'}
                panel=(await page.evaluate(PROBE,args))['paytable']
                self.assertFalse(panel.get('evidenceText'))
                await page.locator('table').evaluate("el=>el.insertRow().innerHTML='<td>36</td><td>4000</td>'")
                panel=(await page.evaluate(PROBE,args))['paytable']
                self.assertTrue(panel['ready'])
                self.assertIn('4000',panel['evidenceText'])
                await page.locator('#payout_symbol').evaluate('el=>el.hidden=true')
                self.assertFalse((await page.evaluate(PROBE,args)).get('paytable',{}).get('ready'))
            finally:
                await browser.close()

    async def test_manual_pg_overlay_reads_actual_rows_and_notifies_without_matching_button_gesture(self):
        origin='http://127.0.0.1:18180'
        client='''<div id=game-shell><div id=game-overlay></div></div><button id=manual>?</button>
        <script>
        document.getElementById('manual').onclick=()=>{
          document.getElementById('game-overlay').innerHTML='<div class=rules><div id=rules-container><div class=rulesContent><p class=rules-segment>Winning symbols</p></div>Game Rules · Loading resources failed (C1009) · Retry</div></div>';
        };</script>'''
        with tempfile.TemporaryDirectory() as tmp,patch.object(capture_runtime,'DATA',Path(tmp)):
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(headless=True)
                page=await browser.new_page()
                manager=await attach_workspace(page,origin)
                try:
                    await page.route('**/*',lambda r:r.fulfill(body='<main></main>' if r.request.url.startswith(origin) else client,content_type='text/html'))
                    await page.goto(origin+'/')
                    wid='5'*32
                    await page.evaluate("""async wid=>{
                      window.updates=0; document.addEventListener('fp-panel-evidence',()=>window.updates++);
                      const f=document.createElement('iframe');Object.assign(f.dataset,{windowId:wid,frameToken:wid,gameId:'tes-61'});
                      document.body.append(f);await window.__fpCaptureArm(f);f.src='https://pg.fixture/';
                    }""",wid)
                    game=page.frame_locator('iframe')
                    await game.locator('#manual').click()
                    await asyncio.sleep(.8)
                    cap=manager.windows[wid]
                    self.assertFalse(cap.panel_evidence)
                    await game.locator('#rules-container').evaluate("""el=>el.innerHTML='<div class="rulesContent"><p class="rules-segment">This game pays on thirty fixed bet lines with matching symbols.</p></div>'""")
                    await self.wait_evidence(cap,'rules')
                    await game.locator('#game-overlay').evaluate("""el=>el.innerHTML='<div id=paytable-container style="display:none"><div class=paytable><div id=paytable-container><div id=paytable-content><div id=symbol_payout><div id=symbol_payout_table>Symbol Payout Values · 5 = 500 · 4 = 200</div></div></div></div></div></div>'""")
                    await asyncio.sleep(.8)
                    self.assertNotIn('paytable',cap.panel_evidence)
                    await game.locator('#game-overlay > div').evaluate("el=>el.style.display='block'")
                    await self.wait_evidence(cap,'paytable')
                    await page.wait_for_function('window.updates===2')
                    self.assertEqual({r['game_id'] for r in cap.panel_evidence.values()},{'tes-61'})
                finally:
                    await manager.close()
                    await browser.close()

    async def test_original_css_atlas_and_hidden_child_frame(self):
        origin='http://127.0.0.1:18180'
        game_dir=Path(__file__).resolve().parents[3]/'games/sdstest.ink/fortune-gods/frontend/3'
        css=(game_dir/'25e5f90fd3.078dc.css').read_text('utf-8')
        image=(game_dir/'224469086d.d0442.png').read_bytes()
        document="""<meta charset=utf-8><link rel=stylesheet href=/lines.css><button>Paytable</button>
        <section id=user-profile-paytable-internal-page hidden><div id=paytable-container>
        <i class="paytable_payline payline_01"></i><i class="paytable_payline payline_02"></i>
        </div></section><script>document.querySelector('button').onclick=()=>document.querySelector('section').hidden=false</script>"""
        with tempfile.TemporaryDirectory() as tmp, patch.object(capture_runtime,'DATA',Path(tmp)):
            async with async_playwright() as driver:
                browser=await driver.chromium.launch(headless=True)
                page=await browser.new_page()
                manager=await attach_workspace(page,origin)
                valid=False
                async def route(req):
                    url=req.request.url
                    if url.startswith(origin):
                        await req.fulfill(body='<main></main>',content_type='text/html')
                    elif url.endswith('/shell'):
                        await req.fulfill(body='<iframe width=500 height=210 src="/help"></iframe>',content_type='text/html')
                    elif url.endswith('.css'):
                        await req.fulfill(body=css,content_type='text/css')
                    elif url.endswith('.png'):
                        await req.fulfill(body=image if valid else b'error',content_type='image/png')
                    else:
                        await req.fulfill(body=document,content_type='text/html')
                await page.route('**/*',route)
                try:
                    await page.goto(origin+'/')
                    wid='a'*32
                    async def arm(token):
                        await page.evaluate("""async ([id,token])=>{
                          const f=document.createElement('iframe');f.width=600;f.height=300;
                          Object.assign(f.dataset,{windowId:id,frameToken:token,gameId:'tes-108'});document.body.append(f);
                          await window.__fpCaptureArm(f);f.src='https://game.test/shell';
                        }""",[wid,token])
                        return page.frame_locator('iframe[data-frame-token="'+token+'"]')
                    first=await arm('a'*32)
                    child=first.frame_locator('iframe')
                    await child.locator('#paytable-container').evaluate("el=>el.append('Wild pays 3 = 10 credits')")
                    await child.locator('button').click()
                    await asyncio.sleep(.8)
                    cap=manager.windows[wid]
                    self.assertFalse(cap.panel_evidence)
                    # 新签发的同一窗口获得可见子帧；旧帧之后即使拿到真图也不再代表当前窗口。
                    valid=True
                    second=await arm('b'*32)
                    await first.locator('iframe').evaluate("e=>e.contentWindow.location.reload()")
                    await child.locator('button').click()
                    await asyncio.sleep(.8)
                    self.assertFalse(cap.panel_evidence)
                    mounted=second.frame_locator('iframe')
                    await mounted.locator('button').click()
                    await second.locator('iframe').evaluate("e=>e.style.transform='translateX(2000px)'")
                    await asyncio.sleep(.8)
                    self.assertFalse(cap.panel_evidence)
                    await second.locator('iframe').evaluate("e=>e.style.transform=''")
                    await self.wait_evidence(cap,'paytable')
                finally:
                    await manager.close()
                    await browser.close()

    async def test_real_open_ready_content_session_and_archive(self):
        origin = 'http://127.0.0.1:18180'
        with tempfile.TemporaryDirectory() as tmp, patch.object(capture_runtime, 'DATA', Path(tmp)):
            async with async_playwright() as driver:
                browser = await driver.chromium.launch(headless=True)
                self.addAsyncCleanup(browser.close)
                page = await browser.new_page()
                manager = await attach_workspace(page, origin)
                await page.clock.install()
                async def route(request):
                    await request.fulfill(body='<main></main>' if request.request.url.startswith(origin) else CLIENT,
                                          content_type='text/html; charset=utf-8')
                await page.route('**/*', route)
                await page.goto(origin+'/')
                async def new_frame(wid, game):
                    await page.evaluate("""async ([id,game])=>{
                      const f=document.createElement('iframe');
                      Object.assign(f.dataset,{windowId:id,frameToken:id,gameId:game});document.body.append(f);
                      await window.__fpCaptureArm(f);f.src='https://game.test/108/index.html';
                    }""", [wid, game])
                    locator=page.frame_locator('iframe[data-window-id="'+wid+'"]')
                    await locator.locator('#show-rules').wait_for()
                    return locator, manager.windows[wid]
                left, cap = await new_frame('1'*32, 'tes-108')
                right, other = await new_frame('2'*32, 'tes-108')
                try:
                    # 原始正文已经下载。即使脚本展开面板，没通过真实控件打开也不能满足条件。
                    await left.locator('#rules p').evaluate("(p)=>p.textContent='Three matching symbols on a payline award a win.'")
                    await left.locator('#show-rules').evaluate('b=>b.click()')
                    await asyncio.sleep(.6)
                    self.assertFalse(cap.panel_evidence)
                    await left.locator('#reset').click()
                    await left.locator('#rules p').evaluate("p=>p.innerHTML='<progress></progress>'")
                    await left.locator('#show-rules').click()
                    await page.clock.run_for(600)
                    await page.clock.fast_forward(60000)
                    self.assertFalse(cap.panel_evidence)
                    # 已打开的内页历经慢加载。关闭再由脚本显示不能继承上次真实点击。
                    await left.locator('#rules').evaluate('e=>e.hidden=true')
                    await left.locator('#rules').evaluate('e=>e.hidden=false')
                    await left.locator('#rules p').evaluate("p=>p.textContent='Three matching symbols on a payline award a win.'")
                    await page.clock.run_for(2600)
                    self.assertFalse(cap.panel_evidence)
                    await left.locator('#reset').click()
                    await left.locator('#rules p').evaluate("p=>p.innerHTML='<progress></progress>'")
                    await left.locator('#show-rules').click()
                    await page.clock.run_for(600)
                    await page.clock.fast_forward(60000)
                    await left.locator('#rules p').evaluate("p=>p.textContent='Three matching symbols on a payline award a win.'")
                    await page.clock.run_for(2600)
                    await self.wait_evidence(cap, 'rules')
                    await left.locator('#show-pay').click()
                    await left.locator('#pay p').evaluate("p=>p.textContent='No records available'")
                    await asyncio.sleep(.7)
                    self.assertNotIn('paytable',cap.panel_evidence)
                    await left.locator('#pay p').evaluate("""p=>{p.style.opacity=0;p.textContent='Wild pays 3 = 10 credits'}""")
                    await asyncio.sleep(.7)
                    self.assertNotIn('paytable',cap.panel_evidence)
                    await left.locator('#pay p').evaluate("p=>p.style.opacity=1")
                    await self.wait_evidence(cap, 'paytable')
                    self.assertFalse(other.panel_evidence)
                    first_entry=cap.panel_evidence['rules']['entry_row']
                    self.assertGreater(first_entry,0)
                    await left.locator('body').evaluate('()=>location.reload()')
                    await left.locator('#show-rules').wait_for()
                    self.assertFalse(cap.snapshot(False)['panel_evidence'])
                    self.assertEqual(len(cap.prior_panel_evidence),2)
                    for kind,button,panel in [('rules','rules','rules'),('paytable','pay','pay')]:
                        text='Three matching symbols on a payline award a win.' if kind=='rules' else 'Wild pays 3 = 10 credits'
                        await left.locator('#'+panel+' p').evaluate('(p,s)=>p.textContent=s',text)
                        await left.locator('#show-'+button).click()
                        await self.wait_evidence(cap,kind)
                        self.assertGreater(cap.panel_evidence[kind]['entry_row'],first_entry)
                    active=game_rows(Path(tmp),[cap.snapshot(False),other.snapshot(False)])[0]
                    self.assertEqual({e['kind'] for e in active['panel_evidence']},{'rules','paytable'})
                    await manager.finish(cap.fp_window_id)
                    saved=game_rows(Path(tmp))[0]
                    self.assertEqual(saved['archived_windows'],[dict(window_id=cap.fp_window_id,batch_id=cap.id)])
                    self.assertEqual(active['panel_evidence'], saved['panel_evidence'])
                    for e in saved['panel_evidence']:
                        self.assertEqual((e['game_id'],e['window_id'],e['batch_id']),('tes-108', cap.fp_window_id, cap.id))
                        self.assertRegex(e['content_sha256'], '^[0-9a-f]{64}$')
                finally:
                    await manager.close()
                    await browser.close()

    async def wait_evidence(self, cap, kind):
        for _ in range(60):
            if kind in cap.panel_evidence:
                return
            await asyncio.sleep(.05)
        self.fail('缺少已实际打开的面板证据：'+kind)
