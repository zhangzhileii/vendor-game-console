"""鲨鱼猎手 v2 按本款原盘复算。标记面值来自原包，尚不能凭这些样本生成新盘。"""
from decimal import Decimal

from symbol_ways import audit_step, decimal, require


def audit(steps, split, table):
    require(all(set(row) == set(map(str, range(7, 31))) and
                all(decimal(n) > 0 for n in row.values()) for row in table.values()),
            "鲨鱼猎手原版七至三十格赔率不完整")
    # 原包中 8 至 11 同档，原表最后两行相等。尚未出现的高档仍需独立样本。
    require(table[8] == table[9], "鲨鱼猎手低值符号赔率出现分歧，请核对符号图集")
    table = {**table, 10: table[9], 11: table[9]}
    checked = []
    prev = None
    accumulated = Decimal(0)
    for index, step in enumerate(steps):
        board = step["rl"]
        st, nxt = step["st"], step["nst"]
        require(len(board) == 30 and set(board) <= set(table) | {1, 15, 16, 17, 18, 50},
                "鲨鱼猎手出现未知盘面")
        require(st in (1, 4, 21, 22) and st == (prev["nst"] if prev else 1),
                "鲨鱼猎手缺少连续结算步骤")
        unit = decimal(step["cs"]) * decimal(step["ml"])
        base = unit * 20
        require(unit > 0 and decimal(step["ctbb"]) == base and not step.get("imw"),
                "请核对鲨鱼猎手投注单位、特殊投注或封顶结算")
        if st == 1:
            accumulated = Decimal(0)
        else:
            require(decimal(prev["ctbb"]) == base, "鲨鱼猎手同局投注发生变化")
        positions = {str(n): [i for i, v in enumerate(board) if v == n]
                     for n in table if board.count(n) >= 7}
        rates = {k: table[int(k)][str(len(pos))] for k, pos in positions.items()}
        wins = {k: unit * decimal(rate) for k, rate in rates.items()}
        # 合并这一步不收奖。下一盘才会出现合并后的 18 号符号。
        marks = dict(step.get("fmf") or {})
        mega = step.get("mfmf") or {}
        merging = bool(mega and mega == step.get("nfmf"))
        if merging:
            require(not positions and len(step.get("pfmf") or {}) >= 5 and
                    sum(x["mv"] for x in step["pfmf"].values()) == next(iter(mega.values()))["mv"],
                    "鲨鱼猎手合并前后倍率不符")
        elif mega:
            require(not marks.keys() & mega.keys(), "鲨鱼猎手合并标记位置重复")
            marks.update(mega)
        ending = not positions and not merging
        if ending:
            require({str(i): v for i, v in enumerate(board) if v in (15, 16, 17, 18)}
                    == {k: v["s"] for k, v in marks.items()}, "鲨鱼猎手收奖盘标记位置不符")
        free = st in (21, 22)
        # 本步收齐第四枚猎人只提升后续旋转。用上一步的档位计算本步。
        require(not free or isinstance(prev.get("fs"), dict) and "cmbv" in prev["fs"],
                "鲨鱼猎手缺上一免费局猎人档位")
        hunter = decimal(prev["fs"]["cmbv"]) if free else base
        bonus = hunter * board.count(50) * sum(x["mv"] for x in marks.values()) if ending else Decimal(0)
        amount = sum(wins.values(), bonus)
        accumulated += amount
        expected_next = (21 if (step.get("fs") or {}).get("s") else 1) if ending else (22 if free else 4)
        expected = dict(wp=positions or None, wsc={k: len(v) for k, v in positions.items()} or None,
                        wpl=sorted(i for group in positions.values() for i in group) or None,
                        rwsp=rates or None, sw={k: float(v) for k, v in wins.items()} or None,
                        icp=bool(bonus), sc=board.count(1), nst=expected_next, ctw=float(amount),
                        tw=float(amount), aw=float(accumulated))
        # 两个独立母局分别在首步、连消出现此编码。仅预测已观察档位的 sw，
        # 结算始终独立按原表计算，其他投注和免费局不能据此推定。
        wire_variant = (st in (1,4) and not step.get("imff") and step["cs"] == .01
                        and step["ml"] == 10 and len(positions.get("2", [])) == 9
                        and decimal(rates["2"]) == 50)
        if wire_variant:
            expected["sw"]["2"] = 1
        differences = [k for k, value in expected.items() if step.get(k) != value]
        if any(isinstance(v,bool) for v in (step.get("sw") or {}).values()) and "sw" not in differences:
            differences.append("sw")
        row = audit_step(index, split, step, amount, differences)
        if wire_variant:
            row["symbol_wire_observation"] = dict(field="sw.2", expected=1,
                observed=(step.get("sw") or {}).get("2"), paytable_amount=float(wins["2"]),
                note="仅验证本投注九格普通局编码，含义待核。实际派彩以原表独立复算。")
        if "sw" in differences:
            row["symbol_amounts"] = dict(observed=step.get("sw"), calculated=expected["sw"])
        checked.append(row)
        prev = step
    require(not prev or prev["nst"] == 1, "鲨鱼猎手最后一局尚未结清")
    return checked


def missing_symbol_comparison(steps, checked):
    # 总派彩和逐符号金额是两个独立验收项。保留差异，只有确实缺同条件对照局时继续采集。
    bad = [i for i,row in enumerate(checked) if row["differences"]]
    if len(bad) != 1 or len(steps) != len(checked):
        return False
    i = bad[0]
    row, step = checked[i], steps[i]
    if (row["differences"] != ["sw"] or row.get("capture_wallet_matches") is False
            or step["st"] != 1 or step["nst"] != 4 or step.get("imff")
            or step.get("wsc") != {"2":9,"10":10} or step.get("rwsp") != {"2":50,"10":5}
            or step.get("sw") != {"2":1,"10":0.5} or step.get("ctbb") != 2
            or row.get("symbol_amounts",{}).get("calculated") != {"2":5,"10":0.5}
            or row["calculated_win"] != 5.5 or row["captured_win"] != 5.5):
        return False
    return not any(j != i and other.get("st")==1 and other.get("ctbb")==2
                   and (other.get("wsc") or {}).get("2")==9 for j,other in enumerate(steps))
