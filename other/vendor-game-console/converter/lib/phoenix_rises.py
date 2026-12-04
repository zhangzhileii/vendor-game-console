"""凤凰传奇 /82 这个版本的 243 路与已取得原包的免费局验算。"""
from decimal import Decimal

from symbol_ways import audit_step, decimal, require, score


TABLE = ("/82/c6c47eb601.80819.json", "1abed3a152d6a49525e42128ac35a601557a940f878bed39ff0447036df5df5a")
RULES = ("/82/cbff7a4b9e.a9f64.json", "9766b61b5899c5725a36549863f80488c21a25f3511672262d30962586a47efe")


def audit(steps, split, manifest, sources, table):
    from original_payout_audit import matches_payout_field

    require(manifest.get("entry", {}).get("path") == "/82/index.html" and
            any((s.get("path"), s.get("sha256")) == TABLE and s.get("paytable") for s in sources) and
            any((s.get("path"), s.get("sha256")) == RULES and s.get("rules") for s in sources),
            "凤凰传奇入口、赔付表或规则正文与已核实的版本不一致")
    rates = {str(icon): values for icon, values in table.items()}
    results = []
    previous = None
    accumulated = Decimal(0)
    for i, step in enumerate(steps):
        board = step["rl"]
        phase, following = step["st"], step["nst"]
        require(len(board) == 15 and all(type(icon) is int and 0 <= icon <= 9 for icon in board)
                and 0 not in board[:3] + board[-3:], "凤凰传奇盘面或 Wild 位置有变")
        scatters = board.count(1)
        require(step.get("sc") == scatters and phase in (1, 2) and following in (1, 2),
                "凤凰传奇 Scatter 个数或回合阶段不符")
        reels = [[(board[j], [j]) for j in range(start, start + 3)] for start in range(0, 15, 3)]
        wins = score(reels, [], rates, step["cs"], step["ml"])
        base = sum((decimal(v) for v in (wins["lw"] or {}).values()), Decimal(0))
        free = step.get("fs")
        if phase == 1:
            require(previous is None or previous["nst"] == 1, "凤凰传奇上一段免费局尚未结束")
            require(following == (2 if scatters in (5, 6, 7) else 1)
                    and scatters <= 7, "凤凰传奇入场 Scatter 与免费触发不符")
            remaining = total = 12
            increment = scatters - 4
            multiplier = next_multiplier = increment
            accumulated = Decimal(0)
            amount = base
            added = 0
        else:
            require(previous is not None and previous["nst"] == 2 and step.get("_same_parent") is True
                    and (step["cs"], step["ml"]) == (previous["cs"], previous["ml"]) and step["tb"] == 0,
                    "凤凰传奇免费步骤缺少同一付费局的前序或投注档")
            prior = previous["fs"]
            increment = prior["gmli"]
            multiplier = prior["ngml"]
            next_multiplier = min(150, multiplier + increment)
            # 原版规则明确五枚散布的加局；更高数量的再触发尚无同款原包可核。
            require(scatters <= 5, "凤凰传奇免费盘超过五枚 Scatter 的加局需取得同款原包")
            added = 12 if scatters == 5 else 0
            total = prior["ts"] + added
            remaining = prior["s"] + added - 1
            amount = base * multiplier
            accumulated += amount
            require(following == (1 if remaining == 0 else 2), "凤凰传奇免费结束状态或剩余步数不符")
        if phase == following == 1:
            require(free is None, "凤凰传奇普通局含额外的免费数据")
        else:
            require(isinstance(free, dict) and (free.get("s"), free.get("ts"), free.get("as")) ==
                    (remaining, total, added), "凤凰传奇免费次数、再触发或剩余步数不符")
            require((free.get("gml"), free.get("ngml"), free.get("gmli")) ==
                    (multiplier, next_multiplier, increment), "凤凰传奇免费倍率与上一步不符")
            require(free.get("aw") is not None and decimal(free["aw"]) == accumulated,
                    "凤凰传奇累计免费派彩与同局已计算结果不符")
        expected = {key: wins[key] for key in ("wp", "snww", "rwsp", "lw")}
        # 本版无奖回包省略 snww，中奖回包必须逐符号提供真实路数。
        if expected["snww"] is None and "snww" not in step:
            del expected["snww"]
        expected.update(tw=float(amount), ctw=float(amount))
        different = [key for key, value in expected.items() if not matches_payout_field(step, key, value, False)]
        if not step["_wallet_ok"]:
            different.append("原包内余额")
        results.append(audit_step(i, split, step, amount, different))
        previous = step
    return results


def missing_features(steps):
    closed = set()
    trigger = None
    retriggered = closed_retrigger = False
    for step in steps:
        if step["st"] == 1:
            trigger = step["sc"] if step["nst"] == 2 else None
            retriggered = False
        elif trigger is not None:
            retriggered |= step["fs"]["as"] == 12
            if step["nst"] == 1:
                closed.add(trigger)
                closed_retrigger |= retriggered
                trigger = None
    gaps = []
    if trigger is not None:
        gaps.append("本段免费局仍缺回到普通局的末步。")
    missing = sorted({5, 6, 7} - closed)
    if missing:
        gaps.append("本次导航缺 " + "、".join(map(str, missing)) +
                    " 枚 Scatter 触发并完整结算的免费局。请先核对同版其他归档，保留各自的父局和导航。")
    if not closed_retrigger:
        gaps.append("需同局免费盘五枚 Scatter 追加 12 次至最终结算的原包。")
    return gaps
