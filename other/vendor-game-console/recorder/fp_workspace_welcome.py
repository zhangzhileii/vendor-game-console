"""确认 PG 设备测试页和欢迎层的入口；每个加载轮次由调用方记录已点击步骤。"""
from contextlib import AsyncExitStack

from playwright.async_api import Error as PlaywrightError

from fp_frame_input import HIT_POINT, click_in_game
from game_probe import PROBE, PROBE_ARGS
import fp_window_actions as actions


WELCOME_ARGS = {**PROBE_ARGS, 'labels': {**PROBE_ARGS['labels'], 'welcome': ['Get Started'],
                                        'device': ['Continue to Game']}}
WAGER_CONTROLS = ('spin', 'autoOpen', 'autoStart', 'autoStop')

# 通用探针负责可见性、唯一命中和画布坐标。这里再核对欢迎层身份，排除同文案的业务按钮。
VERIFY = r"""(target, {kind, nodeName, activateDom}) => {
  if (!target || !target.element) return false;
  const exact = value => /^get\s+started$/i.test(String(value || '').trim());
  const names = ['__startedButton', 'getStartedButton', 'splash-start-button'];
  const layer = /splash|welcome|intro(?:screen|layer|panel)/i;
  const wager = /spin|auto.?play|wager|purchase|payment|deposit|checkout|wallet|(?:^|[^a-z])(?:bet|buy|pay)(?:[^a-z]|$)|投注|旋转|旋轉|购买|購買|支付/i;
  const financial = value => wager.test(String(value || '').replace(/([a-z])([A-Z])/g, '$1 $2'));
  const el = target.element;
  if (!target.point) {
    const identity = e => [e.id, e.className, e.getAttribute('data-action'), e.getAttribute('data-testid')].join(' ');
    const labels = [el.innerText, el.value, el.getAttribute('aria-label'), el.getAttribute('title')].filter(v => v && v.trim());
    const allowed = kind === 'device' ? value => /^continue\s+to\s+game$/i.test(value.trim()) : exact;
    if (!labels.length || !labels.every(allowed) || el.closest('form,:disabled,[aria-disabled=true],[inert]')) return false;
    let inLayer = false;
    let deviceTitle = false;
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      if (financial(identity(e))) return false;
      if (e !== el && layer.test(identity(e))) inLayer = true;
      if (kind === 'device' && !deviceTitle && e !== el) {
        const text = (e.innerText || '').trim();
        if (text.length < 1800 && text.split(/\r?\n/).some(line => /^game device test$/i.test(line.trim()))) deviceTitle = true;
      }
    }
    const verified = kind === 'device'
      ? deviceTitle && (el.matches('button,[role=button],input[type=button]') ||
        el.closest('.npve_container') && el.matches('.npve_continue_button_port,.npve_continue_button_land'))
      : inLayer && names.some(name => el.id === name || el.classList.contains(name));
    if (!verified || !activateDom) return !!verified;
    const original = kind === 'device'
      ? el.closest('#npveSplash .npve_container') && el.matches('.npve_continue_button_port,.npve_continue_button_land')
      : el.matches('#splash #__startedButton') && el.querySelector('#get-started-text');
    if (!original) return null;
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left+r.width/2, r.top+r.height/2);
    if (!el.isConnected || !hit || !el.contains(hit)) return false;
    HTMLElement.prototype.click.call(el);
    return true;
  }
  if (kind !== 'welcome') return false;
  const cc = window.cc;
  const scene = cc?.director?.getScene?.() || cc?.director?._scene;
  if (!scene || el !== (cc?.game?.canvas || document.querySelector('canvas#GameCanvas'))) return false;
  const pending = [scene], buttons = [];
  while (pending.length) {
    const node = pending.pop();
    if (!node || node.activeInHierarchy === false || node.opacity === 0 || node.scaleX === 0 || node.scaleY === 0) continue;
    pending.push(...(node.children || []));
    for (const c of node._components || []) {
      if (c.enabled === false || c.enabledInHierarchy === false) continue;
      if (financial(c.__classname__)) return false;
      if (c.interactable === true && (c.__classname__ === 'cc.Button' || cc.Button && c instanceof cc.Button)) {
        buttons.push({node, button:c});
      }
    }
  }
  if (buttons.length !== 1 || nodeName !== buttons[0].node.name || !names.includes(nodeName)) return false;
  const {node, button} = buttons[0];
  if ((button.clickEvents || []).some(e => financial(e.handler))) return false;
  let inLayer = false;
  for (let p = node.parent; p; p = p.parent) {
    if (financial(p.name)) return false;
    if (layer.test(p.name || '')) inLayer = true;
  }
  if (!inLayer) return false;
  const labels = [], descendants = [node];
  while (descendants.length) {
    const n = descendants.pop();
    if (n.activeInHierarchy === false || n.opacity === 0 || n.scaleX === 0 || n.scaleY === 0) continue;
    descendants.push(...(n.children || []));
    for (const c of n._components || []) {
      if (c.enabled !== false && c.enabledInHierarchy !== false && typeof c.string === 'string' && c.string.trim()) labels.push(c.string);
    }
  }
  return labels.length > 0 && labels.every(exact);
}"""


def _step(state, completed):
    controls = state.get('controls', {})
    if (any(controls.get(key, {}).get('enabled') for key in WAGER_CONTROLS)
            or any(state.get(key) for key in ('interruption', 'pgNotice', 'autoPanel', 'autoRunning'))):
        return None
    for kind in ('device', 'welcome'):
        if controls.get(kind, {}).get('enabled') is True:
            return None if kind in completed else kind
    return None


async def resume_welcome(frame, state, completed):
    """返回确实发送过点击的步骤；画面切换、已有点击或证据不足时返回 None。"""
    kind = _step(state, completed) if isinstance(state, dict) else None
    if not kind or not actions.available():
        return None
    try:
        live = await frame.evaluate(PROBE, WELCOME_ARGS)
        if _step(live, completed) != kind:
            return None
        args = {**WELCOME_ARGS, 'want': kind}
        async with AsyncExitStack() as handles:
            candidate = await frame.evaluate_handle(PROBE, args)
            handles.push_async_callback(candidate.dispose)
            if not await candidate.evaluate(VERIFY, {'kind': kind, 'nodeName': live['controls'][kind].get('label')}):
                return None
            element = await candidate.get_property('element')
            handles.push_async_callback(element.dispose)
            target = element.as_element()
            point = await candidate.evaluate('v => v.point')
            if not await target.evaluate(HIT_POINT,point):
                return None
            live = await frame.evaluate(PROBE, WELCOME_ARGS)
            if _step(live, completed) != kind:
                return None
            latest = await frame.evaluate_handle(PROBE, args)
            handles.push_async_callback(latest.dispose)
            same = await latest.evaluate("""(v, old) => !!v && v.element === old.element &&
                (!v.point && !old.point || v.point && old.point &&
                 Math.abs(v.point.x-old.point.x)<0.5 && Math.abs(v.point.y-old.point.y)<0.5)""", candidate)
            verify = {'kind': kind, 'nodeName': live['controls'][kind].get('label')}
            if not same or not await latest.evaluate(VERIFY, verify):
                return None
            # 原版 DOM 入口按帧内命中结果激活，多窗同时进入时无需争抢宿主页的滚动或鼠标位置。
            if point is None:
                activated = await latest.evaluate(VERIFY, {**verify, 'activateDom': True})
                if activated is not None:
                    if activated:
                        actions.reserve()
                    return kind if activated else None
            return kind if await click_in_game(frame,target,point) else None
    except PlaywrightError:
        return None
