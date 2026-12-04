"""从象财神原版规则与本款盘面建立 243 路收集 Wild 的试玩模型。"""
from fixed_summoning_lines import require
from original_payout_audit import symbol_table
from ways_engine import require_sample

FAMILY = 'ganesha-243-wild-meter'
GAPS = ['卷轴分布来自本款建模样本，原厂概率及 RTP 未核实。免费局额外派彩展示字段按实录投注比例换算，其他投注档的表现需要原版实录核对。']


def matches(identity, wording):
    return identity == ('ganesha-gold', 'v4') and all(text in wording for text in
        ('243 ways (fixed)', '12, 15 or 20 free spins', 'If 3 Wild symbols have been collected',
         'maximum multiplier value achievable is x20', 'Wild symbol appears on reels 2, 3 and 4 only'))


def compile_family(steps, gameinfo, tables, wording, split):
    from emitter import audit_native_steps
    training = steps[:split]
    require(gameinfo.get('mxl') == 30, '象财神的原版基础注数改变')
    require_sample(any(s['st'] == 2 and s['nst'] == 1 for s in training),
                   '请在一次完整免费奖励结束后继续普通局，保留独立的有奖和零奖留出段。')
    coins = gameinfo['cs']
    flags = {key: training[0][key] for key in ('pf', 'wt', 'wk')}
    require(all(all(s.get(k) == v for k,v in flags.items()) for s in steps), '象财神出现另一种结算模式')
    model = dict(schema=1, family=FAMILY, implementation='ganesha_gold', width=5, height=3, base_bet=30,
                 coins=coins, levels=gameinfo['ml'], flags=flags, paytable=symbol_table(tables, range(2,10)),
                 win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')])
    for phase, state in (('paid_reels', 1), ('free_reels', 2)):
        boards = [s['rl'] for s in training if s['st'] == state]
        model[phase] = [[board[c:c+3] for board in boards] for c in range(0,15,3)]
    audit = audit_native_steps(model,steps,split)
    return model, audit
