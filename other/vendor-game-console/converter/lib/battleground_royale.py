"""绝地大逃杀 v2 历史盘面验算。补位输入来自原包，不能作为独立新局生成。"""
from symbol_ways import audit_step, decimal, require, score

COLUMNS = tuple(range(a, b) for a, b in zip((0, 3, 7, 12, 16), (3, 7, 12, 16, 19)))


def payout(board, table, coin, level):
    require(len(board) == 19 and all(type(x) is int and 0 <= x <= 12 for x in board),
            "绝地大逃杀需要 3、4、5、4、3 行的原盘")
    reels = [[(board[p], [p]) for p in col] for col in COLUMNS]
    result = score(reels, [], table, coin, level)
    # 纯百搭组合只付百搭奖。更长的组合仍可经百搭连到后续列的普通符号。
    wild = (result["wp"] or {}).get("0")
    if wild:
        for key, cells in list(result["wp"].items()):
            if key == "0" or not any(max(wild) in col and max(cells) in col for col in COLUMNS):
                continue
            count = result["snww"][key] - result["snww"]["0"]
            if count:
                result["snww"][key] = count
                result["lw"][key] = float(decimal(coin) * level * count * result["rwsp"][key])
            else:
                for field in ("wp", "snww", "rwsp", "lw"):
                    del result[field][key]
    return {key: result[key] or None for key in ("wp", "snww", "rwsp", "lw")}


def cascade(previous, removed, fresh, sticky):
    require(isinstance(fresh, list) and len(fresh) == 5, "连消缺少五列补位输入")
    board = list(previous)
    for col, added in zip(COLUMNS, fresh):
        slots = [p for p in col if not (sticky and p == 9)]
        require(isinstance(added, list) and len(added) == sum(p in removed for p in slots),
                "连消补位数与实际消除数不同")
        values = added + [previous[p] for p in slots if p not in removed]
        for p, value in zip(slots, values):
            board[p] = value
    return board


def audit(steps, split, table):
    require(set(table) == {"0", *map(str, range(2, 13))} and
            all(set(row) == {"3", "4", "5"} and all(decimal(v) > 0 for v in row.values()) for row in table.values()),
            "绝地大逃杀原版百搭与普通符号赔率不全")
    require(steps, "缺少绝地大逃杀原局")
    checked = []
    state, factor, remaining, total, free_aw, award = 1, 1, 0, 0, 0, 0
    for index, s in enumerate(steps):
        bad = []
        require(s.get("st") == state, f"第 {index+1} 步与上一盘不连续，需核对缺失的连消或免费局")
        free = state in (21, 22)
        if state == 1:
            factor, remaining, total, free_aw, award = 1, 0, 0, 0, 0
            coin, level, parent = s["cs"], s["ml"], s["psid"]
        require(s.get("psid") == parent, "同一母局尚未结清就切换局号")
        if state in (1, 21):
            selected = s["smc"]
            require(selected in (-1, 2, 3, 4, 5, 6) and (not free or selected != -1),
                    "待核本次变百搭的中心符号")
            before = s.get("orl") or s["rl"]
            if selected != -1 and not s.get("orl"):
                bad.append("中心符号")
            if s.get("rns") is not None:
                bad.append("首盘补位")
            if free:
                remaining -= 1
        else:
            before = cascade(board, removed, s.get("rns"), selected != -1)
            if before != s.get("orl"):
                bad.append("掉落盘")
        changed = {p for p, x in enumerate(before) if x == selected or p == 9} if selected != -1 else set()
        board = [0 if p in changed else x for p, x in enumerate(before)]
        fields = payout(board, table, coin, level)
        hits = {p for cells in (fields["wp"] or {}).values() for p in cells}
        removed = hits - ({9} if selected != -1 else set())
        amount = sum(map(decimal, (fields["lw"] or {}).values())) * factor
        award += amount
        scatter = board.count(1)
        extra = 8 + (scatter - 3) * 2 if not hits and scatter >= 3 else 0
        remaining += extra
        total += extra
        if free:
            free_aw += amount
        nxt = (22 if free else 4) if hits else (21 if remaining else 1)
        fs = dict(s=remaining, ts=total, aw=float(free_aw), **{"as": extra if free else 0}) if total else None
        stake = float(decimal(coin) * level * 20) if state == 1 else 0
        fields.update(tb=stake, tbb=stake, rl=board, smc=selected, st=state, nst=nxt, sc=scatter, gm=factor,
                      cs=coin, ml=level, ctw=float(amount), tw=float(amount), aw=float(award), fs=fs)
        for key, value in fields.items():
            if key not in s or s[key] != value:
                bad.append(key)
        for key, expected in (("ptbr", removed), ("wpl", hits),
                              ("smcp", changed)):
            if key not in s or sorted(s[key] or []) != sorted(expected):
                bad.append(key)
        checked.append(audit_step(index, split, s, amount, bad))
        factor = 1 if not free and nxt == 21 else factor + int(bool(hits))
        state = nxt
    require(state == 1, "绝地大逃杀末局连消或免费局尚未结清")
    return checked
