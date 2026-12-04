"""只处理当前录制窗明确给出的重新加载选项。保留原票和所有对账状态。"""
import asyncio
import json
import logging
import time
from pathlib import Path

from fp_frame_input import click_in_game
import fp_window_actions as actions

FIND = Path(__file__).with_suffix('.js').read_text(encoding='utf8')
SAME = """old => {
  const next = (""" + FIND + """)();
  return !!next && next.element===old.element && next.box===old.box &&
    next.button===old.button && next.kind===old.kind &&
    JSON.stringify(next.point)===JSON.stringify(old.point);
}"""
CLICK = 'old=>{if (!('+SAME+')(old)) return false; old.element.click(); return true}'
LOG = Path(__file__).resolve().parents[1]/'instance/worklist/弹窗恢复.jsonl'


def record(card, kind, attempt, run, outcome):
    # 只记本窗定位信息，不保存入口参数、账户或弹窗中的交易信息。
    row = dict(time=time.time(), window=card['id'], batch=card['batch'], game=card.get('gameId'),
               button=kind, attempt=attempt, outcome=outcome, confirmed=run['confirmed'], pending=bool(run.get('pendingAttempt')))
    try:
        LOG.parent.mkdir(parents=True,exist_ok=True)
        with LOG.open('a', encoding='utf8') as f:
            f.write(json.dumps(row,ensure_ascii=False)+'\n')
    except OSError as exc:
        logging.warning('弹窗恢复记录写入失败 %s',type(exc).__name__)


def observe_progress(driver,card,run):
    last=driver.prompt_checks.get(card['id'])
    if not last:
        return
    batch,confirmed,kind,attempt=last
    if batch!=card.get('batch'):
        driver.prompt_checks.pop(card['id'],None)
    elif run['confirmed']>confirmed:
        driver.prompt_checks.pop(card['id'],None)
        record(card,kind,attempt,run,f'同窗确认数从 {confirmed} 增长，仍按原流程核对钱包')


async def recover_prompt(frame, driver, identity, history, current_identity):
    wid = identity['windowId']
    active = driver.windows.get(wid)
    if not active:
        return False
    card = active[0]
    if (not card.get('batch') or card.get('token')!=identity['frameToken']
            or card.get('gameId')!=identity['gameId']):
        return False
    clock = asyncio.get_running_loop().time
    traffic = driver.pg_traffic.get(frame)
    # 正常连续转动时省去第二遍场景遍历。最后一个回包后最多再等四秒。
    if frame not in driver.recovery_dialogs and traffic and traffic.response_at and clock()-traffic.response_at<4:
        return False
    candidate = await frame.evaluate_handle(FIND)
    try:
        info = await candidate.evaluate('p=>p && ({kind:p.kind,point:p.point})')
        if not info:
            driver.recovery_dialogs.pop(frame,None)
            return False
        # 隐藏的旧 iframe 内部仍能读到可见按钮。只要求宿主有布局，允许整张卡片在屏幕外。
        host_frame=frame
        while host_frame.parent_frame:
            host=await host_frame.frame_element()
            try:
                if not await host.is_visible():
                    driver.recovery_dialogs.pop(frame,None)
                    return False
            finally:
                await host.dispose()
            host_frame=host_frame.parent_frame
        def block(label):
            driver.recovery_dialogs[frame]=(wid,card['token'],card['batch'],clock()+7,info['kind']+' · '+label)
        block('正在核对本窗进度')
        if not actions.available() or not await driver.current(card):
            return True
        run = await driver.call(card,'read',batch=card['batch'])
        if run['phase'] in ('saving','completed','closed') or not run.get('target'):
            return True
        now = clock()
        progress = (card['batch'],run['confirmed'])
        state = history.get(wid)
        if not state or state['progress']!=progress:
            state = history[wid] = dict(progress=progress,attempts=0,next=0,seen=None)
        # 同窗换导航不能清空退避。若仍在收到新步骤，重新开始等待。
        def protocol_stamp(value):
            protocol=(value.get('conditions') or {}).get('activeProtocol') or {}
            return (protocol.get('lastSpinRow'),protocol.get('lastResponseSha256'),
                    protocol.get('rewardActivity'),protocol.get('roundOpen'))
        seen = (card['token'],info['kind'],getattr(traffic,'spins',0),getattr(traffic,'response_sha',''),
                protocol_stamp(run),run.get('pendingAttempt'))
        if state['seen']!=seen:
            state.update(seen=seen,since=now)
        uncertain = run.get('pendingAttempt') or protocol_stamp(run)[-1] or (traffic and (traffic.pending or traffic.round_open or traffic.bonus_pending))
        delay=max(state['next']-now,state['since']+20-now if uncertain else 0)
        if delay>0:
            block(('保留待核对回合，' if uncertain else '')+f'{int(delay)+1} 秒后再检查')
            return True
        async def still_current():
            if not await driver.current(card):
                return False
            live = await current_identity()
            if not live or any(live[k]!=identity[k] for k in ('windowId','frameToken','gameId')):
                return False
            latest_run=await driver.call(card,'read',batch=card['batch'])
            if any(latest_run.get(k)!=run.get(k) for k in ('phase','target','confirmed','pendingAttempt')):
                return False
            latest = driver.pg_traffic.get(frame)
            if protocol_stamp(latest_run)!=seen[4] or latest is not traffic or (latest and (latest.spins,latest.response_sha)!=seen[2:4]):
                return False
            return await driver.current(card) and await candidate.evaluate(SAME)

        async with driver.input_lock(frame):
            handle = await candidate.get_property('element')
            try:
                dispatched=False
                async def prepare():
                    nonlocal dispatched
                    if not await still_current():
                        return False
                    dispatched=True
                    state['attempts']+=1
                    state['next']=clock()+(30,90,300,900)[min(state['attempts']-1,3)]
                    block('等待重新加载和回合核对')
                    return True
                result='导航变化或点击未确认'
                try:
                    if info['point'] is None and state['attempts']%2==0:
                        if not await prepare() or not actions.reserve():
                            return True
                        clicked=await candidate.evaluate(CLICK)
                    else:
                        # 有些网页只监听按下和抬起。再次出现同一弹窗时改用本帧鼠标输入。
                        clicked=await click_in_game(frame,handle.as_element(),info['point'],before_press=prepare)
                        if not clicked and not dispatched and info['point'] is None and await prepare() and actions.reserve():
                            clicked=await candidate.evaluate(CLICK)
                        if not clicked and not dispatched and info['point'] is not None:
                            state['next']=clock()+30
                            if not state.get('reported'):
                                await driver.call(card,'report_issue',batch=card['batch'],code='recorder_stalled',
                                    detail='发现重新加载弹窗，无法在原游戏帧确认画布按钮位置或输入目标。保留现场，不按固定坐标点击。')
                                state['reported']=True
                    if clicked:
                        result='已点击，待核实重新入场'
                finally:
                    if dispatched:
                        driver.prompt_checks[wid]=(*progress,info['kind'],state['attempts'])
                        record(card,info['kind'],state['attempts'],run,result)
                        if state['attempts']==3:
                            await driver.call(card,'report_issue',batch=card['batch'],code='recorder_stalled',
                                detail=f"同窗已尝试 {info['kind']} 三次，确认次数仍为 {run['confirmed']}。请核对入场、最新回包和未结钱包。")
            finally:
                await handle.dispose()
        return True
    finally:
        await candidate.dispose()
