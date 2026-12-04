"""在 Chromium 中验证 PG 局内信息与可见游戏场景必须属于同一窗、同一文档。"""
import asyncio
import secrets
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'recorder'))
from fp_workspace_browser import attach_monitor


GAME = 'https://pg-scene-fixture.invalid'
INFO = '/game-api/buffalo-win/v2/GameInfo/Get'
GAME_PAGE = """<!doctype html><html><body>
  <canvas id="GameCanvas" width="300" height="110"></canvas><progress hidden></progress>
  <script>
    const canvas = document.querySelector('canvas');
    const paint = canvas.getContext('2d');
    paint.fillStyle = '#386d3c'; paint.fillRect(0, 0, canvas.width, canvas.height);
    const scene = {name:'GameScene', active:true, activeInHierarchy:true,
      children:[{name:'Reels', active:true, activeInHierarchy:true, children:[]}]};
    window.cc = {director:{getScene:()=>scene}, game:{canvas}};
    window.readGameInfo = outcome => fetch('/game-api/buffalo-win/v2/GameInfo/Get', {
      method:'POST', body:outcome
    }).then(async response=>[response.status, (await response.json()).err]);
  </script></body></html>"""


async def run():
    # 工作台的请求也在 Chromium 内部响应，不监听端口或连接已有服务。
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        origin = 'http://127.0.0.1:' + str(probe.getsockname()[1])
    ids = [secrets.token_hex(16) for _ in range(2)]
    tokens = [secrets.token_hex(16) for _ in ids]
    cards = ''.join(f'<article class="game-window" data-game-id="tes-108" data-window-id="{wid}" data-spin-target="{i}">'
                    f'<iframe width="340" height="160" name="slot-{i}" data-frame-token="{tokens[i]}" '
                    f'src="{GAME}/play/{i}"></iframe></article>' for i,wid in enumerate(ids))
    host = """<!doctype html><meta charset="utf-8"><script>
      window.observed = [];
      window.addEventListener('vendor-console:frame-signal', e=>window.observed.push(e.detail));
      </script>""" + cards
    requests, unexpected = [], []
    release_load = asyncio.Event()

    async def route(r):
        url = urlsplit(r.request.url)
        if r.request.url == origin + '/':
            return await r.fulfill(content_type='text/html', body=host)
        if r.request.url.startswith(GAME + '/play/'):
            html = GAME_PAGE
            if url.query=='slow=1':
                html=html.replace('</body>','<script defer src="/pending.js"></script></body>')
            return await r.fulfill(content_type='text/html', body=html)
        if r.request.url == GAME + '/pending.js':
            await asyncio.wait_for(release_load.wait(),8)
            return await r.fulfill(content_type='text/javascript', body='')
        if url.netloc == urlsplit(GAME).netloc and url.path == INFO and r.request.method=='POST':
            ok = r.request.post_data == 'success'
            requests.append((r.request.frame.name, r.request.post_data))
            return await r.fulfill(status=200, json={
                'dt':{'ls':{'si':{'st':1}}, 'cc':'USD','bl':100},
                'err':None if ok else {'cd':'3001','msg':'测试业务拒绝'}
            })
        unexpected.append((r.request.method,url.path))
        await r.abort()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            ctx = await browser.new_context(service_workers='block')
            await ctx.route('**/*', route)
            page = await ctx.new_page()
            monitor = await attach_monitor(page,origin)
            try:
                await page.goto(origin, wait_until='load')
                a, b = [page.frame(name=f'slot-{i}') for i in range(2)]
                async def no_ready():
                    # 让生产识别逻辑至少检查一次每个真实 frame，不靠缩短轮询间隔。
                    await asyncio.gather(monitor.inspect_notice(a),monitor.inspect_notice(b))
                    observed=await page.evaluate('window.observed')
                    assert not [d for d in observed if d['kind']=='ready'],observed

                async def received(frame,token):
                    # 先确认生产监听器已读完有效响应，再改文档，避免负向断言抢在 JSON 解析前。
                    async def wait():
                        while monitor.game_info.get(frame) != token:
                            await asyncio.sleep(.01)
                    await asyncio.wait_for(wait(),3)

                await no_ready()
                # 错误响应仍刻意附齐业务数据；只看 HTTP 200 或 dt 的做法会误报。
                status,err = await a.evaluate("readGameInfo('failure')")
                assert status==200 and err['cd']=='3001'
                await no_ready()
                # B 窗有合法响应，但画布隐藏，不能借用 A 窗已显示的游戏场景。
                await b.locator('canvas').evaluate('el=>el.hidden=true')
                assert await b.evaluate("readGameInfo('success')")==[200,None]
                await received(b,tokens[1])
                await no_ready()
                # 保留父层原 iframe 和 token，只更换游戏文档；上一代 GameInfo 也不能借用。
                await b.goto(GAME+'/play/1?generation=2',wait_until='load')
                assert await page.locator('iframe[name="slot-1"]').get_attribute('data-frame-token')==tokens[1]
                await no_ready()
                # 先令当前文档缺一条脚本，再标记有可见进度条；两种情况均不能提前就绪。
                await b.goto(GAME+'/play/1?slow=1',wait_until='commit')
                await b.wait_for_function("typeof readGameInfo==='function'")
                assert await b.evaluate("readGameInfo('success')")==[200,None]
                await received(b,tokens[1])
                assert await b.evaluate("document.readyState")!='complete'
                await no_ready()
                await b.locator('progress').evaluate('el=>el.hidden=false')
                release_load.set()
                await b.wait_for_function("document.readyState==='complete'")
                await no_ready()
                await b.locator('progress').evaluate('el=>el.hidden=true')
                # 与原版一样，游戏信息、画布和转轴节点先就绪，加载百分比仍可显示在 DOM 或引擎标签。
                await b.evaluate("""() => {const el=document.createElement('div'); el.id='resource-label';
                    el.textContent='Loading resources [84%]'; document.body.appendChild(el)}""")
                await no_ready()
                await b.evaluate("""() => {document.getElementById('resource-label').remove();
                    cc.director.getScene().children.push({name:'status',children:[],_components:[{string:'Loading resources [92%]'}]})}""")
                await no_ready()
                await b.evaluate("cc.director.getScene().children.pop(); void 0")
                await page.wait_for_function("window.observed.some(x=>x.kind==='ready')",timeout=8000)
                ready=await page.evaluate("window.observed.filter(x=>x.kind==='ready').map(x=>[x.windowId,x.frameToken])")
                assert ready==[[ids[1],tokens[1]]],ready
                assert requests==[('slot-0','failure'),('slot-1','success'),('slot-1','success')] and not unexpected
            finally:
                release_load.set()
                await monitor.close()
        finally:
            await browser.close()


if __name__=='__main__':
    asyncio.run(run())
