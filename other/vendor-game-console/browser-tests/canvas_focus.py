"""两排跨站游戏复现 PG 在原生 mousedown 里主动聚焦画布的行为。"""
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'recorder'))
from fp_frame_input import click_in_game


DESK = 'https://desk.fixture.test/'
GAME = 'https://pg.example.test/'
BOARD = """<!doctype html><style>
body { margin:0; padding-bottom:500px } header { height:120px }
main { display:grid; grid-template-columns:repeat(5,1fr); gap:12px }
iframe { width:100%; height:580px; border:0 }
</style><header><select><option>PG</option><option>全部</option></select></header><main></main>
<script>
for(let i=0;i<10;i++){
  const f=document.createElement('iframe'); f.name='game'+i; f.src='GAME'+i;
  document.querySelector('main').appendChild(f);
}
let seen=[]; addEventListener('scroll',()=>seen.push(scrollY));
</script>""".replace("'GAME'", "'"+GAME+"'")
CLIENT = """<!doctype html><style>*{margin:0}canvas{display:block;width:100%;height:570px}</style>
<canvas id="GameCanvas" tabindex="0"></canvas><script>
const surface=document.querySelector('canvas');
let downs=0, spins=0;
surface.addEventListener('mousedown',e=>{if(e.isTrusted){downs++;surface.focus()}});
surface.addEventListener('click',e=>{if(e.isTrusted)spins++});
</script>"""
SETTLED = '() => new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))'


async def main():
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(args=['--site-per-process'])
        page = await browser.new_page(viewport={'width':1150,'height':500})
        await page.add_init_script(path=str(Path(__file__).resolve().parents[1]/'recorder'/'fp-game-focus.js'))
        await page.route(DESK, lambda route: route.fulfill(content_type='text/html',body=BOARD))
        await page.route(GAME+'*', lambda route: route.fulfill(content_type='text/html',body=CLIENT))
        await page.goto(DESK)
        frames = [page.frame(name='game'+str(i)) for i in range(10)]
        canvases = [await frame.wait_for_selector('canvas') for frame in frames]

        async def spin_both_rows():
            for top in range(5):
                for i in (top,top+5):
                    assert await click_in_game(frames[i],canvases[i],{'x':40,'y':480})
            await page.evaluate(SETTLED)

        async def watch():
            await page.evaluate(SETTLED)
            return await page.evaluate('() => {seen.length=0;return scrollY}')

        # 无人工焦点，滚动到第一排中间；随后两排交替自动按下。
        await page.evaluate('scrollTo(0,210)')
        y = await watch()
        await frames[9].evaluate("""() => {
          const input=document.createElement('input');input.autofocus=true;
          document.body.appendChild(input);surface.focus();setTimeout(()=>input.focus(),0);
        }""")
        await page.evaluate(SETTLED)
        assert await page.evaluate("() => [scrollY,seen,document.activeElement.tagName]") == [y,[],'BODY']
        assert not await frames[9].locator('input').evaluate('e=>e.autofocus || document.activeElement===e')
        await spin_both_rows()
        result = await page.evaluate("() => [scrollY,seen,document.activeElement.tagName]")
        assert result == [y,[],'BODY'], (y,result)

        # 工作台下拉框原本打开时，离屏自动操作也不能关掉它或抢走输入。
        select = page.locator('select')
        await select.focus()
        await page.keyboard.press('Alt+ArrowDown')
        assert await select.evaluate("el=>el.matches(':open')")
        y = await watch()
        await spin_both_rows()
        assert await page.evaluate('() => [scrollY,seen]') == [y,[]]
        assert await select.evaluate("el=>el===document.activeElement && el.matches(':open')")
        await page.keyboard.press('Escape')

        # 操作者滚到第二排，亲自点击第十款游戏。手动聚焦仍应生效。
        await page.mouse.move(2,90)
        await page.mouse.wheel(0,870)
        await page.wait_for_function('()=>scrollY>550')
        await frames[9].locator('canvas').click(position={'x':40,'y':480})
        assert await frames[9].evaluate("document.activeElement===surface")
        y = await watch()
        await spin_both_rows()
        assert await page.evaluate("() => [scrollY,seen,document.activeElement.name]") == [y,[],'game9']
        assert await frames[9].evaluate("document.activeElement===surface")
        for i,frame in enumerate(frames):
            count = 3 + int(i==9)
            assert await frame.evaluate('[downs,spins]') == [count,count]
            assert await frame.evaluate("!Object.hasOwn(surface,'focus')")
        await browser.close()


if __name__ == '__main__':
    asyncio.run(main())
