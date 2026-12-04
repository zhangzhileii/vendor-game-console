"""在隔离的本地玩家会话内点击原版界面的 Spin，交回实际响应供服务验算。"""
import asyncio
import base64
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, Error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'recorder'))
from game_probe import PROBE, PROBE_ARGS
from menu_check import check_menus, local_player
from history_check import inspect_history


async def check_spin(page, origin, spin_path):
    deadline=asyncio.get_running_loop().time()+50
    clicked=set()
    ready_since={}
    while asyncio.get_running_loop().time()<deadline:
        for frame in page.frames:
            if urlsplit(frame.url).netloc!=origin.netloc:
                continue
            args={**PROBE_ARGS,'localAcceptance':True}
            state=await frame.evaluate(PROBE,args)
            controls=(state or {}).get('controls',{})
            kind=next((k for k in ('device','welcome','spin') if k not in clicked and controls.get(k,{}).get('enabled')),None)
            if kind != 'spin':
                ready_since.pop(frame,None)
            if not kind:
                continue
            if kind == 'spin':
                now = asyncio.get_running_loop().time()
                if now - ready_since.setdefault(frame,now) < 1.6:
                    continue
            target=await frame.evaluate_handle(PROBE,{**args,'want':kind,'requirePlayable':kind=='spin'})
            try:
                if not await target.evaluate('v=>!!v'):
                    continue
                element=(await target.get_property('element')).as_element()
                point=await target.evaluate('v=>v.point')
                if kind!='spin':
                    await element.click(position=point,delay=80,timeout=2500)
                    clicked.add(kind)
                    break
                def is_spin(response):
                    parsed=urlsplit(response.url)
                    return parsed.netloc==origin.netloc and parsed.path==spin_path and response.request.method=='POST'
                async with page.expect_response(is_spin,timeout=10000) as pending:
                    await element.click(position=point,delay=80,timeout=2500)
                reply=await pending.value
                body=await reply.body()
                if reply.status==200 and 0<len(body)<=65536:
                    return dict(status='observed',body=base64.b64encode(body).decode('ascii'))
                return dict(status='pending',reason='界面 Spin 未取得有效本地回包。')
            finally:
                await target.dispose()
        await asyncio.sleep(.3)
    return dict(status='pending',reason='本地冷启动后未确认可操作的原版 Spin 控件。')



async def check(site, spin_path):
    origin=urlsplit(site)
    if origin.scheme!='http' or origin.hostname!='127.0.0.1' or not origin.port:
        raise ValueError('验收入口必须是本机隔离服务')
    previous=[]
    async with async_playwright() as pw:
        for attempt in range(2):
            browser=await pw.chromium.launch(args=['--enable-unsafe-swiftshader'])
            try:
                async with local_player(browser, site) as player:
                    requests=[]
                    def observe(request):
                        u=urlsplit(request.url)
                        if (u.scheme,u.netloc,u.path,request.method)==(origin.scheme,origin.netloc,spin_path,'POST'):
                            requests.append(request)
                    player.page.on('request',observe)
                    try:
                        spin=await asyncio.wait_for(check_spin(player.page,origin,spin_path),65)
                    except (Error,TimeoutError,OSError) as exc:
                        spin=dict(status='pending',reason='原版界面 Spin 未取得可核对的回包（'+type(exc).__name__+'）。')
                    if (attempt==0 and not requests and spin.get('status')=='pending'
                            and not player.startup_failures and not player.external):
                        previous.append({'reason':spin['reason'],'spin_requests':0})
                        continue
                    spin['menus']=await check_menus(player,site)
                    for result in spin['menus'].values():
                        result['cold_starts']=attempt+1
                        if previous:
                            result['previous_starts']=previous
                    spin['history']=await inspect_history(player,site,spin_path)
                    return spin
            finally:
                await browser.close()


if __name__=='__main__':
    try:
        result=asyncio.run(asyncio.wait_for(check(*sys.argv[1:]),250))
    except (Error,TimeoutError,OSError,ValueError):
        result=dict(status='pending',reason='本次浏览器冷启动或原版界面 Spin 未取得验收证据。')
    print(json.dumps(result))
