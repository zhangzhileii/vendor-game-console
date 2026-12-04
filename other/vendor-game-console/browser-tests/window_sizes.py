"""验证所有游戏沿用首窗高度，画面宽度可按游戏比例独立调整。"""
import asyncio
import json
import sys
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect

CARDS = 'article.game-window'


async def geometry(page):
    return await page.locator(CARDS).evaluate_all("""nodes => Object.fromEntries(nodes.map(node => {
      const frame = node.querySelector('iframe'), card = node.getBoundingClientRect(), game = frame.getBoundingClientRect();
      return [node.dataset.windowId, [card.width, card.height, game.width, game.height]];
    }))""")


def same_size(previous, current):
    for wid, expected in previous.items():
        assert wid in current and all(abs(before - after) <= 1 for before, after in zip(expected, current[wid])), (
            '窗格或 iframe 尺寸发生变化',wid,expected,current.get(wid))


async def scroll_workspace(page):
    return await page.locator(CARDS).first.evaluate("""node => {
      const root=document.documentElement;
      for (let p=node.parentElement; p && p!==document.body; p=p.parentElement) {
        if (!['scroll','auto'].includes(getComputedStyle(p).overflowX) || p.scrollWidth<=p.clientWidth) continue;
        const old=p.scrollLeft;
        p.scrollLeft=p.scrollWidth;
        const movement=p.scrollLeft; p.scrollLeft=old;
        return {movement, pageOverflow:root.scrollWidth-root.clientWidth};
      }
      return {movement:0, pageOverflow:root.scrollWidth-root.clientWidth};
    }""")


async def run(ui):
    errors=[]
    async with async_playwright() as pw:
        browser=await pw.chromium.launch()
        try:
            ctx=await browser.new_context(viewport={'width':2560,'height':1250},service_workers='block')
            async def local_only(route):
                if urlsplit(route.request.url).netloc==urlsplit(ui).netloc:
                    return await route.continue_()
                errors.append(route.request.url)
                await route.abort()
            await ctx.route('**/*',local_only)
            page=await ctx.new_page()
            page.on('pageerror',lambda e:errors.append(str(e)))
            await page.goto(ui)
            await page.locator('#game').select_option('connection-check')
            async def add(count):
                await page.locator('#open-check').click()
                await expect(page.locator(CARDS+' .window-state[data-state=ready]')).to_have_count(count)
                return await geometry(page)

            sizes=await add(1)
            first_id=next(iter(sizes))
            assert sizes[first_id][3]==650 and abs(sizes[first_id][2]-650*9/16)<=1,sizes
            assert sizes[first_id][0]==sizes[first_id][2]+2
            await page.set_viewport_size({'width':390,'height':730})
            same_size(sizes,await geometry(page))
            narrow=await scroll_workspace(page)
            assert narrow['movement']>0 and narrow['pageOverflow']<=1,narrow
            pair=await add(2)
            second_id=next(wid for wid in pair if wid!=first_id)
            same_size(sizes,pair)
            assert pair[second_id]==sizes[first_id],pair
            await page.set_viewport_size({'width':1366,'height':860})
            await add(3)
            await add(4)
            five=await add(5)
            same_size(pair,five)
            assert len({tuple(size) for size in five.values()})==1,five
            measured=next(wid for wid in five if wid not in pair)
            await page.locator(CARDS+'[data-window-id="'+measured+'"]').evaluate("""card=>{
                const emit=(token,aspect)=>window.dispatchEvent(new CustomEvent('vendor-console:game-aspect',
                    {detail:{windowId:card.dataset.windowId,frameToken:token,aspect}}));
                emit(card.querySelector('iframe').dataset.frameToken, 4/3);
                emit('old-token', 2);
            }""")
            five=await geometry(page)
            assert five[measured][3]==650 and abs(five[measured][2]-650*4/3)<=1
            assert all(size[3]==650 for size in five.values())
            await page.locator('#layout-single').click()
            await expect(page.locator('#layout-single')).to_have_attribute('aria-pressed','true')
            same_size(five,await geometry(page))
            assert len(set(await page.locator(CARDS).evaluate_all('cards=>cards.map(c=>Math.round(c.getBoundingClientRect().left))')))==1
            await page.set_viewport_size({'width':1080,'height':680})
            await page.reload()
            await expect(page.locator(CARDS+' .window-state[data-state=ready]')).to_have_count(5)
            same_size(five,await geometry(page))
            for wid, (_,_,width,height) in five.items():
                game=page.frame_locator(CARDS+'[data-window-id="'+wid+'"] iframe').locator('body')
                inner=await game.evaluate('()=>[window.innerWidth,window.innerHeight]')
                assert abs(inner[0]-width)<=1 and abs(inner[1]-height)<=1,(inner,width,height)
            retry_card=page.locator(CARDS+'[data-window-id="'+measured+'"]')
            old_token=await retry_card.locator('iframe').get_attribute('data-frame-token')
            await retry_card.frame_locator('iframe').locator('#disconnect').click()
            await expect(retry_card.locator('.window-state')).to_have_attribute('data-state','retry')
            same_size(five,await geometry(page))
            await page.wait_for_function("""([id,token])=>{
              const card=document.querySelector('[data-window-id="'+id+'"]');
              const frame=card.querySelector('iframe');
              return frame && frame.dataset.frameToken!==token && card.querySelector('.window-state[data-state=ready]');
            }""",arg=[measured,old_token],timeout=12000)
            same_size(five,await geometry(page))
            await page.locator('#layout-auto').click()
            await retry_card.locator('.window-close').click()
            await expect(retry_card).to_have_count(0)
            same_size(pair,await geometry(page))

            # 旧版会给同一排写入大小不同的开窗尺寸，且紧凑窗可能排在第一项。
            await page.set_viewport_size({'width':390,'height':844})
            await page.evaluate("""([a,b])=>sessionStorage.setItem('vendor-game-workspace.v1',JSON.stringify({
              windows:[{id:a,compact:true,frameHeight:210},{id:b,compact:false,frameHeight:600}].map(x=>({
                id:x.id,gameId:'connection-check',acknowledged:true,nextOperation:'resume',
                openingSize:{width:505,height:800,frameHeight:x.frameHeight,compact:x.compact}})),closed:[],layout:'auto'}))""",
                [first_id,second_id])
            await page.reload()
            await expect(page.locator(CARDS+' .window-state[data-state=ready]')).to_have_count(2)
            assert all(size[3]==600 and abs(size[2]-600*9/16)<=1 for size in (await geometry(page)).values())
            # 更早的会话没有保存尺寸，采用本次首窗高度。
            await page.evaluate("""id=>sessionStorage.setItem('vendor-game-workspace.v1', JSON.stringify({
              windows:[{id,gameId:'connection-check',acknowledged:true,attempts:0,nextOperation:'resume'}],
              closed:[],layout:'auto'}))""",second_id)
            await page.reload()
            await expect(page.locator(CARDS+' .window-state[data-state=ready]')).to_have_count(1)
            legacy=await geometry(page)
            assert list(legacy)==[second_id]
            assert abs(legacy[second_id][2]-legacy[second_id][3]*9/16)<=1 and abs(legacy[second_id][3]-844*.54)<=1,legacy
            await page.set_viewport_size({'width':1920,'height':1080})
            same_size(legacy,await geometry(page))
            await page.reload()
            await expect(page.locator(CARDS+' .window-state[data-state=ready]')).to_have_count(1)
            same_size(legacy,await geometry(page))
            assert not errors,errors
            print(json.dumps({'first':sizes[first_id],'fifth':list(five.values())[-1],'legacy':legacy[second_id],
                              'workspaceScroll':narrow['movement']}))
        finally:
            await browser.close()


if __name__=='__main__':
    asyncio.run(run(sys.argv[1]))
