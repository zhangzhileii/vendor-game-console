"""处理 FP 游戏帧中 PG 的加载超时与可选交易单号查询。"""
import asyncio

from playwright.async_api import TimeoutError as PlaywrightTimeout
from game_probe import PROBE, PROBE_ARGS
import fp_window_actions as actions


# 原版语言包同时给出 MaxLoadTimeoutMsg / BtnRefresh / BtnWait。只接受三者在同一可见区域。
FIND_WAIT = r"""() => {
  const copy = [
    ['Your Internet seems a bit slow, would you like to Refresh or continue Waiting?', 'Refresh', 'Wait'],
    ['您的网络有点慢，点击刷新可能更快或继续等待？', '刷新', '等待']
  ];
  const plain = value => (value || '').replace(/\s+/g, '').toLowerCase();
  const source = plain(document.body?.innerText);
  const text = copy.find(row => source.includes(plain(row[0])));
  if (!text) return null;
  const visible = el => {
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1 || r.bottom <= 0 || r.right <= 0 || r.top >= innerHeight || r.left >= innerWidth) return false;
    for (let p = el; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (p.hidden || p.getAttribute('aria-hidden') === 'true' || s.display === 'none' ||
          s.visibility === 'hidden' || Number(s.opacity) < .02) return false;
    }
    return true;
  };
  const choices = new Map();
  for (const el of document.querySelectorAll('button,[role=button],input[type=button],a,div,span,label,p')) {
    if (el.children.length && !el.matches('button,[role=button],input[type=button],a')) continue;
    const label = plain(el.value || el.innerText);
    if ((label !== plain(text[1]) && label !== plain(text[2])) || !visible(el)) continue;
    const action = el.closest('button,[role=button],input[type=button],a') || el;
    choices.set(action, label);
  }
  const waits = new Set();
  for (const [el, label] of choices) {
    if (label !== plain(text[2])) continue;
    for (let box = el.parentElement; box; box = box.parentElement) {
      const body = plain(box.innerText);
      if (body.length > 320 || !visible(box)) break;
      if (!body.includes(plain(text[0]))) continue;
      const local = [...choices].filter(([e]) => box.contains(e));
      if (local.filter(([,v]) => v === plain(text[1])).length !== 1 ||
          local.filter(([,v]) => v === plain(text[2])).length !== 1) continue;
      if (el.closest('form,[inert],:disabled,[aria-disabled=true]')) break;
      const r = el.getBoundingClientRect(), hit = document.elementFromPoint(r.x+r.width/2, r.y+r.height/2);
      if (hit && el.contains(hit)) waits.add(el);
      break;
    }
  }
  return waits.size === 1 ? [...waits][0] : null;
}"""

# 在同一个 JS 调用里重读同一套探针并激活已确认的目标，避免多窗口争抢宿主页滚动和鼠标。
CLICK_WAIT = """old => {
  const current = (""" + FIND_WAIT + """)();
  if (!current || current !== old) return false;
  HTMLElement.prototype.click.call(current);
  return true;
}"""

CLICK_IGNORE = r"""([old, args]) => {
  const current = (""" + PROBE + r""")(args);
  if (!old || !current || current.element !== old.element || current.box !== old.box) return false;
  const {element, box} = current;
  const label = (element.value || element.innerText || '').trim();
  if (!['Ignore', '忽略'].includes(label) || !box.contains(element) ||
      element.closest('form,[inert],:disabled,[aria-disabled=true]')) return false;
  for (let e = element; e; e = e.parentElement) {
    const s = getComputedStyle(e);
    if (e.hidden || e.getAttribute('aria-hidden') === 'true' || s.display === 'none' ||
        s.visibility === 'hidden' || Number(s.opacity) <= .02) return false;
  }
  document[Symbol.for('fp.workspace.pendingPgNotice')] = box;
  HTMLElement.prototype.click.call(element);
  return true;
}"""

PG_NOTICE_CLOSED = """() => {
  const key = Symbol.for('fp.workspace.pendingPgNotice');
  const box = document[key];
  if (!box) return true;
  if (box.isConnected && box.getClientRects().length) {
    let shown = true;
    for (let e = box; e; e = e.parentElement) {
      const css = getComputedStyle(e);
      if (e.hidden || e.getAttribute('aria-hidden') === 'true' || css.display === 'none' ||
          css.visibility === 'hidden' || Number(css.opacity) <= .02) { shown = false; break; }
    }
    if (shown) return false;
  }
  delete document[key];
  return true;
}"""


async def dismiss_pg_notice(frame):
    """仅在同一可见验证卡片的唯一 Ignore 被激活且原卡片收起后返回成功。"""
    args = {**PROBE_ARGS, 'want': 'pgIgnore'}
    candidate = await frame.evaluate_handle(PROBE, args)
    try:
        if not actions.available() or not await frame.evaluate(CLICK_IGNORE, [candidate, args]):
            return False
        actions.reserve()
        try:
            closed = await frame.wait_for_function(PG_NOTICE_CLOSED, timeout=1000)
            await closed.dispose()
        except PlaywrightTimeout:
            return False
        return not (await frame.evaluate(PROBE, PROBE_ARGS)).get('pgNotice')
    finally:
        await candidate.dispose()


async def check_slow_prompt(frame, states, token):
    """返回 waiting、disconnected 或 None。窗口换代后可在新的加载中再选择一次等待。"""
    handle = await frame.evaluate_handle(FIND_WAIT)
    try:
        button = handle.as_element()
        state = states.get(token)
        if button is None:
            if state and state['frame'] == frame:
                state['gone'] = True
            return None
        now = asyncio.get_running_loop().time()
        if state:
            if state['clicked'] is not None and (state['gone'] or now - state['clicked'] >= 15):
                return 'disconnected'
            return 'waiting'
        if len(states) >= 64:
            states.pop(next(iter(states)))
        state = states[token] = {'frame': frame, 'clicked': None, 'gone': False}
        try:
            if not actions.available() or not await frame.evaluate(CLICK_WAIT, button):
                states.pop(token, None)
                return None
            actions.reserve()
        except BaseException:
            states.pop(token, None)
            raise
        state['clicked'] = asyncio.get_running_loop().time()
        try:
            await button.wait_for_element_state('hidden', timeout=450)
            state['gone'] = True
        except PlaywrightTimeout:
            pass
        return 'waiting'
    finally:
        await handle.dispose()
