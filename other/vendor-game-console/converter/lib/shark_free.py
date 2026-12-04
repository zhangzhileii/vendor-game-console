"""鲨鱼猎手 v2 免费局。只核对原盘计数和实录派彩累计，不推定随机生成。"""
from decimal import Decimal
import math


def money(value):
    return type(value) in (float, int) and 0 <= value <= 1e12 and math.isfinite(value)


def multiplier(level):
    return (1, 2, 3, 5)[level] if level < 4 else (level - 3) * 10


def tier(fs, base):
    current = Decimal(str(fs["cmbv"])) / base
    level = {1: 0, 2: 1, 3: 2, 5: 3}.get(current)
    if level is None:
        if current < 10 or current > 1e12 or current % 10:
            return -1
        level = 3 + int(current / 10)
    return level if Decimal(str(fs["cmbv"])) == base * multiplier(level) else -1


def valid(fs, step):
    st, nxt = step.get("st"), step.get("nst")
    if fs is None:
        return st not in (21, 22) and nxt not in (21, 22)
    counters = {"as", "ccc", "s", "tcc", "ts"}
    if (not isinstance(fs, dict) or set(fs) != counters | {"aw", "cmbv", "pmbv", "fscg"}
            or any(type(fs[k]) is not int or fs[k] < 0 for k in counters)
            or not all(money(fs[k]) for k in ("aw", "cmbv", "pmbv"))
            or not money(step.get("ctbb")) or not step["ctbb"]):
        return False
    # fscg 会跨步保留。这里仅核对结构，不能按它的数值替代本局实际加局数。
    changes = fs["fscg"]
    if not isinstance(changes, list) or not all(
            isinstance(x, dict) and set(x) == {"cmbv", "pmbv"}
            and all(money(v) for v in x.values()) for x in changes):
        return False
    if not (fs["ts"] >= 10 and fs["s"] <= fs["ts"] and fs["tcc"] < 4
            and fs["ccc"] <= 30 and fs["as"] <= fs["s"] and fs["as"] % 5 == 0):
        return False
    base = Decimal(str(step["ctbb"]))
    level = tier(fs, base)
    if level < 0:
        return False
    if (Decimal(str(fs["pmbv"])) != base * multiplier(level + 1)
            or fs["ts"] - 5 * level not in range(10, 65, 2)):
        return False
    if st in (1, 4):
        scatter = step.get("sc")
        return (nxt == 21 and type(scatter) is int and 3 <= scatter <= 30
                and fs["ts"] == fs["s"] == 10 + 2 * (scatter - 3)
                and not (level or fs["as"] or fs["ccc"] or fs["tcc"] or fs["aw"]))
    return (st in (21, 22) and step.get("tb") == 0 and nxt in (1, 21, 22)
            and (nxt == 22 and not fs["as"] or nxt == (21 if fs["s"] else 1)))


def valid_merged(value, step):
    """合并时按原规则相加。后续标记可以移动，倍率由同局上一步核对。"""
    if (step.get("st") not in (4, 22) or step.get("nst") not in (1, 4, 21, 22)
            or not isinstance(value, dict) or len(value) != 1):
        return False
    pos, mark = next(iter(value.items()))
    if (pos not in {str(i) for i in range(30)} or not isinstance(mark, dict)
            or set(mark) != {"s", "mv"} or type(mark["s"]) is not int or mark["s"] != 18
            or type(mark["mv"]) is not int or not 5 <= mark["mv"] <= 30 * 50):
        return False
    if value != step.get("nfmf"):
        return True
    from pg_json_fields import _v2_value
    prior = step.get("pfmf")
    return (isinstance(prior, dict) and len(prior) >= 5
            and _v2_value("reel_shark_marks", prior, 30)
            and sum(x["mv"] for x in prior.values()) == mark["mv"])


def check_merged(previous, step):
    mark = step.get("mfmf")
    if not mark:
        return
    prior = (previous or {}).get("mfmf")
    if not valid_merged(mark, step) or not previous or previous["psid"] != step["psid"]:
        raise ValueError("鲨鱼猎手合并标记缺少同局证据")
    if mark == step.get("nfmf"):
        # 六列各五格，标记随下方消除的格数下移。先恢复位置，再核对合并前的标记。
        removed = set(previous.get("ptbr") or [])
        moved = {}
        for pos, item in (previous.get("fmf") or {}).items():
            cell = int(pos)
            shift = sum(cell < p and p // 5 == cell // 5 for p in removed)
            moved[str(cell + shift)] = item
        if moved != step.get("pfmf"):
            raise ValueError("鲨鱼猎手合并前的标记与上一步不符")
    elif not prior or list(prior.values()) != list(mark.values()):
        raise ValueError("鲨鱼猎手合并后的倍率不连续")


def check_transition(previous, step):
    check_merged(previous, step)
    fs = step.get("fs")
    if not valid(fs, step):
        raise ValueError("鲨鱼猎手免费局结构或触发档不符")
    if step["st"] not in (21, 22):
        return
    prior = (previous or {}).get("fs")
    if (not prior or previous["nst"] != step["st"] or previous["psid"] != step["psid"]
            or step["ctbb"] != previous["ctbb"]):
        raise ValueError("鲨鱼猎手免费局缺少同一母局的上一步")
    # 只有一轮掉落结束才收集猎人。连消期间保留上一次收集数，不能重复累加。
    finished = step["nst"] != 22
    collected = step["rl"].count(50) if finished else prior["ccc"]
    levels, left = divmod(prior["tcc"] + (collected if finished else 0), 4)
    added = 5 * levels
    base = Decimal(str(step["ctbb"]))
    if (fs["ccc"] != collected or fs["tcc"] != left or fs["as"] != added
            or fs["ts"] != prior["ts"] + added
            or fs["s"] != prior["s"] - int(step["st"] == 21) + added
            or tier(fs, base) != tier(prior, base) + levels
            or Decimal(str(fs["aw"])) != Decimal(str(prior["aw"])) + Decimal(str(step["tw"]))):
        raise ValueError("鲨鱼猎手猎人收集、加局、剩余次数或累计派彩不连续")
