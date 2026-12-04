"""假面嘉年华只取开发段的卷轴，用原版五轴移位和赔付表生成新回合。"""
from original_payout_audit import symbol_table
from symbol_ways import require
from ways_engine import require_sample


FAMILY = 'mask-shifting-ways'
GAPS = ['卷轴来自本款开发段，厂商权重与 RTP 未核实。前三轴纯 Wild 路数的优先计奖和封顶结算仍待原包。']


def matches(identity, wording):
    clues = ('Mask Carnival', '5-reel 4-row', '20 base bet', '1024', 'all reels are shifted to the right',
             'extra reel is added to the left', 'increases by 1', 'increases by 2', '10 free spins',
             'trigger 2 more free spins', '1 free spin is awarded for each +1 symbol')
    return identity == ('mask-carnival','v2') and all(clue in wording for clue in clues)


def build_model(steps, gameinfo, tables):
    require(gameinfo['mxl'] == 20, '假面嘉年华基础投注与原版不符')
    require_sample(steps and steps[0]['st']==1 and steps[-1]['nst']==1, '假面嘉年华需要完整付费局建模')
    reels = [[[] for _ in range(5)] for _ in range(2)]
    left_reels = [[],[]]
    previous = None
    for step in steps:
        board = step['orl']
        stage = step['st']
        require(stage in (1,4,21,22) and len(board)==20 and all(type(v) is int and 0<=v<=10 for v in board),
                '假面嘉年华原始盘面尺寸、符号或阶段有变')
        require(not previous or previous['nst']==stage, '假面嘉年华训练段的相邻原局阶段断开')
        require(step['rl']==board, '假面嘉年华原始盘面与结算盘面发生尚未核实的变换')
        free = int(stage>=21)
        if stage in (4,22):
            require(previous and board[4:]==previous['rl'][:16],
                    '假面嘉年华右移后的四轴与前一步不符')
            left_reels[free].append(board[:4])
        else:
            for col,pool in enumerate(reels[free]):
                pool.append(board[col*4:col*4+4])
        previous = step
    for mode in range(2):
        require_sample(all(reels[mode]) and left_reels[mode], '请保存普通局和免费局的开局及中奖后左轴补入')
    require_sample(any(s['st']>=21 and s['nst']==1 for s in steps) and
                   any((s.get('fs') or {}).get('nosa',0)>0 for s in steps),
                   '请保存本款免费玩法的 +1 加局和最终结清')
    table = symbol_table(tables,(0,*range(2,11)))
    return dict(schema=1,family=FAMILY,implementation='mask_carnival',width=5,height=4,base_bet=20,
                paytable={k:v for k,v in table.items() if k!=0}, wild_paytable=table[0],
                coins=gameinfo['cs'],levels=gameinfo['ml'],
                win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')],
                flags={k:steps[0][k] for k in ('wid','wt','wk','pf')},reels=reels,left_reels=left_reels)


def compile_family(steps, gameinfo, tables, wording, split):
    from emitter import audit_native_steps
    require_sample(0<split<len(steps) and steps[split]['st']==1,
                   '请按本款完整付费局划分开发段和独立留出段')
    model = build_model(steps[:split],gameinfo,tables)
    return model,audit_native_steps(model,steps,split)
