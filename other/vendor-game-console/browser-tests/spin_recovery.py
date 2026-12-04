"""由 spin-recovery.browser.test.mjs 启动，使用独立本机服务、模拟钱包和浏览器上下文。"""

import asyncio
import json
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "recorder"))
from fp_workspace_browser import attach_monitor, launch_browser
from managed_fixture import enqueue_batch, recorded_workspace, select_spin_mode


SPIN_PATH = "/game-api/buffalo-win/v2/Spin"

GAME_HTML = """<!doctype html><html lang="en"><body>
<div id="splash" hidden><button id="splash-start-button">GET STARTED</button></div>
<main id="controls"><output id="player"></output><button id="ordinary-start">Start</button><button id="spin">Spin</button>
<button id="network">Network fixture</button><button id="expire">Session fixture</button></main>
<div id="notice" role="alert"></div><script>
const player = new URL(location.href).searchParams.get("player");
document.querySelector("#player").textContent = player;
if (SHOW_WELCOME) {
  document.querySelector("#splash").hidden = false;
  document.querySelector("#controls").hidden = true;
}
document.querySelector("#splash-start-button").onclick = () => {
  document.querySelector("#splash").hidden = true;
  document.querySelector("#controls").hidden = false;
  document.querySelector("#controls").dataset.passedWelcome = "yes";
  fetch("/qa-welcome/"+player,{method:"POST"});
};
document.querySelector("#ordinary-start").onclick = () => fetch("/qa-ordinary/"+player,{method:"POST"});
function notice(message) { document.querySelector("#notice").textContent = message; }
document.querySelector("#spin").onclick = () => {
  fetch("/game-api/buffalo-win/v2/Spin", {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({player})
  }).catch(() => notice("Network error. Please check your network connection."));
};
document.querySelector("#expire").onclick = () => notice("Session timeout, please login again.");
document.querySelector("#network").onclick = () => notice("Failed to connect to game server, please check your network connection or try again.");
</script></body></html>"""


async def until(condition, description, seconds=10):
    deadline = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < deadline:
        if condition():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(description)


async def run(ui, callback, scenario=None):
    async with async_playwright() as playwright:
        browser = await launch_browser(playwright, headless=True)
        try:
            context = await browser.new_context(service_workers="block")
            page = await context.new_page()
            async with recorded_workspace(page,ui) as recorder:
                if scenario == '--reward-session':
                    await reward_session(context,page,ui)
                else:
                    await exercise(context, page, ui, callback)
                assert len(recorder.windows) == 1 and any(cap.rows for cap in recorder.windows.values())
        finally:
            await browser.close()


async def reward_session(context,page,ui):
    operations=[]
    async def route_request(route):
        url=urlsplit(route.request.url)
        if url.netloc==urlsplit(ui).netloc:
            if url.path.startswith('/api/windows/') and route.request.method=='POST':
                operations.append(url.path.rsplit('/',1)[-1])
            await route.continue_()
        elif url.netloc=='game.qa.invalid' and url.path=='/play':
            await route.fulfill(content_type='text/html',body='<main>模拟游戏已加载</main>')
        else:
            await route.abort('blockedbyclient')
    await context.route('**/*',route_request)
    await page.goto(ui)
    await page.locator('#game').select_option('tes-108')
    await select_spin_mode(page,'fixed')
    target=page.locator('#spin-target')
    await target.fill('10')
    async with page.expect_response(lambda r:'/api/worklist' in r.url and r.request.method=='POST'):
        await target.press('Tab')
    await enqueue_batch(page,'tes-108',1)
    card=page.locator('article.game-window')
    async def loaded():
        await card.frame_locator('iframe').locator('main').wait_for()
        await card.locator('.window-state[data-state=unconfirmed],.window-state[data-state=waiting]').wait_for()
        return await card.locator('iframe').get_attribute('data-frame-token')
    async def events(*details):
        await card.evaluate("""(card,events) => {
          const base={windowId:card.dataset.windowId,batch:card.dataset.captureBatch,
            frameToken:card.querySelector('iframe').dataset.frameToken};
          for(const event of events) window.dispatchEvent(new CustomEvent('vendor-console:frame-signal',
            {detail:Object.assign({},base,event)}));
        }""",list(details))
    async def reloaded(old,expected):
        await page.wait_for_function("""token=>{
          const frame=document.querySelector('article iframe');return frame && frame.dataset.frameToken!==token;
        }""",arg=old)
        token=await loaded()
        assert operations==expected, operations
        return token
    key='a'*64
    expire={'kind':'expired'}
    timeout={'kind':'spin-timeout-reload','sameRewardSession':True,'attempt':2,'rewardKey':key}
    settled={'kind':'reward-session-settled','rewardKey':key}
    original=await loaded()
    await events(expire,timeout)
    first=await reloaded(original,['launch','resume'])
    assert await card.get_attribute('data-reward-session')==key
    await events({**settled,'frameToken':original},{**settled,'batch':'f'*32},{**settled,'rewardKey':'e'*64},
                 {'kind':'ready'},timeout,expire)
    second=await reloaded(first,['launch','resume','resume'])
    await events({'kind':'disconnected'})
    await reloaded(second,['launch','resume','resume','resume'])
    await page.reload()
    await loaded()
    assert await card.get_attribute('data-reward-session')==key
    assert operations==['launch','resume','resume','resume','resume'],operations
    current=await card.locator('iframe').get_attribute('data-frame-token')
    await events(settled,expire)
    await reloaded(current,['launch','resume','resume','resume','resume','renew'])
    assert await card.get_attribute('data-reward-session') is None


async def exercise(context, page, ui, callback):
    actions, spins, welcomes, ordinary_starts = [], [], [], []
    visits = Counter()

    async def simulated_network(route):
        parsed = urlsplit(route.request.url)
        if parsed.netloc == urlsplit(ui).netloc and parsed.scheme == "http":
            await route.continue_()
            return
        if parsed.netloc != "game.qa.invalid" or parsed.scheme != "https":
            await route.abort("blockedbyclient")
            return
        if parsed.path == "/play":
            player = parse_qs(parsed.query)["player"][0]
            visits[player] += 1
            asset = f'<script defer src="/assets/{player}-{visits[player]}.js"></script>'
            html = GAME_HTML.replace("SHOW_WELCOME", "true" if visits[player] == 2 else "false")
            await route.fulfill(content_type="text/html", body=html.replace("</body>", asset + "</body>"))
        elif parsed.path.startswith("/qa-welcome/") or parsed.path.startswith("/qa-ordinary/"):
            (welcomes if parsed.path.startswith("/qa-welcome/") else ordinary_starts).append(parsed.path.split("/")[-1])
            await route.fulfill(status=204)
        elif parsed.path.startswith("/assets/"):
            await route.fulfill(content_type="text/javascript", body="window.fixtureAssetLoaded=true;")
        elif parsed.path == SPIN_PATH and route.request.method == "POST":
            player = route.request.post_data_json["player"]
            spins.append(player)
            reply = await context.request.post(callback + "/api/v1/callbacks/fp/cashTransferInOut", data={
                "operator_token": "test-merchant", "secret_key": "test-only-secret", "player_name": player,
                "game_id": "108", "bet_id": "round-1", "parent_bet_id": "round-1", "bet_amount": 1,
                "win_amount": 0, "transfer_amount": -1, "updated_time": 1800000000000,
            })
            result = await reply.json()
            assert reply.ok and result["code"] == 0 and result["data"]["balance_amount"] == 99
            # 先走真实本地钱包结算，再让玩家收到传输错误。
            await route.abort("connectionreset")
        else:
            await route.fulfill(status=404)

    def record(request):
        parts = urlsplit(request.url).path.split("/")
        if parts[1:3] == ["api", "windows"]:
            actions.append((parts[3], parts[4] if len(parts) == 5 else request.method))

    await context.route("**/*", simulated_network)
    page.on("request", record)
    monitor = await attach_monitor(page, ui)
    try:
        await page.goto(ui)
        await page.locator("#game").select_option("tes-108")
        await enqueue_batch(page,'tes-108',2)
        cards = page.locator("article.game-window")
        first, other = cards.nth(0), cards.nth(1)
        frame = first.frame_locator("iframe")
        affected = await frame.locator("#player").inner_text()
        sibling = await other.frame_locator("iframe").locator("#player").inner_text()
        assert affected != sibling
        first_id = await first.get_attribute("data-window-id")
        other_id = await other.get_attribute("data-window-id")
        original_token = await first.locator("iframe").get_attribute("data-frame-token")
        sibling_token = await other.locator("iframe").get_attribute("data-frame-token")
        assert original_token and sibling_token
        assert await other.locator(".window-reconnect,.window-renew").count() == 0
        # 第一条故障信号只能来自被测监测器；追加两条同代通知模拟密集上报。
        await page.evaluate("""() => {
          window.fixtureSignals = [];
          window.addEventListener('vendor-console:frame-signal', event => {
            const d = event.detail;
            if (d.fixtureDuplicate || d.kind === 'ready') return;
            window.fixtureSignals.push(d);
            if (d.kind === 'disconnected') Promise.resolve().then(() => {
              for (let i = 0; i < 2; i++) window.dispatchEvent(new CustomEvent(
                'vendor-console:frame-signal', {detail:Object.assign({}, d, {fixtureDuplicate:true})}));
            });
          });
        }""")
        await frame.locator("#spin").click()
        await until(lambda: visits[affected] == 2, "丢失 Spin 响应后未自动恢复受影响窗口")
        await frame.locator('#controls[data-passed-welcome="yes"]').wait_for(timeout=12000)
        await until(lambda: welcomes == [affected], "PG 欢迎层未自动继续或被重复点击")
        assert await frame.locator("#player").inner_text() == affected
        signals = await page.evaluate("window.fixtureSignals")
        assert any(s["windowId"] == first_id and s["frameToken"] == original_token and
                   s["kind"] == "disconnected" for s in signals), signals
        assert actions.count((first_id, "resume")) == 1
        assert actions.count((first_id, "renew")) == 0
        assert visits[sibling] == 1 and await other.locator("iframe").get_attribute("data-frame-token") == sibling_token
        await frame.locator("#network").click()
        await until(lambda: actions.count((first_id, "renew")) == 1 and visits[affected] == 3,
                    "局内明确网络错误未被识别")
        assert await frame.locator("#player").inner_text() == affected
        assert "generation=2" in (await first.locator("iframe").get_attribute("src"))
        # 此处等待服务器对上一次签发的 5 秒冷却，不触碰旧会话。
        await asyncio.sleep(5.1)
        await frame.locator("#expire").click()
        await until(lambda: actions.count((first_id, "renew")) == 2 and visits[affected] == 4,
                    "局内会话超时提示未触发原窗口换址", seconds=18)
        assert await frame.locator("#player").inner_text() == affected
        assert "generation=3" in (await first.locator("iframe").get_attribute("src"))
        assert visits[sibling] == 1 and visits[affected] == 4 and spins == [affected]
        assert (other_id, "resume") not in actions and (other_id, "renew") not in actions
        async with page.expect_response(lambda r: r.request.method == "DELETE" and r.url.endswith(first_id)):
            await first.locator(".window-close").click()
        before = list(actions)
        await page.evaluate("""() => { for (const detail of window.fixtureSignals) window.dispatchEvent(
          new CustomEvent('vendor-console:frame-signal', { detail:Object.assign({}, detail, {fixtureDuplicate:true}) })); }""")
        # 旧帧的信号不能重开已关闭的窗，也不能把新动作绑定到留下的兄弟窗。
        await page.clock.install()
        await page.clock.fast_forward(60_000)
        assert await cards.count() == 1 and await cards.first.get_attribute("data-window-id") == other_id
        assert actions == before and visits[affected] == 4 and visits[sibling] == 1 and spins == [affected]
        assert welcomes == [affected] and not ordinary_starts, (welcomes, ordinary_starts)
    finally:
        await monitor.close()
    print(json.dumps({"affected": affected, "sibling": sibling}))


if __name__ == "__main__":
    asyncio.run(run(*sys.argv[1:]))
