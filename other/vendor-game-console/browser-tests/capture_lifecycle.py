"""普通 18118 工作台 → 独立 worker → 同款两窗及另一款，隔离验证保存归属。"""
import asyncio
import io
import json
from pathlib import Path
import re
import secrets
import socket
import sys
import tempfile
from urllib.parse import urljoin, urlsplit
import zipfile

from playwright.async_api import async_playwright, expect

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'recorder'))
from fp_game_archive import write_archive_zip
from fp_game_library import published_directory
from managed_fixture import enqueue_batch

PG, PP='tes-108','tes-90020006'
DIRECTORIES={PG:'PG-美洲野牛',PP:'PP-古时代宝石 Megaways'}
CARDS='article.game-window'


async def wait_for_disk(path, condition=lambda _:True, timeout=12):
    for _ in range(int(timeout*20)):
        if path.is_file():
            value=json.loads(path.read_bytes()) if path.suffix=='.json' else None
            if condition(value):
                return value
        await asyncio.sleep(.05)
    raise AssertionError('未按时保存预期文件：'+str(path))


async def delegated(page,action):
    async with page.expect_response(lambda r:urlsplit(r.url).path=='/api/capture/open',timeout=30000) as response:
        await action()
    answer=await response.value
    assert answer.ok,(answer.status,await answer.text())
    await expect(page.locator(CARDS)).to_have_count(0)
    return answer.request.post_data_json


async def select(page,game):
    await page.locator('#brand').select_option('PG' if game==PG else 'PP')
    await page.locator('#game').select_option(game)


async def enqueue(page,game,quantity):
    await select(page,game)
    snapshot=await enqueue_batch(page,game,quantity)
    return next(item['id'] for item in snapshot['queue']['pending'] if item['gameId']==game)


async def game_state(page,game,predicate):
    for _ in range(90):
        result=await page.request.get(urljoin(page.url,'/api/worklist'))
        assert result.ok
        book=await result.json()
        state=book['games'][game]
        if predicate(state):
            return book
        await asyncio.sleep(.08)
    raise AssertionError((game,state,book['queue']))


async def highlight(page,game,opened,ready,phase='active'):
    await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    if not await page.locator('#catalog-results').is_visible():
        await page.locator('#browse-results').click()
    if not await page.locator('#queue-list').is_visible():
        await page.locator('#toggle-queue').click()
    cells=[page.locator('#result-list .game-result[data-game-id="'+game+'"]')]
    running=page.locator('#queue-list .batch-row[data-game-id="'+game+'"]').and_(
        page.locator('[data-phase="'+phase+'"]' if phase else '[data-phase="active"],[data-phase="mounted"]'))
    if phase == 'active':
        await expect(running).to_be_visible(timeout=10000)
        await expect(running.locator('.queue-state')).to_have_text('执行中')
    elif not phase:
        await expect(running).to_have_count(0,timeout=10000)
    for cell in cells:
        await expect(cell).to_have_attribute('data-open-count',str(opened),timeout=10000)
        await expect(cell).to_have_attribute('data-ready-count',str(ready),timeout=10000)
        badge=cell.locator('.mount-badge')
        if opened:
            await expect(badge).to_contain_text('已开窗')
            await expect(badge).to_be_visible()
        else:
            await expect(badge).to_be_hidden()
        if opened>ready:
            await expect(cell.locator('[data-stage=loading]')).to_contain_text(str(opened-ready))
        if ready:
            await expect(cell.locator('[data-stage=ready]')).to_contain_text(str(ready))


async def mounted(page):
    await expect(page.locator(CARDS)).to_have_count(3)
    cards={}
    for card in await page.locator(CARDS).all():
        wid=await card.get_attribute('data-window-id')
        game=await card.get_attribute('data-game-id')
        child=card.frame_locator('iframe').frame_locator('iframe')
        await expect(child.locator('#done')).to_have_text(game+'/'+wid)
        cards[wid]=game
    return cards


async def exercise(ui,cdp,root):
    async with async_playwright() as pw:
        browser=await pw.chromium.launch()
        try:
            ctx=await browser.new_context(service_workers='block')
            external=[]
            async def guard(route):
                parsed=urlsplit(route.request.url)
                if parsed.netloc==urlsplit(ui).netloc and parsed.scheme=='http':
                    return await route.continue_()
                external.append((parsed.hostname,parsed.port));await route.abort()
            await ctx.route('**/*',guard)
            normal=await ctx.new_page()
            await normal.goto(ui)
            await select(normal,PG)
            await expect(normal.locator('#start-next')).to_be_disabled()
            # 按升级前的状态初始化，继续验证首次就绪后的旧标记清理。
            result=await normal.request.post(ui+'/api/worklist',headers={'Origin':ui},
                data=dict(action='status',gameId=PG,status='failed'))
            assert result.ok,await result.text()
            await game_state(normal,PG,lambda s:s['status']=='failed')
            async with normal.expect_response(lambda r:urlsplit(r.url).path=='/api/capture/open',timeout=30000) as issued:
                first_batch=await enqueue(normal,PG,2)
            dispatch=await issued.value
            assert dispatch.ok,(dispatch.status,await dispatch.text())
            command=dispatch.request.post_data_json
            assert command['action']=='next' and command['batchId']==first_batch and len(command['operationId'])==32

            # CDP 只控制本测试 worker 独占的 Chromium；此浏览器由真实 worker.open 创建。
            remote=await pw.chromium.connect_over_cdp(cdp)
            assert len(remote.contexts)==1 and len(remote.contexts[0].pages)==1
            game_page=remote.contexts[0].pages[0]
            await expect(game_page.locator(CARDS)).to_have_count(2)
            await select(normal,PG)
            await game_state(normal,PG,lambda s:s['mountedCount']==2 and s['readyCount']==0 and s['status']=='failed')
            await highlight(normal,PG,2,0)
            await highlight(game_page,PG,2,0)
            # 先让一个游戏加载真实可见的旋转控件；监测器只读取状态，测试也不点击该按钮。
            for card in await game_page.locator(CARDS).all():
                await card.frame_locator('iframe').frame_locator('iframe').locator('#reel').evaluate('button=>button.hidden=false')
            await game_state(normal,PG,lambda s:s['readyCount']==2 and s['status']=='recording' and not s['manualStatus'])
            await highlight(normal,PG,2,2)
            await highlight(game_page,PG,2,2)
            duplicate=await enqueue(normal,PG,1)
            second_batch=await enqueue(normal,PP,1)
            await select(normal,PG)
            book=await game_state(normal,PG,lambda s:s['openCount']==2)
            ids=await mounted(game_page)
            assert sorted(ids.values())==[PG,PG,PP]
            # 同款可排下一批，当前仍有该款窗口时先处理其他待开游戏。
            # 本测试仅验收三窗归档，取消尚未开启的手动采集批次。
            batch_row=normal.locator('#queue-list [data-batch-id="'+duplicate+'"]')
            await batch_row.get_by_role('button',name=re.compile('^移出队列 ')).click()
            book=await game_state(normal,PP,lambda s:s['mountedCount']==1)
            assert {b['id'] for b in book['queue']['active']}=={first_batch,second_batch}
            assert not book['queue']['pending']
            target=normal.locator('#queue-list [data-batch-id="'+second_batch+'"]')
            async with normal.expect_response(lambda r:urlsplit(r.url).path=='/api/capture/workspace') as located:
                await target.get_by_role('button',name=re.compile('^定位窗口 ')).click()
            assert (await located.value).ok
            assert await game_page.locator(CARDS+'[data-game-id="'+PP+'"]').evaluate("""card=>{
                const r=card.getBoundingClientRect();
                return r.bottom>0 && r.top<innerHeight && !document.activeElement.closest('article.game-window');
            }""")
            assert await mounted(game_page) == ids
            await game_page.reload(wait_until='domcontentloaded')
            assert await mounted(game_page)==ids
            pg=[wid for wid,game in ids.items() if game==PG]
            pp=next(wid for wid,game in ids.items() if game==PP)
            def card(wid):return game_page.locator(CARDS+'[data-window-id="'+wid+'"]')
            def manifest(game):return root/DIRECTORIES[game]/'manifest.json'
            first=card(pg[0])
            await first.frame_locator('iframe').frame_locator('iframe').locator('body').evaluate('()=>window.startTail()')
            await wait_for_disk(root.parent/'holding')
            await first.locator('.window-close').click()
            await expect(first).to_be_visible()
            (root.parent/'release').touch()
            await expect(first).to_have_count(0,timeout=12000)
            partial=await wait_for_disk(manifest(PG),lambda m:len(m['fp_archive']['session_ids'])==1)
            assert not manifest(PP).exists()
            first_sid=partial['fp_archive']['session_ids'][0]
            assert partial['fp_archive']['sessions'][first_sid]['fp_window_id']==pg[0]
            await expect(card(pg[1])).to_have_count(1)
            await expect(card(pp)).to_have_count(1)
            book=await game_state(normal,PG,lambda s:s['mountedCount']==1 and s['openCount']==1)
            assert {b['gameId'] for b in book['queue']['active']}=={PG,PP}
            assert book['queue']['next'] is None
            await highlight(normal,PG,1,book['games'][PG]['readyCount'])
            await card(pp).locator('.window-close').click()
            await wait_for_disk(manifest(PP))
            await expect(card(pg[1])).to_have_count(1)
            await select(normal,PP)
            await game_state(normal,PP,lambda s:s['openCount']==0 and s['mountedCount']==0 and s['status']=='unmet')
            await highlight(normal,PP,0,0,phase=None)
            missing=await normal.request.post(urljoin(ui,'/api/capture/workspace'),headers={'Origin':ui},data={'gameId':PP})
            assert missing.status == 409,(missing.status,await missing.text())
            await expect(game_page.locator(CARDS)).to_have_count(1)
            await game_page.close()
            await wait_for_disk(manifest(PG),lambda m:len(m['fp_archive']['session_ids'])==2)
            book=await game_state(normal,PG,lambda s:s['openCount']==0 and s['mountedCount']==0 and s['status']=='unmet')
            assert not book['queue']['active'] and book['queue']['next'] is None
            await select(normal,PG)
            await highlight(normal,PG,0,0,phase=None)
            await expect(normal.locator('#start-next')).to_be_disabled()
            for game,folder in DIRECTORIES.items():
                wanted={wid for wid,g in ids.items() if g==game}
                path=published_directory(root,game)
                assert path==root/folder,(path,folder)
                output=io.BytesIO()
                write_archive_zip(path,output,include_har=True)
                with zipfile.ZipFile(output) as archive:
                    final=json.loads(archive.read('manifest.json'))
                    assert final==json.loads(manifest(game).read_bytes())
                    sessions=final['fp_archive']['sessions']
                    assert {s['fp_window_id'] for s in sessions.values()}==wanted
                    assert len(sessions)==len(wanted)
                    for sid,session in sessions.items():
                        wid=session['fp_window_id']
                        rows=[r for r in final['rows'] if r['fp_batch_id']==sid]
                        assert all(wid in urlsplit(r['url']).path for r in rows)
                        by_path={urlsplit(r['url']).path:r for r in rows}
                        for action in ('asset','info')+(('tail',) if wid==pg[0] else ()):
                            row=by_path['/'+action+'/'+game+'/'+wid]
                            assert archive.read(row['body'])==(action+':'+game+'/'+wid).encode()
                            if action=='info':
                                digest = row['fp_request_body_sha256']
                                ext = final['fp_archive'].get('object_extensions', {}).get(digest, '.bin')
                                assert archive.read('bodies/'+digest+ext)==(game+'/'+wid).encode()
            response=await ctx.request.get(ui+'/api/worklist')
            assert response.ok
            data=await response.json()
            for game in DIRECTORIES:
                # 该场景只访问盘面，归档完整仍需保留待补的两个菜单。
                assert data['games'][game]['autoStatus']=='unmet'
                assert set(data['games'][game]['conditions']['missing']) == {'rules','paytable'}
            assert not external and not (root.parent/'unexpected-requests').exists()
        finally:
            await browser.close()


async def legacy_window(ui,cdp,root):
    old=secrets.token_hex(16)
    async with async_playwright() as pw:
        browser=await pw.chromium.launch()
        try:
            ctx=await browser.new_context(service_workers='block')
            external=[]
            async def only_local(route):
                if urlsplit(route.request.url).netloc==urlsplit(ui).netloc:
                    return await route.continue_()
                external.append(urlsplit(route.request.url).netloc)
                await route.abort()
            await ctx.route('**/*',only_local)
            page=await ctx.new_page()
            await page.goto(ui)
            await expect(page.locator('#brand')).to_have_value('PG')
            tab=await page.evaluate("sessionStorage.getItem('vendor-game-workspace.tab.v1')")
            seed=await ctx.request.post(ui+'/api/windows/'+old+'/launch',
                headers={'Origin':ui,'X-Workspace-Tab':tab}, data={'gameId':PG,'operationId':secrets.token_hex(16)})
            assert seed.ok,seed.status
            await page.evaluate("""old=>sessionStorage.setItem('vendor-game-workspace.v1',JSON.stringify({
              windows:[{id:old,gameId:'tes-108',acknowledged:true,nextOperation:'resume',attempts:0}],
              closed:[],layout:'auto'}))""",old)
            calls=[]
            def observe(request):
                path=urlsplit(request.url).path
                if path.startswith('/api/windows/') or path=='/api/capture/open':
                    calls.append((request.method,path))
            page.on('request',observe)
            await page.reload()
            card=page.locator(CARDS+'[data-window-id="'+old+'"]')
            resume=card.get_by_role('button',name='在录制工作台打开')
            await expect(resume).to_be_enabled()
            await expect(card.locator('iframe')).to_have_count(0)
            assert not calls,calls

            receipts=[]
            async def drop_first(route):
                command=route.request.post_data_json
                assert command=={'action':'open','operationId':old,'gameId':PG,'quantity':1}
                result=await route.fetch(timeout=40000)
                assert result.ok,(result.status,await result.text())
                receipts.append(await result.json())
                if len(receipts)==1:
                    return await route.abort('connectionreset')
                await route.fulfill(response=result)
            await page.route('**/api/capture/open',drop_first)
            await resume.click()
            await expect(card.locator('.window-state')).to_contain_text('可再次点击',timeout=35000)
            await expect(card.locator('iframe')).to_have_count(0)
            remote=await pw.chromium.connect_over_cdp(cdp)
            target=remote.contexts[0].pages[0]
            new=receipts[0]['windowIds'][0]
            assert new!=old
            new_card=target.locator(CARDS+'[data-window-id="'+new+'"]')
            await expect(new_card.frame_locator('iframe').frame_locator('iframe').locator('#done')).to_have_text(PG+'/'+new)
            await resume.click()
            await expect(card).to_have_count(0)
            await expect(target.locator(CARDS)).to_have_count(1)
            assert receipts[0]==receipts[1] and len(receipts)==2
            attempt=[('DELETE','/api/windows/'+old),('POST','/api/capture/open')]
            assert calls==attempt*2,calls
            await highlight(page,PG,1,0,phase='mounted')
            await new_card.locator('.window-close').click()
            manifest=await wait_for_disk(root/DIRECTORIES[PG]/'manifest.json')
            sessions=manifest['fp_archive']['sessions']
            assert len(sessions)==1 and next(iter(sessions.values()))['fp_window_id']==new
            assert not external and not (root.parent/'unexpected-requests').exists()
        finally:
            await browser.close()


async def main(node,scenario):
    with tempfile.TemporaryDirectory(prefix='fp-lifecycle-') as directory:
        root=Path(directory)/'game'/'fp'
        root.mkdir(parents=True)
        with socket.socket() as s:
            s.bind(('127.0.0.1',0));port=s.getsockname()[1]
        server=await asyncio.create_subprocess_exec(node,str(HERE/'capture_console_fixture.mjs'),sys.executable,str(root),str(port),
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE)
        try:
            ui=(await asyncio.wait_for(server.stdout.readline(),8)).decode().strip()
            assert ui.startswith('http://127.0.0.1:'),ui
            await scenario(ui,'http://127.0.0.1:'+str(port),root)
        finally:
            (root.parent/'release').touch()
            server.stdin.close()
            await asyncio.wait_for(server.wait(),30)


if __name__=='__main__':
    asyncio.run(main(sys.argv[1],legacy_window if '--legacy-window' in sys.argv else exercise))
