"""寻宝黄金城 87/v2 的原局派彩核对。"""
from math import prod

from symbol_top import layout
from symbol_ways import audit_step, decimal, paytable, require, score
from ways_engine import CaptureGap, RuleGap


RULES = ("/87/cbff7a4b9e.084f1.json", "8863ae2ba761d2d3391d777b163850469565ecccb1dd05a540c6159fe27209c3")
TABLE = ("/87/c6c47eb601.6ea52.json", "5d4adc2ad8f7f0e6eda968868ce7f359ab52eef4eb24e94bbca26cdb1e7cef64")
STATES = (1, 4, 21, 22)


def calculate(step, table, multiplier):
    reels = layout(step["orl"], step.get("esb") or {})
    top = step["torl"]
    require(len(top) == 4 and all(type(symbol) is int and 0 <= symbol <= 12 for symbol in step["orl"] + top),
            "寻宝黄金城主盘或四格顶轴含未适配符号")
    wins = score(reels, top, table, step["cs"], step["ml"])
    ways = [len(reel) + int(1 <= index <= 4) for index, reel in enumerate(reels)]
    scatter = sum(symbol == 1 for reel in reels for symbol, _ in reel) + top.count(1)
    amount = sum(map(decimal, (wins["lw"] or {}).values()), decimal(0)) * multiplier
    return {**wins, "nowpr": ways, "now": prod(ways), "sc": scatter, "gml": multiplier,
            "tw": amount, "ctw": amount}


def preflight(steps, split, output, tables, rounds):
    from compile_engine import round_totals

    for expected, role in ((RULES, "rules"), (TABLE, "paytable")):
        found = {(row["path"], row["sha256"]) for row in output["rule_sources"]
                 if row.get(role) and row["path"].startswith("/87/")}
        if not found:
            raise CaptureGap("寻宝黄金城此版缺少原版" + ("规则" if role == "rules" else "符号赔付表"))
        require(found == {expected}, "寻宝黄金城规则或赔付表版本已变，需要按新版本核对")
    chart = paytable(tables, range(2, 13))
    counts = rounds["counts"]
    require(rounds["unique_steps"] == len(steps) and not any(counts.get(k) for k in
            ("out_of_sequence", "invalid_round_stake", "conflicting_duplicate", "unreadable")),
            "寻宝黄金城的父局、扣注或回包顺序不一致")
    output.update(matched_family="treasures-of-aztec", partial_rule="六列组合符号、顶轴中奖、普通和免费递增倍率、逐步派彩",
                  training_steps=split, holdout_steps=len(steps) - split, steps=[], verified_steps=0)
    free_rounds = 0
    previous = None
    for i, step in enumerate(steps):
        state = step["st"]
        require(state in STATES and step["nst"] in STATES, f"寻宝黄金城第 {i + 1} 步出现未知状态")
        if previous is None:
            if state != 1:
                raise CaptureGap("寻宝黄金城此段缺少同一父局的付费起点")
            multiplier, total, saw_free = 1, decimal(0), False
        else:
            require(previous["nst"] == state and state != 1, f"寻宝黄金城第 {i + 1} 步父局状态不连续")
            if previous["st"] in (1, 4) and state in (21, 22):
                multiplier = 2
            elif previous["tw"] > 0:
                multiplier += 2 if state in (21, 22) else 1
        calculated = calculate(step, chart, multiplier)
        total += calculated["tw"]
        calculated["aw"] = total
        money = ("tw", "ctw", "aw")
        # 规范化协议会省略无奖步骤中的空位置映射。
        wrong = [key for key, value in calculated.items() if
                 (decimal(step[key]) if key in money and key in step else step.get(key)) != value]
        if not step["_wallet_ok"]:
            wrong.append("回包内余额")
        output["steps"].append(audit_step(i, split, step, calculated["tw"], wrong))
        if wrong:
            raise RuleGap(f"寻宝黄金城第 {i + 1} 步与原局不符：" + "、".join(wrong))
        output["verified_steps"] += 1
        saw_free = saw_free or state in (21, 22)
        previous = step if step["nst"] != 1 else None
        if previous is None and saw_free:
            free_rounds += 1
    output.update(captured_rounds=round_totals(output["steps"]), free_feature_check={"closed_free": free_rounds})
    if previous or any(not row["closed"] for row in rounds["rounds"]):
        raise CaptureGap("寻宝黄金城此段缺少同一父局结清步骤")
    gap = f"寻宝黄金城已逐步复算 {len(steps)} 步派彩，含 {free_rounds} 段完整免费局。"
    if not free_rounds:
        gap += "当前导航没有可从触发核到结算的免费局。"
    elif free_rounds == 1:
        gap += "当前导航缺少第二段独立完整免费局以验证特殊过程。"
    raise RuleGap(gap + "仍需独立生成新盘、特殊状态与原版试玩验收。")

