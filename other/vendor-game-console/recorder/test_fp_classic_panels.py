"""在隔离的录制窗口验证经典信息面板翻页、受信输入和其他布局回退。"""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from playwright.async_api import async_playwright

import capture_runtime
from fp_spin_driver import SpinDriver, WindowState
from fp_workspace_capture import attach_workspace
from game_probe import PROBE, PROBE_ARGS


CLASSIC = """<canvas width=400 height=300 style="width:200px;height:150px"></canvas><script>
const canvas=document.querySelector('canvas'), paths=new Map(), roots=[], colliders=[], clicks=[];
function node(path){
  if(paths.has(path))return paths.get(path);
  const parts=path.split('/'), name=parts.pop(), parent=parts.length && node(parts.join('/'));
  const n={name,activeInHierarchy:true,layer:1,components:[],transform:{children:[]}};
  Object.assign(n.transform,{gameObject:n,parent:parent && parent.transform});
  if(parent)parent.transform.children.push(n.transform);else roots.push(n);
  paths.set(path,n);return n;
}
const root='GameRoot/UI Root/XTRoot/Root/';
function hit(path,x,y){
  const n=node(root+path);
  const c={enabled:true,gameObject:n,transform:n.transform,x,y,GetTransformedCenterAndSize:()=>({center:{x:c.x,y:c.y,z:0}})};
  colliders.push(c);return c;
}
const spin=hit('GUI/Interface/TopBar/RightGroup/SpinButtons/StartSpin_Button',200,120);
const settings=hit('GUI/Interface/BottomBar/LeftContent/Settings/ButtonOpen/ButtonOpenExpanded',40,260);
const pay=hit('GUI/Interface/TopBar/Paytable/Paytable_Button_Open',340,40);
const next=hit('Paytable/Buttons/Next',60,210), close=hit('Paytable/Buttons/Close',60,40);
const buy=hit('GUI/Interface/BuyFeature',0,0);
const payout=node(root+'Paytable/Pages/Page1/Symbols/Symbol3/PaytableValuesLabel');
payout.components=[{_text:'5 x 100'}];
const rules=node(root+'Paytable/Pages/Page2/FSRules/Label');
rules.components=[{_text:'Three scatter symbols trigger the bonus feature.'}];
let covered=true;
next.enabled=close.enabled=payout.activeInHierarchy=rules.activeInHierarchy=false;
window.globalRuntime={sceneRoots:roots};
const camera={enabled:true,gameObject:{activeInHierarchy:true},cullingMask:2,WorldToScreenPoint:p=>p,ScreenToWorldPoint:p=>p};
window.globalRenderer={renderer:{view:canvas,width:400,height:300},orderedCameras:[camera]};
function at(p){
  if(covered && p.x===pay.x && p.y===pay.y)return buy;
  return colliders.find(c=>c.enabled && c.x===p.x && c.y===p.y);
}
window.globalColliderInputManager={colliders,getHoveredCollider:at};
canvas.onclick=e=>{
  const c=at({x:e.offsetX*2,y:e.offsetY*2});
  clicks.push((e.isTrusted?'':'untrusted:')+(c && c.gameObject.name));
  if(c===pay){next.enabled=close.enabled=payout.activeInHierarchy=true;pay.enabled=false}
  if(c===next){payout.activeInHierarchy=false;rules.activeInHierarchy=true}
};
</script>"""


class ClassicPanels(unittest.IsolatedAsyncioTestCase):
    async def test_driver_checks_real_hit_and_reads_distinct_visible_pages(self):
        origin='http://127.0.0.1:18180'
        game='https://classic.fixture'
        with tempfile.TemporaryDirectory() as tmp, patch.object(capture_runtime,'DATA',Path(tmp)):
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(args=['--site-per-process'])
                page=await browser.new_page()
                manager=await attach_workspace(page,origin)
                async def respond(route):
                    await route.fulfill(content_type='text/html',body=CLASSIC if route.request.url.startswith(game) else '<main></main>')
                await page.route('**/*',respond)
                try:
                    await page.goto(origin)
                    wid,token='1'*32,'2'*32
                    batch=await page.evaluate("""async ([id,token,game])=>{
                        const c=document.createElement('article');c.dataset.windowId=id;
                        c.innerHTML='<button class="window-close">关闭</button><span class="window-state" data-state="ready"></span><iframe width="500" height="340"></iframe>';
                        document.body.appendChild(c);const f=c.querySelector('iframe');
                        Object.assign(f.dataset,{windowId:id,frameToken:token,gameId:'tes-90020006'});
                        const cap=await window.__fpCaptureArm(f);c.dataset.captureBatch=cap.id;f.src=game;return cap.id;
                    }""",[wid,token,game])
                    await page.frame_locator('iframe').locator('canvas').wait_for()
                    frame=page.frames[-1]
                    lock=asyncio.Lock()
                    driver=SpinDriver(page,origin,lambda _:lock)
                    state=WindowState(since=0)
                    card=dict(id=wid,token=token,batch=batch)
                    cap=manager.windows[wid]
                    async def read(card,action,**kwargs):
                        self.assertEqual(action,'read')
                        missing=[k for k in ('rules','paytable') if k not in cap.panel_evidence]
                        return {'phase':'ready','confirmed':1,'conditions':{'missing':missing}}
                    driver.call=read
                    async def collect():
                        state.panel_check_at=0
                        await driver.collect_panels(card,state,await read(card,'read'),asyncio.get_running_loop().time())
                    await collect()
                    self.assertEqual(await frame.evaluate('clicks'),[])
                    self.assertFalse(cap.panel_evidence)
                    # 与初始布局不同的位置。被购买控件盖住时绝不能点透。
                    await frame.evaluate('covered=false;pay.x=100;pay.y=230')
                    snapshot=await frame.evaluate(PROBE,{**PROBE_ARGS,'classicMenu':True})
                    self.assertTrue(snapshot.get('classic',{}).get('canOpen'),snapshot)
                    self.assertTrue(await driver.current(card),(card,await page.locator('article').inner_html()))
                    self.assertIn(frame,await driver.game_frames(card))
                    await frame.evaluate("window.events=[];for(const t of ['pointerdown','pointerup','click'])document.addEventListener(t,e=>events.push([t,e.clientX,e.clientY]),true)")
                    await collect()
                    self.assertTrue(state.panel_action,(await frame.evaluate(PROBE,{**PROBE_ARGS,'want':'classicOpen'}),await frame.evaluate('events')))
                    for _ in range(28):
                        await asyncio.sleep(.15)
                        if set(cap.panel_evidence)=={'rules','paytable'}:break
                        await collect()
                    self.assertEqual(await frame.evaluate('clicks'),['Paytable_Button_Open','Next'],await frame.evaluate('events'))
                    self.assertEqual(set(cap.panel_evidence),{'rules','paytable'})
                    self.assertNotEqual(cap.panel_evidence['rules']['content_sha256'],cap.panel_evidence['paytable']['content_sha256'])
                    # 不匹配经典引擎时从当前 DOM 重新识别入口。
                    await frame.evaluate("""()=>{delete window.globalRenderer;document.body.innerHTML='<button>Game rules</button>'}""")
                    snapshot=await frame.evaluate(PROBE,{**PROBE_ARGS,'classicMenu':True})
                    self.assertIsNone(snapshot['classic'])
                    self.assertTrue(snapshot['controls']['rules']['enabled'])
                finally:
                    await manager.close()
                    await browser.close()
