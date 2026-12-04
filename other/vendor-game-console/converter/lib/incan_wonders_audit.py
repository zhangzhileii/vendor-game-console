"""印加奇迹 v2 的五线派彩及双列锁定重转。满屏倍数按同局连续步骤核算。"""
import json
import re

from fixed_summoning_lines import _paylines
from symbol_ways import audit_step, decimal, require


def line_order(doc):
    # 图集 pl1 是顶行，原表把它标为第 2 线。编号以表中的 value 为准。
    orders = []
    for segment in doc.get("data", []):
        if segment.get("segment_id") != "payline":
            continue
        for part in segment.get("segment_content", []):
            if part.get("id") != "payline_table":
                continue
            order = {}
            for item in part.get("content", []):
                icons = item.get("icon", {}).get("img_src")
                match = (re.fullmatch(r"iw_paytable_paylines pl([1-5])", str(icons[0]))
                         if isinstance(icons, list) and len(icons) == 1 else None)
                key = str(item.get("value"))
                require(match and key in "1 2 3 4 5".split() and key not in order,
                        "印加奇迹线号或图标不唯一")
                order[key] = int(match[1])
            require(set(order.values()) == set(range(1, 6)), "印加奇迹五条线图不全")
            orders.append([order[str(i)] for i in range(1, 6)])
    require(len(orders) == 1, "印加奇迹缺少唯一的线号对照表")
    return orders[0]


def materials(directory, manifest, sources):
    from original_payout_audit import scalar_table
    require(manifest["entry"]["path"] == "/1850016/index.html", "印加奇迹入口版本不符")
    names = ("h_sol", "h_jaguar", "m_toad", "m_piranha", "l_corn", "l_leaf")
    table = scalar_table(sources, names, range(2, 8))
    require(all(decimal(row["3"]) > 0 for row in table.values()), "印加奇迹符号倍率无效")
    assets = {(a["path"], a["source_sha256"]): a for a in manifest["assets"]}
    orders = []
    for ref in sources:
        if not ref.get("scalar_symbol_values"):
            continue
        asset = assets.get((ref["path"], ref["sha256"]))
        require(asset, "印加奇迹赔付表与来源摘要不符")
        orders.append(line_order(json.loads((directory / asset["file"]).read_bytes())))
    require(orders and all(v == orders[0] for v in orders), "印加奇迹同版线号不一致")
    atlas = _paylines(directory, dict(manifest, assets=list(assets.values())), 3, 3, 5, sources=sources)
    return [atlas[n-1] for n in orders[0]], table


def moving_reel(board):
    for reel in range(3):
        if len({v for j, v in enumerate(board) if j // 3 != reel}) == 1:
            return reel
    return -1


def valid_bonus(step):
    """本版已见的重转满屏、逐格锁倍、无新增结算。未见的编码保持待核。"""
    board = step.get("rl")
    if (step.get("ibs") is not True or step.get("isf") is not False
            or not isinstance(board, list) or len(board) != 9 or board != step.get("orl")
            or any(type(v) is not int for v in board)):
        return False
    reel = step.get("rcl")
    if type(reel) is not int:
        return False
    strip = step.get("smr")
    b = step.get("bns")
    if step.get("st") == 4:
        return (step.get("nst") == 3 and reel in (0, 1, 2) and b is None
                and step.get("ism") is True and len(set(board)) == 1 and board[0] in range(2, 8)
                and isinstance(strip, list) and len(strip) == 5 and strip[1:4] == board[:3]
                and all(type(v) is int and 2 <= v <= 7 for v in strip))
    if (step.get("st") != 3 or reel != -1 or step.get("ism") is not False or strip is not None
            or not isinstance(b, dict) or set(b) != {"nmp", "mrl", "lws", "ltw"}):
        return False
    pos, cells, symbol = b["nmp"], b["mrl"], b["lws"]
    if (type(pos) is not int or type(symbol) is not int or symbol not in range(2, 8)
            or type(b["ltw"]) not in (int, float) or not 0 < b["ltw"] < float("inf")
            or not isinstance(cells, list) or len(cells) != 9
            or any(type(v) is not int or v not in (0, 2, 3, 5, 10) for v in cells)
            or not sum(cells) or type(step.get("gm")) is not int or sum(cells) != step["gm"]):
        return False
    if pos == -1:
        return step.get("nst") == 1 and board == [symbol] * 9
    return 0 <= pos < 9 and cells[pos] > 0 and step.get("nst") == 3 and board == [-1] * 9


def bonus_step(step, bonus, count):
    require(bonus is not None and valid_bonus(step), "印加奇迹倍数局缺满屏起点或出现未核对结构")
    b = step["bns"]
    require(step["tb"] == 0 and (step["cs"], step["ml"]) == bonus["bet"]
            and b["lws"] == bonus["symbol"], "印加奇迹倍数局投注或满屏符号变化")
    # ltw 在同链保持不变，计算派彩只使用原赔表和锁定位置。
    require(b["ltw"] == bonus.setdefault("ltw", b["ltw"]), "印加奇迹同局 ltw 变化")
    cells = bonus["cells"]
    pos = b["nmp"]
    if pos >= 0:
        require(not cells[pos], "印加奇迹重复锁定同一格")
        cells[pos] = b["mrl"][pos]
    require(cells == b["mrl"], "印加奇迹锁定倍数变化或缺少中间步骤")
    bonus["spins"] += 1
    amount = bonus["base"] * sum(cells) if pos == -1 else 0
    require(bonus["base"] * sum(cells) < bonus["cap"], "印加奇迹封顶路径需原局核对")
    return amount, dict(wp=None, lw=None, rwsp=None, ssaw=0, fstc={"4": count, "3": bonus["spins"]},
                        ctw=float(amount), tw=float(amount), aw=float(amount))


def audit(steps, split, lines, table):
    from original_payout_audit import fixed_lines
    checked = []
    prev = None
    count = 0
    bonus = None
    for index, step in enumerate(steps):
        board, state = step["rl"], step["st"]
        if state == 3:
            require(prev and prev["nst"] == 3 and not step.get("imw"), "印加奇迹倍数链断开或封顶")
            amount, expected = bonus_step(step, bonus, count)
            different = [k for k, v in expected.items() if step.get(k) != v]
            checked.append(audit_step(index, split, step, amount, different))
            prev = step
            continue
        bonus = None
        require(len(board) == 9 and all(type(v) is int and v in table for v in board)
                and board == step.get("orl") and not step.get("imw"), "印加奇迹出现未核对盘面或封顶")
        full = len(set(board)) == 1
        require(full == bool(step.get("ibs")) and (not full or valid_bonus(step)), "印加奇迹未核对的满屏触发")
        require(state in (1, 4) and state == (prev["nst"] if prev else 1),
                "印加奇迹重转缺少连续起点")
        unit = decimal(step["cs"]) * decimal(step["ml"])
        require(unit > 0 and decimal(step["tb"]) == (5 * unit if state == 1 else 0),
                "印加奇迹五线投注金额不符")
        fields = fixed_lines(board, lines, table, unit, None)
        amount = unit * sum(fields["rwsp"].values())
        if state == 1:
            count = 0
            reel = -1 if amount else moving_reel(board)
        else:
            count += 1
            reel = prev["rcl"]
            require(reel in (0, 1, 2) and all(step[k] == prev[k] for k in ("cs", "ml"))
                    and all(v == prev["rl"][j] for j, v in enumerate(board) if j // 3 != reel),
                    "印加奇迹重转中固定列或投注发生变化")
        expected = {k: v or None for k, v in fields.items()}
        expected.update(rcl=reel, nst=4 if reel >= 0 and not amount else 1,
                        fstc={"4": count} if count else None, gm=1, ssaw=0,
                        ctw=float(amount), tw=float(amount), aw=float(amount))
        if full:
            bonus = dict(base=amount, symbol=board[0], cells=[0]*9, spins=0,
                         bet=(step["cs"], step["ml"]), cap=4500 * 5 * unit)
            expected.update(nst=3, tw=0, aw=0)
            amount = 0
        different = [k for k, v in expected.items() if step.get(k) != v]
        checked.append(audit_step(index, split, step, amount, different))
        prev = step
    require(not prev or prev["nst"] == 1, "印加奇迹重转尚未结清")
    return checked
