"""火树赢花按本版三行可见区计奖，顶部备用格只参加补位。"""
from ways_engine import require_sample
from fixed_summoning_lines import require

FAMILY='fireworks-stacked-ways'
GAPS=['按本款样本分列抽取卷轴与 Wild 长度，原版权重未知。免费再触发和极限派彩尚待原局核对。']


def matches(identity,wording):
    return identity==('wild-fireworks','v2') and all(s in wording for s in (
        'Stacked Wild symbol','243 Ways','10 free spins','2 more free spins','nudged in fully','multiplied by x2'))


def training_columns(train):
    def strips(stage):
        # 含上一步黏格的列由状态继承，不能当作新抽中的堆叠。
        return [[dict(reel=s['orl'][4*i:4*i+4],length=s['baf']['wa'][i])
                 for s in train if s['st']==stage and (not s['baf']['wa'][i] or s['baf']['ewc'][i])]
                for i in range(5)]
    drops=[[[*s['rns'][i]] for s in train if s.get('rns') and s['rns'][i] and 0 not in s['rns'][i]] for i in range(5)]
    paid,free=strips(1),strips(21)
    return paid,free,drops


def training_gaps(train):
    gaps=[]
    if not any(s['st']==21 and s['orl']!=s['rl'] for s in train):
        gaps.append('火树赢花还需免费起转时半列 Wild 补齐的原局')
    if not any(s['st']==22 and s['baf']['wa']!=[0]*5 for s in train):
        gaps.append('还需免费中奖后堆叠 Wild 消除补位')
    if not any(s['st'] in (21,22) and s['nst']==1 for s in train):
        gaps.append('还需免费结束回到普通局')
    for label,cols in zip(('普通起转','免费起转','普通补位'),training_columns(train)):
        missing=[str(i+1) for i,col in enumerate(cols) if not col]
        if missing:
            gaps.append('火树赢花还缺第'+'、'.join(missing)+'列'+label+'样本')
    return gaps


def build(steps,gameinfo,tables,split):
    train=steps[:split]
    gaps=training_gaps(train)
    require_sample(not gaps,'。'.join(gaps))
    pay=[t for t in tables if len(t)==9 and all(set(row)=={'3','4','5'} for row in t)]
    require(len(pay)==1,'需要本版九种符号的三至五轴赔付表')
    paid,free,drops=training_columns(train)
    require_sample(all(paid+free+drops),'需补齐五列起转及普通补位样本')
    return dict(schema=1,family=FAMILY,implementation='wild_fireworks',width=5,height=4,base_bet=20,
                coins=gameinfo['cs'],levels=gameinfo['ml'],flags={k:train[0][k] for k in ('pf','wk','wt')},
                win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')],
                paytable={str(i):row for i,row in enumerate(pay[0],2)},paid=paid,free=free,drops=drops,
                lengths=[s['baf']['wa'][i] for s in train for i,v in enumerate(s['baf']['ewc']) if v],gaps=GAPS)


def compile_family(steps,gameinfo,tables,wording,split):
    from emitter import audit_native_steps
    model=build(steps,gameinfo,tables,split)
    return model,audit_native_steps(model,steps,split)
