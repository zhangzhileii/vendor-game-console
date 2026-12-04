"""新国粹按上一盘验算下一盘。范围限定同版顶轴、组合框与免费旗标。"""
from symbol_ways import require


def positions(groups):
    return {p for cells in (groups or {}).values() for p in cells}


def stop_boards(step):
    """蓝旗先加 Wild，再按入场盘计奖；旗标及金框消失属于停盘后的画面。"""
    board, top = list(step['orl']), list(step['torl'])
    require(len(board)==30 and len(top)==4, '新国粹缺少六列五行主盘或四格顶轴')
    mode = step.get('ft')
    require(mode in (0,3,4,5,6,8), '新国粹旗标模式尚未核对')
    if mode in (3,4):
        require(not any(9<=v<=12 for v in board+top), '新国粹红旗盘中出现了扑克牌')
    blue = (step.get('oguf') or {}).get('rwp') or {}
    if step['st'] in (1,21) and mode in (5,6):
        require(set(blue)<={'0','1'} and 3<=sum(map(len,blue.values()))<=5, '新国粹蓝旗须加入三到五枚 Wild')
    else:
        require(not blue, '新国粹在蓝旗启动以外的阶段加入了 Wild')
    grouped = positions(step.get('esb'))
    for key, reel in [('0',top),('1',board)]:
        marks = blue.get(key,[])
        require(len(marks)==len(set(marks)), '新国粹蓝旗重复标记同一格')
        for i in marks:
            require(type(i) is int and 0<=i<len(reel) and reel[i]>=2 and
                    (key=='0' or (5<=i<25 and i not in grouped)), '新国粹蓝旗 Wild 替换位置无原件支持')
            reel[i]=0
    return board,top


def check_display(step, board, top, winning, top_winning):
    after, upper = board[:], top[:]
    groups = step.get('esb') or {}
    frames = step.get('ebb') or {}
    require(set(groups)==set(frames), '新国粹组合图案与原框编号不符')
    if step['st'] in (21,22):
        free=step.get('fs')
        require(isinstance(free,dict),'新国粹免费停盘缺少旗标记录')
        for reel, shown, key in [(after,step['rl'],'sp'),(upper,step['trl'],'tsp')]:
            fresh=[i for i,v in enumerate(reel) if v==1]
            require(fresh==(free.get(key) or []),'新国粹新增旗位置与本步原始 Scatter 不符')
            for i in fresh:
                require(shown[i] in (13,14),'新国粹免费 Scatter 未转换为红旗或蓝旗')
                reel[i]=shown[i]
    hit = positions(winning)
    kept, remaining = {}, {}
    remove = set(hit)
    for key,cells in groups.items():
        frame = dict(frames[key])
        require(2<=len(cells)<=4 and 1<=cells[0]//5<=4 and
                (frame['bt'],frame['ls']) in ((1,1),(1,2),(2,1)) and
                (frame['fp'],frame['lp'])==(cells[0],cells[-1]) and
                len({after[p] for p in cells})==1,'新国粹组合框的格数、图案或等级不符')
        if hit.intersection(cells):
            require(set(cells)<=hit,'新国粹组合图案只命中部分绘制格')
            if frame['bt']!=1: continue
            remove.difference_update(cells)
            frame['ls']-=1
            if frame['ls']==0:
                for i in cells:after[i]=0
                continue
        kept[key]=cells
        remaining[key]=frame
    require(kept==(step.get('es') or {}) and remaining==(step.get('eb') or {}),'新国粹中奖后组合框的保留、升级或解体不符')
    require(after==step['rl'] and upper==step['trl'],'新国粹显示停盘与旗标及金框变化不符')
    require(remove==set(step.get('ptbr') or []) and positions(top_winning)==set(step.get('tptbr') or []),
            '新国粹主盘或顶轴将要移除的中奖位置不符')


def verify_fall(previous, step):
    rs=step.get('rs')
    require(previous and previous['nst']==step['st'] and step.get('_same_parent', previous.get('psid')==step.get('psid')),
            '新国粹掉落缺少本局实际中奖的上一盘')
    require(isinstance(rs,dict) and set(rs)=={'esst','espt','bweb','rns','trns'}
            and len(rs['rns'])==6,'新国粹掉落原件缺少六列补位或变框记录')
    board=list(previous['rl'])
    removed=set(previous.get('ptbr') or [])
    top_removed=set(previous.get('tptbr') or [])
    hit=positions(previous.get('wp'))
    changes,moves,destroyed={}, {}, {}
    for k,cells in (previous.get('esb') or {}).items():
        frame=previous['ebb'][k]
        if frame['bt']!=1 or not hit.intersection(cells):continue
        old=previous['orl'][cells[0]]
        event=rs['esst'].get(k) or {}
        symbol=event.get('ns')
        require(type(symbol) is int and (symbol==0 if frame['ls']==1 else
                2<=symbol<=(8 if step['ft'] in (3,4) else 12)),'新国粹缺少银框随机换符或金框转 Wild 的原始值')
        changes[k]={'os':old,'ns':symbol}
        if symbol==0:destroyed[k]=dict(frame,ls=0)
        for pos in cells:board[pos]=symbol
    groups,frames={}, {}
    for k,cells in (previous.get('es') or {}).items():
        offset=sum(p>cells[-1] and p//5==cells[0]//5 for p in removed)
        moved=[p+offset for p in cells]
        if offset:moves[k]={'op':cells,'np':moved}
        groups[k]=moved
        frames[k]=dict(previous['eb'][k],fp=moved[0],lp=moved[-1])
    require(groups==(step.get('esb') or {}) and frames==(step.get('ebb') or {}) and
            changes==rs['esst'] and moves==rs['espt'] and destroyed==rs['bweb'],'新国粹掉落的组合框移动、变色或解体记录不符')
    for n,incoming in enumerate(rs['rns']):
        kept=[board[p]for p in range(n*5,n*5+5) if p not in removed]
        require(isinstance(incoming,list) and incoming+kept==step['orl'][n*5:n*5+5],'新国粹主轴补位无法还原下一盘')
    top=[v for i,v in enumerate(previous['trl']) if i not in top_removed]
    require(isinstance(rs['trns'],list) and top+rs['trns']==step['torl'],'新国粹顶轴去除赢家并左移后无法还原下一盘')


DUAL_FLAG_TARGET='请定向保留同一免费停盘同时新收集红蓝两色的原包（fs.sp/tsp、fs.sfr），以及消耗完队首旧旗、按顺序启动这两面新旗的两次免费入场（st=21、ft）。'


def observed_dual_flags(steps):
    """同一步新增两色且随后两色确实按队列启动，才算取得这段证据。"""
    for index,step in enumerate(steps):
        if step['st'] not in (21,22):continue
        free=step.get('fs') or {}
        groups=step.get('es') or {}
        nonheads={p for cells in groups.values() for p in cells[1:]}
        colors=[step['rl'][p] for p in free.get('sp') or [] if p not in nonheads]
        colors.extend(step['trl'][p] for p in free.get('tsp') or [])
        if set(colors)!={13,14}:continue
        queue=free.get('sfr') or []
        tail=queue[-len(colors):]
        if (tail.count(4),tail.count(6))!=(colors.count(13),colors.count(14)):continue
        pos=0
        prior=step
        for s in steps[index+1:]:
            if prior.get('nst')!=s['st'] or s['st'] not in (21,22) or not s.get('_same_parent',s.get('psid')==step.get('psid')):break
            prior=s
            if s['st']==21:
                if pos==len(queue) or s.get('ft')!=queue[pos]:break
                pos+=1
                if pos==len(queue):return True
    return False
