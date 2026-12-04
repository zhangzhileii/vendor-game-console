"""从原规则、原盘面与独立留出回合校验双向计奖、逐列掉落和分侧倍率。"""
from collections import Counter
from decimal import Decimal
import hashlib
import json
from math import prod
import random
import re

from ways_engine import RuleGap, require_sample


FAMILY = "bidirectional-variable-ways"
FIELDS = set("lm rm plm prm mp nmp wpl lwpk rwpk rns orl twbm".split())
GAPS = ["超过原版基础触发数量的 Scatter，以及免费重触发时的追加次数、动画和结束回包需补抓；触及该分支时本局扣款前结束。",
        "当前符号权重为本地样本模型，尚无原厂滚轴权重或封顶事件可核验。"]


def require(ok, message):
    if not ok:
        raise RuleGap(message)


def matches(evidence, wording):
    return (FIELDS <= set(evidence.get("spin_fields", []))
            and "win multipliers in both ways" in wording.lower())


def geometry(wording):
    match = re.search(r"(\d+)-reel \(([^)]+)\)", wording, re.I)
    require(match, "双向路数缺少逐列高度规则")
    heights = [0] * int(match[1])
    for height, first, second in re.findall(r"(\d+) rows in reels (\d+) and (\d+)", match[2]):
        for reel in (int(first), int(second)):
            require(0 < reel <= len(heights) and not heights[reel-1], "盘面列号重复或越界")
            heights[reel-1] = int(height)
    require(all(0 < x <= 16 for x in heights), "原规则没有列出所有轴的高度")
    return heights


def reels_of(heights):
    result, start = [], 0
    for n in heights:
        result.append(list(range(start, start + n)))
        start += n
    return result


def payouts(model, board, unit):
    reels = reels_of(model["heights"])
    wp, ways, raw, lw, left, right = {}, {}, {}, {}, [], []
    base = Decimal(0)
    for symbol_key, pays in model["paytable"].items():
        symbol = int(symbol_key)
        for direction, ordered in ((left, reels), (right, reversed(reels))):
            run = []
            for col in ordered:
                hits = [i for i in col if board[i] in (symbol, model["wild"])]
                if not hits:
                    break
                run.append(hits)
            factor = pays.get(str(len(run)))
            if factor is None:
                continue
            cells = sorted(i for r in run for i in r)
            count = prod(map(len, run))
            amount = unit * count * factor
            require(symbol_key not in wp or (wp[symbol_key] == cells and lw[symbol_key] == float(amount)),
                    "同符号双向分开计奖时的回包表示尚未校验")
            wp[symbol_key], ways[symbol_key], raw[symbol_key], lw[symbol_key] = cells, count, factor, float(amount)
            direction.append(symbol)
            base += amount
    return {"wp":wp or None, "lw":lw or None, "snww":ways or None, "rwsp":raw or None,
            "lwpk":left or None, "rwpk":right or None,
            "wpl":sorted({i for cells in wp.values() for i in cells}) or None, "twbm":float(base)}, base


def dropped(model, previous, new):
    require(isinstance(new, list) and len(new) == len(model["heights"]), "掉落缺少逐轴补位")
    survivors = []
    cells = []
    fresh = []
    removed = set(previous["wpl"] or [])
    old = previous["rl"]
    for indices, top in zip(reels_of(model["heights"]), new):
        kept = [old[i] for i in indices if i not in removed]
        require(len(top) + len(kept) == len(indices), "补位数量与消除不符")
        cells.extend(top + kept)
        fresh.extend(indices[:len(top)])
        survivors.append(indices[len(top):])
    # 原版按轴倒序登记仍在盘上的旧倍率符号，新增符号按盘面顺序排列。
    return cells, [i for reel in reversed(survivors) for i in reel], fresh


def calculate(model, previous, counters, board, refill, coin, level):
    state = previous["nst"] if previous else 1
    normal, tumble, free, free_tumble = model["states"]
    is_free = state in (free, free_tumble)
    continues = state in (tumble, free_tumble)
    sun, moon = model["multipliers"]
    fresh = list(range(len(board)))
    old_cells = []
    if continues:
        rebuilt, old_cells, fresh = dropped(model, previous, refill)
        require(rebuilt == board, "连续回合补位与实际盘面不一致")
    else:
        require(refill is None, "新旋转携带未知的补位资料")
    new_marks = [i for i in fresh if board[i] in (sun, moon)]
    marks = [i for i in old_cells if board[i] in (sun, moon)] + new_marks
    increment = model["free_increment"] if is_free else 1
    if not previous:
        previous_l = previous_r = 1
    elif is_free and previous["st"] not in (free, free_tumble):
        previous_l = previous_r = model["free_initial"]
    else:
        previous_l, previous_r = previous["lm"], previous["rm"]
    lm = previous_l + increment * sum(board[i] == sun for i in new_marks)
    rm = previous_r + increment * sum(board[i] == moon for i in new_marks)
    unit = Decimal(str(coin)) * level
    stake = unit * model["base_bet"]
    paid = stake if state == normal else Decimal(0)
    score, base = payouts(model, board, unit)
    multiplier = (lm if score["lwpk"] else 0) + (rm if score["rwpk"] else 0)
    win = base * multiplier
    running = Decimal(str(previous["aw"])) + win if previous else win
    sub_win = Decimal(str(previous["ssaw"])) + win if continues else win
    scatters = board.count(model["scatter"])
    fs = None
    if is_free:
        fs = previous["fs"].copy()
        fs["s"] -= int(state == free)
        fs["aw"] = float(Decimal(str(fs["aw"])) + win)
    if win:
        nxt = free_tumble if is_free else tumble
    elif scatters >= model["trigger"]:
        require(not is_free and scatters == model["trigger"], "需补抓免费重触发或额外 Scatter 的计数与完整结束回包")
        fs = {"s": model["free_spins"], "ts": model["free_spins"], "as": 0, "aw": 0}
        nxt = free
    else:
        nxt = free if fs and fs["s"] > 0 else normal
    if state != normal:
        counters[str(state)] += 1
    gwt = max((i for i,t in enumerate(model["thresholds"],1) if win >= stake * Decimal(str(t))), default=-1)
    return {**model["constant_fields"], **score, "st":state, "nst":nxt, "rl":board, "orl":board,
            "cs":coin, "ml":level, "tb":float(paid), "tbb":float(paid), "tw":float(win), "ctw":float(win),
            "np":float(win-paid), "gwt":gwt, "aw":float(running), "ssaw":float(sub_win), "sc":scatters,
            "lm":lm, "rm":rm, "plm":0 if is_free else previous_l, "prm":0 if is_free else previous_r,
            "rns":refill, "mp":marks or None, "nmp":new_marks or None, "fs":fs,
            "cwc":((previous["cwc"] if continues else 0)+1) if win else 0,
            "pcwc":int(bool(win) and state != tumble), "fstc":dict(counters) or None,
            "ge":[2 if nxt == free else 1, 11]}


def compile_family(steps, gameinfo, tables, wording, split):
    train = steps[:split]
    require(tables and all(t == tables[0] for t in tables), "需同版且一致的符号赔付表")
    heights = geometry(wording)
    cols = reels_of(heights)
    require("both win multipliers will be added together" in wording.lower()
            and "the two win multipliers are x1" in wording.lower()
            and "increased by 1 for each sun symbol" in wording.lower()
            and "increased by 1 for each moon symbol" in wording.lower()
            and "wild symbol substitutes for all symbols except scatter symbol" in wording.lower(),
            "缺少双向同中和 Wild 替代的原规则")
    def value(pattern):
        m = re.search(pattern, wording, re.I)
        require(m, "双向路数缺少倍率、下注或免费触发规则")
        return int(m[1])
    bonus = re.search(r"(\d+) Scatter symbols appearing anywhere will trigger the Free Spins Feature with (\d+) free spins", wording, re.I)
    require(bonus, "缺少免费触发数量或初始免费次数")
    require(gameinfo.get("maxwm") is None, "GameInfo 声明了封顶参数，需补抓封顶回包后适配派彩上限")
    starts = [s for s in train if s["st"]==1]
    symbols = {v for s in train for v in s["rl"]}
    marked = sorted({s["rl"][i] for s in starts for i in s.get("mp") or []})
    require(len(marked)==2, "无法从初始倍率符号位置识别双侧符号")
    suns = [x for x in marked if all(s["lm"]==1+s["rl"].count(x) for s in starts)]
    scatters = [x for x in symbols if all(s["rl"].count(x)==s["sc"] for s in train)]
    require(len(suns)==1 and len(scatters)==1, "倍率符号或 Scatter 身份冲突")
    ordinary = sorted(set(int(k) for s in train for k in s.get("wp") or {}))
    # 宽表中稀有高奖符号可能不中奖；由逐步核对确认连续的原符号编号及赔付顺序。
    require_sample(ordinary, "开发样本没有中奖符号")
    regular = list(range(min(marked), min(marked)+len(tables[0])))
    wilds = symbols-set(regular)-set(scatters)
    require(set(ordinary) <= set(regular) and len(wilds)==1 and set(regular) <= symbols,
            "符号编号与同版赔付表或 Wild 不一致")
    normal = 1
    on_win = {s["nst"] for s in starts if s["tw"]}
    on_free = {s["nst"] for s in train if s["st"] in ({normal}|on_win) and s["fs"] and not s["tw"]}
    on_free_win = {s["nst"] for s in train if s["st"] in on_free and s["tw"]}
    require_sample(on_win and on_free and on_free_win, "需完整的付费掉落、免费旋转和免费掉落状态链")
    require(len(on_win)==len(on_free)==len(on_free_win)==1, "付费掉落、免费旋转或免费掉落对应多个状态")
    states = [normal,next(iter(on_win)),next(iter(on_free)),next(iter(on_free_win))]
    require(len(set(states))==4, "双向免费和掉落状态无法区分")
    openings = {}
    refills = {}
    for label, state, cascade in (("normal",normal,states[1]),("free",states[2],states[3])):
        opening = [s for s in train if s["st"]==state]
        tumble = [s for s in train if s["st"]==cascade]
        require_sample(opening and tumble, "缺少付费或免费模式的起始盘面或掉落")
        require(all(len(s["rl"]) == sum(heights) for s in opening), "付费或免费盘面与同版滚轴尺寸不一致")
        openings[label] = [[[s["rl"][i] for i in indices] for s in opening] for indices in cols]
        refills[label] = [[s["rns"][c] for s in tumble if s["rns"][c]] for c in range(len(cols))]
        require_sample(all(refills[label]), "缺少某轴的连续掉落补位样本")
    constants = {k:v for k,v in starts[0].items() if k in {"wk","wt","wid","it","pf","imw","ocr","mr","hashr"}}
    require(all(all(s.get(k)==v for k,v in constants.items()) for s in train), "玩法静态字段在开发回合变化")
    model = {"schema":1, "family":FAMILY, "heights":heights, "states":states, "constant_fields":constants,
             "gaps":list(GAPS), "local_weights":"按普通或免费模式分别抽取同版各轴窗、同轴同长度的补位；缺少该长度时取本轴窗前缀。",
             "paytable":dict(zip(map(str,regular),tables[0])), "multipliers":[suns[0],next(x for x in marked if x!=suns[0])],
             "wild":wilds.pop(), "scatter":scatters[0], "base_bet":value(r"with (\d+) base bet"),
             "trigger":int(bonus[1]), "free_spins":int(bonus[2]),
             "free_initial":value(r"free spins feature, the two win multipliers are x(\d+)"),
             "free_increment":value(r"during any free spin, whenever .*? increased by (\d+)"),
             "coins":gameinfo["cs"], "levels":gameinfo["ml"],
             "thresholds":[gameinfo["wt"][k] for k in ("mw","bw","mgw","smgw")], "opening":openings, "refill":refills}
    audit = []
    prev = None
    counters = Counter()
    for i,s in enumerate(steps):
        if s["st"]==1:
            prev, counters = None, Counter()
        actual = calculate(model, prev, counters, s["rl"], s["rns"], s["cs"], s["ml"])
        errors = [k for k,v in actual.items() if s.get(k) != v]
        errors.extend(k for k in s.keys()-actual.keys()-{"_wallet_ok"} if s[k] is not None)
        audit.append({"step":i+1,"set":"holdout" if i>=split else "development","state":s["st"],"next":s["nst"],
                      "board_sha256":hashlib.sha256(json.dumps(s["rl"],separators=(",",":")).encode()).hexdigest(),
                      "stake":s["tb"],"captured_win":s["tw"],"calculated_win":actual["tw"],
                      "capture_wallet_matches":s["_wallet_ok"],"differences":errors})
        prev = actual
    return model,audit


def generate(model,seed,coin,level):
    if coin not in model["coins"] or level not in model["levels"]:
        raise RuleGap("下注面额或等级不在原版 GameInfo 允许范围")
    rng = random.Random(seed)
    steps, counters = [], Counter()
    cols = reels_of(model["heights"])
    normal, tumble, free, free_tumble = model["states"]
    while len(steps) < 256:
        previous = steps[-1] if steps else None
        state = previous["nst"] if previous else normal
        label = "free" if state in (free, free_tumble) else "normal"
        refill = None
        if state in (tumble, free_tumble):
            cleared = set(previous["wpl"])
            refill = []
            for i,col in enumerate(cols):
                count = sum(pos in cleared for pos in col)
                if count:
                    # 按本轴实际连续片段补位；未观察到该长度时，使用同模式正常轴窗的前缀。
                    observed = [strip for strip in model["refill"][label][i] if len(strip) == count]
                    refill.append(rng.choice(observed or model["opening"][label][i])[:count])
                else:
                    refill.append([])
            board,_,_ = dropped(model, previous, refill)
        else:
            board = [symbol for pool in model["opening"][label] for symbol in rng.choice(pool)]
        step = calculate(model,previous,counters,board,refill,coin,level)
        steps.append(step)
        if step["nst"] == normal:
            return steps
    raise RuleGap("本局长度超过已验证边界，结算前中止")

