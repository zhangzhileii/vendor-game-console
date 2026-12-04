"""隔离 Chromium 与本机模拟厂商；每个被测 Spin 必须来自受信任的原生输入。"""
import asyncio
import json
import os
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from playwright.async_api import async_playwright, expect

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'recorder'))
from fp_workspace_browser import attach_monitor, launch_browser
from fp_workspace_capture import attach_workspace
from fp_game_library import game_rows
import fp_workspace_capture
import fp_spin_driver
from managed_fixture import enqueue_batch, HELP_PANELS, select_spin_mode, wait_for_capture_complete, with_live_recorder

CLIENT = """<!doctype html><meta charset=utf-8><progress></progress>
<div role=dialog><p>Tutorial</p><button id=close>Got it</button></div><button id=reel>Spin</button>
<button id=fast>Turbo</button><button id=options>Spin Options</button><output id=speed-toast></output>
<section role=dialog id=speed-panel hidden><h2>Spin Options</h2><p>Spin Speed</p>
<button id=normal>Normal</button><button id=choose aria-pressed=false>Turbo</button>
<button id=close-speed>Close</button><button id=auto-start>Start Auto Spin</button></section>
<canvas id=GameCanvas width=120 height=200></canvas>
<script>
const player=new URL(location.href).searchParams.get('player');
let inputCount = 0;
fetch('/game-api/buffalo-win/v2/GameInfo/Get',{method:'POST'});
const progress=document.querySelector('progress'), modal=document.querySelector('[role=dialog]'), reel=document.querySelector('#reel');
const mode='SPEED_MODE', fast=document.querySelector('#fast'), options=document.querySelector('#options'),
  panel=document.querySelector('#speed-panel'), choice=document.querySelector('#choose'), toast=document.querySelector('#speed-toast');
let turbo=mode==='on' || mode==='toast' || mode==='open-on';
const settingsMode=['settings','open-on','open-off'].includes(mode);
fast.hidden=mode==='absent'||settingsMode||mode==='canvas';options.hidden=!settingsMode;
if(mode!=='toast')fast.setAttribute('aria-pressed',turbo);
function speedEvent(e,kind){if(!e.isTrusted || !modal.hidden || !progress.hidden) fetch('/bad');fetch('/speed/'+kind+'/'+player)}
fast.onclick=e=>{speedEvent(e,'toggle');turbo=!turbo;if(mode==='toast')toast.textContent=turbo?'Turbo Spin Enabled':'Turbo Spin Disabled';
  else fast.setAttribute('aria-pressed',turbo)};
options.onclick=e=>{speedEvent(e,'open');panel.hidden=false;reel.disabled=true};
choice.onclick=e=>{speedEvent(e,'select');turbo=true;choice.setAttribute('aria-pressed','true')};
document.querySelector('#close-speed').onclick=e=>{speedEvent(e,'close');panel.hidden=true;reel.disabled=false};
document.querySelector('#auto-start').onclick=()=>fetch('/bad');
document.querySelector('#close').onclick=e=>{
  if(!progress.hidden || !e.isTrusted) {fetch('/bad');return}
  fetch('/dismiss/'+player);
  const finish=()=>{
    modal.hidden=true;
    if(mode==='open-on'||mode==='open-off'){
      panel.hidden=false;reel.disabled=true;choice.setAttribute('aria-pressed',String(turbo));
    }
  };
  if(mode==='open-on')setTimeout(finish,900);else finish();
};
async function takeSpin(e){
  if(!e.isTrusted || !progress.hidden || !modal.hidden || !panel.hidden || (!turbo && mode!=='absent') || reel.disabled) {fetch('/bad');return}
  if(++inputCount===MISS_AT){fetch('/missed/'+player);return}
  reel.disabled=true;
  const later=performance.now()+REEL_DELAY;
  requestAnimationFrame(function frame(time){if(time>=later)reel.disabled=false;else requestAnimationFrame(frame)});
  const cancelled=requestAnimationFrame(()=>fetch('/bad'));cancelAnimationFrame(cancelled);
  await fetch('/game-api/buffalo-win/v2/spin?player='+encodeURIComponent(player),{method:'POST'});
}
if (CANVAS_CONTROL) {
  reel.hidden=true;
  const canvas=document.querySelector('canvas'), at=(x,y)=>({activeInHierarchy:true,convertToWorldSpaceAR:()=>({x,y})});
  const control={__classname__:'SpinButtonViewController',get enabled(){return !reel.disabled},
    circleCollider:{node:at(72,36),radius:10},iconSprite:{node:at(20,180)}};
  const button={...at(25,130),name:'spin_button_controller',width:40,height:40,anchorX:.5,anchorY:.5,
    children:[],_components:[control]};
  window.cc={v2:(x,y)=>({x,y}),game:{canvas},director:{getScene:()=>({children:[button]})},
    Camera:{findCamera:()=>({getWorldToScreenPoint:p=>p})},
    view:{getViewportRect:()=>({x:0,y:0}),getScaleX:()=>1,getScaleY:()=>1}};
  canvas.onclick=e=>{
    if(Math.hypot(e.offsetX-72,e.offsetY-164)>10){fetch('/bad');return}
    takeSpin(e);
  };
} else {
  reel.onclick=takeSpin;
}
if(mode==='canvas'){
  const canvas=document.querySelector('canvas');
  const sw={name:'turbo_spin_button',width:28,height:28,anchorX:.5,anchorY:.5,activeInHierarchy:true,
    convertToWorldSpaceAR:()=>({x:28,y:28}),children:[],_components:[{interactable:true},
    {get spriteFrame(){return {name:turbo?'turboOn':'turboOff'}}}]};
  window.cc={v2:(x,y)=>({x,y}),game:{canvas},director:{getScene:()=>({children:[sw]})},
    Camera:{findCamera:()=>({getWorldToScreenPoint:p=>p})},view:{getViewportRect:()=>({x:0,y:0}),getScaleX:()=>1,getScaleY:()=>1}};
  canvas.onclick=e=>{if(Math.hypot(e.offsetX-28,e.offsetY-172)>12){fetch('/bad');return}
    speedEvent(e,'toggle');turbo=!turbo};
}
fetch('/images/fixture.png').then(r=>r.arrayBuffer());
if(REPORT_PROGRESS) {
  progress.max=100; progress.value=0;
  const timer=setInterval(()=>{progress.value+=7;if(progress.hidden)clearInterval(timer)},400);
}
setTimeout(()=>{progress.hidden=true},LOAD_TIME);
</script>""" + HELP_PANELS


async def main(ui, callback, quantity, target):
    root = Path(os.environ['FP_CAPTURE_ROOT'])
    assert root.name.startswith('fp-spin-archives-')
    tally, requests, missed, dismissed, players, bad = Counter(), Counter(), [], [], [], []
    modes, speeds = {}, {}
    loading, peak_loads = set(), 0
    unblocked = asyncio.Event()
    check_menus = quantity == 1 and target == 2
    paytable_requested, release_paytable = asyncio.Event(), asyncio.Event()
    last_wallet, release_spin = asyncio.Event(), asyncio.Event()
    saves = []
    original_publish = fp_workspace_capture.publish_staged

    def save(root_dir,folder):
        saves.append(folder.name)
        if len(saves)==1:
            raise OSError('模拟首次归档暂不可写')
        return original_publish(root_dir,folder)

    async with async_playwright() as pw:
        browser = await launch_browser(pw, headless=True)
        context = await browser.new_context(service_workers='block')
        page = await context.new_page()
        async def route(request):
            nonlocal peak_loads
            url = urlsplit(request.request.url)
            if url.netloc == urlsplit(ui).netloc:
                if request.request.method=='DELETE' and url.path.startswith('/api/windows/'):
                    wid=url.path.rsplit('/',1)[-1]
                    if not await page.locator('article[data-window-id="'+wid+'"]').count():
                        bad.append('关闭请求发出前窗格已移除')
                return await request.continue_()
            if url.hostname != 'game.qa.invalid':
                return await request.abort()
            if url.path in ('/play','/108/index.html'):
                player = parse_qs(url.query)['player'][0]
                if url.path=='/play':
                    players.append(player)
                    loading.add(player)
                    peak_loads = max(peak_loads,len(loading))
                    if quantity==2 and len(players)==2:
                        # 首转漏点必须有本窗数字入口及同帧 GameInfo。保留子帧边框、偏移和缩放。
                        return await request.fulfill(content_type='text/html',body=('<!doctype html><iframe '
                            'style="width:94%;height:270px;margin:6px;border:3px solid;transform:scale(.94);transform-origin:0 0" '
                            'src="/108/index.html?player='+player+'"></iframe>'))
                nested = quantity==2 and player!=players[0]
                html=CLIENT.replace('LOAD_TIME','5500').replace('REPORT_PROGRESS','false' if player==players[0] else 'true')
                modes[player]=['off','settings','on','toast','absent','canvas','off','settings','open-on','open-off'][players.index(player)]
                html=html.replace('SPEED_MODE',modes[player])
                missed_input = 501 if target==1000 else int(nested)
                html=html.replace('MISS_AT',str(missed_input)).replace('REEL_DELAY','10' if target==1000 else '300')
                html=html.replace('CANVAS_CONTROL','true' if nested else 'false')
                return await request.fulfill(content_type='text/html',body=html)
            if check_menus and url.path == '/qa/paytable':
                paytable_requested.set()
                await asyncio.wait_for(release_paytable.wait(),20)
            elif url.path.startswith('/dismiss/'):
                dismissed.append(url.path.split('/')[-1])
                loading.discard(dismissed[-1])
            elif url.path.startswith('/speed/'):
                _,_,kind,player=url.path.split('/')
                speeds.setdefault(player,[]).append(kind)
            elif url.path.startswith('/missed/'):
                missed.append(url.path.split('/')[-1])
            elif url.path.endswith('/spin'):
                player = parse_qs(url.query)['player'][0]
                requests[player] += 1
                # 同一付费局中，PG 的免费续转只返回游戏数据，不产生新的钱包回执。
                if quantity==2 and player==players[1] and requests[player] in (2,3):
                    step=requests[player]
                    return await request.fulfill(json={'dt':{'si':{'sid':str(step),'psid':'1','st':2,'nst':2 if step==2 else 1,'tb':0}},'err':None})
                tally[player] += 1
                count = tally[player]
                if quantity>1 and player==players[0] and count==1:
                    try:
                        await asyncio.wait_for(unblocked.wait(),22)
                    except asyncio.TimeoutError:
                        print('等候并发结算超时',await page.locator('.window-info').all_text_contents(),
                              '请求次数',list(requests.values()),'漏点次数',len(missed),flush=True)
                        raise
                stake = 0.01 if target==1000 else 1
                data = dict(operator_token='test-merchant',secret_key='test-only-secret',game_id='108',
                            player_name=player,bet_id=f'{player}-{count}',parent_bet_id=f'{player}-{count}',
                            bet_amount=stake,win_amount=0,transfer_amount=-stake,updated_time=1800000000000)
                for _ in range(2):
                    response=await context.request.post(callback+'/api/v1/callbacks/fp/cashTransferInOut',data=data)
                    assert response.ok and (await response.json())['code']==0
                    await response.dispose()
                if check_menus and count==target:
                    last_wallet.set()
                    await asyncio.wait_for(release_spin.wait(),18)
                if player!=players[0] and count==2:
                    unblocked.set()
            elif url.path == '/bad':
                bad.append(url.path)
            elif url.path == '/images/fixture.png':
                return await request.fulfill(content_type='application/octet-stream',body=b'original-static-fixture')
            return await request.fulfill(status=200,body='ok')

        await context.route('**/*',route)
        await page.goto('about:blank')
        capture = await attach_workspace(page,ui)
        monitor = await attach_monitor(page,ui)
        try:
            with (patch.object(fp_spin_driver,'ENTRY_TIMEOUT',2),
                  patch.object(fp_spin_driver,'POLL_INTERVAL',0.02 if target==1000 else fp_spin_driver.POLL_INTERVAL),
                  patch.object(fp_workspace_capture,'publish_staged',save)):
                await page.goto(ui)
                await page.evaluate("""() => {
                  window.measuredWindows = new Set();
                  window.addEventListener('vendor-console:game-aspect', e => {
                    const id=e.detail.windowId, f=document.querySelector('article[data-window-id="'+id+'"] iframe');
                    if(f && Math.abs(f.clientWidth/f.clientHeight - .6)<.003) measuredWindows.add(id);
                  });
                }""")
                spin = page.locator('#spin-target')
                await expect(spin).to_be_enabled()
                await select_spin_mode(page,'fixed')
                # 本用例验证两窗同时加载，其余排队。显式设置，避免依赖工作台默认值。
                loading_limit=page.locator('#load-concurrency')
                await expect(loading_limit).to_be_enabled()
                if await loading_limit.input_value()!='2':
                    await loading_limit.fill('2')
                    async with page.expect_response(lambda r:'/api/worklist' in r.url and r.request.method=='POST'):
                        await loading_limit.press('Tab')
                assert await spin.input_value()=='0'
                await spin.fill(str(target))
                async with page.expect_response(lambda r:'/api/worklist' in r.url and r.request.method=='POST'):
                    await spin.press('Tab')
                await page.locator('#game').select_option('tes-108')
                await enqueue_batch(page,'tes-108',quantity)
                cards=page.locator('article.game-window')
                await expect(cards).to_have_count(quantity)
                window_ids=await cards.evaluate_all('nodes=>nodes.map(n=>n.dataset.windowId)')
                await page.wait_for_function("n=>Array.from(document.querySelectorAll('article iframe')).filter(f=>f.src.startsWith('https://')).length===n",arg=min(2,quantity))
                if quantity>2:
                    await expect(page.locator(".window-state[data-state=queued]")).to_have_count(quantity-2)
                    geometry=await cards.evaluate_all("""cards=>{
                      const positions=()=>cards.map(c=>[c.offsetLeft,c.offsetTop,c.offsetWidth,c.offsetHeight]);
                      const c=cards[cards.length-1], f=c.querySelector('iframe'), before=positions();
                      for(const aspect of [1.8,9/16]) window.dispatchEvent(new CustomEvent('vendor-console:game-aspect',
                        {detail:{windowId:c.dataset.windowId,frameToken:f.dataset.frameToken,aspect}}));
                      return [before,positions()];
                    }""")
                    assert geometry[0]==geometry[1],geometry
                    # 用实际滚轮检查冷加载中的工作台仍能向下、向上滚动。
                    await page.evaluate('window.scrollTo(0,0)')
                    await page.mouse.move(3,180)
                    await page.mouse.wheel(0,360)
                    await page.wait_for_function('()=>window.scrollY>100',timeout=2000)
                    await page.mouse.wheel(0,-480)
                    await page.wait_for_function('()=>window.scrollY===0',timeout=2000)
                if quantity>1:
                    field = page.locator('#game' if quantity==10 else '#game-search')
                    await field.focus()
                    await page.evaluate('window.scrollTo(0,0)')
                    if quantity==10:
                        await page.keyboard.press('Alt+ArrowDown')
                        await expect(field).to_have_attribute('aria-expanded','true')
                        await expect(page.locator('#catalog-results')).to_be_visible()
                        field=page.locator('#result-list .game-result:focus')
                        await expect(field).to_have_count(1)
                        assert await cards.last.evaluate('c=>c.getBoundingClientRect().top>=innerHeight')
                        await field.evaluate('el=>{window.pickerChoice=el}')
                    else:
                        await page.keyboard.type('108')
                    await field.evaluate("""field=>{
                      window.fpInputTest={scrolls:[],blurs:0};
                      window.addEventListener('scroll',()=>{if(scrollY!==0) fpInputTest.scrolls.push(scrollY)});
                      field.addEventListener('blur',()=>fpInputTest.blurs++);
                    }""")
                async def card_for_player(player):
                    frame=next(f for f in page.frames if parse_qs(urlsplit(f.url).query).get('player')==[player])
                    host=await frame.frame_element()
                    try:
                        wid=await host.get_attribute('data-window-id')
                    finally:
                        await host.dispose()
                    return page.locator('article[data-window-id="'+wid+'"] .window-info')
                await cards.first.frame_locator('iframe').locator('#reel,iframe').first.wait_for(state='attached')
                first_frame=next(f for f in page.frames if parse_qs(urlsplit(f.url).query).get('player')==[players[0]])
                await first_frame.locator('#reel').wait_for(state='attached')
                await expect(await card_for_player(players[0])).to_contain_text('未进入游戏',timeout=12000)
                if quantity>1:
                    await expect(await card_for_player(players[1])).not_to_contain_text('未进入游戏',timeout=1000)
                if check_menus:
                    await asyncio.wait_for(last_wallet.wait(),20)
                    await expect(cards.first.locator('.window-info')).to_contain_text('等待最后一局奖励步骤及回包归档',timeout=8000)
                    assert not await first_frame.locator('#fixture-help').is_visible()
                    release_spin.set()
                    await asyncio.wait_for(paytable_requested.wait(),20)
                    row = page.locator('#queue-list [data-game-id="tes-108"]')
                    await expect(row.locator('.queue-state')).to_have_text('待打开菜单',timeout=7000)
                    await row.get_by_role('button',name='需满足条件',exact=True).hover()
                    facts = page.locator('#condition-panel .condition-fact')
                    await expect(facts.filter(has_text='规则页')).to_contain_text('已采集，待归档')
                    await expect(facts.filter(has_text='赔付表')).to_contain_text('待打开')
                    tab = await page.locator('html').get_attribute('data-workspace-tab')
                    refused = await page.request.post(ui+'/api/worklist',headers={'Origin':ui,'X-Workspace-Tab':tab},
                        data={'action':'status','gameId':'tes-108','status':'completed'})
                    assert refused.status == 409 and tally[players[0]] == target
                    await refused.dispose()
                    release_paytable.set()
                try:
                    await expect(cards).to_have_count(0,timeout=545000 if target==1000 else 55000)
                except AssertionError:
                    print('剩余测试窗',await cards.locator('.window-info').all_text_contents(),
                          '请求次数',list(requests.values()),'漏点次数',len(missed),flush=True)
                    raise
                assert set(await page.evaluate('Array.from(measuredWindows)'))==set(window_ids)
                assert peak_loads==min(2,quantity) and not loading, (peak_loads,len(loading))
                if quantity>1:
                    await expect(field).to_be_focused()
                    assert await page.evaluate('fpInputTest')=={'scrolls':[],'blurs':0}
                    if quantity==10:
                        assert await field.evaluate('el=>el===window.pickerChoice')
                        await page.keyboard.press('Escape')
                        await expect(page.locator('#catalog-results')).to_be_hidden()
                        await expect(page.locator('#game')).to_be_focused()
                    else:
                        await page.keyboard.type('0')
                        assert await field.input_value()=='1080'
                # 关窗回执与工作台读取已发布归档分开到达。
                book = await wait_for_capture_complete(page,ui,'tes-108')
                game = book['games']['tes-108']
                assert not game['canComplete'] and set(game['conditions']['archived'])=={'rules','paytable'}
                assert len(set(players))==quantity and sorted(dismissed)==sorted(players) and not bad
                expected={'off':['toggle'],'canvas':['toggle'],'settings':['open','select','close'],'on':[],'toast':[],'absent':[],
                          'open-on':['close'],'open-off':['select','close']}
                assert all(speeds.get(p,[])==expected[modes[p]] for p in players),(modes,speeds)
                assert missed == ([players[0]] if target==1000 else [players[1]] if quantity==2 else [])
                assert not capture.windows and not capture.saving
                archive=game_rows(root)[0]
                assert archive['available'] and archive['file_count']>0 and archive['session_count']==quantity
                assert len(saves)>=quantity+1
                manifest = json.loads((Path(archive['directory'])/'manifest.json').read_text('utf-8'))
                assert {e['kind'] for e in archive['panel_evidence']} == {'rules','paytable'}
                archived_spins = sum(row.get('method')=='POST' and urlsplit(row['url']).path.endswith('/spin')
                                     for row in manifest['rows'])
                assert archived_spins==quantity*target+(2 if quantity==2 else 0),archived_spins
                print(json.dumps(dict(confirmed=[tally[p] for p in players],archived=archive['session_count'],
                                      windowIds=window_ids,archivedSpins=archived_spins)))
        finally:
            release_spin.set()
            release_paytable.set()
            await monitor.close()
            await capture.close()
            await browser.close()


if __name__=='__main__':
    asyncio.run(with_live_recorder(main(sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]) if len(sys.argv)>4 else 2)))
