"""从正常玩家入口打开原版菜单，在断网环境将实际显示的图集与交付文件核对。"""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Error
from game_probe import PROBE, PROBE_ARGS


HERE = Path(__file__).resolve().parent
NAMES = {'rules': '玩法规则', 'paytable': '赔付表'}
RESOURCE = re.compile(r'\.(?:png|jpe?g|webp|avif|gif|bmp|ico|css|json)(?:$|\?)|/GameRule/Get', re.I)


def compare(proof, index):
    hashes, missing = set(), list(proof['missing']) + list(proof['denied'])
    unverified = [] if proof['covered'] else ['面板有尚未遍历的滚动内容']
    for image in proof['images']:
        sha = image.get('sha256')
        if sha in index:
            hashes.add(sha)
        elif image.get('sources') and all(s.get('sha256') in index for s in image['sources']):
            hashes.update(s['sha256'] for s in image['sources'])
        elif image.get('error'):
            missing.append(image['path'] + ' ' + image['error'])
        else:
            unverified.append(image['path'] + ' SHA-256 ' + str(sha))
    files = {path: sha for sha in hashes for path in index[sha]}
    return dict(images_seen=len(proof['images']), scroll_views=proof['pages'], captured_files=sorted(files), file_sha256=files,
                missing=sorted(set(missing)), unverified=sorted(set(unverified)))


@dataclass
class OfflinePlayer:
    page: object
    external: set = field(default_factory=set)
    faults: set = field(default_factory=set)
    startup_failures: set = field(default_factory=set)
    inspecting: bool = False


@asynccontextmanager
async def local_player(browser, site):
    origin = urlsplit(site)
    ctx = await browser.new_context(viewport={'width':460,'height':840}, service_workers='block')
    try:
        await ctx.add_init_script(path=HERE/'menu-check.js')
        page = await ctx.new_page()
        player = OfflinePlayer(page)
        async def local(route):
            u = urlsplit(route.request.url)
            if (u.scheme, u.netloc) == (origin.scheme, origin.netloc):
                await route.continue_()
            else:
                if player.inspecting or RESOURCE.search(u.path):
                    player.external.add(u.scheme + '://' + u.netloc + u.path)
                await route.abort()
        def response(reply):
            u = urlsplit(reply.url)
            if reply.status >= 400 and (RESOURCE.search(u.path) or reply.request.resource_type in ('image','script','document','xhr','fetch')):
                error = u.path + ' HTTP ' + str(reply.status)
                if player.inspecting:
                    player.faults.add(error)
                else:
                    player.startup_failures.add(error)
        await ctx.route('**/*', local)
        await ctx.route_web_socket('**/*', lambda socket: socket.close())
        await page.bring_to_front()
        page.on('response', response)
        await page.goto(site, wait_until='domcontentloaded', timeout=20000)
        yield player
    finally:
        await ctx.close()


async def close_panel(frame, kind, args):
    target = await frame.evaluate_handle(PROBE, {**args, 'want':'closePanel'})
    try:
        if not await target.evaluate('v=>!!v'):
            return False
        element = (await target.get_property('element')).as_element()
        await element.click(position=await target.evaluate('v=>v.point') or None, delay=75, timeout=2500)
    finally:
        await target.dispose()
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline:
        state = await frame.evaluate(PROBE, args)
        controls = (state or {}).get('controls', {})
        available = [key for key in ('rules','paytable','menu','spin') if controls.get(key,{}).get('enabled')]
        if state and not state.get('busy') and not state.get('interruption') and kind not in state.get('panels',{}) and available:
            return True
        await asyncio.sleep(.15)
    return False


async def panel(player, site, kind, index, progress):
    page, steps = player.page, progress['actions']
    origin = urlsplit(site).netloc
    faults = player.faults = set()
    external = player.external
    try:
        args = {**PROBE_ARGS, 'localAcceptance':True}
        clicked = set()
        progress['stage'] = '等待游戏和菜单控件就绪'
        menu_options = set()
        clock = asyncio.get_running_loop().time
        next_menu, deadline = 0, clock() + 45
        result = dict(images_seen=0, captured_files=[], unverified=[], missing=[])
        while asyncio.get_running_loop().time() < deadline:
            for frame in page.frames:
                if urlsplit(frame.url).netloc != origin:
                    continue
                if kind in clicked:
                    panels = await frame.evaluate_handle(PROBE, {**args,'want':'panelContent','includePanelElement':True})
                    try:
                        if await panels.evaluate('(p,k)=>!!(p[k] && p[k].ready && p[k].element && p[k].evidenceText)', kind):
                            progress['stage'] = '遍历面板并核对配图'
                            proof = await panels.evaluate('(p,k)=>window.__fpMenuCheck.inspect(p[k].element)',kind)
                            result = compare(proof, index)
                            result['missing'] = sorted(set(result['missing']) | faults | external)
                            if not result['missing'] or result['unverified'] or faults or external or proof['denied']:
                                status = 'missing' if result['missing'] else 'unverified' if result['unverified'] else 'passed'
                                progress['stage'] = '关闭面板并确认已返回'
                                closed = await close_panel(frame, kind, args)
                                if closed:
                                    steps.append('closePanel')
                                else:
                                    if status == 'passed':
                                        status = 'unverified'
                                    result['reason'] = NAMES[kind]+'正文已核对，尚未确认关闭并返回菜单或主界面。'
                                return dict(status=status, actions=steps, closed=closed, **result)
                        if faults or external:
                            break
                    finally:
                        await panels.dispose()
                    continue
                state = await frame.evaluate(PROBE, args)
                controls = (state or {}).get('controls', {})
                visible_options = {k for k in ('sound','paytable','rules','history') if controls.get(k,{}).get('enabled')}
                menu_options.update(visible_options)
                menu_open = (len(visible_options) >= 2 and
                             (state.get('wallet') or controls.get('close',{}).get('enabled')))
                key = next((k for k in (kind, 'device','welcome','menu') if controls.get(k,{}).get('enabled')
                            and (clock() >= next_menu and not menu_open if k == 'menu' else k not in clicked)),None)
                if key:
                    target = await frame.evaluate_handle(PROBE, {**args, 'want':key})
                    try:
                        if await target.evaluate('v=>!!v'):
                            el = (await target.get_property('element')).as_element()
                            if key in ('menu',kind):
                                player.inspecting = True
                            progress['stage'] = '点击 ' + key
                            await el.click(position=await target.evaluate('v=>v.point') or None, delay=75, timeout=2500)
                            clicked.add(key)
                            steps.append(key)
                            progress['stage'] = '等待面板正文就绪' if key == kind else '等待游戏和菜单控件就绪'
                            if key == 'menu':
                                next_menu = clock() + 4
                            await asyncio.sleep(.45)
                    finally:
                        await target.dispose()
            if faults or external:
                break
            await asyncio.sleep(.3)
        for frame in page.frames:
            if urlsplit(frame.url).netloc == origin:
                faults.update(await frame.evaluate('window.__fpMenuCheck.denied'))
        result['missing'] = sorted(set(result['missing']) | faults | external)
        if kind not in clicked:
            result['reason'] = (NAMES[kind] + '入口尚未能点击。已识别的可用菜单项为 ' +
                                ('、'.join(sorted(menu_options)) or '无') + '。')
        else:
            result['reason'] = NAMES[kind] + '已点击，请核对正文、滚动内容和配图的加载结果。'
        if kind in clicked:
            result['closed'] = False
        return dict(status='missing' if result['missing'] else 'unverified',actions=steps,**result)
    except (Error, OSError, TimeoutError) as exc:
        return dict(status='missing' if faults or external else 'unverified',missing=sorted(faults|external),
                    **progress, reason=NAMES[kind] + '在「' + progress['stage'] + '」时中断（' + type(exc).__name__ + '）')
    finally:
        player.inspecting = False


async def check_menus(player, site):
    index = {}
    for row in json.loads(Path('frontend/fixtures/resource-index.json').read_bytes())['resources']:
        if row['path'].lower().endswith('.png'):
            index.setdefault(row['sha256'],set()).add(row['path'])
    # 从同一冷启动原版界面逐个开合，两次核验各自记录正文、配图及返回动作。
    results = {}
    for kind in NAMES:
        if any(item.get('closed') is False for item in results.values()):
            results[kind] = dict(status='unverified',actions=[],reason='上一面板仍在显示，待确认关闭后再核验'+NAMES[kind]+'。')
            continue
        progress = {'stage': '等待当前游戏菜单', 'actions': []}
        try:
            results[kind] = await asyncio.wait_for(panel(player,site,kind,index,progress),70)
        except (TimeoutError, Error) as exc:
            cause = '等待超过 70 秒' if isinstance(exc, TimeoutError) else type(exc).__name__
            results[kind] = dict(status='unverified', **progress,
                                 reason=NAMES[kind] + '在「' + progress['stage'] + '」时中断（' + cause + '）')
    return results
