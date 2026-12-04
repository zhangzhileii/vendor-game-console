"""三款 PG 游戏各自的盘面规则。输入始终来自该款游戏的同一版本。"""
from decimal import Decimal

from symbol_ways import decimal, require, score
from ways_engine import columns


class OperaFreeSpins:
    """从同一付费局的 Scatter、旗标图案与实际连消逐步计算免费局。"""

    def __init__(self):
        self.remaining = self.total = 0
        self.next_state = None

    def settle(self, step, base):
        free = step.get('fs')
        if not free:
            require(not self.total and step['st'] not in (21,22) and step['nst'] not in (21,22),
                    "新国粹免费局的触发或结算记录缺失")
            return base
        if step['st'] in (1,4):
            scatters = sum(icon == 1 for reel in columns(step['orl'], step.get('esb') or {}, 5)
                           for icon, _, cells in reel) + step['torl'].count(1)
            require(scatters == step['sc'] and scatters >= 4 and step['nst'] == 21
                    and not self.total and free['sfr'] == [],
                    "新国粹免费玩法缺少 Scatter 触发盘")
            self.total = self.remaining = 8 + 2 * (scatters - 4)
            self.flags = []
            self.prize = Decimal(0)
            self.red = self.blue = 0
            self.multiplier = 1
            amount = base
        else:
            require(self.total > 0 and step['st'] == self.next_state,
                    "新国粹免费续局缺少付费触发起点")
            if step['st'] == 21:
                self.remaining -= 1
                self.mode = self.flags.pop(0) if self.flags else 8
                self.multiplier = 2 if self.mode in (4,6) else 1
                self.red = self.blue = 0
            else:
                require(step['st'] == 22, "新国粹免费连消状态尚未核实")
                if self.mode in (4,6):
                    self.multiplier = min(10, self.multiplier + 2)
            require(step['ft'] == self.mode, "新国粹免费局旗标与原版收集顺序不符")
            collected = []
            for key, reel, groups, height in (('sp', step['rl'], step.get('es') or {}, 5),
                                               ('tsp', step['trl'], {}, 1)):
                marks = free[key] or []
                require(all(type(pos) is int and 0 <= pos < len(reel) for pos in marks)
                        and len(set(marks)) == len(marks), "新国粹收集位置无效")
                marked = set(marks)
                for column in columns(reel, groups, height):
                    for icon, _, cells in column:
                        if marked.intersection(cells):
                            # 组合旗的一组绘制格只贡献一次免费旋转。
                            require(icon in (13, 14) and marked.issuperset(cells),
                                    "新国粹收集位置缺少完整旗标")
                            collected.append(icon)
            red, blue = collected.count(13), collected.count(14)
            self.red += red
            self.blue += blue
            # 同一步可能同时收集两色。原包的队尾保留收集顺序，逐色核对盘面数量。
            queue = free['sfr']
            added = queue[len(self.flags):]
            require(queue[:len(self.flags)] == self.flags and len(added) == len(collected)
                    and (added.count(4), added.count(6)) == (red, blue),
                    "新国粹新加入的旗标与本步收集盘面不符")
            self.flags = list(queue)
            amount = base * self.multiplier
            self.prize += amount
            if amount:
                require(decimal(free['twbm']) == base, "新国粹原版记录的倍增前派彩与盘面不符")
            if step['nst'] != 22:
                self.remaining += self.red + self.blue
                self.total += self.red + self.blue
            require(step['nst'] == (22 if amount else 21 if self.remaining else 1),
                    "新国粹免费局中奖后的连消或奖励结束状态不符")
        require((free['s'], free['ts'], free['as'], free['m']) ==
                (self.remaining, self.total, self.red + self.blue, self.multiplier)
                and (free['npsc'],free['rwsc']) == (self.red,self.blue)
                and decimal(free['aw']) == self.prize, "新国粹免费局次数、倍率或累计派彩不符")
        if step['nst'] == 1:
            self.total = 0
        self.next_state = step['nst']
        return amount


def opera(step, table):
    from opera_transitions import stop_boards, check_display
    board, top = stop_boards(step)
    reels = [[(icon, cells) for icon, _, cells in reel] for reel in columns(board, step.get("esb") or {}, 5)]
    result = score(reels, top, table, step["cs"], step["ml"])
    check_display(step, board, top, result['wp'], result['twp'])
    amount = sum(map(decimal, (result["lw"] or {}).values()), Decimal(0))
    return result, amount


def jane(step, table, multiplier):
    board = step["orl"]
    require(len(board) == 22, "丽影奇兵的 3-4-4-4-4-3 盘面布局改变")
    reels = []
    start = 0
    for height in (3, 4, 4, 4, 4, 3):
        reels.append([(board[pos], [pos]) for pos in range(start, start+height)])
        start += height
    new = step.get("nswp") or []
    require(len(new) == len(set(new)) and all(3 <= p < 19 and board[p] == 0 for p in new),
            "丽影奇兵的新 Wild 位置与原始盘面不符")
    field = score(reels, [], table, step["cs"], step["ml"])
    amount = sum(map(decimal, (field["lw"] or {}).values()), Decimal(0)) * multiplier
    return {k: field[k] for k in ("wp", "rwsp", "lw", "snww")} | {"gm":multiplier,"ctw":float(amount)}, amount


def gem_groups(board):
    require(len(board) == 36 and all(type(i) is int and 0 <= i <= 8 for i in board), "宝石侠的宝石编号或 6×6 盘面改变")
    remaining = set(range(36))
    groups = {}
    while remaining:
        first = min(remaining)
        remaining.remove(first)
        cells, todo = [first], [first]
        while todo:
            p = todo.pop()
            for neighbor in (p-6, p+6, p-1, p+1):
                if (neighbor not in remaining or abs(p//6-neighbor//6)+abs(p%6-neighbor%6) != 1
                        or board[p] != board[neighbor]):
                    continue
                remaining.remove(neighbor)
                cells.append(neighbor)
                todo.append(neighbor)
        if len(cells) >= 4 and board[first] < 8:
            groups.setdefault(str(board[first]), []).append(sorted(cells))
    return groups


def gems(step, table):
    groups = gem_groups(step["rl"])
    unit = decimal(step["cs"]) * step["ml"]
    rates = {symbol:table[int(symbol)]["3"] for symbol in groups}
    prizes = {}
    amount = Decimal(0)
    for symbol, connected in groups.items():
        per_gem = unit * rates[symbol]
        subtotal = per_gem * sum(map(len, connected))
        prizes[symbol] = [float(per_gem), float(subtotal)]
        amount += subtotal
    stake = unit * 30
    monster, relic = step.get("m") or {}, step.get("rlc") or {}
    if monster.get("pz"):
        # 本版客户端 EnemyType 按 rock_pillar、skeleton、chest_guy、gargoyle 等顺序编号。
        # 多只怪物的奖金相加，只有全部怪物血量归零的奖励回包才接受。
        multipliers = {1:3, 2:3, 3:6, 4:15, 5:15, 6:6, 7:44, 8:3}
        kinds = monster["mt"]
        require(monster.get("if") and kinds and len(kinds)==len(monster["hp"]) and not any(monster["hp"])
                and all(k in multipliers for k in kinds),
                "请匹配这次怪物被击败的原版形态与公开奖励")
        award = stake * sum(multipliers[k] for k in kinds)
        require(decimal(monster["pz"]) == award, "已观察怪物组合的派彩与原版说明不符")
        amount += award
    if relic.get("wa"):
        # 遗迹的具体抽奖值来自本局，区间由规则原文限制，不能反推原厂随机分布。
        choices = {1:(10, 15, 20, 30), 2:(2, 3, 4, 5)}.get(relic.get("rt"), ())
        awarded = decimal(relic["wa"])
        require(relic.get("if") and awarded in [stake*x for x in choices], "遗迹奖励类别或倍数与原版规则不符")
        amount += awarded
    return {"wp":groups, "rwsp":rates, "sw":prizes, "ctw":float(amount)}, amount
