"""仅对当前已付费回合中能够核实的免费／奖励续步发送原生输入。"""
from contextlib import AsyncExitStack
import re

from fp_frame_input import click_in_game


REWARD_CONTROL = r"""() => {
  const visible=e=>{
    const r=e.getBoundingClientRect();
    if(r.width<=1 || r.height<=1 || e.closest('[hidden],[inert],[aria-hidden=true]'))return false;
    for(let n=e;n;n=n.parentElement){
      const s=getComputedStyle(n);
      if(s.display==='none' || s.visibility!=='visible' || Number(s.opacity)<.02)return false;
    }
    return true;
  };
  const dialogs=Array.from(document.querySelectorAll(
    'dialog[open],[role=dialog],[aria-modal=true],.modal,.popup,.free-spins-popup,.bonus-popup,.bonus-dialog'
  )).filter(visible);
  if(!dialogs.length)return {blocked:false};
  if(dialogs.length!==1)return {blocked:true};
  const box=dialogs[0], text=box.innerText.trim();
  const sensitive=/\b(buy|purchas\w*|bet|bets|wager\w*|double|gambl\w*|stake|price|cost|subscribe|deposit|withdraw|exchange|terms|choose|select|cash\s*out)\b|购买|購買|加注|下注|投注|押注|翻倍|充值|兑换|兌換|条款|條款|价格|價格|选择|選擇/i;
  const earned=/\b(?:won|awarded|earned|triggered|collected)\b.{0,35}\b(?:free spins?|bonus (?:round|game|wins?)|respins?)\b|\b(?:free spins?|bonus (?:round|game)|respins?)\b.{0,40}\b(?:remaining|awarded|won|earned|completed?|finished|triggered|total win)\b|\b(?:\d+\s+)?(?:free spins?|respins?)\s+(?:left|remaining)\b|(?:获得|獲得|已赢得|已贏得|触发|觸發|剩余|剩餘).{0,14}(?:免费旋转|免費旋轉|免费游戏|免費遊戲|奖励回合|獎勵回合|重转|重轉)|(?:免费旋转|免費旋轉|免费游戏|免費遊戲|奖励回合|獎勵回合|重转|重轉).{0,16}(?:结束|結束|完成|剩余|剩餘|总奖金|總獎金)/i;
  if(!earned.test(text.replace(/\s+/g,' ')) || sensitive.test(text) || box.querySelector('form'))return {blocked:true};
  const buttons=Array.from(box.querySelectorAll('button,[role=button],input,a[href],select,textarea,[onclick],[tabindex]'))
    .filter(e=>visible(e) && !e.disabled && e.getAttribute('aria-disabled')!=='true');
  const actions=/^(?:continue(?: (?:free spins?|bonus (?:round|game)|respins?))?|start free spins?|collect(?: (?:winnings|win|reward|bonus win))?|继续(?:免费旋转|免费游戏|奖励回合)?|繼續(?:免費旋轉|免費遊戲|獎勵回合)?|领取(?:奖金|獎金|奖励)?|領取(?:獎金|獎勵)?)$/i;
  const dismiss=/^(?:close|back|dismiss|关闭|關閉|返回|×|✕)$/i;
  const hits=[];
  for(const b of buttons){
    const names=[b.innerText,b.getAttribute('aria-label'),b.getAttribute('title'),b.tagName==='INPUT'?b.value:'']
      .map(v=>(v||'').trim()).filter(Boolean);
    if(!names.length || names.some(v=>sensitive.test(v)))return {blocked:true};
    if(names.every(v=>dismiss.test(v)))continue;
    if(!names.every(v=>actions.test(v)) || !b.matches('button,[role=button],input[type=button]') ||
       b.closest('a[href],form'))return {blocked:true};
    const r=b.getBoundingClientRect();
    if(!b.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)))return {blocked:true};
    hits.push(b);
  }
  return {blocked:true,element:hits.length===1?hits[0]:null,documentTime:performance.timeOrigin};
}"""


def step_key(protocol):
    if protocol.get('roundOpen') is not True or protocol.get('checking') or protocol.get('blocked'):
        return None
    entry, step, body = (protocol.get(k) for k in ('entryRow','openStepSha256','openResponseSha256'))
    if type(entry) is int and entry>0 and all(isinstance(v,str) and re.fullmatch(r'[0-9a-f]{64}',v) for v in (step,body)):
        return entry,step,body
    return None


async def continue_reward(driver, card, state, protocol, *, tracked=None):
    if tracked:
        frame,traffic,step=tracked
        key=(card.get('token'),(step.route,step.parent,step.sid),step.body)
    else:
        key=step_key(protocol)
    if not key or not card.get('token') or not card.get('batch'):
        return False
    dedup = (card['batch'],key[1])
    async with AsyncExitStack() as stack:
        candidate = None
        for frame in ([tracked[0]] if tracked else await driver.game_frames(card)):
            probe = await frame.evaluate_handle(REWARD_CONTROL)
            stack.push_async_callback(probe.dispose)
            if not await probe.evaluate('v=>v.blocked'):
                continue
            target = await probe.get_property('element')
            stack.push_async_callback(target.dispose)
            button = target.as_element()
            traffic = driver.pg_traffic.get(frame)
            if not button or not traffic or (not tracked and traffic.response_sha!=key[2]) or candidate:
                return 'blocked'
            candidate = frame,button,traffic,await probe.evaluate('v=>v.documentTime')
        if not candidate:
            return None
        frame,button,traffic,document = candidate
        if dedup in state.reward_inputs:
            return 'waiting'
        async with driver.input_lock(frame):
            async def reserve():
                if not await driver.current(card):
                    return False
                run = await driver.call(card,'read',batch=card['batch'])
                if run['phase'] not in ('ready','awaiting') or (not tracked and step_key(run.get('conditions',{}).get('activeProtocol') or {})!=key):
                    return False
                refreshed = await frame.evaluate_handle(REWARD_CONTROL)
                try:
                    same = await refreshed.evaluate('(v,old)=>v.element===old',button)
                    if not same or await refreshed.evaluate('v=>v.documentTime')!=document:
                        return False
                finally:
                    await refreshed.dispose()
                current=(traffic is tracked[1] and traffic.bonus==tracked[2] and
                         not (traffic.pending or traffic.initializing or traffic.bonus_pending)) if tracked else traffic.response_sha==key[2]
                if driver.pg_traffic.get(frame) is not traffic or not current or dedup in state.reward_inputs:
                    return False
                # 保留到该录制窗口结束。即使输入派发结果未知，也不重发同一步骤。
                state.reward_inputs.add(dedup)
                return True
            return 'clicked' if await click_in_game(frame,button,before_press=reserve) else 'blocked'
