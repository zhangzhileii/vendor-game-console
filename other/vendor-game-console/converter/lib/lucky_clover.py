"""幸运草之恋按本款六列盘面核对黏住、补位、升级和派彩。"""
from ways_engine import require_sample
from fixed_summoning_lines import require

FAMILY='clover-sticky-count'
GAPS=['逐格按揭示结果复算升级和倍率。新局升级概率和卷轴权重为本地假设，免费再触发次数待实录，封顶尚未实现。']


def matches(identity,wording):
    return identity==('lucky-clover-riches','v2') and all(v in wording for v in (
        '8 or more matching symbols','Level-up symbol','x2 to x20','15 free spins','7500'))


def training_gaps(train):
    gaps=[]
    if not any(s['st']==22 for s in train) or not any(s['st']>=21 and s['nst']==1 for s in train):
        gaps.append('需免费局中黏住中奖、补位揭示和结清后的独立留出局')
    if not any(s.get('usf') for s in train):
        gaps.append('需升级符号实际揭示')
    if not multipliers(train):
        gaps.append('需实际揭示倍率格')
    return gaps


def multipliers(train):
    return [v for s in train for v in (s.get('mf') or {}).values() if 2<=v<=20]


def build(steps,info,tables,split):
    train=steps[:split]
    gaps=training_gaps(train)
    require_sample(not gaps,'。'.join(gaps))
    pay=[t for t in tables if len(t)==10 and all(set(row)=={str(i) for i in range(8,31)} for row in t)]
    require(len(pay)==1,'需本版十种符号的八至三十格赔付表')
    def reels(st):
        return [[s['orl'][5*c:5*c+5] for s in train if s['st']==st] for c in range(6)]
    drops=[[n for s in train if s['rns'] for n in s['rns'][c]] for c in range(6)]
    require_sample(all(drops),'需六列补位样本')
    return dict(schema=1,family=FAMILY,implementation='lucky_clover',width=6,height=5,base_bet=20,
                coins=info['cs'],levels=info['ml'],flags={k:train[0][k] for k in ('pf','wk','wt')},
                win_thresholds=[info['wt'][k] for k in ('mw','bw','mgw','smgw')],
                paytable={str(i):row for i,row in enumerate(pay[0],2)},paid=reels(1),free=reels(21),
                drops=drops,multipliers=multipliers(train),gaps=GAPS)


def compile_family(steps,gameinfo,tables,wording,split):
    from emitter import audit_native_steps
    model=build(steps,gameinfo,tables,split)
    return model,audit_native_steps(model,steps,split)
