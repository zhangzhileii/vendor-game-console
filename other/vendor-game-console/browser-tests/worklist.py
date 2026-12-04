"""使用隔离的工作台、抓取状态和 Chromium，按实际页面入口验证目录与批次。"""
import asyncio
from collections import Counter
from contextlib import AsyncExitStack
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'recorder'))
from managed_fixture import open_capture_settings, enqueue_batch, recorded_workspace
from window_sizes import geometry, same_size

CATALOG = json.loads((ROOT/'tes-catalog.json').read_text(encoding='utf-8'))['games']
BRANDS = Counter(g['brand'] for g in CATALOG)
CARDS = 'article.game-window'


async def read_worklist(page):
    tab = await page.evaluate("sessionStorage.getItem('vendor-game-workspace.tab.v1')")
    response = await page.request.get('/api/worklist', headers={'X-Workspace-Tab':tab})
    assert response.ok, response.status
    return await response.json()


async def wait_worklist(page, predicate, description):
    deadline = asyncio.get_running_loop().time() + 6
    while asyncio.get_running_loop().time() < deadline:
        state = await read_worklist(page)
        if predicate(state):
            return state
        await asyncio.sleep(.08)
    raise AssertionError((description, state['queue']))


async def dimensions(page):
    return await page.evaluate("""() => {
      const root=document.documentElement, box=document.querySelector('main').getBoundingClientRect();
      const cards=Array.from(document.querySelectorAll('article.game-window'),n=>n.getBoundingClientRect());
      return {width:root.clientWidth, overflow:root.scrollWidth-root.clientWidth,
        left:Math.round(box.left), right:Math.round(root.clientWidth-box.right),
        count:cards.length, columns:new Set(cards.map(r=>Math.round(r.left))).size,
        outside:cards.filter(r=>r.left<box.left-.5||r.right>box.right+.5).length};
    }""")


async def select_game(page, game_id):
    await page.locator('#game').select_option(game_id)
    await expect(page.locator('#game')).to_have_value(game_id)

async def listed_ids(page):
    return await page.locator('#game').evaluate("""el=>Array.from(el.options)
       .filter(o=>!o.hidden && !o.closest('optgroup[hidden]') && o.value.startsWith('tes-')).map(o=>o.value)""")


async def open_context(browser, ui, errors, mobile=False, managed_stack=None):
    ctx = await browser.new_context(base_url=ui, service_workers='block', has_touch=mobile, is_mobile=mobile,
        viewport=({'width':390, 'height':844} if mobile else {'width':1920,'height':1080}))
    await guard_context(ctx,ui,errors)
    page = await ctx.new_page()
    if managed_stack:
        await managed_stack.enter_async_context(recorded_workspace(page,ui))
    page.set_default_timeout(7000)
    page.on('pageerror', lambda e: errors.append(str(e)))
    await page.goto('/')
    await expect(page.locator('#capture-settings')).not_to_have_attribute('open','')
    await expect(page.locator('#enqueue')).to_be_visible()
    await expect(page.locator('#queue-filter')).to_have_value('current')
    await open_capture_settings(page)
    await expect(page.locator('#brand')).to_have_value('PG')
    return ctx, page

async def guard_context(context, ui, errors):
    async def route(request_route):
        url = urlsplit(request_route.request.url)
        if url.netloc == urlsplit(ui).netloc and url.scheme == 'http':
            return await request_route.continue_()
        if url.hostname == 'worklist-fixture.invalid' and url.scheme == 'https' and url.path.startswith('/play/'):
            return await request_route.fulfill(content_type='text/html', body='<!doctype html><title>隔离游戏窗口</title>')
        await request_route.abort('blockedbyclient')
        errors.append('页面发出未预期的外部请求：'+str(url.hostname))
    await context.route('**/*', route)


async def verify_catalog(page):
    brand, game, search = [page.locator(s) for s in ('#brand','#game','#game-search')]
    await expect(page.locator('#edit-status')).to_be_enabled()
    names = await brand.locator('option').evaluate_all('items=>items.map(x=>[x.value,x.label])')
    for name, total in BRANDS.items():
        label = dict(names).get(name, '')
        seen = 1 if name=='PG' else 0
        assert ('部分抓取' if seen else '从未抓取') in label and f'{seen}/{total}' in label, (name,label)
    pg = sorted('tes-'+g['externalId'] for g in CATALOG if g['brand']=='PG')
    assert sorted(await listed_ids(page)) == pg
    await page.locator('#status-filter').select_option('never_captured')
    assert sorted(await listed_ids(page)) == [i for i in pg if i!='tes-108']
    await page.locator('#status-filter').select_option('')
    for term in ('美洲野牛', 'Buffalo Win', '108'):
        await search.fill(term)
        assert 'tes-108' in await listed_ids(page)
    await search.fill('不存在于目录的测试名称')
    assert not await listed_ids(page)
    await search.fill('')
    await page.locator('#brand').select_option('PP')
    assert len(await listed_ids(page)) == BRANDS['PP']
    await page.locator('#brand').select_option('PG')

async def verify_covers(page, touch=False):
    browse = page.locator('#browse-results')
    if not await page.locator('#catalog-results').is_visible():
        await browse.click()
    await expect(page.locator('#more-results')).to_have_count(0)
    await expect(page.locator('#result-list .game-result')).to_have_count(len(await listed_ids(page)))
    await page.locator('#game-search').fill('Buffalo Win')
    card=page.locator('#result-list [data-game-id="tes-108"]')
    image=card.locator('img')
    await expect(image).to_have_attribute('src','/api/game-logos/tes-108.png')
    await image.evaluate("e=>e.decode()")
    preview=page.locator('.game-cover-preview')
    if touch:
        # 真实触屏手势先将封面滚进视野再点按，避免点按后由浏览器补发滚动并收起预览。
        await card.scroll_into_view_if_needed()
        await page.evaluate('new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))')
        await card.tap()
        await expect(preview).to_be_visible()
    else:
        await card.hover()
        await expect(preview).to_be_visible()
        await page.keyboard.press('Escape')
        await expect(preview).to_be_hidden()
        await page.locator('#game-search').fill('Buffalo Win')
        await page.locator('#close-results').focus()
        for _ in range(await page.locator('#result-list button').count()+1):
            await page.keyboard.press('Tab')
            if await card.evaluate('e=>e===document.activeElement'):
                break
        await expect(card).to_be_focused()
        await expect(preview).to_be_visible()
    preview_box=await preview.bounding_box()
    assert preview_box and preview_box['x']>=0 and preview_box['x']+preview_box['width']<=page.viewport_size['width']+.5, (preview_box, await dimensions(page))
    await page.locator('#game-search').fill('糖心风暴')
    missing=page.locator('#result-list [data-game-id="tes-100"]')
    await expect(missing.locator('img')).to_have_count(0)
    mark=missing.locator('.game-cover-platform')
    await expect(mark).to_contain_text('TES Admin')
    await expect(mark.locator('small')).to_have_text('平台')
    if touch:
        await mark.scroll_into_view_if_needed()
        await page.evaluate('new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))')
        await mark.tap()
    else:
        await missing.focus()
    await expect(page.locator('.game-cover-wordmark-large:visible')).to_have_text('TES Admin')
    await expect(page.locator('.game-cover-preview span')).to_contain_text('来源平台 TES Admin · 糖心风暴暂无专属封面')
    await page.keyboard.press('Escape')
    await expect(page.locator('.game-cover-preview')).to_be_hidden()
    await page.locator('#game-search').fill('')
    await page.locator('#close-results').click()
    await expect(preview).to_be_hidden()
    await page.locator('#game-search').fill('Buffalo Win')
    await page.locator('#game').select_option('tes-108')
    cover=page.locator('#selected-game-cover button')
    await expect(cover.locator('img')).to_have_attribute('src','/api/game-logos/tes-108.png')
    if touch:
        await cover.tap()
    else:
        await cover.focus()
    await expect(page.locator('.game-cover-preview')).to_be_visible()
    await page.keyboard.press('Escape')
    await expect(page.locator('.game-cover-preview')).to_be_hidden()
    select=page.locator('#game')
    if touch:
        await select.tap()
    else:
        await select.press('Alt+ArrowDown')
    await expect(card).to_be_focused()
    if touch:
        await card.locator('.result-cover').tap()
        await expect(page.locator('#catalog-results')).to_be_visible()
        await expect(preview).to_be_visible()
        await card.locator('.result-info').tap()
    else:
        await card.click()
    await expect(page.locator('#catalog-results')).to_be_visible()
    await expect(select).to_have_value('tes-108')
    await page.keyboard.press('Escape')
    await expect(page.locator('#catalog-results')).to_be_visible()
    await page.locator('#close-results').click()
    await expect(page.locator('#catalog-results')).to_be_hidden()
    await page.locator('#game-search').fill('')

async def verify_status(page):
    expected_marks = {'tes-100':'failed','tes-1':'recording','tes-101':'not_entered',
                      'tes-102':'unmet','tes-108':'success'}
    game = page.locator('#game')
    status_filter = page.locator('#status-filter')
    edit = page.locator('#edit-status')
    for game_id,status in expected_marks.items():
        await select_game(page,game_id)
        await expect(edit.locator('option[value="completed"]')).to_have_count(0)
        if game_id=='tes-108':
            await wait_worklist(page,lambda w:w['games'].get(game_id,{}).get('autoStatus')==status,
                                '已有 FP 归档状态未进入目录')
        else:
            # 模拟升级前的历史标记，验证新版仍可读取和筛选。
            origin = await page.evaluate('location.origin')
            response = await page.request.post('/api/worklist', headers={'Origin':origin},
                data=dict(action='status',gameId=game_id,status=status))
            assert response.ok, response.status
            await wait_worklist(page,lambda w:w['games'].get(game_id,{}).get('manualStatus')==status,
                                '手动状态未保存：'+game_id)
    await page.reload()
    await open_capture_settings(page)
    await expect(page.locator('#brand')).to_have_value('PG')
    rank = {'unseen':0,'recording':1,'unmet':2,'not_entered':3,'failed':4,'success':5}
    state=(await read_worklist(page))['games']
    ordered=[rank[state.get(i,{}).get('status','unseen')] for i in await listed_ids(page)]
    assert ordered == sorted(ordered) and set(ordered)==set(rank.values()), ordered
    if not await page.locator('#catalog-results').is_visible():
        await page.locator('#browse-results').click()
    colors, markers = set(), set()
    for status in rank:
        await status_filter.select_option(status)
        if status != 'unseen':
            assert await listed_ids(page)==[key for key,value in expected_marks.items() if value==status]
        await expect(game).to_have_attribute('data-status',status)
        swatches = await page.locator(
            '#game, #game option:checked, #status-filter, #status-filter option:checked, '
            '#result-list .status-pill'
        ).evaluate_all('nodes => nodes.map(n => [getComputedStyle(n).color, getComputedStyle(n).backgroundColor])')
        assert len(swatches) >= 5 and all(pair == swatches[0] for pair in swatches), (status, swatches)
        colors.add(tuple(swatches[0]))
        option = game.locator('option:checked')
        text = await option.inner_text()
        marker, label = text.split(' ', 1)
        assert label.startswith('【') and label == await option.get_attribute('aria-label'), text
        markers.add(marker)
    assert len(colors) == len(markers) == len(rank)
    await status_filter.select_option('')
    await expect(status_filter).to_have_attribute('data-status','')
    await select_game(page,'tes-108')
    await edit.select_option('rework')
    await wait_worklist(page,lambda w:w['games']['tes-108']['status']=='rework','返工标记未生效')
    await expect(game).to_have_attribute('data-status','rework')
    await edit.select_option('auto')
    await wait_worklist(page,lambda w:not w['games']['tes-108']['manualStatus'] and
                        w['games']['tes-108']['status']=='success','取消手动状态后未恢复归档状态')
    await expect(game).to_have_attribute('data-status','success')
    await expect(edit).to_have_attribute('data-status','success')


async def verify_queue_selection(page):
    game, status_filter, add = [page.locator(s) for s in ('#game', '#status-filter', '#enqueue')]
    # 用自检窗占满容量，验证等待列表及用户改选行为。
    while int(await page.locator('#max-windows').inner_text()) > 1:
        before = await page.locator('#max-windows').inner_text()
        await page.locator('#max-minus').click()
        await expect(page.locator('#max-windows')).to_have_text(str(int(before) - 1))
    await page.locator('#brand').select_option('')
    await select_game(page, 'connection-check')
    await page.locator('#open-check').click()
    await expect(page.locator(CARDS)).to_have_count(1)
    await page.locator('#brand').select_option('PG')
    await status_filter.select_option('unseen')
    games = await listed_ids(page)
    first, second, third = games[:3]
    last = games[-1]
    for chosen in (second, first, last, first):
        await select_game(page, chosen)
        await add.click()
        await expect(game).to_have_value(third)
        await expect(game).not_to_be_focused()
        await expect(game.locator(f'option[value="{chosen}"]')).to_contain_text('【未抓】【已入队】')
    await expect(page.locator(f'#result-list [data-game-id="{second}"] .queue-badge')).to_have_text('已入队')
    pending = (await read_worklist(page))['queue']['pending']
    assert [batch['gameId'] for batch in pending] == [second, first, last]

    await status_filter.select_option('success')
    assert await listed_ids(page) == ['tes-108']
    await add.click()
    await expect(game.locator('option:checked')).to_contain_text('【采集已归档】【已入队】')
    await expect(game).not_to_be_focused()
    await expect(page.locator('#planner-notice')).to_contain_text('当前列表没有其他可加入的游戏')

    await page.reload()
    await open_capture_settings(page)
    await expect(game.locator(f'option[value="{second}"]')).to_contain_text('【已入队】')
    await select_game(page, first)
    await page.locator('#remove-selected').click()
    await expect(page.locator('#remove-selected')).to_be_hidden()
    await game.press('Enter')
    card = page.locator(f'#result-list .game-result[data-game-id="{second}"]')
    await card.press('Enter')
    await expect(game).to_have_value(second)
    await page.locator('#remove-selected').click()
    await expect(page.locator('#remove-selected')).to_be_hidden()
    assert [b['gameId'] for b in (await read_worklist(page))['queue']['pending']] == [last,'tes-108']
    for chosen in (last, 'tes-108'):
        await page.locator(f'#queue-list [data-game-id="{chosen}"]').get_by_role('button', name=re.compile('^移出队列 ')).click()
        await expect(game.locator(f'option[value="{chosen}"]')).not_to_contain_text('【已入队】')
    # 入队失败应保留原选择。用户在另一次请求期间改选时，迟到的回执只更新标记。
    saved, release = asyncio.Event(), asyncio.Event()
    async def intercept_add(route):
        if route.request.method != 'POST' or route.request.post_data_json.get('action') != 'enqueue':
            return await route.fallback()
        if route.request.post_data_json['gameId'] == first:
            return await route.fulfill(status=503, json={'message':'测试入队失败'})
        response = await route.fetch()
        saved.set()
        await asyncio.wait_for(release.wait(), 5)
        await route.fulfill(response=response)
    await page.route('**/api/worklist', intercept_add)
    try:
        await select_game(page, first)
        await add.click()
        await expect(page.locator('#planner-notice')).to_contain_text('测试入队失败')
        await expect(game).to_have_value(first)
        await expect(game.locator('option:checked')).not_to_contain_text('【已入队】')
        await select_game(page, second)
        await add.click()
        await asyncio.wait_for(saved.wait(), 5)
        await select_game(page, last)
        release.set()
        await expect(game.locator(f'option[value="{second}"]')).to_contain_text('【已入队】')
        await expect(game).to_have_value(last)
    finally:
        release.set()
        await page.unroute('**/api/worklist', intercept_add)
    await page.locator(f'#queue-list [data-game-id="{second}"]').get_by_role('button', name=re.compile('^移出队列 ')).click()
    await expect(page.locator('#queue-list .batch-row')).to_have_count(0)
    for chosen in games[:13]:
        await select_game(page, chosen)
        await add.click()
        await expect(game.locator(f'option[value="{chosen}"]')).to_contain_text('【已入队】')
    await expect(page.locator('#queue-list .batch-row')).to_have_count(12)
    await expect(page.locator('#queue-page')).to_have_text('1 / 2')
    await page.locator('#queue-next').click()
    await expect(page.locator('#queue-list .batch-row')).to_have_count(1)
    await expect(page.locator('#queue-list .batch-row')).to_have_attribute('data-game-id', games[12])
    await page.locator('#queue-prev').click()
    for chosen in games[:13]:
        head = page.locator('#queue-list .batch-row').first
        await expect(head).to_have_attribute('data-game-id', chosen)
        await head.get_by_role('button', name=re.compile('^移出队列 ')).click()
    await expect(page.locator('#queue-list .batch-row')).to_have_count(0)
    await page.locator(CARDS+' .window-close').click()
    await expect(page.locator(CARDS)).to_have_count(0)
    await page.locator('#status-filter').select_option('')


async def verify_queue(page):
    first, second = 'tes-108', 'tes-100'
    limit = page.locator('#max-windows')
    while int(await limit.inner_text()) < 10:
        value = int(await limit.inner_text())
        await page.locator('#max-plus').click()
        await expect(limit).to_have_text(str(value + 1))
    await select_game(page, first)
    await expect(page.locator('#quantity')).to_be_hidden()
    await expect(page.locator('#open-windows')).to_be_hidden()
    await enqueue_batch(page,first,12)
    await expect(page.locator(CARDS)).to_have_count(10, timeout=15000)
    await expect(page.locator('#max-minus')).to_be_disabled()
    await expect(page.locator(f'#game option[value="{first}"]')).to_contain_text('【已启动】')
    await expect(page.locator(f'#game option[value="{first}"]')).to_contain_text('累计 Spin')
    await expect(page.locator(CARDS+' iframe')).to_have_count(10)
    state = await wait_worklist(page, lambda w:len(w['queue']['active'])==1 and bool(w['queue']['pending']),
                                '开窗数大于最大窗口数时应按空位拆批')
    assert state['queue']['pending'][0]['quantity'] == 2
    actual = await page.locator(CARDS).evaluate_all('nodes=>nodes.map(n=>n.dataset.windowId)')
    assert set(actual) == set(state['queue']['active'][0]['windowIds'])
    await page.locator('#queue-list [data-phase="active"] button').filter(has_text='定位窗口').click()
    assert await page.evaluate("""() => {
      const card=document.querySelector('article.game-window[data-game-id="tes-108"]');
      const r=card.getBoundingClientRect();
      return r.bottom>0 && r.top<innerHeight && !document.activeElement.closest('article.game-window');
    }""")
    await expect(page.locator('#next-batch')).to_contain_text('美洲野牛')
    await expect(page.locator('#next-game-cover img')).to_have_attribute('src','/api/game-logos/tes-108.png')
    await expect(page.locator('#queue-list .batch-row[data-game-id="tes-108"] .game-cover img').first).to_be_visible()
    await expect(page.locator(CARDS+' .window-cover img').first).to_be_visible()
    wide = await dimensions(page)
    assert wide['count']==10 and wide['columns']>1 and not wide['overflow'] and not wide['outside'], wide
    original_sizes = await geometry(page)
    await page.set_viewport_size({'width':390,'height':844})
    mobile = await dimensions(page)
    same_size(original_sizes, await geometry(page))
    assert mobile['columns']==1 and not mobile['overflow'] and not mobile['outside'], mobile
    await page.set_viewport_size({'width':1920,'height':1080})

    # 浏览第二款不会入队。明确加入后沿用原 FIFO 顺序。
    await expect(page.locator('#spin-mode')).to_have_value('dynamic')
    await expect(page.locator('#spin-target-label')).to_have_text('每窗 Spin 上限')
    await page.locator('#spin-mode').select_option('fixed')
    await wait_worklist(page,lambda w:w['spinMode']=='fixed','固定局数设置未保存')
    await expect(page.locator('#spin-target-label')).to_have_text('每窗 Spin 次数')
    await page.locator('#spin-target').fill('20')
    await page.locator('#spin-target').press('Tab')
    await expect(page.locator('#auto-enqueue')).to_have_count(0)
    await select_game(page,second)
    assert [b['gameId'] for b in (await read_worklist(page))['queue']['pending']]==[first]
    await enqueue_batch(page,second,1)
    await wait_worklist(page,lambda w:[b['gameId'] for b in w['queue']['pending']]==[first,second], 'FIFO 顺序错误')
    await expect(page.locator(f'#queue-list [data-game-id="{second}"]')).to_contain_text('Spin 0 / 20')
    queued = page.locator(f'#queue-list [data-game-id="{second}"]')
    await expect(queued.get_by_role('button', name=re.compile('^移出队列 '))).to_be_enabled()
    await page.locator('#queue-filter').select_option('pending')
    await expect(page.locator('#queue-list li.batch-row')).to_have_count(2)
    await page.locator('#max-plus').click()
    await expect(limit).to_have_text('11')
    await expect(page.locator(CARDS)).to_have_count(11)
    await expect(page.locator('#next-batch')).to_contain_text('美洲野牛')

    async def close_one(game_id):
        card = page.locator(CARDS+'[data-game-id="'+game_id+'"]').first
        window = await card.get_attribute('data-window-id')
        await card.locator('.window-close').click()
        await page.locator(CARDS+'[data-window-id="'+window+'"]').wait_for(state='detached')
    await close_one(first)
    await expect(page.locator('#next-batch')).to_contain_text('糖心风暴')
    await close_one(first)
    await expect(page.locator(CARDS+'[data-game-id="'+second+'"]')).to_have_count(1)
    # 无协议回执的隔离页关闭后，完成资格、剩余数、重试按钮均应与后端一致。
    await close_one(second)
    await page.locator('#queue-filter').select_option('blocked')
    blocked = page.locator(f'#queue-list [data-game-id="{second}"]').first
    await expect(blocked).to_contain_text('未达标')
    await expect(blocked).to_contain_text('Spin 0 / 20')
    retry = blocked.get_by_role('button', name=re.compile('^优先重试 '))
    await expect(retry).to_have_text('优先重试')
    await retry.click()
    await expect(page.locator(CARDS+'[data-game-id="'+second+'"]')).to_have_count(1)
    while await page.locator(CARDS).count():
        await close_one(await page.locator(CARDS).first.get_attribute('data-game-id'))
    await wait_worklist(page,lambda w:not w['queue']['active'],'逐窗关闭后仍有运行批次')
    await page.locator('#queue-filter').select_option('all')
    await expect(page.locator('#start-next')).to_be_disabled()
    return wide, mobile


async def verify_conversion_display(page,touch=False):
    """用隔离工作单响应验证采集证据、验算结论和补抓按钮的浏览器交互。"""
    game_id = 'tes-108'
    book = await read_worklist(page)
    book['spinTarget'] = 3
    book['spinMode'] = 'dynamic'
    info = book['games'][game_id]
    protocol = dict(checks={'startup':True,'gameInfo':True,'wallet':True}, paidRounds=3,winningRounds=2,losingRounds=1,holdoutPaidSteps=0,
                    observedSteps=5, issue='同版样本还缺有派彩的留出步骤。')
    info['conditions'] = dict(required=['rules','paytable'],observed=['rules','paytable'],
                              archived=['rules','paytable'],missing=[],protocol=protocol)
    result = dict(status='needs_capture',stage='preflight',jobId=2,spinConfirmed=3,spinTarget=3,
                  checks={'archive':'passed','client':'passed','protocol':'failed'},message='已解码但缺少有派彩样本。',reportUrl='/api/conversion/jobs/2/report')
    info.update(captureComplete=True,canComplete=False,status='rework',conversion=result)
    result['gameId'] = game_id
    book['queue'].update(active=[],pending=[],blocked=[],current=None,next=None,retryPositions=[],verification=[result])
    submitted = []
    async def worklist(route):
        if route.request.method == 'POST':
            body = route.request.post_data_json
            submitted.append(body)
            if body['action']=='spinTarget': book['spinTarget'] = body['target']
        await route.fulfill(json=book)
    await page.route('**/api/worklist',worklist)
    await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    await select_game(page,game_id)
    panel = page.locator('#condition-panel')
    await expect(page.locator('#selected-conditions')).to_have_count(0)
    await page.locator('#queue-filter').select_option('verification')
    entry = page.locator('#queue-list .condition-entry')
    trigger = entry.get_by_role('button',name='需满足条件',exact=True)
    await expect(trigger).to_have_count(1)
    await expect(panel).to_be_hidden()
    await expect(entry).to_contain_text('归档预检待补抓 · 启动与回合协议未通过 · Spin 3 / 3')
    await expect(page.locator('#short-spin-help')).to_contain_text('同一次启动至少 8 个已结算的付费回合')
    await expect(page.locator('#spin-target')).to_have_value('3')
    if touch:
        await trigger.tap()
        await expect(trigger).to_have_attribute('aria-expanded','true')
        await trigger.tap()
        await expect(panel).to_be_hidden()
        await trigger.tap()
    else:
        await entry.locator('.condition-summary').hover()
        await expect(panel).to_be_hidden()
        await page.locator('#spin-target').hover()
        await expect(panel).to_be_hidden()
        await trigger.hover()
        await expect(panel).to_be_visible()
        await page.locator('#spin-target').hover()
        await expect(panel).to_be_hidden()
        await trigger.focus()
        await expect(panel).to_be_visible()
        await page.keyboard.press('Tab')
        await expect(page.locator('#condition-close')).to_be_focused()
        await page.keyboard.press('Escape')
        await expect(panel).to_be_hidden()
        await expect(trigger).to_be_focused()
        await trigger.click()
    await expect(panel).to_be_visible()
    await expect(panel.locator('.condition-group')).to_have_count(6)
    await expect(panel).to_contain_text('待补采集材料')
    await expect(panel).to_contain_text('样本里还缺一次完整的中奖结算')
    await expect(panel).to_contain_text('通过标准')
    if not touch:
        original = dict(result)
        # 同一弹层按报告内容更新。历史诊断中提到的适配缺口不能覆盖运行中的转换任务。
        for status, message, label in [
            ('needs_adapter','原版声明未覆盖 Spin 字段 106','待认清游戏数据'),
            ('needs_adapter','未识别为组合符号连续掉落玩法','待修计奖规则'),
            ('needs_adapter','新局生成和原版试玩仍须验证特殊面具','待验证本地玩法'),
            ('running','原版声明未覆盖 Spin 字段 106','转换器验算中'),
        ]:
            result.update(status=status,message=message)
            await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            await expect(panel.locator('.condition-fact').filter(has_text='当前处理')).to_contain_text(label)
            await expect(panel).to_contain_text(message)
        result.update(original)
        await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        await expect(panel).to_contain_text('待补采集材料')
    await expect(panel.locator('.condition-group').filter(has=page.get_by_role('heading',name='本次启动的协议预检')).locator('.condition-fact')).to_have_count(6)
    await expect(panel.locator('.condition-group').last.locator('.condition-fact')).to_have_count(8)
    await expect(panel.locator('.condition-fact').filter(has_text='闭合有派彩 / 零派彩')).to_contain_text('2 局 / 1 局')
    await expect(panel.locator('.condition-fact').filter(has_text='留出有派彩 / 零派彩')).to_contain_text('0 步 / 待核实')
    await expect(panel.locator('.condition-fact').filter(has_text='逐步余额核对')).to_contain_text('已核实')
    await expect(panel.locator('.condition-fact').filter(has_text='启动与回合协议')).to_contain_text('未通过')
    await expect(panel).to_contain_text('采集条件已达标，已归档')
    await expect(panel).to_contain_text(result['message'])
    await expect(page.locator('#edit-status option[value=completed]')).to_have_count(0)
    bounds = await panel.evaluate("""p=>{
      const r=p.getBoundingClientRect(), b=document.querySelector('#condition-body');
      b.scrollTop=b.scrollHeight;
      return [r.left>=0,r.right<=document.documentElement.clientWidth+1,r.top>=0,r.bottom<=window.innerHeight+1,
        parseFloat(getComputedStyle(b).fontSize)>=14,b.scrollTop>0,document.documentElement.scrollWidth<=document.documentElement.clientWidth];
    }""")
    assert all(bounds), bounds
    if touch:
        for size in [dict(width=320,height=568),dict(width=568,height=320)]:
            await page.keyboard.press('Escape')
            await page.set_viewport_size(size)
            await trigger.scroll_into_view_if_needed()
            await trigger.tap()
            await expect(panel).to_be_visible()
            assert await panel.evaluate("""p=>{
              const r=p.getBoundingClientRect();
              return r.left>=0 && r.right<=window.innerWidth+1 && r.top>=0 && r.bottom<=window.innerHeight+1 &&
                p.querySelector('button').getBoundingClientRect().bottom<=r.bottom;
            }"""), size
        await page.keyboard.press('Escape')
        await page.set_viewport_size(dict(width=390,height=844))
        await trigger.tap()
    await page.locator('#spin-target').click()
    await expect(panel).to_be_hidden()
    await page.locator('#set-eight-spins').click()
    await expect(page.locator('#spin-target')).to_have_value('8')
    await expect(page.locator('#short-spin-help')).to_be_hidden()
    await page.locator('#queue-filter').select_option('verification')
    row = page.locator('#queue-list .batch-row')
    row_trigger = row.get_by_role('button',name='需满足条件',exact=True)
    await expect(row_trigger).to_have_count(1)
    await expect(row).to_contain_text('归档预检待补抓')
    await row_trigger.click()
    await expect(row_trigger).to_have_attribute('aria-expanded','true')
    await expect(panel.get_by_role('link',name='查看验算报告')).to_have_attribute('href',result['reportUrl'])
    # 普通状态轮询更新已有浮层，并保留正在读取的任务与焦点。
    report_link = panel.get_by_role('link',name='查看验算报告')
    if not touch: await report_link.focus()
    protocol['winningRounds'] = 4
    await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    await expect(panel.locator('.condition-fact').filter(has_text='闭合有派彩 / 零派彩')).to_contain_text('4 局 / 1 局')
    await expect(row_trigger).to_have_attribute('aria-expanded','true')
    if not touch:
        await expect(report_link).to_be_focused()
        await panel.get_by_role('link',name='打开转换任务').focus()
        await page.keyboard.press('Tab')
        await expect(row.get_by_role('button',name='补抓并重验（最多 8 次 Spin）')).to_be_focused()
        await expect(panel).to_be_hidden()
    else:
        await page.locator('#condition-close').click()
    await row.get_by_role('button',name='补抓并重验（最多 8 次 Spin）').click()
    assert submitted == [dict(action='spinTarget',target=8,mode='dynamic'),dict(action='supplement',gameId=game_id,target=8)], submitted
    await row_trigger.click()
    jobs = [dict(id=i,gameId=game_id,nameZh='美洲野牛',status='failed',message='测试验算结果') for i in range(1,14)]
    jobs[0].update(status='success',checks={'local_playable':'passed','source_wallet':'failed','full_verification':'failed'})
    jobs[1].update(stage='preflight',failureKind='needs_capture',checks={'archive':'passed','client':'failed'})
    jobs[2].update(stage='conversion',failureKind='failed',checks={'typescript':'failed'})
    jobs[3].update(stage='preflight',failureKind='needs_adapter',checks={'archive':'passed','protocol':'failed'})
    await page.context.route('**/api/conversion',lambda route:route.fulfill(json={'games':[],'jobs':jobs,'running':False}))
    async with page.expect_popup() as opened:
        await panel.get_by_role('link',name='打开转换任务').click()
    task = await opened.value
    await expect(task.locator('#job-2')).to_be_focused()
    await expect(task.locator('#job-page')).to_have_text('2 / 2')
    await expect(task.locator('#job-2 .pill')).to_have_text('预检待补抓')
    await expect(task.locator('#job-1')).to_contain_text('原版客户端可玩、已支持玩法计奖 · 通过')
    await expect(task.locator('#job-1')).to_contain_text('全部玩法及原站钱包 · 玩法覆盖待核实，原站钱包有差异')
    await expect(task.locator('#job-2')).to_contain_text('原版客户端可玩、已支持玩法计奖 · 待验证')
    await task.locator('#job-2 .job-checks summary').click()
    stages = task.locator('#job-2 .job-checks .stage-list > li')
    failed = task.locator('#job-2 .job-checks .stage-list > li[data-state="failed"]')
    await expect(failed.locator('.stage-heading strong')).to_have_text('原版资源')
    await expect(failed.locator('.stage-state')).to_have_text('未通过')
    await expect(stages.last).to_have_attribute('data-state', 'pending')
    await expect(stages.last.locator('.stage-heading strong')).to_have_text('成品交付')
    await expect(stages.last.locator('.stage-state')).to_have_text('待验证')
    await task.locator('#job-filter').select_option('preflight')
    await expect(task.locator('#jobs > li')).to_have_count(2)
    await expect(task.locator('#job-4 .pill')).to_have_text('预检待适配')
    await task.locator('#job-filter').select_option('conversion')
    await expect(task.locator('#jobs > li')).to_have_count(1)
    await expect(task.locator('#job-3 .pill')).to_have_text('正式转换失败')
    await task.close()


async def main(ui):
    errors = []
    async with async_playwright() as playwright, AsyncExitStack() as recording_stack:
        browser = await playwright.chromium.launch()
        try:
            ctx, page = await open_context(browser, ui, errors, managed_stack=recording_stack)
            await verify_catalog(page)
            await verify_covers(page)
            await verify_status(page)
            await verify_queue_selection(page)
            wide, mobile = await verify_queue(page)
            await page.locator('#brand').select_option('')
            await select_game(page,'connection-check')
            await page.locator('#open-check').click()
            await expect(page.locator(CARDS+' .window-state[data-state=ready]')).to_have_count(1)
            await expect(page.frame_locator(CARDS+' iframe').locator('#session')).to_have_text(re.compile('^[0-9a-f]{32}$'))
            await page.locator(CARDS+' .window-close').click()
            await verify_conversion_display(page)
            await ctx.close()
            phone, touch = await open_context(browser,ui,errors,mobile=True)
            await verify_covers(touch,touch=True)
            await verify_conversion_display(touch,touch=True)
            await phone.close()
        finally:
            await browser.close()
    assert not errors, errors
    print(json.dumps({'brands':len(BRANDS),'pg':BRANDS['PG'],'peakWindows':wide['count'],
                      'desktopColumns':wide['columns'],'mobileColumns':mobile['columns']}))


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1]))
