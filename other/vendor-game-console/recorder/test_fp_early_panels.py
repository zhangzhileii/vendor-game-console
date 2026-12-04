"""隔离浏览器内从普通单转入口验证提前打开、归还界面与保守回退。"""
import asyncio
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from playwright.async_api import async_playwright
from PIL import Image

import capture_runtime
from fp_early_panels import EarlyPanels, Opened
from fp_spin_driver import SpinDriver, WindowState
from fp_workspace_capture import attach_workspace
from game_probe import PROBE, PROBE_ARGS


DIRECT = """
<button id="spin-button">Spin</button>
<button aria-controls="r" data-show="r">Rules</button><button aria-controls="p" data-show="p">Paytable</button>
<section id=r role=dialog hidden><h2>Rules</h2><p>Three matching symbols win on the reels.</p><button>Close</button></section>
<section id=p role=dialog hidden><h2>Paytable</h2><p>Three symbols pay 5 x 20.</p><button>Close</button></section>
<script>
const clicks=[];let settledSpins=0;
document.addEventListener('click',e=>{
 if(!e.isTrusted)throw Error('未受信任的输入');
 const b=e.target;if(b.tagName!=='BUTTON')return;
 clicks.push(b.textContent);
 if(b.id==='spin-button'){settledSpins++;return;}
 if(b.dataset.show){const panel=document.getElementById(b.dataset.show);panel.hidden=false;return;}
 if(b.textContent==='Close')b.closest('section').hidden=true;
});
</script>"""

WALLET = """
<button id="spin-button">Spin</button><button aria-controls="user-profile" id="user-profile-button">Wallet</button>
<div id="user-profile" hidden>
  <div id="user-profile-content-container"><div id="wallet-list-view">Wallet</div>
    <div class="c1egbkgl" style="width:28px;height:28px"><i></i><i></i></div>
    <button id="user-profile-rules-button">Rules</button><button id="user-profile-paytable-button">Paytable</button>
    <button>Quit</button></div>
  <div id="user-profile-header" hidden><button><i></i></button><span></span></div>
  <section id="user-profile-rules-internal-page" hidden><div id="rules-container">Three matching symbols win on the reels.</div></section>
  <section id="user-profile-paytable-internal-page" hidden><div id="paytable-container">Three symbols pay 5 x 20.</div></section>
</div><script>
const clicks=[];let settledSpins=0;
const id=s=>document.getElementById(s), profile=id('user-profile'), wallet=id('user-profile-content-container'), head=id('user-profile-header');
document.addEventListener('click',e=>{
 if(!e.isTrusted)throw Error('未受信任的输入');
 const b=e.target.closest('button,.c1egbkgl');if(!b)return;
 if(b.id==='spin-button'){clicks.push('Spin');settledSpins++;}
 else if(b.id==='user-profile-button'){clicks.push('Wallet');profile.hidden=false;}
 else if(b.classList.contains('c1egbkgl')){clicks.push('Close wallet');profile.hidden=true;}
 else if(head.contains(b)){clicks.push('Back');profile.querySelectorAll('section').forEach(s=>s.hidden=true);head.hidden=true;wallet.hidden=false;}
 else if(b.textContent==='Rules'||b.textContent==='Paytable'){
  clicks.push(b.textContent);wallet.hidden=true;head.hidden=false;head.querySelector('span').textContent=b.textContent;
  id('user-profile-'+b.textContent.toLowerCase()+'-internal-page').hidden=false;
 }else clicks.push(b.textContent);
});
</script>"""


class EarlyCapture(unittest.IsolatedAsyncioTestCase):
    def test_panel_deadline_follows_new_evidence_but_expires_on_repeated_polls(self):
        state=WindowState(0,stall_seconds=20,gap_since=5,last_panel_progress=5)
        run={'conditions':{'observed':[]}}
        self.assertFalse(state.panel_gap_expired(run,{'ready':True},40))
        run['conditions']['observed']=['rules']
        self.assertFalse(state.panel_gap_expired(run,{'ready':True},82))
        self.assertFalse(state.panel_gap_expired(run,{'ready':True},126))
        self.assertTrue(state.panel_gap_expired(run,{'ready':True},127))
        run['conditions']['observed'].append('paytable')
        self.assertTrue(state.panel_gap_expired(run,{'ready':True},185))

    async def test_pending_paytable_allows_entry_and_wallet_recovery_before_spin(self):
        page=AsyncMock()
        driver=SpinDriver(page,'http://work.test',None)
        card=dict(id='a'*32,token='b'*32,batch='c'*32,ready=False,phase='waiting')
        run=dict(phase='ready',target=100,confirmed=0,entered=True,
                 conditions={'missing':['paytable']},decision={'action':'open_panels','panels':['paytable']})
        driver.call=AsyncMock(return_value=run)
        driver.early_menu=AsyncMock(return_value=False)
        driver.playable=AsyncMock(side_effect=[None,(object(),{})])
        driver.recover_visible_wallet=AsyncMock(return_value=True)
        driver.display=AsyncMock()
        driver.click_once=AsyncMock()
        state=WindowState(0)
        await driver.step_window(card,state)
        driver.recover_visible_wallet.assert_awaited_once()
        await driver.step_window(card,state)
        self.assertEqual(page.evaluate.await_args.args[1],
                         dict(windowId=card['id'],frameToken=card['token'],kind='ready'))
        driver.click_once.assert_not_awaited()

    def test_unverified_panels_remain_eligible_after_two_visits(self):
        state=WindowState(0,stall_seconds=20)
        state.visited_panel('rules',0)
        self.assertEqual(state.panel_goals(['rules','paytable'],5),['paytable'])
        state.visited_panel('rules',25)
        self.assertEqual(state.panel_goals(['rules'],50),[])
        self.assertEqual(state.panel_goals(['rules'],65),['rules'])
        self.assertEqual(state.panel_goals(['paytable'],65),['paytable'])

    async def test_background_game_draws_without_changing_visible_pixels_or_focus(self):
        css=(Path(__file__).resolve().parents[1]/'public/style.css').read_text('utf-8')
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(args=['--site-per-process'])
            try:
                page=await browser.new_page(viewport={'width':800,'height':600})
                async def serve(route):
                    if route.request.url.endswith('/style.css'):
                        await route.fulfill(body=css,content_type='text/css')
                        return
                    body=('<link rel=stylesheet href=/style.css><header class=topbar style="height:60px;background:linear-gradient(90deg,#142e33,#fff)">'
                          '<input id=search style="margin:20px"></header><main style="margin-top:1800px"><section class=window-area>'
                          '<div class=windows><article class="game-window recording-slot"><div class=frame-slot>'
                          '<iframe style="width:182px;height:324px" src="https://game.fixture/"></iframe></div></article></div></section></main>')
                    if route.request.url.startswith('https://game.fixture'):
                        body='<body style="background:red"><script>window.framesDrawn=0;requestAnimationFrame(function draw(){framesDrawn++;requestAnimationFrame(draw)})</script>'
                    await route.fulfill(body=body,content_type='text/html')
                await page.route('**/*',serve)
                await page.goto('http://work.fixture/')
                await page.locator('#search').focus()
                area={'x':0,'y':0,'width':32,'height':16}
                before=await page.screenshot(clip=area)
                frame=page.frames[1]
                initial=await frame.evaluate('framesDrawn')
                await page.locator('iframe').evaluate("el=>el.classList.add('offscreen-recording')")
                await frame.wait_for_function('n=>framesDrawn>=n+5',arg=initial,polling=100,timeout=5000)
                after=await page.screenshot(clip=area)
                self.assertEqual(Image.open(BytesIO(before)).tobytes(),Image.open(BytesIO(after)).tobytes())
                self.assertEqual(await page.evaluate("()=>[scrollY,document.activeElement.id,document.elementFromPoint(2,2).tagName]"),
                                 [0,'search','HEADER'])
            finally:
                await browser.close()

    async def test_visible_requested_page_waits_for_evidence_after_twelve_seconds(self):
        async with async_playwright() as pw:
            browser=await pw.chromium.launch()
            try:
                page=await browser.new_page()
                await page.set_content('<div id=panel><button>Close</button></div>')
                stamp=await page.evaluate('performance.timeOrigin')
                plan=await page.evaluate_handle("()=>({layer:document.querySelector('#panel')})")
                task=EarlyPanels(page.main_frame,('t','b',stamp,1),'rules')
                task.opened.append(Opened('rules',plan,0,seen=True))
                class Driver:
                    async def current(self,card):
                        return True
                self.assertTrue(await task.advance(Driver(),{'token':'t','batch':'b'},{'conditions':{'missing':['rules']}},30))
                self.assertEqual(task.opened[-1].closing.count,0)
                self.assertIn('正文采集确认',task.message)
                await task.dispose()
            finally:
                await browser.close()

    async def test_offscreen_prompt_animation_finishes_without_scrolling_or_advancing_paused_animation(self):
        clock=Path(__file__).with_name('fp-animation-frame.js')
        async with async_playwright() as pw:
            browser=await pw.chromium.launch()
            try:
                page=await browser.new_page(viewport={'width':800,'height':600})
                await page.add_init_script(path=str(clock))
                async def serve(route):
                    if route.request.url=='http://work.test/':
                        html='<div style="height:3000px"></div><iframe src="http://game.test/" style="width:150px;height:324px"></iframe>'
                    else:
                        html="""<style>@keyframes reveal{from{opacity:0}to{opacity:1}}
                          .gh-vrf-popup-anim{animation:reveal 220ms both}
                          .paused{animation:reveal 220ms paused both}</style>
                          <div class="gh-vrf-popup-anim">Ignore <span class="paused">Paused</span></div>"""
                    await route.fulfill(body=html,content_type='text/html')
                await page.route('**/*',serve)
                await page.goto('http://work.test/')
                frame=page.frames[1]
                await frame.evaluate('() => window.__fpRecorderFrameClock(true)')
                await frame.wait_for_function("() => getComputedStyle(document.querySelector('.gh-vrf-popup-anim')).opacity==='1'",
                                              polling=75,timeout=5000)
                self.assertEqual(await frame.locator('.paused').evaluate('e=>getComputedStyle(e).opacity'),'0')
                self.assertEqual(await page.evaluate('scrollY'),0)
            finally:
                await browser.close()

    async def test_compact_profile_mounts_after_its_canvas_button_then_returns_through_header(self):
        from test_fp_pg_manual_hit import SCENE
        async with async_playwright() as pw:
            browser=await pw.chromium.launch()
            try:
                page=await browser.new_page()
                await page.set_content(SCENE)
                await page.evaluate("""()=>{
                  ctl.activeInHierarchy=false;
                  node('Reels',scene,0,0);
                  node('wallet_button',scene,120,100,60,45)._components=[
                    {enabled:true,interactable:true,clickEvents:[{handler:'openUserProfileMenu'}]}];
                }""")
                state=await page.evaluate(PROBE,PROBE_ARGS)
                self.assertTrue(state['nativeGameMenu'])
                self.assertNotIn('spin',state['controls'])
                menu=await page.evaluate_handle(PROBE,{**PROBE_ARGS,'want':'early:menu'})
                self.assertTrue(await menu.evaluate('p=>p.pgMount'))
                await page.evaluate("""()=>{
                  const p=document.createElement('div');p.id='game-shell';
                  p.innerHTML='<div id=game-overlay><div id=user-profile><div id=user-profile-content-container>'+
                    '<div class=c1egbkgl style="width:32px;height:32px"><i></i><i></i></div>'+
                    '<div id=user-profile-rules-button>Rules</div><div id=user-profile-paytable-button>Paytable</div></div></div></div>';
                  document.body.prepend(p);
                }""")
                menu_query={**PROBE_ARGS,'ownedKind':'menu','ownedPlan':menu,'includePanelElement':True}
                self.assertTrue(await page.evaluate(PROBE,{**menu_query,'want':'ownedVisible'}))
                rules=await page.evaluate_handle(PROBE,{**PROBE_ARGS,'want':'early:rules'})
                self.assertTrue(await rules.evaluate('p=>p.pgTab'))
                await page.evaluate("""()=>{
                  const c=document.querySelector('#user-profile-content-container');
                  c.innerHTML='<div id=user-profile-header><button style="width:32px;height:32px"></button>Game Rules</div>'+
                    '<div id=user-profile-rules-internal-page><div class=rules><div id=rules-container>'+
                    'Three matching symbols on the reels pay a prize.</div></div></div>';
                }""")
                query={**PROBE_ARGS,'ownedKind':'rules','ownedPlan':rules,'includePanelElement':True}
                self.assertTrue(await page.evaluate(PROBE,{**query,'want':'ownedVisible'}))
                evidence=await page.evaluate(PROBE,{**PROBE_ARGS,'want':'panelContent'})
                self.assertIn('matching symbols',evidence['rules']['evidenceText'])
                back=await page.evaluate_handle(PROBE,{**query,'want':'ownedExit'})
                self.assertTrue(await back.evaluate("p=>p?.element===document.querySelector('#user-profile-header > button')"))
            finally:
                await browser.close()

    async def test_cocos_full_paytable_and_pointer_area_are_distinct_from_reel_symbols(self):
        # 61 与 1 的场景同时含每个格子的 payout_button 和侧栏的 PayoutButton。
        from test_fp_pg_manual_hit import SCENE
        async with async_playwright() as pw:
            browser=await pw.chromium.launch()
            try:
                page=await browser.new_page()
                await page.set_content(SCENE)
                await page.evaluate("""()=>{
                  const menu=node('setting_menu',scene,0,0), layer=node('MoreMenuLayer',menu,0,0);
                  const reels=node('Reels',scene,0,0);
                  for(let i=0;i<15;i++)node('payout_button',reels,20+i*10,180,8,8)._components=[{interactable:true}];
                  const p=node('PayoutButton',layer,235,190,56,56);
                  const hit=node('circleCollider',p,235,190,56,56);
                  hit.convertToWorldSpaceAR=o=>({x:hit.x+o.x,y:hit.y+o.y});
                  p._components=[{__classname__:'GenericSettingButton',circleCollider:hit}];
                  window.menuLayer=layer;
                }""")
                target=await page.evaluate_handle(PROBE,{**PROBE_ARGS,'want':'paytable'})
                try:
                    point=await target.evaluate('p=>p.point')
                    self.assertAlmostEqual(point['x'],235)
                    self.assertAlmostEqual(point['y'],70)
                finally:
                    await target.dispose()
                canvas=await page.locator('canvas').element_handle()
                try:
                    rect=await canvas.bounding_box()
                    for dx,expected in [(20,'paytable'),(32,None)]:
                        gesture=dict(target=canvas,x=rect['x']+235+dx,y=rect['y']+70)
                        self.assertEqual(await page.evaluate(PROBE,{**PROBE_ARGS,'want':'panelGesture','gesture':gesture}),expected)
                finally:
                    await canvas.dispose()
                await page.evaluate('menuLayer.activeInHierarchy=false')
                self.assertIsNone(await page.evaluate(PROBE,{**PROBE_ARGS,'want':'paytable'}))
            finally:
                await browser.close()

    async def drive_fixture(self,html,expected,has_evidence,preconfigure=None,stop_after=2,stale=False,known=(),on_menu=None):
        origin, game = 'http://127.0.0.1:18180','https://panels.fixture'
        with tempfile.TemporaryDirectory() as tmp, patch.object(capture_runtime,'DATA',Path(tmp)):
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(args=['--site-per-process'])
                try:
                    page = await browser.new_page()
                    manager = await attach_workspace(page,origin)
                    async def respond(route):
                        await route.fulfill(content_type='text/html',body=html if route.request.url.startswith(game) else '<main></main>')
                    await page.route('**/*',respond)
                    await page.goto(origin)
                    wid,token='1'*32,'2'*32
                    batch=await page.evaluate("""async ([id,token,game])=>{
                        const c=document.createElement('article');c.dataset.windowId=id;
                        c.innerHTML='<button class="window-close">关闭</button><span class="window-state" data-state="ready"></span><iframe width="600" height="350"></iframe>';
                        document.body.appendChild(c);const f=c.querySelector('iframe');
                        Object.assign(f.dataset,{windowId:id,frameToken:token,gameId:'tes-90020006'});
                        const cap=await window.__fpCaptureArm(f);c.dataset.captureBatch=cap.id;f.src=game;return cap.id;
                    }""",[wid,token,game])
                    await page.frame_locator('iframe').locator('#spin-button').wait_for()
                    frame=page.frames[-1]
                    if preconfigure:
                        await frame.evaluate(preconfigure)
                    cap=manager.windows[wid]
                    for kind in known:
                        cap.record_panel(kind,'已经采集的'+kind+'正文')
                    lock=asyncio.Lock()
                    driver=SpinDriver(page,origin,lambda _:lock)
                    claims=[]
                    async def call(card,action,**kwargs):
                        n=await frame.evaluate('settledSpins')
                        if action=='claim':
                            self.assertEqual(kwargs['expected'],n)
                            claims.append(n)
                            return {'granted':True}
                        self.assertEqual(action,'read')
                        missing=[kind for kind in ('rules','paytable') if stale or kind not in cap.panel_evidence]
                        return dict(target=8,confirmed=n,phase='ready',entered=True,
                                    conditions=dict(missing=missing,activeProtocol=dict(entryRow=1,roundOpen=False,
                                        winningRounds=0,losingRounds=n)))
                    driver.call=call
                    state=WindowState(since=0)
                    card=dict(phase='ready',ready=True,id=wid,token=token,batch=batch)
                    for _ in range(120):
                        await driver.step(card,state)
                        if on_menu and await frame.evaluate("clicks.includes('Wallet')"):
                            cap.record_panel(on_menu,'菜单打开期间收到的'+on_menu+'正文')
                            on_menu=None
                        if await frame.evaluate('settledSpins') >= stop_after:break
                        await asyncio.sleep(.08)
                    self.assertEqual(await frame.evaluate('clicks'),expected)
                    self.assertEqual(claims,list(range(stop_after)))
                    self.assertEqual(set(cap.panel_evidence),{'rules','paytable'} if has_evidence else set())
                finally:
                    if 'manager' in locals():
                        await manager.close()
                    await browser.close()

    async def test_direct_closes_owned_dialog_and_resumes(self):
        await self.drive_fixture(DIRECT,['Rules','Close','Paytable','Close']+['Spin']*8,True,stop_after=8)

    async def test_pg_wallet_uses_header_then_cross_and_resumes(self):
        await self.drive_fixture(WALLET,['Wallet','Rules','Back','Close wallet','Wallet','Paytable','Back','Close wallet','Spin','Spin'],True)

    async def test_only_paytable_missing_despite_stale_queue(self):
        await self.drive_fixture(WALLET,['Wallet','Paytable','Back','Close wallet','Spin','Spin'],True,stale=True,known=('rules',))

    async def test_only_rules_missing_despite_stale_queue(self):
        await self.drive_fixture(WALLET,['Wallet','Rules','Back','Close wallet','Spin','Spin'],True,stale=True,known=('paytable',))

    async def test_both_already_captured_leave_wallet_closed(self):
        await self.drive_fixture(WALLET,['Spin','Spin'],True,stale=True,known=('rules','paytable'))

    async def test_returns_from_panel_translated_offscreen_without_reloading(self):
        html=DIRECT.replace("b.closest('section').hidden=true","b.closest('section').style.transform='translateX(-200vw)'")
        await self.drive_fixture(html,['Rules','Close','Spin','Spin'],True,known=('paytable',))

    async def test_pg_wallet_ignores_native_cross_twice_then_accepts_its_own_dom_exit(self):
        html=WALLET.replace("if(!e.isTrusted)throw", "if(!e.isTrusted && !e.target.matches('.c1egbkgl'))throw")
        setup="""()=>document.addEventListener('click',e=>{
          if(e.isTrusted && e.target.closest('.c1egbkgl')){clicks.push('Ignored cross');e.stopImmediatePropagation()}
        },true)"""
        await self.drive_fixture(html,['Wallet','Paytable','Back','Ignored cross','Ignored cross','Close wallet','Spin','Spin'],
                                 True,setup,known=('rules',))

    async def test_target_captured_while_menu_opens_returns_without_opening_it(self):
        await self.drive_fixture(WALLET,['Wallet','Close wallet','Spin','Spin'],True,stale=True,known=('rules',),on_menu='paytable')

    async def test_stale_missing_does_not_reopen_captured_pages(self):
        await self.drive_fixture(DIRECT,['Rules','Close','Paytable','Close']+['Spin']*3,True,stop_after=3,stale=True)

    async def test_return_controls_rebuilt_and_first_close_ignored(self):
        setup="""() => {
          const cross=document.querySelector('.c1egbkgl');
          head.addEventListener('click',()=>cross.replaceWith(cross.cloneNode(true)),{once:true});
          let first=true;
          document.addEventListener('click',event=>{
            if(first && event.target.closest('.c1egbkgl')){
              first=false;clicks.push('Ignored close');event.stopImmediatePropagation();
            }
          },true);
        }"""
        await self.drive_fixture(WALLET,['Wallet','Rules','Back','Ignored close','Close wallet',
                                        'Wallet','Paytable','Back','Close wallet','Spin','Spin'],True,setup)

    async def test_recovers_wallet_already_open_on_attachment(self):
        await self.drive_fixture(WALLET,['Rules','Back','Close wallet','Wallet','Paytable','Back','Close wallet','Spin','Spin'],True,
                                 '()=>{profile.hidden=false}')

    async def test_controls_first_available_after_a_spin(self):
        setup="""() => {
          const controls=document.querySelectorAll('[data-show]');
          controls.forEach(b=>b.hidden=true);
          document.getElementById('spin-button').addEventListener('click',()=>controls.forEach(b=>b.hidden=false));
        }"""
        await self.drive_fixture(DIRECT,['Spin','Rules','Close','Paytable','Close','Spin'],True,setup)

    async def test_unverifiable_exit_and_canvas_only_leave_original_spin_path(self):
        setup="""() => {
          document.querySelector('#r').insertAdjacentHTML('beforeend','<button>Back</button>');
          document.querySelector('[data-show=p]').remove();document.body.insertAdjacentHTML('beforeend','<canvas></canvas>');
        }"""
        await self.drive_fixture(DIRECT,['Spin','Spin'],False,setup)

    async def test_intervening_unrelated_dialog_remains_until_game_removes_it(self):
        setup="""() => {
          document.querySelector('#r button').addEventListener('click',()=>{
            const box=document.createElement('section');box.setAttribute('role','dialog');
            box.innerHTML='<h2>Game notice</h2><p>Temporary status</p><button>Close</button>';
            document.body.appendChild(box);setTimeout(()=>box.remove(),1100);
          });
        }"""
        await self.drive_fixture(DIRECT,['Rules','Close','Paytable','Close','Spin','Spin'],True,setup)
