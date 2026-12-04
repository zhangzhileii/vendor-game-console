"""在临时数据目录里使用真实 FP 捕获绑定。"""
from contextlib import asynccontextmanager
from pathlib import Path
import asyncio
import json
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.async_api import expect

# 测试厂商通过原版入口异步显示两类正文，点击前不提供内容。
HELP_PANELS = """<div style="position:fixed;bottom:0;right:0">
<button id="show-rules">Rules</button><button id="show-paytable">Paytable</button></div>
<section id="fixture-help" role="dialog" hidden style="position:fixed;inset:0;background:white;z-index:10">
<h2></h2><p></p><button>Back</button></section>
<script>
(() => {
  const box=document.querySelector('#fixture-help');
  for(const name of ['rules','paytable'])document.querySelector('#show-'+name).onclick=async e=>{
    if(!e.isTrusted)return;
    box.hidden=false;box.querySelector('h2').textContent=e.currentTarget.textContent;
    box.querySelector('p').textContent='Loading...';
    if (name==='paytable') await fetch('/qa/paytable');
    setTimeout(()=>box.querySelector('p').textContent=name==='rules'
      ? 'Wins are awarded for matching symbols on adjacent reels starting from the leftmost reel.'
      : 'Symbol payouts: 3 matching symbols pay 5, 4 symbols pay 10, and 5 symbols pay 20.',800);
  };
  box.querySelector('button').onclick=()=>{box.hidden=true};
})();
</script>"""


async def with_live_recorder(scenario):
    # 测试里的 Chromium 和录制器位于同一 Python 进程，向隔离的 Node 工作台提供相同的 list 结果。
    import capture_runtime
    from fp_game_library import game_rows
    root = Path(os.environ['FP_CAPTURE_ROOT'])
    assert root.name.startswith('fp-spin-archives-')
    live = root / '.fixture-games.json'
    async def publish():
        previous = None
        while True:
            with capture_runtime.MANAGER_LOCK:
                snapshots = [cap.snapshot(include_rows=False) for cap in capture_runtime.SESSIONS.values()]
            rows = await asyncio.to_thread(game_rows, root, snapshots)
            data = json.dumps(rows,ensure_ascii=False)
            if data != previous:
                staging = live.with_suffix('.tmp')
                staging.write_text(data,encoding='utf-8')
                os.replace(staging,live)
                previous = data
            await asyncio.sleep(.2)
    task = asyncio.create_task(publish())
    try:
        return await scenario
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)


async def enqueue_batch(page, game_id, quantity):
    """单窗走当前界面，多窗通过原有队列接口准备既有批次。"""
    if quantity == 1:
        async with page.expect_response(lambda r: urlsplit(r.url).path == '/api/worklist' and
                r.request.method == 'POST' and r.request.post_data_json.get('action') == 'enqueue') as posted:
            await page.locator('#enqueue').click()
        response = await posted.value
        assert response.ok, (response.status, await response.text())
        return await response.json()
    url = urlsplit(page.url)
    origin = url.scheme+'://'+url.netloc
    tab = await page.locator('html').get_attribute('data-workspace-tab')
    response = await page.request.post(origin+'/api/worklist', headers={'Origin':origin,'X-Workspace-Tab':tab},
                                       data={'action':'enqueue','gameId':game_id,'quantity':quantity})
    try:
        assert response.ok, (response.status, await response.text())
        result = await response.json()
    finally:
        await response.dispose()
    await page.locator('#reload-catalog').click()
    return result


async def open_capture_settings(page):
    settings = page.locator('#capture-settings')
    if not await settings.evaluate('el => el.open'):
        await settings.locator('summary').click()


async def select_spin_mode(page, mode):
    await open_capture_settings(page)
    selector = page.locator('#spin-mode')
    await expect(selector).to_be_enabled()
    if await selector.input_value() != mode:
        async with page.expect_response(lambda r:urlsplit(r.url).path=='/api/worklist' and r.request.method=='POST' and
                                        r.request.post_data_json.get('mode')==mode) as posted:
            await selector.select_option(mode)
        assert (await posted.value).ok


async def wait_for_capture_complete(page, origin, game_id):
    """关窗与归档分开上报，返回实际确认本款采集完成的那次工作单响应。"""
    tab = await page.locator('html').get_attribute('data-workspace-tab')
    deadline = asyncio.get_running_loop().time() + 12
    while True:
        response = await page.request.get(origin+'/api/worklist',headers={'X-Workspace-Tab':tab},timeout=3000)
        try:
            assert response.ok, response.status
            book = await response.json()
        finally:
            await response.dispose()
        game = book['games'][game_id]
        if game['captureComplete']:
            return book
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError((game_id,game['status'],game['conditions']['archived']))
        await asyncio.sleep(.15)

@asynccontextmanager
async def recorded_workspace(page, origin):
    with TemporaryDirectory(prefix='fp-managed-qa-') as directory, patch.dict(os.environ,{'FP_CAPTURE_ROOT':directory}):
        from fp_workspace_capture import attach_workspace
        from fp_game_paths import DEFAULT_FP_ROOT
        import capture_runtime
        with patch.object(capture_runtime,'DATA',Path(directory)),patch.object(capture_runtime,'SESSIONS',{}):
            if capture_runtime.DATA.resolve()==DEFAULT_FP_ROOT.resolve() or capture_runtime.DATA.resolve()!=Path(directory).resolve():
                raise RuntimeError('录制测试只能写入本次分配的临时目录。')
            recorder = await attach_workspace(page,origin)
            try:
                yield recorder
            finally:
                await recorder.close()
