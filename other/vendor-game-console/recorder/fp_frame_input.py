"""把受信任的鼠标输入发到游戏自己的 Chromium 帧，不移动工作台视口。"""
import asyncio
from contextlib import suppress
import inspect

from playwright.async_api import Error as PlaywrightError
import fp_window_actions as actions


HIT_POINT = """(el, point) => {
  if (!el.isConnected || el.closest(':disabled,[aria-disabled=true],[hidden],[inert]')) return null;
  const r=el.getBoundingClientRect(), s=getComputedStyle(el);
  if (!r.width || !r.height || s.visibility!=='visible' || s.pointerEvents==='none') return null;
  const x=r.left+(point ? point.x : r.width/2), y=r.top+(point ? point.y : r.height/2);
  if (!Number.isFinite(x) || !Number.isFinite(y) || !el.contains(document.elementFromPoint(x,y))) return null;
  return {x,y};
}"""

# 同一游戏有时还嵌套同站 iframe，它和父帧共用 Chromium 输入目标。
PARENT_POINT = """(el, p) => {
  const r=el.getBoundingClientRect(), s=getComputedStyle(el);
  if (!el.offsetWidth || !el.offsetHeight || !r.width || !r.height) return null;
  for (let n=el; n; n=n.parentElement) {
    const transform=getComputedStyle(n).transform;
    if (transform==='none') continue;
    if (typeof DOMMatrixReadOnly!=='function') return null;
    const m=new DOMMatrixReadOnly(transform);
    if (!m.is2D || m.b || m.c || m.a<=0 || m.d<=0) return null;
  }
  const x=r.left+(el.clientLeft+parseFloat(s.paddingLeft)+p.x)*r.width/el.offsetWidth;
  const y=r.top+(el.clientTop+parseFloat(s.paddingTop)+p.y)*r.height/el.offsetHeight;
  return document.elementFromPoint(x,y)===el ? {x,y} : null;
}"""

# 保留原生输入。除了浏览器默认聚焦，PG 的按下处理还会同步调用 canvas.focus()。
# 有效期内若目标被弹窗遮挡，拦住这个坐标的事件，避免点到新出现的控件。
GUARD = """(el, p) => {
  if (!el.isConnected || !el.contains(document.elementFromPoint(p.x,p.y))) return null;
  const types=['pointerdown','mousedown','pointerup','mouseup','click'];
  let restoreFocus;
  const ownedEvents=new WeakSet();
  if (el instanceof HTMLCanvasElement) {
    const original=el.focus, previous=Object.getOwnPropertyDescriptor(el,'focus');
    function canvasFocus(...args) {
      if (this===el && ownedEvents.has(window.event)) return;
      return original.apply(this,args);
    }
    // 仅覆盖当前画布和本次输入。手动点击、键盘和游戏内其他元素仍按原本规则获得焦点。
    if (previous ? previous.configurable || previous.writable : Object.isExtensible(el)) {
      const descriptor=previous && !previous.configurable ? {value:canvasFocus}
        : {configurable:true,writable:true,value:canvasFocus};
      Object.defineProperty(el,'focus',descriptor);
      restoreFocus=()=>{
        if (el.focus!==canvasFocus) return;
        if (previous) Object.defineProperty(el,'focus',previous);
        else delete el.focus;
      };
    }
  }
  function guard(e) {
    // 同站内嵌页的 CSS 缩放及 Chromium 的坐标取整会让鼠标事件偏离小数落点。
    // DOM 控件以实际命中的节点为准，画布热点才需要按帧内坐标区分。
    if (!e.isTrusted || e.button!==0) return;
    if ((p.hotspot || !el.contains(e.target)) && (Math.abs(e.clientX-p.x)>2 || Math.abs(e.clientY-p.y)>2)) return;
    if (!el.contains(e.target)) { e.preventDefault(); e.stopImmediatePropagation(); }
    else {
      ownedEvents.add(e);
      if (e.type==='mousedown') e.preventDefault();
    }
  }
  function clear() {
    for (const type of types) window.removeEventListener(type,guard,true);
    if (restoreFocus) restoreFocus();
    clearTimeout(timer);
  }
  for (const type of types) window.addEventListener(type,guard,{capture:true,passive:false});
  const timer=setTimeout(clear,3000);
  return clear;
}"""


async def _input_target(frame, position):
    while frame.parent_frame:
        try:
            session = await frame.page.context.new_cdp_session(frame)
            return session, position
        except PlaywrightError as exc:
            if 'does not have a separate CDP session' not in str(exc):
                raise
        if frame.parent_frame == frame.page.main_frame:
            break
        host = await frame.frame_element()
        try:
            position = await host.evaluate(PARENT_POINT, position)
        finally:
            await host.dispose()
        if not position:
            break
        frame = frame.parent_frame
    return None, None


async def click_in_game(frame, element, point=None, before_press=None, hold_seconds=0):
    """仅向独立游戏帧发送输入。before_press 在实际按下前检查并登记本局。"""
    if not actions.available():
        return False
    local = await element.evaluate(HIT_POINT, point)
    if not local:
        return False
    session, position = await _input_target(frame, local)
    if session is None:
        return False
    try:
        guard = await element.evaluate_handle(GUARD, {**local,'hotspot':point is not None})
        try:
            if not await guard.evaluate("clear => typeof clear==='function'"):
                return False
            if before_press is not None:
                permitted = before_press()
                if inspect.isawaitable(permitted):
                    permitted = await permitted
                if not permitted:
                    return False
            if not actions.reserve():
                return False
            button = {**position, 'button':'left', 'clickCount':1}
            try:
                await session.send('Input.dispatchMouseEvent', {**button,'type':'mousePressed','buttons':1})
                if hold_seconds:
                    await asyncio.sleep(hold_seconds)
            finally:
                await session.send('Input.dispatchMouseEvent', {**button,'type':'mouseReleased','buttons':0})
            return True
        finally:
            with suppress(PlaywrightError):
                await guard.evaluate('clear => { if (clear) clear(); }')
                await guard.dispose()
    finally:
        with suppress(PlaywrightError):
            await session.detach()
