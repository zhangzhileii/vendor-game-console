"""在原有转换验收结束时只打开历史菜单。不会点击投注或修改玩家记录。"""
import asyncio
from urllib.parse import urlsplit
from game_probe import PROBE, PROBE_ARGS


async def inspect_history(player, site, spin_path):
    page = player.page
    origin = urlsplit(site).netloc
    checks = {}
    gaps = set()
    replies = {}
    tasks = []

    async def observe(reply):
        u = urlsplit(reply.url)
        if u.netloc != origin:
            return
        if reply.status >= 400:
            # 只保存缺失的文件名和状态，不写入查询串及玩家身份。
            name = u.path.rsplit('/',1)[-1]
            if name.endswith(('.json','.png','.js','.css','.plist')):
                gaps.add(name[:120]+' HTTP '+str(reply.status))
        key = {'/web-api/game-proxy/v2/BetSummary/Get':'summary',
               '/web-api/game-proxy/v2/BetHistory/Get':'list'}.get(u.path)
        if not key:
            return
        try:
            data = await reply.json()
            if reply.status != 200 or data.get('err') or not isinstance(data.get('dt'),dict):
                raise ValueError
            replies[key] = data['dt']
        except Exception:
            checks[key]='failed'

    def observed(r):
        tasks.append(asyncio.create_task(observe(r)))

    async def run():
        clicked=set()
        frame=None
        while frame is None:
            for f in page.frames:
                if urlsplit(f.url).netloc!=origin:
                    continue
                args={**PROBE_ARGS,'localAcceptance':True}
                controls=(await f.evaluate(PROBE,args) or {}).get('controls',{})
                key=next((k for k in ('history','menu') if k not in clicked and controls.get(k,{}).get('enabled')),None)
                if not key:
                    continue
                target=await f.evaluate_handle(PROBE,{**args,'want':key})
                try:
                    if not await target.evaluate('v=>!!v'):
                        continue
                    element=(await target.get_property('element')).as_element()
                    await element.click(position=await target.evaluate('v=>v.point') or None,timeout=2000,delay=75)
                    clicked.add(key)
                    if key=='history':
                        frame=f
                        break
                finally:
                    await target.dispose()
            await asyncio.sleep(.25)
        while 'summary' not in replies or 'list' not in replies:
            if 'failed' in checks.values():
                return
            await asyncio.sleep(.2)
        bs=replies['summary']['bs']
        rows=replies['list']['bh']
        if not isinstance(bs,dict) or not isinstance(rows,list) or type(bs.get('bc'))!=int:
            return
        if bs['bc']==0 and rows==[]:
            if await frame.get_by_text('No records',exact=False).first.is_visible():
                checks.update(menu='passed',empty='passed')
            return
        if not rows:
            return
        row=rows[0]
        tid=str(row['tid'])
        link=frame.get_by_text(tid,exact=True).first
        await link.wait_for(state='visible',timeout=6000)
        if not row.get('bd') or not all(isinstance(x.get('tid'),str) for x in row['bd']):
            return
        checks['menu']='passed'
        await link.click(timeout=2500)
        # 明细可见和原版回放成功分别记录，禁止把通用明细算作图形回放。
        try:
            await frame.get_by_text('Round '+tid,exact=False).first.wait_for(state='visible',timeout=5500)
            checks['transactions']='passed'
        except Exception:
            pass
        if 'C1009' in await frame.locator('body').inner_text(timeout=1500):
            checks['native_replay']='failed'
            gaps.add('原版单局回放 C1009')

    page.on('response',observed)
    try:
        await asyncio.wait_for(run(),24)
    except Exception as exc:
        gaps.add('原生菜单或列表待核实（'+type(exc).__name__+'）')
    finally:
        page.remove_listener('response',observed)
        if tasks:
            await asyncio.wait(tasks,timeout=2)
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
    return dict(checks=checks,missing=sorted(gaps))
