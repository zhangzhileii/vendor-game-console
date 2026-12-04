"""关掉整个录制页，换一个新浏览器会话，用续抓按钮完成同款两窗各自的剩余次数。"""
import asyncio
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright, expect

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'recorder'))
from fp_game_library import game_rows
from fp_workspace_browser import attach_monitor, launch_browser, WorkspaceBrowser
from unittest.mock import patch
from fp_workspace_capture import attach_workspace
from managed_fixture import enqueue_batch, HELP_PANELS, select_spin_mode, with_live_recorder


async def main(ui,callback,mode='interrupted'):
    root=Path(os.environ['FP_CAPTURE_ROOT'])
    assert root.name.startswith('fp-spin-archives-')
    counts, players = Counter(), []
    async with async_playwright() as pw:
        browser=await launch_browser(pw,headless=True)
        for resumed in (False,True):
            ctx=await browser.new_context(service_workers='block')
            page=await ctx.new_page()
            async def route(r):
                url=urlsplit(r.request.url)
                if url.netloc==urlsplit(ui).netloc:
                    return await r.continue_()
                if url.hostname!='game.qa.invalid':
                    return await r.abort()
                player=parse_qs(url.query).get('player',[''])[0]
                if url.path=='/play':
                    if player in players and not resumed:
                        return await r.fulfill(content_type='text/html',body='<button disabled>Spin</button>'+HELP_PANELS)
                    players.append(player)
                    limit=99 if resumed else (1 if len(players)==1 else 3)
                    return await r.fulfill(content_type='text/html',body=f"""<button aria-pressed=true>Turbo</button>
                    <button id=reel>Spin</button><script>let n=0;
                    fetch('/game-api/buffalo-win/v2/GameInfo/Get',{{method:'POST'}});
                    reel.onclick=async e=>{{if(!e.isTrusted || reel.disabled)return;reel.disabled=true;
                    await fetch('/game-api/buffalo-win/v2/Spin?player='+encodeURIComponent({json.dumps(player)}),{{method:'POST'}});
                    if(++n<{limit})reel.disabled=false;}};</script>""" + HELP_PANELS)
                if url.path.endswith('/Spin'):
                    counts[player]+=1
                    bet=f'{player}-{counts[player]}'
                    result=await ctx.request.post(callback+'/api/v1/callbacks/fp/cashTransferInOut',data={
                        'operator_token':'test-merchant','secret_key':'test-only-secret','game_id':'108',
                        'player_name':player,'bet_id':bet,'parent_bet_id':bet,'bet_amount':1,
                        'win_amount':0,'transfer_amount':-1,'updated_time':1800000000000})
                    assert result.ok and (await result.json())['code']==0
                    await result.dispose()
                return await r.fulfill(json={'dt':{},'err':None})
            await ctx.route('**/*',route)
            if not resumed:
                await page.add_init_script("""let factory;
                  Object.defineProperty(window,'createGamePlanner',{
                    set(fn){factory=fn},get(){return options=>{
                      window.checkEntries=options.recoverFailedEntries;
                      return factory(options);
                    }}
                  });""")
            recorder=await attach_workspace(page,ui)
            monitor=await attach_monitor(page,ui)
            try:
                await page.goto(ui)
                spin=page.locator('#spin-target')
                await expect(spin).to_be_enabled()
                await select_spin_mode(page,'fixed')
                await spin.fill('0' if resumed else '5')
                async with page.expect_response(lambda r:r.url.endswith('/api/worklist') and r.request.method=='POST'):
                    await spin.press('Tab')
                cards=page.locator('article.game-window')
                if resumed:
                    if mode=='maintenance':
                        # 维护保存走原票重试。意外断开的总页才有中断组。
                        endpoint=ui.rstrip('/')+'/api/worklist'
                        book=await (await page.request.get(endpoint)).json()
                        tickets={t['id'] for t in book['queue']['blocked'] if t['gameId']=='tes-108'}
                        assert tickets
                        for ticket in tickets:
                            response=await page.request.post(endpoint,headers={'Origin':ui.rstrip('/')},
                                data={'action':'retry','id':ticket})
                            assert response.ok,await response.text()
                        await page.locator('#reload-catalog').click()
                    else:
                        button=page.locator('#resume-interrupted')
                        await expect(button).to_contain_text('（2）',timeout=15000)
                        await expect(button).to_have_attribute('title',re.compile('剩余 [24] 次'))
                        await button.click()
                    await expect(cards).to_have_count(2)
                    await page.wait_for_function("()=>Array.from(document.querySelectorAll('article[data-spin-target]')).map(c=>c.dataset.spinTarget).sort().join() === '2,4'")
                    await expect(cards).to_have_count(0,timeout=25000)
                else:
                    await page.locator('#game').select_option('tes-108')
                    await enqueue_batch(page,'tes-108',2)
                    await expect(cards).to_have_count(2)
                    for n in (1,3):
                        await expect(cards.filter(has_text=f'Spin {n}/5')).to_have_count(1,timeout=15000)
                    # 模拟刷新时原钱包已过期。禁止丢失进度或用旧导航的采集提示覆盖过期原因。
                    async def expired(route):
                        await route.fulfill(status=410,json={'message':'原游戏会话已失效。'})
                    refs=await cards.evaluate_all("nodes=>nodes.map(n=>({id:n.dataset.windowId,batch:n.dataset.captureBatch}))")
                    # 模拟单窗入场核验停滞。奖励有进展或有在途请求时不能刷新，同一计数最多两次。
                    await page.evaluate("""async ([ref])=>{
                      const real=window.__fpRefreshCapture, fetchOld=window.fetch, clock=Date.now;
                      const key='fp.return.'+ref.id+'.'+ref.batch;
                      let now=clock(), calls=0;
                      const p={lastSpinRow:1,rewardActivity:1};
                      const run={entered:true,phase:'failed',reason:'reload_entry',confirmed:1,target:5,
                        conditions:{activeProtocol:p}};
                      const book={watchdog:{entrySeconds:90,maxRetries:2},queue:{active:[{gameId:'tes-108'}]}};
                      const tick=async seconds=>{
                        now+=seconds*1000;
                        window.checkEntries(book);
                        await new Promise(resolve=>setTimeout(resolve,10));
                      };
                      try {
                        Date.now=()=>now;
                        window.__fpRefreshCapture=cmd=>{
                          if(cmd.scope==='window' && cmd.windows[0].id===ref.id) calls++;
                          return true;
                        };
                        window.fetch=(url,opts)=>String(url)==='/api/windows/'+ref.id+'/spin' &&
                          JSON.parse(opts.body).action==='read' ? Promise.resolve(ResponseMock()) : fetchOld(url,opts);
                        function ResponseMock(){return new Response(JSON.stringify(run),{status:200})}
                        await tick(0);p.rewardActivity++;await tick(91);await tick(89);
                        run.pendingAttempt='pending';await tick(3);await tick(100);
                        if(calls) throw Error('奖励推进或等待回执时误刷新');
                        delete run.pendingAttempt;
                        for(let i=0;i<3;i++){await tick(1);await tick(91)}
                        if(calls!==2) throw Error('同局刷新次数异常 '+calls);
                        run.confirmed++;await tick(1);await tick(91);
                        if(calls!==3) throw Error('新付费局没有恢复重试额度');
                      } finally {
                        window.__fpRefreshCapture=real;window.fetch=fetchOld;Date.now=clock;
                        sessionStorage.removeItem(key);
                      }
                    }""",refs)
                    manager=WorkspaceBrowser()
                    manager.page=page
                    with patch('fp_workspace_browser.ORIGIN',ui.rstrip('/')):
                        assert not (await manager.refresh(dict(scope='workspace',windows=refs[:1])))['ok']
                        assert not (await manager.refresh(dict(scope='window',windows=[dict(refs[0],batch='0'*32)])))['ok']
                        async with page.expect_response(lambda r:r.url.endswith('/'+refs[0]['id']+'/resume')) as reply:
                            assert (await manager.refresh(dict(scope='window',windows=refs[:1])))['ok']
                        assert (await reply.value).ok
                        assert not (await manager.refresh(dict(scope='window',windows=refs[:1])))['ok']
                        await page.wait_for_function("""refs=>refs.every(ref=>{
                          const node=document.querySelector('[data-window-id="'+ref.id+'"]');
                          return node && node.dataset.captureBatch===ref.batch && node.querySelector('iframe') &&
                            ['loading','waiting','unconfirmed','ready'].includes(node.querySelector('.window-state').dataset.state);
                        })""",arg=refs,timeout=12000)
                        # 总页重新加载时保留原窗和批次。模拟已保存的连接重试耗尽断点。
                        await page.evaluate("""id=>{
                          const key=Object.keys(sessionStorage).find(k=>{
                            try {return JSON.parse(sessionStorage.getItem(k)).windows.some(w=>w.id===id)}
                            catch(e){return false}
                          });
                          const saved=JSON.parse(sessionStorage.getItem(key));
                          saved.windows.find(w=>w.id===id).stopped='exhausted';
                          sessionStorage.setItem(key,JSON.stringify(saved));
                        }""",refs[0]['id'])
                        async with page.expect_response(lambda r:r.url.endswith('/'+refs[0]['id']+'/resume')) as retry:
                            await page.reload()
                        assert (await retry.value).ok
                        await page.wait_for_function("""refs=>refs.every(ref=>{
                          const node=document.querySelector('[data-window-id="'+ref.id+'"]');
                          return node && node.dataset.captureBatch===ref.batch && node.querySelector('iframe') &&
                            ['loading','waiting','unconfirmed','ready'].includes(node.querySelector('.window-state').dataset.state);
                        })""",arg=refs,timeout=12000)
                        # 一次恢复被拒后，仍能直接刷新失败卡片。只重试原窗，不另开玩家。
                        async def transient(route):
                            await route.fulfill(status=400,json={'message':'本次恢复暂不可用'})
                        first=refs[0]
                        endpoint='**/api/windows/'+first['id']+'/resume'
                        await page.route(endpoint,transient,times=1)
                        manager.recent_refresh.clear()
                        assert (await manager.refresh(dict(scope='window',windows=[first])))['ok']
                        failed=page.locator('[data-window-id="'+first['id']+'"] .window-state')
                        await expect(failed).to_have_attribute('data-state','failed',timeout=10000)
                        manager.recent_refresh.clear()
                        async with page.expect_response(lambda r:r.url.endswith('/'+first['id']+'/resume')) as retry:
                            for _ in range(40):
                                if (await manager.refresh(dict(scope='window',windows=[first])))['ok']:
                                    break
                                await asyncio.sleep(.1)
                            else:
                                raise AssertionError('连接失败后原窗未能再次刷新')
                        assert (await retry.value).ok
                        await expect(failed).to_have_attribute('data-state',re.compile('loading|waiting|unconfirmed|ready'))
                        await page.route('**/api/windows/*/resume',expired)
                        manager.recent_refresh.clear()  # 模拟单窗冷却结束
                        async with page.expect_navigation():
                            assert (await manager.refresh(dict(scope='workspace',windows=refs)))['ok']
                        assert not (await manager.refresh(dict(scope='workspace',windows=refs)))['ok']
                    for n in (1,3):
                        card=cards.filter(has_text=f'Spin {n}/5')
                        await expect(card.locator('.window-state')).to_contain_text('原游戏会话已失效',timeout=15000)
                    if mode=='maintenance':
                        with patch('fp_workspace_browser.ORIGIN',ui.rstrip('/')):
                            assert not (await manager.refresh(dict(scope='save-workspace',windows=refs[:1])))['ok']
                            await expect(cards).to_have_count(2)
                            assert (await manager.refresh(dict(scope='save-workspace',windows=refs)))['ok']
                            await expect(cards).to_have_count(0,timeout=30000)
            finally:
                await page.close()
                await monitor.close()
                await recorder.close()
                await ctx.close()
            if not resumed:
                assert game_rows(root)[0]['session_count']==2
        await browser.close()
    assert len(set(players))==4 and sorted(counts[p] for p in players[:2])==[1,3]
    assert sorted(counts[p] for p in players[2:])==[2,4]
    assert game_rows(root)[0]['session_count']==4
    print(json.dumps(dict(paid=sum(counts.values()),sessions=4)))


if __name__=='__main__':
    asyncio.run(with_live_recorder(main(*sys.argv[1:])))
