"""按连续列的有效符号组合独立核算金额，并保存开发集与留出集的逐步对账。"""
from decimal import Decimal
import hashlib
import json
from math import prod

from ways_engine import RuleGap


def decimal(value):
    return Decimal(str(value))


def require(condition, message):
    if not condition:
        raise RuleGap(message)


def paytable(tables, symbols):
    require(tables and all(t == tables[0] for t in tables) and len(tables[0]) == len(symbols),
            "原版赔付表与普通符号数量不一致")
    return dict(zip(map(str, symbols), tables[0]))


def score(reels, top, table, coin, level):
    """reels 按列存放 (图标, 绘制位置)。顶部单格随自己的主列参与路数。"""
    wp, twp, bwp, counts, raw, amounts = {}, {}, {}, {}, {}, {}
    for key, rates in table.items():
        symbol = int(key)
        blocks, upper, ways = [], [], []
        for col, reel in enumerate(reels):
            hits = [cells for icon, cells in reel if icon == symbol or icon == 0]
            has_top = 0 < col <= len(top) and top[col - 1] in (symbol, 0)
            count = len(hits) + int(has_top)
            if not count:
                break
            blocks.extend(hits)
            if has_top:
                upper.append(col - 1)
            ways.append(count)
        factor = rates.get(str(len(ways)))
        if factor is None:
            continue
        if blocks:
            wp[key] = [cell for cells in blocks for cell in cells]
            bwp[key] = blocks
        if upper:
            twp[key] = upper
        counts[key] = prod(ways)
        raw[key] = factor
        amounts[key] = float(decimal(coin) * level * factor * counts[key])
    return {k: v or None for k, v in (("wp", wp), ("bwp", bwp), ("twp", twp), ("snww", counts),
                                      ("rwsp", raw), ("lw", amounts))}


def checked_model(steps, split, audit):
    require(len(steps) == len(audit) and split > 0 and split < len(audit), "开发和留出样本不能为空")
    bad = next((r for r in audit if r["differences"]), None)
    require(not bad, f"第 {bad['step']} 步未能独立对账：{'、'.join(bad['differences'])}" if bad else "")
    require(any(s["tw"] for s in steps[split:]) and any(not s["tw"] for s in steps[split:]),
            "留出集未同时覆盖派彩和空奖")


def audit_step(index, split, step, calculated, differences):
    return {"step": index + 1, "set": "development" if index < split else "holdout",
            "state": step["st"], "next": step["nst"], "stake": step["tb"],
            "captured_win": step["tw"], "calculated_win": float(calculated),
            "board_sha256": hashlib.sha256(json.dumps(step["rl"], separators=(",", ":")).encode()).hexdigest(),
            "capture_wallet_matches": step["_wallet_ok"], "differences": differences}


def common_model(gameinfo, train):
    src = train[0]
    flags = {key: src[key] for key in ("ocr", "mr", "it", "imw", "wid", "pf", "wk", "wt") if key in src}
    require(all(all(step.get(k) == v for k, v in flags.items()) for step in train),
            "有尚未适配的协议标志变化")
    limit = gameinfo.get("wt", {})
    tiers = [limit[k] for k in ("mw", "bw", "mgw", "smgw")]
    require(tiers == sorted(tiers), "缺少有效大奖显示阈值")
    return {"schema": 1, "base_bet": 20, "coins": gameinfo["cs"], "levels": gameinfo["ml"],
            "flags": flags, "win_thresholds": tiers}


def check_bet(model, coin, level):
    require(coin in model["coins"] and type(level) is int and level in model["levels"],
            "下注组合未在原版 GameInfo 登记")
    return decimal(coin) * level * model["base_bet"]


def win_tier(model, win, stake):
    return max((i for i, x in enumerate(model["win_thresholds"], 1) if win >= stake * decimal(x)), default=-1)

