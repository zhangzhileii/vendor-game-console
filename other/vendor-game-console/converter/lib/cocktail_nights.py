"""从夜醉佳人的原版规则和建模段提取六列卷轴、组合格及底部倍率。"""
from original_payout_audit import symbol_table
from ways_engine import columns, require_sample
from fixed_summoning_lines import require

FAMILY = "cocktail-gold-multiplier-ways"
GAPS = ["按本款开发段独立抽取各列，原厂权重与购买免费旋转的结算未核实。免费再触发及超出已见范围的底部倍数需要原包核对。"]


def matches(identity, wording):
    return identity == ("cocktail-nights", "v4") and all(label in wording for label in (
        "Cocktail Nights", "6-reel, 5-row", "20 base bet", "gold background", "bigger multipliers",
        "4 Scatter symbols", "10 free spins", "2 more free spins"))


def build_model(steps, info, tables):
    require(info["mxl"] == 20, "基础注数与规则不一致")
    pools = [[[] for _ in range(6)] for _ in range(2)]
    refills = [[] for _ in range(6)]
    for step in steps:
        if step["st"] in (1, 21):
            reels = columns(step["orl"], step.get("esb") or {}, 5)
            require(len(reels) == 6, "入场盘面列数改变")
            for i, reel in enumerate(reels):
                shape = [[symbol, len(cells), step["ebb"][key]["bt"] if key else 0]
                         for symbol, key, cells in reel]
                pools[int(step["st"] == 21)][i].append(shape)
        elif step.get("rs"):
            for i, added in enumerate(step["rs"]["rns"]):
                refills[i].extend(added)
    require_sample(all(all(pool) for pool in pools) and all(refills), "需要普通局、免费局的入场盘面和掉落补位")
    return dict(schema=1, family=FAMILY, implementation="cocktail_nights", width=6, height=5,
                base_bet=20, coins=info["cs"], levels=info["ml"], flags={k:steps[0][k] for k in ("pf","wt","wk")},
                win_thresholds=[info["wt"][k] for k in ("mw","bw","mgw","smgw")],
                paytable=symbol_table(tables,range(2,13)), reels=pools, refills=refills,
                largest_multiplier=max(max(s["mrl"]) for s in steps))


def compile_family(steps, gameinfo, tables, wording, split):
    from emitter import audit_native_steps
    model = build_model(steps[:split], gameinfo, tables)
    return model, audit_native_steps(model, steps, split)
