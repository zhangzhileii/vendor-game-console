"""按本地配置抽取新盘面、计算从左向右的中奖路数和连续掉落。引擎不读取抓取回合。"""
from decimal import Decimal
from math import prod
import random


class RuleGap(ValueError):
    """本次抽取触及尚无证据的机制，整局在扣款前结束。"""


class CaptureGap(RuleGap):
    """原始采集缺少可明确指出的材料，操作员可按报告补抓。"""


def require_sample(condition, message):
    if not condition:
        raise CaptureGap(message)


def columns(board, groups, height):
    """组合符号作为一个计奖单位，但响应仍返回其全部绘制位置。"""
    covered = {}
    for key, cells in groups.items():
        if not cells or cells != list(range(cells[0], cells[-1] + 1)) or cells[0] < 0 or cells[-1] >= len(board):
            raise RuleGap("组合符号位置无效")
        if cells[0] // height != cells[-1] // height or any(i in covered or board[i] != board[cells[0]] for i in cells):
            raise RuleGap("组合符号跨列、重叠或包含不同符号")
        for pos in cells:
            covered[pos] = (key, cells)
    result = [[] for _ in range(len(board) // height)]
    for pos, symbol in enumerate(board):
        key, cells = covered.get(pos, (None, [pos]))
        if cells[0] == pos:
            result[pos // height].append((symbol, key, cells))
    return result


def score(model, board, groups, coin, level):
    reels = columns(board, groups, model["height"])
    raw, ways, positions, blocks, amounts = {}, {}, {}, {}, {}
    for symbol, pays in model["paytable"].items():
        matches = []
        for reel in reels:
            visible = [cells for icon, _, cells in reel if icon in (int(symbol), model["wild"])]
            if not visible:
                break
            matches.append(visible)
        factor = pays.get(str(len(matches)))
        if factor is None:
            continue
        count = prod(len(found) for found in matches)
        tiles = [cells for found in matches for cells in found]
        blocks[symbol] = tiles
        positions[symbol] = [pos for cells in tiles for pos in cells]
        ways[symbol], raw[symbol] = count, factor
        amounts[symbol] = float(Decimal(str(coin)) * level * factor * count)
    return {"wp": positions or None, "bwp": blocks or None, "snww": ways or None,
            "rwsp": raw or None, "lw": amounts or None}


def multiplier(model, depth):
    start = model["activation"]
    return 1 if depth < start else (depth - start + 1) * model["increment"]


class RoundGenerator:
    def __init__(self, model, seed):
        self.model = model
        self.random = random.Random(seed)
        self.height = model["height"]
        self.next_id = 1
        self.pinned = set(model["pinned"])

    def block(self, symbol, width, kind):
        key = None
        if kind:
            key = str(self.next_id)
            self.next_id += 1
        return [symbol, width, kind, key]

    def pick_symbol(self, col, width, kind):
        pools = self.model["symbol_pools"][col]
        key = f"{width}/{kind}"
        return self.random.choice(pools[key])

    def initial(self):
        reels = []
        for col, choices in enumerate(self.model["layouts"]):
            reel = []
            pos = col * self.height
            for width, kind in self.random.choice(choices):
                symbol = self.model["locked"] if pos in self.pinned else self.pick_symbol(col, width, kind)
                reel.append(self.block(symbol, width, kind))
                pos += width
            reels.append(reel)
        return reels

    def inspect(self, reels):
        board, groups, frames = [], {}, {}
        for reel in reels:
            for symbol, width, kind, key in reel:
                start = len(board)
                board.extend([symbol] * width)
                if key:
                    groups[key] = list(range(start, start + width))
                    frames[key] = {"fp": start, "lp": start + width - 1, "bt": kind, "ls": 1}
        return board, groups, frames

    def refill(self, col, spaces):
        """按剩余格数从可容纳的符号块中补齐；不移动固定格。"""
        result = []
        candidates = self.model["refill"][col]
        while spaces:
            options = [pair for pair in candidates if pair[0] <= spaces]
            if not options:
                raise RuleGap("补位符号的尺寸不能填满空位")
            width, kind = self.random.choice(options)
            result.append(self.block(self.pick_symbol(col, width, kind), width, kind))
            spaces -= width
        return result

    def tumble(self, reels, removed, depth, old_groups, changed):
        additions, drops = [], []
        for col, reel in enumerate(reels):
            survivors, fixed = [], []
            pos = col * self.height
            for tile in reel:
                symbol, width, _, _ = tile
                if pos in self.pinned:
                    fixed.append((pos % self.height, tile))
                    tile[0] = self.model["wild"] if depth >= self.model["activation"] else self.model["locked"]
                elif pos not in removed:
                    survivors.append(tile)
                pos += width
            free = self.height - sum(tile[1] for tile in survivors) - sum(tile[1] for _, tile in fixed)
            tiles = self.refill(col, free)
            drops.append([tile[0] for tile in tiles for _ in range(tile[1])])
            additions.extend(t[3] for t in tiles if t[3])
            # 固定格两侧的抽取符号须保持连续。本机在固定列只补单格。
            moving = tiles + survivors
            layout = []
            offset = 0
            for offset_fixed, anchor in fixed:
                while offset < offset_fixed and moving:
                    item = moving.pop(0)
                    offset += item[1]
                    layout.append(item)
                if offset != offset_fixed:
                    raise RuleGap("固定符号两侧出现未适配的跨格掉落")
                layout.append(anchor)
                offset += anchor[1]
            reels[col] = layout + moving
        _, groups, frames = self.inspect(reels)
        moved = {key: {"op": cells, "np": groups[key]} for key, cells in old_groups.items()
                 if key in groups and groups[key] != cells}
        return {"rns": drops, "espt": moved, "esst": {}, "bweb": changed,
                "es": {key:groups[key] for key in additions}, "eb": {key:frames[key] for key in additions}}

    def generate(self, coin, level):
        model = self.model
        if coin not in model["coins"] or type(level) is not int or level not in model["levels"]:
            raise RuleGap("下注组合未在原版 GameInfo 登记")
        unit = Decimal(str(coin)) * level
        stake = unit * model["base_bet"]
        reels = self.initial()
        chain, drops, accumulated = [], None, Decimal(0)
        for depth in range(100):
            board, before_groups, before_frames = self.inspect(reels)
            scored = score(model, board, before_groups, coin, level)
            scatter_count = sum(tile[0] == model["scatter"] for reel in reels for tile in reel)
            if scatter_count >= model["free_trigger"]:
                raise RuleGap("触发免费旋转，缺少已验证的免费局状态迁移；本局未扣款")
            factor = multiplier(model, depth)
            base_win = sum((Decimal(str(v)) for v in (scored["lw"] or {}).values()), Decimal(0))
            win = base_win * factor
            accumulated += win
            if accumulated >= stake * model["maximum_win"]:
                raise RuleGap("达到最高派彩边界，缺少封顶回包；本局未扣款")
            winning = {pos for cells in (scored["wp"] or {}).values() for pos in cells}
            removed, changed = set(), {}
            cursor = 0
            for reel in reels:
                for tile in reel:
                    symbol, width, kind, key = tile
                    if cursor in winning and cursor not in self.pinned:
                        if kind == 3 and symbol != model["wild"]:
                            tile[0], tile[2] = model["wild"], 2
                            changed[key] = {**before_frames[key], "ls": 0}
                        else:
                            removed.update(range(cursor, cursor + width))
                    cursor += width
            shown, groups, frames = self.inspect(reels)
            for key, cells in before_groups.items():
                if cells[0] in removed:
                    del groups[key], frames[key]
            stage = model["cascade_state"]
            bet = stake if depth == 0 else Decimal(0)
            ways_per_reel = [sum(1 for sym, _, _ in col if sym != model["locked"])
                             for col in columns(board, before_groups, self.height)]
            thresholds = model["win_thresholds"]
            gwt = max((i for i,value in enumerate(thresholds, 1) if win >= stake * Decimal(str(value))), default=-1)
            step = {**model["constant_fields"], **scored,
                    "st": 1 if not depth else stage, "nst": stage if win else 1, "cs": coin, "ml": level,
                    "tb": float(bet), "tbb": float(bet), "tw": float(win), "ctw": float(win), "np": float(win - bet),
                    "aw": float(accumulated), "ssaw": float(accumulated), "twbm": float(base_win), "gm": factor,
                    "orl": board, "rl": shown, "esb": before_groups, "ebb": before_frames, "es": groups, "eb": frames,
                    "sc": scatter_count, "gwt": gwt, "rsc": depth, "cwc": depth + 1 if win else 0,
                    "pcwc": int(bool(win) and depth == 0), "mwbs": depth >= model["activation"],
                    "nowpr": ways_per_reel, "now": prod(ways_per_reel), "fstc": {str(stage):depth} if depth else None}
            if removed:
                step["ptbr"] = sorted(removed)
            if drops is not None:
                step["rs"] = drops
            chain.append(step)
            if not win:
                return chain
            drops = self.tumble(reels, removed, depth + 1, groups, changed)
        raise RuleGap("连续掉落超出可验证的回合长度；本局未扣款")
