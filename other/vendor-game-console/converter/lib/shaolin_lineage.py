"""少林足球的独立建模批次须为所验原票之前的同族合法窗，并逐整局排除复制盘面。"""
import hashlib
import json
import sqlite3
from pathlib import Path

from ways_engine import CaptureGap


def allowed_ancestors(conn, game, current_window, expected_family=None):
    rows=conn.execute("""SELECT s.window_id,s.source_id,q.batch_id,q.family,q.phase,q.sequence
        FROM queue_slots s JOIN queue_items q ON q.batch_id=s.batch_id WHERE q.game_id=?""",(game,)).fetchall()
    slots={row[0]:row for row in rows}
    row=slots.get(current_window)
    if not row:
        raise CaptureGap("本次验收窗无法归到工作台本游戏的原票。")
    root=row[3] or row[2]
    if expected_family and root!=expected_family:
        raise CaptureGap("所选原件与正式作业要求的任务家族不符。")
    lineage=[]
    seen=set()
    while row:
        win,parent,ticket,family,phase,seq=row
        if win in seen or phase=="removed" or (family or ticket)!=root:
            raise CaptureGap("原窗位关系包含已撤回、重复或其他家族的任务。")
        lineage.append({"window":win,"task":ticket,"sequence":seq})
        seen.add(win)
        if ticket==root and parent is None:
            return root,lineage
        previous=slots.get(parent)
        # 另设额度时根票仍保留旧窗来源。仅确认边界存在，绝不纳入旧家族。
        if (ticket==root and family==ticket and previous and previous[5]<seq
                and (previous[3] or previous[2])!=root and previous[4]!='removed'):
            return root,lineage
        if not previous or previous[5]>=seq or ticket==root:
            break
        row=previous
    raise CaptureGap("同族原窗位的前序关系断开，不能将其纳入独立验证。")


def worklist_database(folder):
    """两种原件位置均使用所属工作台的固定账本。"""
    folder = Path(folder).resolve()
    if folder.is_file():
        folder = folder.parent
    base = folder.parent
    if base.name == 'Converted':
        base = base.parent
    if base.name != 'fp' or base.parent.name != 'game':
        return None
    return base.parent.parent / 'instance/worklist/worklist.sqlite'


def job_recordings(folder, game, job, expected_family=None):
    """在挑选验收盘面前限定原票。其他批次仍可按原有同版校验补静态资源。"""
    database = worklist_database(folder)
    if database is None or (not expected_family and not str(job).isdigit()):
        return None
    if not database.is_file():
        if expected_family:
            raise CaptureGap("缺少核验原票的工作台账。")
        return None
    conn = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        conn.execute("BEGIN")
        if str(job).isdigit():
            task = conn.execute("SELECT automatic,game_id FROM conversion_jobs WHERE id=?", (int(job),)).fetchone()
            if not task or task[1] != game:
                raise CaptureGap("未找到对应的本游戏正式转换作业。")
            scopes = conn.execute("SELECT scope FROM capture_verifications WHERE game_id=? AND job_id=?", (game,int(job))).fetchall()
            if len(scopes)>1 or (task[0] and not scopes):
                raise CaptureGap("无法唯一确定正式转换作业的任务家族。")
            if scopes and scopes[0][0] != 'manual':
                if expected_family and expected_family != scopes[0][0]:
                    raise CaptureGap("指定原票与正式作业不符。")
                expected_family = scopes[0][0]
        if not expected_family:
            return None
        pairs = set(conn.execute("""SELECT r.batch_id,s.window_id FROM queue_items q
            JOIN queue_slots s ON q.batch_id=s.batch_id
            JOIN spin_runs r ON r.window_id=s.window_id AND r.game_id=q.game_id
            WHERE q.game_id=? AND coalesce(q.family,q.batch_id)=? AND q.phase<>'removed'
              AND r.closed=1 AND r.archived=1 AND r.batch_id IS NOT NULL""", (game,expected_family)))
        if not pairs:
            raise CaptureGap("本任务家族没有已保存且归档的录制，不能改用其他任务的回合。")
        return pairs
    finally:
        conn.close()


def eligible_family(folder,game,window,job,expected_family=None):
    database = worklist_database(folder)
    if database is None:
        raise CaptureGap("独立来源需要工作台管理的 FP 归档及同套工作台的原窗票据。")
    if not database.is_file():
        raise CaptureGap("缺少可核对原窗关系的工作台账，无法使用第二份开发原件。")
    conn=sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)
    try:
        conn.execute("BEGIN")
        if str(job).isdigit():
            task=conn.execute("SELECT automatic,game_id FROM conversion_jobs WHERE id=?",(int(job),)).fetchone()
            if not task or task[1]!=game:
                raise CaptureGap("未找到对应的本游戏正式转换作业。")
            if task[0]:
                scopes=conn.execute("SELECT scope FROM capture_verifications WHERE game_id=? AND job_id=?",(game,int(job))).fetchall()
                if len(scopes)!=1 or expected_family and expected_family!=scopes[0][0]:
                    raise CaptureGap("该自动转换作业未唯一关联本游戏的任务家族。")
                expected_family=scopes[0][0]
        return allowed_ancestors(conn,game,window,expected_family)
    finally:
        conn.close()


def original_boards(steps,size=20):
    """在完整局边界分组。仅保留前后盘面与阶段，使局号、金额、下注档改写都无法隐藏复制。"""
    results=set()
    group=[]
    for s in steps:
        st,nst=s["st"],s["nst"]
        if bool(group)==(st==1) or group and group[-1][1]!=st:
            raise CaptureGap("待比对的原始盘面包含断开的回合。")
        rl=s.get("rl");orl=s.get("orl") or rl
        if not isinstance(rl,list) or len(rl)!=size or not isinstance(orl,list) or len(orl)!=size:
            raise CaptureGap("待比对的原版盘面长度不符。")
        group.append([st,nst,orl,rl])
        if nst==1:
            data=json.dumps(group,separators=(",",":")).encode("ascii")
            results.add(hashlib.sha256(data).hexdigest())
            group=[]
    if group or not results:
        raise CaptureGap("不能使用缺少起点或结算的原局证明独立留出。")
    return results


def compare_boards(primary, other,size=20):
    p,d=original_boards(primary,size),original_boards(other,size)
    if p & d:
        raise CaptureGap("开发与验收批内包含相同完整原局的盘面序列，即使局号或钱包不同也不能作为独立来源。")
    return {"primary_round_boards":len(p),"development_round_boards":len(d),"shared_round_boards":0}
