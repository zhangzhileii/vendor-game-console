"""根据原版赔表计算正交连簇、金框转 Wild、累计倍数和免费旋转。"""
from collections import Counter
from decimal import Decimal
import hashlib
import json
import random
import re

from ways_engine import CaptureGap, RuleGap


FAMILY = "gold-cluster-cascade"


def matches(evidence, wording):
    fields = set(evidence.get("spin_fields", []))
    return {"orl", "rl", "cwsp", "wgsp", "gsp", "wsm", "cp", "fs"} <= fields and (
        "touching horizontally or vertically" in wording)


def matches_midas(evidence, wording):
    return ({"orl", "rl", "wsm"} <= set(evidence.get("spin_fields", []))
            and "Gold symbols touching horizontally or vertically" in wording
            and "equal to the number of Wild symbol(s) involved in the win" in wording)


def require(ok, reason):
    if not ok:
        raise RuleGap(reason)


def groups(cells, height, size):
    remaining = set(cells)
    clusters = []
    while remaining:
        stack = [min(remaining)]
        group = []
        while stack:
            pos = stack.pop()
            if pos not in remaining:
                continue
            remaining.remove(pos)
            group.append(pos)
            row = pos % height
            if row:
                stack.append(pos - 1)
            if row + 1 < height:
                stack.append(pos + 1)
            if pos >= height:
                stack.append(pos - height)
            if pos + height < size:
                stack.append(pos + height)
        clusters.append(sorted(group))
    return clusters


def clustered(model, board, gold, old_wilds, unit, previous):
    size, height = len(board), model["height"]
    triggered = [g for g in groups(gold, height, size) if len(g) >= model["min_gold"]]
    golden = {p for g in triggered for p in g}
    wild = model["wild"]
    before = [wild if i in golden else v for i, v in enumerate(board)]
    hits, raw = {}, {}
    for symbol, pay in model["paytable"].items():
        same = int(symbol)
        candidates = (i for i, v in enumerate(before) if v in (wild, same))
        paying = [g for g in groups(candidates, height, size) if len(g) >= model["min_cluster"]
                  and any(before[p] == same for p in g)]
        if paying:
            hits[symbol] = paying
            raw[symbol] = [pay[str(len(g))] for g in paying]
    wins = {p for parts in hits.values() for g in parts for p in g}
    wild_wins = sum(before[p] == wild for p in wins)
    multiplier = previous + wild_wins if wild_wins else 1
    transformed = (wins & gold) - golden
    shown = [wild if i in transformed else value for i, value in enumerate(before)]
    origins = {**old_wilds, **{p: board[p] for p in golden | transformed}}
    base = unit * sum(sum(v) for v in raw.values())
    step = {"rl": shown, "wsm": multiplier}
    if triggered:
        step["cwsp"] = triggered
    if transformed:
        step["wgsp"] = sorted(transformed)
    if origins:
        step["gpps"] = sorted([p, v] for p, v in origins.items())
    if hits:
        step.update(wp=hits, rwsp=raw, wpl=sorted(wins), ptbr=sorted(wins - transformed),
                    wsc={k: sum(map(len, g)) for k, g in hits.items()},
                    sw={k: [float(unit * v[0]), float(unit * sum(v))] for k, v in raw.items()},
                    cp={k: [[float(unit * q), float(unit * q * multiplier)] for q in v] for k, v in raw.items()},
                    twbm=float(base))
    return step, base * multiplier, previous + wild_wins


def tumble(model, prev, drops, new_gold):
    height = model["height"]
    removed = set(prev.get("ptbr", []))
    origins = dict(prev.get("gpps", []))
    fixed_gold = set(prev.get("gsp", [])) - origins.keys()
    board, gold, wilds, moves = [], set(new_gold), {}, []
    require(len(drops) == model["width"], "抓取掉落列数与原版规则不符")
    for col, refill in enumerate(drops):
        start = col * height
        before = [p for p in range(start, start + height) if p not in removed]
        require(len(refill) + len(before) == height, "补位数量与上一盘消除位置不符")
        board.extend(refill)
        for p in before:
            q = len(board)
            board.append(prev["rl"][p])
            if p in origins:
                wilds[q] = origins[p]
            if p in fixed_gold:
                gold.add(q)
                if q != p:
                    moves.append([p, q])
    extra = {"rns": drops}
    if moves:
        extra["cgsp"] = moves
    if new_gold:
        extra["ngsp"] = sorted(new_gold)
    return board, gold, wilds, extra


class RoundState:
    def __init__(self):
        self.stage = 1
        self.free_left = self.free_total = self.depth = self.multiplier = 0
        self.counts = Counter()
        self.total = self.subtotal = self.free_win = Decimal(0)

    def step(self, model, board, gold, wilds, coin, level):
        stage = self.stage
        free = stage in (21, 22)
        unit = Decimal(str(coin)) * level
        stake = unit * model["base_bet"]
        paid = stake if stage == 1 else Decimal(0)
        if stage in (1, 21):
            self.depth = 0
            self.subtotal = Decimal(0)
        if stage == 21:
            self.free_left -= 1
        if stage != 1:
            self.counts[str(stage)] += 1
        results, win, self.multiplier = clustered(model, board, gold, wilds, unit, self.multiplier)
        self.total += win
        self.subtotal += win
        self.depth += 1
        if free:
            self.free_win += win
        scatter = board.count(model["scatter"])
        extra = 0
        if not win and not free and scatter >= model["free_trigger"]:
            self.free_total = self.free_left = model["free_start"] + (scatter - model["free_trigger"]) * model["extra_scatter"]
            self.multiplier = 0
        if not win and free and scatter >= model["retrigger"]:
            # 只使用样本中观察到且金额、状态已核对的重触发档。
            extra = model["retrigger_spins"].get(str(scatter))
            require(extra is not None, "免费重触发出现未核对的 Scatter 数量，需补抓该档的结算和新增次数")
            self.free_total += extra
            self.free_left += extra
        self.stage = (22 if free else 4) if win else (21 if self.free_left else 1)
        results.update(orl=board, st=stage, nst=self.stage, cs=coin, ml=level,
                       tb=float(paid), tbb=float(paid), tw=float(win), np=float(win-paid), aw=float(self.total),
                       wt="C", wk="0_C", pf=1, ge=[2 if self.stage == 21 else 3 if results["wsm"] > 1 else 1, 11],
                       gwt=max((i for i, q in enumerate(model["thresholds"], 1) if win >= stake*Decimal(str(q))), default=-1))
        if gold:
            results["gsp"] = sorted(gold)
        if scatter:
            results["sc"] = scatter
        if self.subtotal:
            results["ssaw"] = float(self.subtotal)
        if win:
            results.update(ctw=float(win), cwc=self.depth)
            if stage != 4:
                results["pcwc"] = 1
        if self.counts:
            results["fstc"] = dict(self.counts)
        if self.free_total:
            values = {"s": self.free_left, "ts": self.free_total, "as": extra, "aw": float(self.free_win)}
            results["fs"] = {k: v for k, v in values.items() if v}
        return results


def canonical(key, value):
    if key in ("cgsp", "gpps", "cwsp"):
        return sorted(sorted(g) if key == "cwsp" else list(g) for g in value or [])
    if key in ("wpl", "wgsp", "ptbr", "gsp", "ngsp"):
        return sorted(value or [])
    if key == "wp":
        return {s: sorted(sorted(g) for g in groups_) for s, groups_ in (value or {}).items()}
    return value


def check(model, steps, split):
    audit = []
    for i, source in enumerate(steps):
        stage = source["st"]
        if stage == 1:
            state = RoundState()
        require(i or stage == 1, "首个抓取步骤缺少开局，无法计算延续状态")
        if stage in (1, 21):
            board, gold, wilds, extra = source["orl"], set(source.get("gsp", [])), {}, {}
        else:
            board, gold, wilds, extra = tumble(model, result, source["rns"], source.get("ngsp", []))
        result = {**state.step(model, board, gold, wilds, source["cs"], source["ml"]), **extra}
        keys = set(source) | set(result)
        ignored = {"_wallet_ok", "hashr"}
        diffs = [k for k in sorted(keys - ignored) if canonical(k, result.get(k)) != canonical(k, source.get(k))]
        audit.append({"step": i+1, "set": "holdout" if i >= split else "development", "state": stage, "next": source["nst"],
                      "board_sha256": hashlib.sha256(json.dumps(board,separators=(",",":")).encode()).hexdigest(),
                      "stake": source["tb"], "captured_win": source["tw"], "calculated_win": result["tw"],
                      "capture_wallet_matches": source["_wallet_ok"], "differences": diffs})
    return audit


def pools(steps, width, height):
    weights = {kind: [Counter() for _ in range(width)] for kind in ("ordinary", "free", "ordinary_drop", "free_drop")}
    for s in steps:
        stage = s["st"]
        if stage in (1,21):
            kind = "free" if stage == 21 else "ordinary"
            columns = [s["orl"][i*height:(i+1)*height] for i in range(width)]
            gold = set(s.get("gsp", []))
        else:
            kind = "free_drop" if stage == 22 else "ordinary_drop"
            columns, gold = s["rns"], set(s.get("ngsp", []))
        for i, reel in enumerate(columns):
            for j, icon in enumerate(reel):
                weights[kind][i][(icon, i*height+j in gold)] += 1
    labels = {"ordinary": "普通局", "free": "免费局", "ordinary_drop": "普通连消补位", "free_drop": "免费连消补位"}
    missing = []
    for kind, cols in weights.items():
        absent = [str(i) for i, col in enumerate(cols, 1) if not col]
        if absent:
            missing.append(labels[kind] + "第" + "、".join(absent) + "列")
    if missing:
        raise CaptureGap("缺少符号样本，继续采集" + "，".join(missing))
    return {k: [[[icon, is_gold, n] for (icon, is_gold), n in sorted(col.items())] for col in cols]
            for k, cols in weights.items()}


def training_symbols(train, ordinary_count):
    # 只用建模段识别特殊符号。留出段首次出现金框变换时，继续收集独立回合。
    symbols = {p for s in train for p in s["orl"]}
    require(all(len(s["orl"]) == len(s["rl"]) for s in train), "金框变换前后盘面长度不同")
    scatter = [icon for icon in symbols if all(s["orl"].count(icon) == s.get("sc", 0) for s in train)]
    wild = {v for s in train for i,v in enumerate(s["rl"]) if v != s["orl"][i]}
    require(len(wild) <= 1, "金框变换指向多个 Wild 编号，需核对变换规则")
    if any(s.get("sc",0) for s in train):
        require(scatter, "Scatter 数量与所有原盘符号均不一致，需核对计数规则")
    missing = []
    if not wild:
        missing.append("金框转 Wild 前后的原盘和结果盘")
    if len(scatter) != 1:
        missing.append("能唯一对应 Scatter 数量的盘面")
    if missing:
        raise CaptureGap("建模段还缺" + "、".join(missing) + "，继续采集完整回合并保留独立验算局")
    wild = wild.pop()
    require(wild != scatter[0], "Wild 和 Scatter 编号冲突")
    ordinary = sorted(symbols - {wild, scatter[0]})
    if len(ordinary) < ordinary_count:
        raise CaptureGap(f"建模段仅见 {len(ordinary)}/{ordinary_count} 种普通符号，继续采集缺少的原盘")
    require(len(ordinary) == ordinary_count, "普通符号数量与图集赔表不符")
    return wild, scatter, ordinary


def compile_family(steps, gameinfo, tables, wording, split):
    def match(pattern, msg):
        evidence = re.search(pattern, wording, re.I)
        require(evidence, msg)
        return tuple(map(int, evidence.groups()))
    width, height = match(r"(\d+) by (\d+) symbols", "缺少同版本的网格列数和行数")
    minimum, = match(r"(\d+) or more symbols touching horizontally or vertically", "缺少簇计奖的正交连通门槛")
    gold_min, = match(r"(\d+) or more Gold symbols touching horizontally or vertically", "缺少金框相邻转 Wild 条件")
    trigger, start = match(r"(\d+) Scatter symbols appearing anywhere will trigger the Free Spins Feature with (\d+) free spins", "缺少免费触发和初始次数")
    add, = match(r"Each additional Scatter symbol will trigger (\d+) more", "缺少额外 Scatter 奖励次数")
    retrigger, amount = match(r"(\d+) Scatter symbols appearing anywhere during the Free Spins Feature will award (\d+) more", "缺少免费再触发条件")
    bet, = match(r"(\d+) base bet", "缺少同版基础下注单位")
    for rule, missing in (
        ("before wins are paid", "相邻金框转换时机"),
        ("involved in a win in the previous round will be transformed into Wild", "中奖金框的处理顺序"),
        ("equal to the number of Wild symbol(s) involved in the win", "参与中奖的 Wild 倍数"),
        ("will remain until the end of the Free Spins Feature", "免费局内倍数延续"),
    ):
        require(rule.lower() in wording.lower(), "缺少可核对的原版规则：" + missing)
    require(2 <= width <= 10 and 2 <= height <= 10 and tables and all(t == tables[0] for t in tables), "网格尺寸或有据可查的符号赔表不符")
    train = steps[:split]
    require(all(len(s["orl"]) == width*height for s in train), "原规则网格与抓取盘面不同")
    wild, scatter, ordinary = training_symbols(train, len(tables[0]))
    free_awards = {str(retrigger):amount}
    for s in train:
        fs = s.get("fs") or {}
        if fs.get("as"):
            key = str(s.get("sc"))
            require(free_awards.setdefault(key,fs["as"]) == fs["as"], "同数量 Scatter 的免费再触发奖励冲突")
    model = {"schema": 1, "family": FAMILY, "width": width, "height": height, "min_cluster": minimum,
             "min_gold": gold_min, "wild": wild, "scatter": scatter[0], "paytable": dict(zip(map(str, ordinary), tables[0])),
             "free_trigger": trigger, "free_start": start, "extra_scatter": add, "base_bet": bet,
             "retrigger": retrigger, "retrigger_spins": free_awards, "coins": gameinfo["cs"], "levels": gameinfo["ml"],
             "thresholds": [gameinfo["wt"][k] for k in ("mw","bw","mgw","smgw")], "weights": pools(train,width,height)}
    model["local_weights"] = "由建模集分别统计普通局、免费局和各自补位时每列的符号及金框频数，逐格本地抽样。"
    model["gaps"] = ["免费再触发已核对的 Scatter 数量为 " + "、".join(sorted(free_awards, key=int))
                     + "。其他数量需补抓触发到新增次数的原版回包；本地在整局扣款前报告。",
                     "最高派彩截断缺少同版规则和边界回包。"]
    return model, check(model, steps, split)


def generate(model, seed, coin, level):
    require(coin in model["coins"] and level in model["levels"], "下注档位不在同版初始化的范围内")
    rng, state, chain = random.Random(seed), RoundState(), []
    height, width = model["height"], model["width"]
    for _ in range(500):
        stage = state.stage
        kind = "free" if stage in (21,22) else "ordinary"
        fresh = stage in (1,21)
        pools_ = model["weights"][kind if fresh else kind+"_drop"]
        removed = set(chain[-1].get("ptbr", [])) if not fresh else set()
        columns, gold = [], set()
        for i in range(width):
            n = height if fresh else sum(p // height == i for p in removed)
            choices = rng.choices(pools_[i], weights=[row[2] for row in pools_[i]], k=n)
            columns.append([row[0] for row in choices])
            gold.update(i*height+j for j,row in enumerate(choices) if row[1])
        if fresh:
            board, wilds, extra = [p for col in columns for p in col], {}, {}
        else:
            board, gold, wilds, extra = tumble(model, chain[-1], columns, gold)
        chain.append({**state.step(model,board,gold,wilds,coin,level), **extra})
        if state.stage == 1:
            return chain
    raise RuleGap("连续玩法超过本地可验证的回合长度，未扣款")
