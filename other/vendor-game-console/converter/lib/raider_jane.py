"""从本款原版开发段提取卷轴与补位符号，金额和状态由独立规则计算。"""
from original_payout_audit import symbol_table
from ways_engine import require_sample
from symbol_ways import require

FAMILY = 'raider-sticky-wild-ways'
HEIGHTS = (3, 4, 4, 4, 4, 3)
GAPS = ['卷轴分布仅来自开发段。原厂权重、RTP 和免费再触发的追加次数尚待原站样本核实。']


def matches(identity, wording):
    return identity == ('raider-janes-crypt-of-fortune','v2') and all(s in wording for s in
        ('Sticky Wild Symbols', '2304', 'start with the value of 3', 'increase the win multiplier by 1',
         'with 10 free spins', 'trigger 2 more free spins'))


def compile_family(steps, gameinfo, tables, wording, split):
    from emitter import audit_native_steps
    require(gameinfo['mxl'] == 20, '丽影奇兵的基础投注与原版不符')
    training = steps[:split]
    require_sample(any(s['st'] >= 21 and s['nst'] == 1 for s in training),
                   '需要保留一段结清的完整免费局及其后的独立验收局。')
    offsets = (0, 3, 7, 11, 15, 19)
    model = dict(schema=1, family=FAMILY, implementation='raider_jane', width=6, height=4,
                 coins=gameinfo['cs'], levels=gameinfo['ml'], base_bet=20,
                 flags={k:training[0][k] for k in ('wid','wt','wk','pf')},
                 paytable=symbol_table(tables, range(2,14)),
                 win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')])
    for phase, key in ((1,'paid_reels'),(21,'free_reels')):
        model[key] = [[s['orl'][offset:offset+h] for s in training if s['st'] == phase]
                      for offset,h in zip(offsets, HEIGHTS)]
    for phase,key in ((4,'paid_refill'),(22,'free_refill')):
        model[key] = [[icon for s in training if s['st']==phase for icon in s['rns'][i]]
                      for i in range(6)]
    return model, audit_native_steps(model, steps, split)
