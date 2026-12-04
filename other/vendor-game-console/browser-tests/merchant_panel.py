"""真实页面配合隔离的商户状态响应，验证切换交互。"""
import asyncio
import sys
from playwright.async_api import async_playwright, expect
from vendor_connection import launch_browser


async def verify(origin):
    slots = [dict(mode=m, id=f'sds_fp_{m}_{i:02}', status='unconfigured')
             for m, n in [('normal', 10), ('demo', 5)] for i in range(1, n+1)]
    for s, state in zip(slots, ['mine', 'free', 'occupied', 'free']):
        s['status'] = state
    relay = dict(slot=slots[0]['id'], slots=slots, rev=1, online=True, origin='https://capture.example')
    relay.update(protocol=2,profile=dict(id='me',name='',rev=0),
                 owners=[dict(id='other',name='采集二号',online=False)])
    slots[2]['owner']='other'
    saves = []

    async def respond(route):
        if route.request.url.endswith('/device-profile'):
            assert route.request.post_data_json == dict(name='采集一号',rev=0)
            relay['profile'].update(name='采集一号',rev=1)
            relay['owners'].append(dict(id='me',name='采集一号',online=True))
            slots[0]['owner']='me'
            return await route.fulfill(json=dict(active=relay['slot'],relay=relay))
        if route.request.url.endswith('/merchant-profile'):
            data = route.request.post_data_json
            saves.append(data)
            if len(saves) > 1:
                return await route.fulfill(status=409, json={'message':'目标已绑定其他电脑'})
            slots[0]['status'], slots[1]['status'] = 'free', 'mine'
            relay.update(slot=data['active'], rev=2)
            return await route.fulfill(json=dict(active=relay['slot'], relay=relay))
        await route.fulfill(json=dict(merchants=dict(active=relay['slot'], relay=relay),
            signing=dict(state='unchecked'), callback=dict(kind='fixed-relay', base=relay['origin'],
            state='ready' if relay['online'] else 'down'), label='测试中继'))

    async with async_playwright() as pw:
        browser = await launch_browser(pw, headless=True)
        try:
            page = await browser.new_page(viewport={'width':390, 'height':844})
            await page.route('**/api/vendor-connection', respond)
            await page.route('**/api/merchant-profile', respond)
            await page.route('**/api/device-profile', respond)
            async def queue(route):
                response=await route.fetch()
                data=await response.json()
                data['deviceQueue']=dict(available=True,online=True,name='采集一号',revisions={'tes-123':2},
                    games={'tes-123':dict(mine=False,name='采集二号',online=True,windows=2)})
                await route.fulfill(response=response,json=data)
            await page.route('**/api/worklist',queue)
            await page.goto(origin+'/#merchants')
            radios = page.locator('#merchant-choices input')
            save = page.locator('#merchant-apply')
            await expect(page.locator('#device-name')).to_be_visible()
            await page.locator('#device-name').fill('采集一号')
            await page.locator('#device-save').click()
            await expect(page.locator('#merchant-current')).to_contain_text('采集一号')
            await expect(page.locator('#merchant-choices')).to_contain_text('采集二号 · 离线保留')
            await page.locator('#device-filter').select_option('other')
            await expect(page.locator('#result-list .game-result')).to_have_count(1)
            await expect(page.locator('#result-list .claim-state')).to_have_text('采集二号 · 开窗中 · 2 窗')
            await expect(page.locator('#enqueue')).to_be_disabled()
            await expect(radios).to_have_count(15)
            await expect(radios.nth(2)).to_be_disabled()
            await page.locator('#merchant-filter').select_option('demo')
            await expect(radios).to_have_count(5)
            await expect(radios.first).to_be_disabled()
            await page.locator('#merchant-filter').select_option('free')
            await expect(radios).to_have_count(2)
            await radios.first.click()
            await save.click()
            await expect(page.locator('#merchant-result')).to_contain_text('已固定使用')
            assert saves == [dict(active=slots[1]['id'], rev=1)]
            await page.reload()
            await page.locator('#merchant-filter').select_option('all')
            await expect(radios.nth(1)).to_be_checked()
            await radios.nth(3).click()
            await save.click()
            await expect(page.locator('#merchant-result')).to_contain_text('目标已绑定其他电脑')
            await expect(radios.nth(1)).to_be_checked()
            relay['online'] = False
            await page.locator('#merchant-refresh').click()
            await expect(page.locator('#merchant-current')).to_contain_text('待核对')
            await expect(radios.nth(3)).to_be_disabled()
            await expect(save).to_be_disabled()
            assert len(saves) == 2
        finally:
            await browser.close()


if __name__ == '__main__':
    asyncio.run(verify(sys.argv[1]))
