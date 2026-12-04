"""由美洲野牛同一导航的开发段提取扩列前的原始卷轴和叠符，不保存回合结果。"""
from original_payout_audit import scalar_table
from symbol_ways import require
from ways_engine import require_sample

FAMILY = "buffalo-infinity-reels"
GAPS = ["新局卷轴频率来自开发段，原厂权重、RTP 与未实测投注档的动画展示值待核验。购买免费局的入参和扣款需要另行验收。"]
SYMBOLS = ("h_cougar","h_wolf","h_horse","h_eagle","l_a","l_k","l_q","l_j","l_10","l_9")


def matches(identity, wording):
    return identity == ("buffalo-win","v2") and all(v in wording for v in
        ("Infinity Reels","Expanding Stacked Symbol Feature","win multiplier increases by 1 for every extra reel added"))


def compile_family(steps, gameinfo, tables, wording, split, *, line_sources, **unused):
    from emitter import audit_native_steps
    require(gameinfo["mxl"]==10, "美洲野牛基础注数与原件不符")
    table = scalar_table(line_sources,SYMBOLS,range(3,13))
    pools = {str(st):[[] for _ in range(3 if st in (1,21) else 1)] for st in (1,4,21,22)}
    factors = set()
    for step in steps[:split]:
        phase = step["st"]
        require(phase in (1,4,21,22), "出现未识别的扩列阶段")
        for icon, pair in (step.get("sw") or {}).items():
            factors.add(pair[0]/table[int(icon)]["3"])
        expanding = phase in (4,22)
        original = step["rs"]["oecrl"] if expanding else step["orl"]
        offset = len(step["rl"])-4 if expanding else 0
        for index, pool in enumerate(pools[str(phase)]):
            start = 4*index+offset
            groups = [[cells[0]-start,len(cells),step["bsc"][k]] for k,cells in (step.get("es") or {}).items()
                      if start<=cells[0]<start+4]
            pool.append({"icons":original[4*index:4*index+4],"groups":groups})
    require_sample(all(all(pool for pool in reels) for reels in pools.values()),
                   "需要同一导航的普通局、普通扩列、免费局及免费扩列。")
    require_sample(len(factors)==1,"扩列结算的符号展示倍率还缺一致的原包")
    first=steps[0]
    model=dict(schema=1,family=FAMILY,implementation="buffalo_reels",width=3,height=4,base_bet=10,
               coins=gameinfo["cs"],levels=gameinfo["ml"],paytable=table,columns=pools,display_factor=factors.pop(),
               flags={k:first[k] for k in ("wid","wk","wt","pf")},
               win_thresholds=[gameinfo["wt"][k] for k in ("mw","bw","mgw","smgw")])
    return model,audit_native_steps(model,steps,split)
