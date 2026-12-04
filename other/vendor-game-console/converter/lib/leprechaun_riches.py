"""爱尔兰精灵按同版规则与赔付表复算。抽样池只取建模段。"""
from ways_engine import require_sample
from fixed_summoning_lines import require

FAMILY = 'leprechaun-framed-ways'
GAPS = ['卷轴、补位和银框变化使用本地分列样本。原版权重、免费再触发的实际回包和十万倍封顶仍需单独验证。']


def matches(identity, wording):
    return identity == ('leprechaun-riches', 'v2') and all(text in wording for text in (
        'Leprechaun Riches', '6-reel, 6-row', 'silver-framed', 'gold frame',
        '15 free spins', '2 more free spins', '100000'))


def strips(steps, stage):
    result = [[] for _ in range(6)]
    for step in steps:
        if step['st'] != stage:
            continue
        for col, pool in enumerate(result):
            start = col * 6
            frames = [dict(f, fp=f['fp']-start, lp=f['lp']-start)
                      for f in step['ebb'].values() if start <= f['fp'] < start+6]
            pool.append(dict(icons=step['orl'][start:start+6], frames=sorted(frames, key=lambda f:f['fp'])))
    return result


def training_gaps(train):
    gaps=[]
    if not any(s['st']==21 for s in train) or not any(s['st'] in (21,22) and s['nst']==1 for s in train):
        gaps.append('请保留从触发到结束的完整免费局及后续独立付费局')
    if not any(v['ns']!=0 for s in train if s.get('rs') for v in s['rs']['esst'].values()):
        gaps.append('需银框中奖后变金框的下一步回包')
    return gaps


def build(steps, gameinfo, tables, split):
    tables = [t for t in tables if len(t) == 11 and all(set(row) == {'3','4','5','6'} for row in t)]
    require(len(tables) == 1, '需本版唯一的 11 项三至六列赔付表')
    train = steps[:split]
    gaps=training_gaps(train)
    require_sample(not gaps,'。'.join(gaps))
    drops = [[n for s in train if s['rs'] for n in s['rs']['rns'][i]] for i in range(6)]
    changes = [v['ns'] for s in train if s['rs'] for v in s['rs']['esst'].values() if v['ns'] != 0]
    # 某列还未实录消除时使用本列普通单格池，明确记录推定范围。
    fallback = [i+1 for i, pool in enumerate(drops) if not pool]
    for col in fallback:
        drops[col-1] = [n for s in train if s['st']==1 for i,n in enumerate(s['orl'])
                        if i//6==col-1 and not any(i in block for block in s['esb'].values())]
    require_sample(all(drops), '缺少分列补位样本')
    return dict(schema=1, family=FAMILY, implementation='leprechaun_riches', width=6, height=6,
                base_bet=20, coins=gameinfo['cs'], levels=gameinfo['ml'],
                flags={k:train[0][k] for k in ('pf','wk','wt')},
                win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')],
                paytable={str(i):row for i,row in enumerate(tables[0],2)},
                paid=strips(train,1), free=strips(train,21), drops=drops, changes=changes,
                gaps=GAPS+([f'第 {fallback} 列补位暂用同列普通单格池，需实录核对。'] if fallback else []))


def compile_family(steps, gameinfo, tables, wording, split):
    from emitter import audit_native_steps
    model = build(steps, gameinfo, tables, split)
    return model, audit_native_steps(model, steps, split)
