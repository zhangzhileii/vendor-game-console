"""以十倍金牛本版线图、符号表及原始重转链构建新局规则。"""
from fixed_summoning_lines import _paylines, require
from fortune_ox_evidence import FULL, FULL_RULE, LAYOUT_RULE, RESPIN_RULE, rule_materials, specified_boards
from ways_engine import require_sample

FAMILY = "fortune-ox-ten-lines"
GAPS = ["本地卷轴权重来自建模样本，原厂概率未知。下注档位和中奖展示阈值取自本版 GameInfo，其他下注档位的展示效果仍需实录比对。"]


def matches(identity, wording, evidence):
    return (identity[1] == "v4" and all(t in wording for t in
            (FULL_RULE, RESPIN_RULE, LAYOUT_RULE, "10 bet lines (fixed)"))
            and set(map(str, evidence["board_sizes"])) == {"12"} and bool(evidence["states"])
            and set(evidence["states"]) <= {"1→1", "1→4", "4→4", "4→1"}
            and {"st", "nst", "rl", "tw", "itw"} <= set(evidence["spin_fields"]))


def has_closed_respin(steps):
    opened = False
    for step in steps:
        if step["st"] == 1:
            opened = step["nst"] == 4 and step.get("fs") is True and step["tw"] == 0
        elif opened:
            if step["st"] != 4 or step.get("fs") is not True or step.get("tb") != 0:
                opened = False
            elif step["nst"] == 1:
                if step["tw"] > 0:
                    return True
                opened = False
            elif step["nst"] != 4 or step["tw"] != 0:
                opened = False
    return False


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources):
    from emitter import audit_native_steps
    training = steps[:split]
    require(gameinfo.get("mxl") == 10, "十倍金牛的原版下注线数改变")
    flags = {k: training[0][k] for k in ("pf", "wk", "wt")}
    require(all(all(s.get(k) == v for k, v in flags.items()) for s in steps), "十倍金牛的结算模式改变")
    paid = [s for s in training if s["st"] == 1]
    normal = [s["rl"] for s in paid if not s.get("fs")]
    feature = [s["rl"] for s in training if s.get("fs")]
    opening = [s for s in paid if s.get("fs")]
    require_sample(normal and opening and has_closed_respin(training),
                   "请补抓金牛特色从同轴触发、免费重转到派彩结束的原始回合")
    wild, chart = rule_materials(directory, manifest, line_sources)
    model = {"schema":1, "family":FAMILY, "implementation":"fortune_ox", "width":3, "height":4,
             "base_bet":10, "coins":gameinfo["cs"], "levels":gameinfo["ml"], "flags":flags,
             "lines":_paylines(directory, manifest, 3, 4, 10, sources=line_sources, reel_heights=(3, 4, 3)),
             "wild_id":wild, "paytable":chart,
             "win_thresholds":[gameinfo["wt"][k] for k in ("mw", "bw", "mgw", "smgw")],
             "paid_draws":len(paid), "feature_draws":len(opening),
             "tease_draws":sum(bool(s.get("rtf")) for s in paid),
             "reels":[[b[i:i+size] for b in normal] for i, size in ((0,3),(4,4),(8,3))],
             "feature_sides":[b[0] for b in feature], "feature_middle":[b[4:8] for b in feature]}
    initial = gameinfo["ls"]["si"]
    model["initial_counters"] = {k:initial.get(k, 0) for k in ("wc", "cwc")}
    continuations = [s for s in training if s["st"] == 4]
    model["full_screen_sampling"] = {"hits":sum(s.get("im") is True for s in continuations), "steps":len(continuations)}
    model["local_weights"] = ("普通局卷轴及特色触发频数取自建模段。重转时进入满屏分支的本地抽样概率为"
                              "（建模段满屏重转步数+1）/（建模段重转步数+2），由本款符号表等权抽取满屏符号，"
                              "在中轴等权选择无 Wild 替换或四个替换位置之一。原厂概率及 RTP 未知。")
    model["specified_boards"] = specified_boards(model)
    checked = audit_native_steps(model, steps, split)
    if all(not row["differences"] for row in checked):
        # 编号与 captured_rounds 中的闭合付费局一一对应。只列实际出现的完整局。
        examples = {"十条固定线的普通中奖": [], "两侧同轴重转至中奖": [], FULL: []}
        first = None
        number = 0
        for step in steps:
            if step["st"] == 1:
                number += 1
                first = step
            if not first or step["nst"] != 1:
                continue
            if step["tw"] > 0:
                if first.get("fs") and first["nst"] == 4 and step["st"] == 4:
                    examples["两侧同轴重转至中奖"].append(number)
                elif step["st"] == 1 and not step.get("fs"):
                    examples["十条固定线的普通中奖"].append(number)
                if step.get("im"):
                    examples[FULL].append(number)
            first = None
        model["rule_derivation"] = {"status":"verified", "cases":model["specified_boards"],
                                    "natural_rounds":{FULL:len(examples[FULL])},
                                    "source_hashes":sorted({s["sha256"] for s in line_sources if s.get("rules") or
                                                           s.get("scalar_symbol_values") or s.get("role")})}
        model["feature_inventory"] = {"rules_sha256": sorted({s["sha256"] for s in line_sources if s.get("rules")}),
                                      "declared": list(examples), "examples": {k:v[:3] for k,v in examples.items()}}
    return model, checked
