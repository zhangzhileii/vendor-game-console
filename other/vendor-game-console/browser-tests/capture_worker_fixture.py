"""执行正式 worker，仅将 Chromium、游戏 HTTP 与慢响应替换为可观测的本机测试夹具。"""
import asyncio
import os
from pathlib import Path
import runpy
import sys
from urllib.parse import urlsplit

RECORDER = Path(__file__).resolve().parents[1]/'recorder'
sys.path.insert(0,str(RECORDER))
import fp_workspace_browser
import fp_workspace_capture
import capture_runtime
from fp_game_paths import DEFAULT_FP_ROOT

scratch = Path(os.environ['FP_CAPTURE_ROOT']).parent
if capture_runtime.DATA.resolve()!=Path(os.environ['FP_CAPTURE_ROOT']).resolve() or capture_runtime.DATA.resolve()==DEFAULT_FP_ROOT.resolve():
    raise RuntimeError('隔离 worker 的抓取根目录无效。')
ui = urlsplit(os.environ['FP_WORKSPACE_ORIGIN']).netloc
original_attach = fp_workspace_capture.attach_workspace


async def route(r):
    url = urlsplit(r.request.url)
    if url.scheme=='http' and url.netloc==ui:
        return await r.continue_()
    parts=url.path.strip('/').split('/')
    if len(parts)==3:
        action,game,wid=parts
        if url.hostname=='lifecycle-game.invalid' and action=='play':
            html='<!doctype html><iframe src="https://lifecycle-child.invalid/embed/'+game+'/'+wid+'"></iframe>'
            return await r.fulfill(content_type='text/html',body=html)
        if url.hostname=='lifecycle-child.invalid':
            if action=='embed':
                return await r.fulfill(content_type='text/html',body="""<!doctype html><output id="done"></output>
                  <button id="reel" hidden>Spin</button><script>
                  const identity=location.pathname.split('/').slice(2).join('/');
                  Promise.all([fetch('/asset/'+identity).then(r=>r.arrayBuffer()),
                    fetch('/info/'+identity,{method:'POST',body:identity}).then(r=>r.text())])
                    .then(()=>document.querySelector('#done').textContent=identity);
                  window.startTail=()=>{fetch('/tail/'+identity).then(r=>r.arrayBuffer());};
                  </script>""")
            if action=='tail':
                (scratch/'holding').touch()
                for _ in range(160):
                    if (scratch/'release').exists():
                        break
                    await asyncio.sleep(.05)
                else:
                    return await r.abort()
            if action in ('asset','info','tail'):
                return await r.fulfill(content_type='application/octet-stream',body=(action+':'+game+'/'+wid).encode())
    with (scratch/'unexpected-requests').open('a',encoding='utf-8') as out:
        out.write(str(url.hostname)+':'+str(url.port)+'\n')
    await r.abort('blockedbyclient')


async def attach(page,origin,*,server=None):
    await page.context.route('**/*',route)
    return await original_attach(page,origin,server=server)


async def launch(pw,*args,**kwargs):
    return await pw.chromium.launch(headless=True,args=['--site-per-process','--remote-debugging-address=127.0.0.1',
        '--remote-debugging-port='+os.environ['FP_FIXTURE_CDP_PORT']])


fp_workspace_capture.attach_workspace=attach
fp_workspace_browser.launch_browser=launch
runpy.run_path(str(RECORDER/'worker.py'),run_name='__main__')
