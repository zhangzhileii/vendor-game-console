"""万胜狂欢夜的三十条支付线来自本版图集。"""
from fixed_summoning_lines import _paylines, require
from ways_engine import require_sample

FAMILY = 'halloween-moving-wild'
GAPS = ['小幽灵的触发率来自开发段，替换位置按原规则保证中奖。卷轴权重、移动分布、未实录的免费档位和封顶行为仍待原站核对。']


def matches(identity, wording):
    return identity == ('mr-hallow-win','v2') and all(k in wording for k in (
        '30 bet lines (fixed)', 'Mini-Haunt', '5 to 8', '8 free spins, 12 free spins or 20 free spins',
        'move to a randomly selected position'))


def development_gaps(steps):
    # 前窗选材和正式建模使用相同的玩法要求。整局连续性和钱包仍由原包验算检查。
    free=[s for s in steps if s.get('st')==3]
    return [name for name,ok in (
        ('小幽灵替换',any(s.get('st')==1 and not s.get('sc') and s.get('mhf') for s in steps)),
        ('免费局结束',any(s.get('nst')==1 for s in free)),
        ('移动 Wild',any((s.get('bns') or {}).get('wm') for s in free)),
    ) if not ok]


def compile_family(steps,gameinfo,tables,wording,split,*,directory,manifest,line_sources,independent=(),original=()):
    from emitter import audit_native_steps
    rows=[t for t in tables if len(t)==9 and all(set(r)=={'3','4','5'} for r in t)]
    require(len(rows)==1,'需本版九种支付符号的原表')
    train=[*independent,*steps[:split]]
    paid=[s for s in train if s['st']==1]
    free=[s for s in train if s['st']==3]
    eligible=[s for s in paid if not s['sc'] and (not s['tw'] or s.get('mhf'))]
    mini=sum(bool(s.get('mhf')) for s in eligible)
    require_sample(not development_gaps(train),
                   '需要小幽灵替换中奖、包含移动 Wild 的完整免费局及独立留出回合')
    def strips(group):
        return [[s['orl'][i:i+4] for s in group] for i in range(0,20,4)]
    model=dict(schema=1,family=FAMILY,implementation='hallow_win',width=5,height=4,base_bet=30,
               coins=gameinfo['cs'],levels=gameinfo['ml'],flags={k:paid[0][k] for k in ('pf','wk','wt')},
               win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')],
               lines=_paylines(directory,manifest,5,4,30,sources=line_sources),
               paytable=dict(zip('023456789',rows[0])),paid=strips(paid),free=strips(free),
               mini=mini,eligible=len(eligible))
    if independent:
        # 全量回查旧局时仍以本窗真正留出的完整回合作末段。旧局只作复核，建模仅用去重段。
        checked=audit_native_steps(model,[*original,*steps[split:]],len(original))
        require(original and len(checked)==len(original)+len(steps)-split and all(not r['differences'] and r['capture_wallet_matches'] for r in checked[:len(original)]),
                '万胜前窗仍有逐步验算差异，不能用于建模')
    return model,audit_native_steps(model,steps,split)
