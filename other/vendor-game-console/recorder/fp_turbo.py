"""只通过原游戏已显示的加速开关或旋转设置切换速度。"""
from contextlib import AsyncExitStack

from fp_frame_input import click_in_game
from game_probe import PROBE, PROBE_ARGS


# 老版 PG 在 Spin Options 内并列显示 Normal 和 Turbo，同时还有开启自动旋转的独立按钮。
SPEED_PANEL = """() => {
  const visible=e=>e && e.getClientRects().length && getComputedStyle(e).visibility==='visible';
  const title=e=>(e.getAttribute('aria-label') || e.innerText || e.value || '').trim();
  const speed=/^(?:turbo|turbo spin|极速|加速|極速)$/i;
  const normal=/^(?:normal|普通|正常)$/i;
  const close=/^(?:close|done|back|关闭|關閉|完成|返回|×|✕)$/i;
  const nodes=Array.from(document.querySelectorAll('button,[role=button],[role=radio],label,input[type=radio],a[aria-label]')).filter(visible);
  const controls=nodes.filter(e=>speed.test(title(e)));
  for(const option of controls){
    for(let box=option.parentElement;box && box!==document.body;box=box.parentElement){
      const local=nodes.filter(e=>box.contains(e));
      if(!/(?:spin speed|旋转速度|旋轉速度)/i.test(box.innerText) || !local.some(e=>normal.test(title(e))))continue;
      const exits=local.filter(e=>close.test(title(e)) || /^(?:close-button|dismiss-button)$/.test(e.id));
      if(exits.length!==1)continue;
      const selected=e=>e.checked===true || e.getAttribute('aria-checked')==='true' ||
        e.getAttribute('aria-pressed')==='true' || !!e.querySelector('input:checked') ||
        e.classList.contains('selected') || e.classList.contains('active');
      return {found:true,option,close:exits[0],on:selected(option)};
    }
  }
  return {found:false};
}"""


async def click_control(frame, control, before_press):
    async with AsyncExitStack() as stack:
        hit = await frame.evaluate_handle(PROBE,{**PROBE_ARGS,'want':control,'requirePlayable':True})
        stack.push_async_callback(hit.dispose)
        if not await hit.evaluate('v=>!!v'):
            return False
        handle = await hit.get_property('element')
        stack.push_async_callback(handle.dispose)
        async def needed():
            state=await frame.evaluate(PROBE,PROBE_ARGS)
            if speed_state(state) is True or control=='turbo' and speed_state(state) is not False:
                return False
            query={**PROBE_ARGS,'want':control,'requirePlayable':True}
            current=await frame.evaluate_handle(PROBE,query)
            try:
                if not await hit.evaluate('''(a,b)=>!!b && a.element===b.element &&
                    (!a.point && !b.point || a.point && b.point && Math.hypot(a.point.x-b.point.x,a.point.y-b.point.y)<.5)''',current):
                    return False
                return before_press()
            finally:
                await current.dispose()
        return await click_in_game(frame,handle.as_element(),await hit.evaluate('v=>v.point'),needed)


def speed_state(snapshot):
    control=snapshot['controls'].get('turbo') or {}
    if isinstance(control.get('state'),bool):
        return control['state']
    if bool(snapshot.get('turboOn'))!=bool(snapshot.get('turboOff')):
        return bool(snapshot.get('turboOn'))
    return None


class TurboSetup:
    def __init__(self, frame, document, now):
        self.frame, self.document = frame, document
        self.after = now + 1.25
        self.clicked = 0
        self.settings = False
        self.picked = False
        self.closing = False
        self.label = ''

    async def prepare(self, snapshot, now, lock):
        if self.label:
            return True
        control = snapshot['controls'].get('turbo')
        speed=speed_state(snapshot)
        if speed is True:
            self.label = 'Turbo 已开启'
            return True
        if control and control['enabled'] and speed is False:
            if self.clicked == 0 or self.clicked == 1 and now >= self.after:
                def record():
                    self.clicked += 1
                    self.after = now + 1.8
                    return True
                async with lock:
                    if not await click_control(self.frame,'turbo',record) and not self.clicked and now >= self.after:
                        self.label = 'Turbo 未确认'
                return False
            if now >= self.after:
                self.label = 'Turbo 未确认'
            return bool(self.label)
        if now < self.after:
            return False
        if not self.clicked and snapshot['controls'].get('speedOptions',{}).get('enabled'):
            def opened():
                self.settings = True
                self.after = now + 3
                return True
            async with lock:
                if await click_control(self.frame,'speedOptions',opened):
                    return False
        self.label = 'Turbo 未确认' if self.clicked or control else '普通速度（未识别 Turbo）'
        return True

    async def handle_settings(self, now, lock):
        async with lock, AsyncExitStack() as stack:
            panel = await self.frame.evaluate_handle(SPEED_PANEL)
            stack.push_async_callback(panel.dispose)
            if not await panel.evaluate('p=>p.found'):
                if self.closing or now >= self.after:
                    self.settings = False
                    if not self.label:
                        self.label = 'Turbo 未确认'
                return
            on = await panel.evaluate('p=>p.on')
            if not on and self.picked and now < self.after:
                return
            action = 'close' if on or self.picked else 'option'
            target = await panel.get_property(action)
            stack.push_async_callback(target.dispose)
            async def record():
                fresh=await self.frame.evaluate_handle(SPEED_PANEL)
                try:
                    if not await panel.evaluate('(p,q)=>q.found && p.option===q.option && p.close===q.close && p.on===q.on',fresh):
                        return False
                finally:
                    await fresh.dispose()
                self.after = now + 1.8
                if action == 'option':
                    self.picked = True
                else:
                    self.closing = True
                    self.label = 'Turbo 已开启' if on else 'Turbo 未确认'
                return True
            if not self.closing or now >= self.after:
                await click_in_game(self.frame,target.as_element(),before_press=record)
