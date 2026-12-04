"""根据直击龙卷风的原版 36 条相邻路线与金 Wild 移动规则生成回合。"""
from fixed_summoning_lines import require
from original_payout_audit import TORNADO_PATHS, symbol_table
from ways_engine import require_sample

FAMILY = "travelling-gold-wild-36"
GAPS = ["符号分布使用本款建模段的普通卷轴。原厂出率、5000 倍封顶回包及同时触发重转和免费局的优先级待核对。"]


def matches(identity, wording):
    return identity == ("tornado-rampage","v4") and all(word in wording for word in
        ("36 connecting ways (fixed)", "one position clockwise", "3 Scatter symbols", "8 free spins",
         "1 free spin will be awarded", "5000"))


def build_model(steps, gameinfo, tables):
    paid = [step for step in steps if step["st"] == 1]
    require(gameinfo.get("mxl")==20 and gameinfo.get("maxwm")==5000 and len(TORNADO_PATHS)==36,
            "原版基础注、封顶倍数或 36 条连线路线发生变化")
    require_sample(paid and any(step["st"]==4 and step["nst"]==1 for step in steps),
                   "需保留移动金 Wild 的普通重转与返回普通局的结算回包")
    offsets = (0,3,7,12,16,19)
    return dict(schema=1, family=FAMILY, implementation="tornado_rampage", width=5, height=5,
                base_bet=20, coins=gameinfo["cs"], levels=gameinfo["ml"], max_win=gameinfo["maxwm"],
                win_thresholds=[gameinfo["wt"][k] for k in ("mw","bw","mgw","smgw")],
                flags={key:paid[0][key] for key in ("pf","wt","wk")},
                routes=TORNADO_PATHS, paytable=symbol_table(tables,(1,*range(3,13))),
                reels=[[s["rl"][start:end] for s in paid] for start,end in zip(offsets,offsets[1:])])


def compile_family(steps, gameinfo, tables, wording, split):
    from emitter import audit_native_steps
    model=build_model(steps[:split], gameinfo, tables)
    return model,audit_native_steps(model,steps,split)
