"""阿努比斯按原版分列建模，累计倍数只在本次有激活列时参与结算。"""
from ways_engine import require_sample
from fixed_summoning_lines import require

FAMILY = 'anubis-multiplier-ways'
GAPS = ['本地分列抽样，原版权重未知。免费再触发、封顶和上一倍率显示仍需原局核对。']


def matches(identity, wording):
    return identity == ('anubis-wrath', 'v2') and all(s in wording for s in (
        'Anubis Wrath', 'Multiplier Reel', '1024', '15 free spins', '3 more free spins', '10000'))


def build(steps, gameinfo, tables, split):
    pay = [t for t in tables if len(t)==11 and all(set(row)=={'3','4','5'} for row in t)]
    require(len(pay)==1, '阿努比斯需本版十一种符号的三至五轴赔付表')
    train = steps[:split]
    def strips(stage):
        return [[dict(reel=s['orl'][4*i:4*i+4], mult=s['ttmrl'][i])
                 for s in train if s['st']==stage] for i in range(5)]
    drops = [[n for s in train for n in (s.get('rns') or {}).get(str(i), [])] for i in range(5)]
    require_sample(any(s['st']==21 and s['nst']==1 for s in train)
                   and any(s['st']==22 and s['gm'] and s['tw'] for s in train)
                   and all(drops), '阿努比斯需五列补位、免费激活倍率结算和免费结束回包')
    return dict(schema=1, family=FAMILY, implementation='anubis_wrath', width=5, height=4,
                base_bet=20, coins=gameinfo['cs'], levels=gameinfo['ml'],
                flags={k:train[0][k] for k in ('pf','wk','wt')},
                win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')],
                paytable={str(i):row for i,row in enumerate(pay[0],2)},
                paid=strips(1), free=strips(21), drops=drops, gaps=GAPS)


def compile_family(steps, gameinfo, tables, wording, split):
    from emitter import audit_native_steps
    model = build(steps, gameinfo, tables, split)
    return model, audit_native_steps(model, steps, split)
