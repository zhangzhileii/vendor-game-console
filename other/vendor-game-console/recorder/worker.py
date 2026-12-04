"""由本机工作台通过标准输入输出管理的 FP 录制器。"""
import asyncio
import json
import os
import subprocess
import sys

import capture_runtime as runtime
from fp_game_library import game_rows, published_directory, recover
from fp_workspace_browser import ORIGIN, WorkspaceBrowser, at_workspace, workspace_command


def reply(request_id, **data):
    print(json.dumps({'id': request_id, **data}, ensure_ascii=True, separators=(',', ':')), flush=True)


async def run():
    from fp_live_revision import enable_published_workers
    enable_published_workers()
    browser = WorkspaceBrowser()
    errors = await asyncio.to_thread(recover, runtime.DATA)
    pending = set()

    async def dispatch(request_id, method, params):
        try:
            account = params.pop('deviceAccount', None) if method in ('workspace', 'open') else None
            if method == 'list' and params in ({}, {'inspectWindows': True}):
                with runtime.MANAGER_LOCK:
                    active = [cap.snapshot(include_rows=False) for cap in runtime.SESSIONS.values()]
                page = browser.page
                cards = []
                if page and not page.is_closed():
                    if not at_workspace(page, ORIGIN):
                        raise ValueError('录制页面尚未就绪，暂时无法核实已开窗游戏。')
                    cards = await page.evaluate("""() => {
                        if (document.getElementById('device-login-form')) return [];
                        if (document.documentElement.dataset.windowsRestored !== 'true') return null;
                        return Array.from(document.querySelectorAll('article.game-window[data-game-id^="tes-"]'),
                            node => ({id: node.dataset.windowId, gameId: node.dataset.gameId,
                                      ready: node.dataset.gameReady === 'true',
                                      phase: node.querySelector('.window-state').dataset.state,
                                      progress: node.querySelector('.window-info').textContent}));
                    }""")
                    if cards is None:
                        reply(request_id, error={'code': 'restoring'})
                        return
                result = {'games': await asyncio.to_thread(game_rows, runtime.DATA, active, errors, cards)}
                if params.get('inspectWindows'):
                    result['openWindowIds'] = [card['id'] for card in cards]
                    result['opening'] = browser.gate.locked()
            elif method == 'refresh':
                result = await browser.refresh(params)
            elif method == 'workspace' and not params:
                result = await browser.open(account=account)
            elif method == 'workspace' and set(params) == {'gameId'} and isinstance(params['gameId'], str):
                result = await browser.open(focus_game=params['gameId'], account=account)
            elif method == 'open':
                _, command = workspace_command(params)
                if not command:
                    raise ValueError('需要明确的游戏或队列开窗指令。')
                result = await browser.open(command=command, account=account)
                if not result.get('ok'):
                    reply(request_id, error={'code': result.get('code', 'unavailable'),
                                             'message': result.get('message') or '窗口暂时无法打开。'})
                    return
            elif method == 'directory' and set(params) == {'gameId'} and isinstance(params['gameId'], str):
                folder = await asyncio.to_thread(published_directory, runtime.DATA, params['gameId'])
                if sys.platform == 'win32':
                    os.startfile(folder)
                else:
                    subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(folder)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                result = {'ok': True}
            else:
                raise ValueError('不支持的录制器操作。')
            reply(request_id, result=result)
        except (ValueError, FileNotFoundError) as error:
            reply(request_id, error={'code': 'invalid', 'message': str(error)})
        except Exception as error:
            print('录制器操作未完成：' + method + ' / ' + type(error).__name__, file=sys.stderr, flush=True)
            reply(request_id, error={'code': 'unavailable', 'message': '录制器暂不可用，请检查工作台和浏览器。'})

    closing = None
    try:
        while raw := await asyncio.to_thread(sys.stdin.buffer.readline):
            try:
                message = json.loads(raw)
                request_id, method = message['id'], message['method']
                params = message.get('params', {})
                if not isinstance(params, dict) or not isinstance(method, str):
                    raise ValueError
            except (ValueError, TypeError, KeyError):
                continue
            if method == 'shutdown':
                closing = request_id
                break
            # 打开游戏页时，该页会并发读取工作单；不能让状态查询排在浏览器启动之后。
            task = asyncio.create_task(dispatch(request_id, method, params))
            pending.add(task)
            task.add_done_callback(pending.discard)
    finally:
        await asyncio.gather(*pending, return_exceptions=True)
        async with browser.gate:
            await browser.release()
        if closing is not None:
            reply(closing, result={'ok': True})


if __name__ == '__main__':
    asyncio.run(run())
