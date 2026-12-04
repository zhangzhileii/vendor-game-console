"""验证 PG 手动单转节点的识别、自动区互斥及早菜单所需的本窗网络状态。"""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from playwright.async_api import async_playwright

from fp_early_panels import EarlyPanels
from fp_spin_driver import HAS_ENTRY_GATE, PgTraffic, SpinDriver, WindowState
from game_probe import PROBE, PROBE_ARGS


SCENE = """<canvas id=GameCanvas width=300 height=260></canvas><script>
const canvas=document.querySelector('canvas'), inputs=[];
function node(name,parent,x,y,w=0,h=0){
  const n={name,parent,activeInHierarchy:true,opacity:255,scaleX:1,scaleY:1,width:w,height:h,anchorX:.5,anchorY:.5,
    x,y,children:[],_components:[],convertToWorldSpaceAR:()=>({x:n.x,y:n.y})};
  if(parent)parent.children.push(n);return n;
}
const scene=node('Game',null,0,0), ctl=node('spin_button_controller',scene,0,0);
const hit=node('spin_button_collider',ctl,180,100,40,40), auto=node('auto_spin_button_collider',ctl,180,100,40,40);
const eventList={callbackInfos:[{callback(){}}]};
hit._bubblingListeners={_callbackTable:{touchstart:eventList,touchend:eventList}};auto.activeInHierarchy=false;
const arrow={name:'arrow'}, comp={__classname__:'SpinButtonViewController',node:ctl,enabled:true,enabledInHierarchy:true,
  normalSpinCollider:hit,autoSpinCollider:auto,spinArrowSprite:{spriteFrame:arrow},normalArrowSF:arrow};ctl._components=[comp];
window.cc={v2:(x,y)=>({x,y}),director:{getScene:()=>scene},game:{canvas},
  Camera:{findCamera:()=>({getWorldToScreenPoint:p=>p})},view:{getViewportRect:()=>({x:0,y:0}),getScaleX:()=>1,getScaleY:()=>1}};
canvas.onclick=e=>inputs.push([e.offsetX,e.offsetY,e.isTrusted]);
</script>"""


class PgManualSpin(unittest.IsolatedAsyncioTestCase):
    async def test_real_input_uses_manual_hit_and_rejects_other_modes(self):
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(args=['--site-per-process'])
            try:
                page=await browser.new_page()
                origin='http://127.0.0.1:18180'
                card=dict(id='1'*32,batch='2'*32,token='3'*32,phase='ready',ready=True)
                async def route(r):
                    body=SCENE if not r.request.url.startswith(origin) else f'''<article data-window-id="{card['id']}"
                        data-capture-batch="{card['batch']}"><button class=window-close></button><span class=window-state data-state=ready></span>
                        <iframe width=430 height=310 data-frame-token="{card['token']}" src="https://pg-collider.fixture/"></iframe></article>'''
                    await r.fulfill(body=body,content_type='text/html')
                await page.route('**/*',route)
                await page.goto(origin)
                frame=page.frames[-1]
                state=WindowState(since=0)
                lock=asyncio.Lock()
                driver=SpinDriver(page,origin,lambda _:lock)
                driver.call=AsyncMock(return_value={'granted':True})
                query={**PROBE_ARGS,'want':'spin','requirePlayable':True}
                for off,on in [
                    ('auto.activeInHierarchy=true','auto.activeInHierarchy=false'),
                    ('comp.spinArrowSprite.spriteFrame={}','comp.spinArrowSprite.spriteFrame=arrow'),
                    ('hit.parent=scene','hit.parent=ctl'),
                    ('hit._bubblingListeners._callbackTable.touchend={callbackInfos:[]}','hit._bubblingListeners._callbackTable.touchend=eventList'),
                ]:
                    await frame.evaluate(off)
                    self.assertIsNone(await frame.evaluate(PROBE,query))
                    await frame.evaluate(on)
                await frame.evaluate('hit.x=147;hit.y=90')
                await driver.click_once(frame,card,state,{'confirmed':0})
                self.assertEqual(await frame.evaluate('inputs'),[[147,170,True]])
                self.assertEqual(driver.call.await_args.args[1],'claim')
                # 美洲野牛的控制器自身有 280×280 输入区域，旧版无需借用内部碰撞区。
                await frame.evaluate("""()=>{ctl.width=ctl.height=280;ctl.x=136;ctl.y=144;
                    delete comp.normalArrowSF;delete hit._bubblingListeners._callbackTable.touchstart}""")
                await driver.click_once(frame,card,state,{'confirmed':0})
                self.assertEqual(await frame.evaluate('inputs'),[[147,170,True],[136,116,True]])
                # 日月星辰的触摸回调属于专用控制器；同节点禁用的 cc.Button 并未接管操作。
                await frame.evaluate("""()=>{Object.assign(ctl,{width:190,height:190,x:115,y:77});
                    window.dsm={__classname__:'DSMSpinButtonController',node:ctl,enabled:true,enabledInHierarchy:true,
                      _mode:0,_animationState:1,_isInteractable:true,spinButtonHolder:{activeInHierarchy:true},
                      autoSpinHolder:{activeInHierarchy:false},arrowSF:arrow,arrowSprite:{spriteFrame:arrow}};
                    window.callback={target:dsm,callback(){}};
                    ctl._components=[dsm,{__classname__:'cc.Button',interactable:true,enabled:false}];
                    ctl._bubblingListeners={_callbackTable:{touchend:{callbackInfos:[callback]}}};}""")
                for off,on in [('dsm._isInteractable=false','dsm._isInteractable=true'),('dsm._mode=2','dsm._mode=0'),
                               ('dsm._animationState=2','dsm._animationState=1'),
                               ('dsm.autoSpinHolder.activeInHierarchy=true','dsm.autoSpinHolder.activeInHierarchy=false'),
                               ('callback.target=ctl','callback.target=dsm')]:
                    await frame.evaluate(off)
                    self.assertIsNone(await frame.evaluate(PROBE,query))
                    await frame.evaluate(on)
                await driver.click_once(frame,card,state,{'confirmed':0})
                self.assertEqual(await frame.evaluate('inputs'),[[147,170,True],[136,116,True],[115,183,True]])
            finally:
                await browser.close()

    async def test_macau_and_halloween_use_their_own_manual_touch_layer(self):
        async with async_playwright() as pw:
            browser=await pw.chromium.launch()
            try:
                page=await browser.new_page()
                await page.set_content(SCENE)
                await page.evaluate("""()=>{ctl.width=200;ctl.height=180;ctl.x=140;ctl.y=100;
                    Object.assign(comp,{__classname__:'DOMSpinButtonController',_mode:0,_animationState:1,_isInteractable:true,
                        spinButtonHolder:{activeInHierarchy:true},autoSpinHolder:{activeInHierarchy:false},
                        arrowSF:arrow,arrowSprite:{spriteFrame:arrow}});
                    ctl._bubblingListeners={_callbackTable:{touchend:{callbackInfos:[{target:comp,callback(){}}]}}};
                }""")
                async def available():
                    return (await page.evaluate(PROBE,PROBE_ARGS))['controls'].get('spin',{}).get('enabled',False)
                self.assertTrue(await available())
                await page.evaluate("comp.arrowSprite.spriteFrame={}")
                self.assertFalse(await available())
                await page.evaluate("""Object.assign(comp,{__classname__:'MHWSpinButtonController',_isTouching:false,
                    uiSpinNode:{activeInHierarchy:true},autoSpinNode:{activeInHierarchy:false}})""")
                self.assertTrue(await available())
                for off,on in [('comp._isTouching=true','comp._isTouching=false'),
                               ('comp._mode=1','comp._mode=0'),
                               ('comp._animationState=0','comp._animationState=1'),
                               ('comp.autoSpinNode.activeInHierarchy=true','comp.autoSpinNode.activeInHierarchy=false')]:
                    await page.evaluate(off)
                    self.assertFalse(await available())
                    await page.evaluate(on)
                await page.evaluate("ctl._bubblingListeners._callbackTable.touchend.callbackInfos[0].target={}")
                self.assertFalse(await available())
            finally:
                await browser.close()

    async def test_reward_and_in_flight_response_block_early_menu_even_if_report_is_stale(self):
        class Frame:
            pass
        frame=Frame()
        driver=SpinDriver(None,None,None)
        driver.pg_traffic[frame]=PgTraffic()
        for nst in [2,1]:
            driver.seen_pg_request(frame,True)
            self.assertFalse(driver.menu_idle(frame))
            response=AsyncMock()
            response.request.frame=frame
            response.body.return_value=('{"dt":{"si":{"nst":'+str(nst)+'}},"err":null}').encode()
            await driver.spin_response(response,None,driver.pg_traffic[frame],driver.pg_traffic[frame].spins)
            self.assertEqual(driver.menu_idle(frame),nst==1)

    async def test_reloaded_game_only_extends_watchdog_on_new_progress_per_stage(self):
        driver=SpinDriver(None,None,None)
        frame=AsyncMock()
        driver.game_frames=AsyncMock(return_value=[frame])
        state=WindowState(since=0,recovery_count=1,recovery_at=1)
        async def loading(phase,value):
            frame.evaluate.return_value={'busy':True,'loadPhase':phase,'loadProgress':value}
            self.assertIsNone(await driver.playable({},state))
        await loading('loadinggame',.85)
        self.assertGreater(state.recovery_at,1)
        state.recovery_at=1
        await loading('loadinggame',.72)
        self.assertEqual(state.recovery_at,1)
        await loading('loadingresources',.34)
        self.assertGreater(state.recovery_at,1)
        state.recovery_at=1
        await loading('loadinggame',.9)
        self.assertGreater(state.recovery_at,1)
        state.recovery_at=1
        state.waiting_receipt=True
        await loading('loadinggame',1)
        self.assertEqual(state.recovery_at,1)

    async def test_stable_idle_menu_precedes_decode_check_before_first_spin_and_after_unreadable_step(self):
        class Frame:
            async def evaluate(self, query, *args):
                if query==HAS_ENTRY_GATE:
                    return False
                return {'documentTime':12,'controls':{'spin':{'enabled':True},'menu':{'enabled':True}}}
        frame=Frame()
        driver=SpinDriver(None,None,None)
        driver.display=AsyncMock()
        driver.finish_capture=AsyncMock(side_effect=AssertionError('当前可操作菜单应先于后台预检等待'))
        driver.game_frames=AsyncMock(return_value=[frame])
        card=dict(id='1'*32,batch='2'*32,token='3'*32,phase='ready',ready=True)
        for count,protocol,missing in [(0,None,['rules','paytable']),
                (26,{'blocked':True,'checking':True,'roundOpen':None},['rules','paytable']),
                (997,None,['paytable'])]:
            run=dict(phase='ready',spinMode='dynamic',target=2000,confirmed=count,entered=True,
                     conditions={'activeProtocol':protocol,'missing':missing})
            driver.call=AsyncMock(return_value=run)
            state=WindowState(since=0)
            if count==997:
                earlier=asyncio.get_running_loop().time()-600
                state.visited_panel('paytable',earlier)
                state.visited_panel('paytable',earlier+60)
            with patch.object(EarlyPanels,'start',new_callable=AsyncMock,return_value=True) as started:
                await driver.step(card,state)
                started.assert_not_awaited()
                await driver.step(card,state)
                started.assert_awaited_once()
                self.assertEqual(state.early_panels.goal,missing[0])
