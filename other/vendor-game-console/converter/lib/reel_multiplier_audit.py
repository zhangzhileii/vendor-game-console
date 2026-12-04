"""用原版赔表复算带顶部横轴、组合符号与四列累加倍数的玩法。"""
from decimal import Decimal

from symbol_top import layout
from symbol_ways import audit_step, paytable, score
from ways_engine import RuleGap


def matches(fields, wording):
    return ({"mrl","nmrl","trl","esb","ebb","twp"} <= set(fields) and
            "current total sum of the active multipliers" in wording and "silver frame" in wording)


def settled_payout_verified(checked, split):
    """只用于判定能否继续采样。独立生成新局和正式转换仍需单独验收。"""
    return (0 < split < len(checked)
            and checked[0]["state"] == checked[split]["state"] == checked[-1]["next"] == 1
            and all(left["next"] == right["state"] for left, right in zip(checked, checked[1:]))
            and all(not step["differences"] and step["capture_wallet_matches"] is True for step in checked))


def verify(steps, tables, split):
    symbols=sorted({v for s in steps[:split] for v in s["orl"]+s["trl"]}-{0,1})
    table=paytable(tables,symbols)
    checked=[]
    previous=None
    for i,s in enumerate(steps):
        stage=s["st"]
        if stage not in (1,4,21,22):
            raise RuleGap("列倍数出现尚未识别的状态")
        free=stage in (21,22)
        opening=stage in (1,21)
        current=([2 if free else 0]*4 if opening else previous)
        if current is None:
            raise RuleGap("缺少列倍数的上一掉落步骤")
        result=score(layout(s["orl"],s.get("esb",{})),s["trl"],table,s["cs"],s["ml"])
        hits={p//5-1 for cells in (result["wp"] or {}).values() for p in cells}
        hits.update(p for cells in (result["twp"] or {}).values() for p in cells)
        updated=[v+(2 if free else 1) if j in hits else v for j,v in enumerate(current)]
        base=sum((Decimal(str(v)) for v in (result["lw"] or {}).values()),Decimal(0))
        win=base*max(1,sum(current))
        different=[k for k,v in result.items() if v!=(s.get(k) or None)]
        for name,observed,expected in (
            ("mrl",s.get("mrl"),[[v] for v in current]),("nmrl",s.get("nmrl"),[[v] for v in updated]),
            ("gm",s.get("gm",0),sum(current)),("tw",Decimal(str(s["tw"])),win)):
            if observed!=expected:
                different.append(name)
        checked.append(audit_step(i,split,s,win,different))
        previous=updated
    return checked
