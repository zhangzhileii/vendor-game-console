"""核算固定路数的不等高轴、末步倍乘和满月奖励。权重为本地列抽样。"""
from collections import Counter
from copy import deepcopy
import random

from symbol_ways import audit_step, check_bet, checked_model, common_model, decimal, paytable, require, score, win_tier
from ways_engine import require_sample

FAMILY = "ways-cascade-moon-bonus"
HEIGHTS = (4, 5, 5, 5, 5, 4)
PRIZE, DOUBLE, ABSORB, ADD = 21, 22, 23, 24
GAPS = ["购买奖励的报价与单次扣款、最高派彩提前截断未逐局验证。",
        "奖励过程展示值与最终钱包派奖使用不同单位，未观察的下注档需补抓奖励显示。"]


def matches(evidence, wording):
    return ("wdp" in evidence.get("spin_fields", ()) and "mp" in evidence.get("spin_fields", ())
            and "Blue Moon" in wording and "Red Moon" in wording and "Yellow Moon" in wording)


def reels(board):
    require(len(board) == sum(HEIGHTS), "不等高轴盘面尺寸不符")
    result, start = [], 0
    for height in HEIGHTS:
        result.append([(board[j], [j]) for j in range(start, start + height)])
        start += height
    return result


def moon_update(previous, arrivals, targets):
    state = deepcopy(previous)
    for sym in state.values():
        if sym[0] != PRIZE:
            sym[1] = (sym[1] - 1) % 5
    require(not (state.keys() & arrivals.keys()), "月亮奖励的新符号覆盖已占用位置")
    state.update(deepcopy(arrivals))
    active = sorted((int(k) for k, v in state.items() if v[1] == 0),
                    key=lambda i: ((ABSORB, DOUBLE, ADD).index(state[str(i)][0]), i))
    changed = {}
    for i in active:
        key = str(i)
        kind = state[key][0]
        if kind == ABSORB:
            state[key][2] = sum(v[2] for v in state.values())
            changed[key] = state[key]
        elif kind == DOUBLE:
            hits = targets(key, state)
            require(len(hits) == 3 and all(str(n) in state and str(n) != key for n in hits),
                    "黄月亮的三次翻倍位置未能匹配")
            for n in hits:
                k = str(n)
                state[k][2] *= 2
                changed[k] = state[k]
        else:
            for k, v in state.items():
                if k != key:
                    v[2] += 1
                changed[k] = v
    return state, active, changed


def compile_family(steps, gameinfo, tables, wording, split):
    require(all(x in wording for x in ("20 base bet", "4 rows in reels 1 and 6", "4 or more Scatter",
                                       "3 bonus spins", "3 randomly selected", "added together")),
            "缺少不等高轴、三月亮、重置次数或累乘文字规则")
    train = steps[:split]
    model = common_model(gameinfo, train)
    table = paytable(tables, range(3, 12))
    pays, bonuses, money = [], [], []
    for s in train:
        if s["st"] == 1:
            pays.append([[x for x, _ in column] for column in reels(s["rl"])])
        money.extend((s.get("mp") or {}).values())
        if s["st"] == 2:
            bonuses.append(list(s["fs"]["ms"].values()))
    require_sample(pays and money and bonuses, "缺少付费开局、倍数符号或月亮奖励的样本")
    moon_amounts = {}
    for s in train:
        if s["st"] == 2 and s["fs"]["am"]:
            key = str((decimal(s["cs"]) * s["ml"]).normalize())
            unit = float(decimal(s["ctw"]) / s["fs"]["am"])
            require(moon_amounts.setdefault(key, unit) == unit, "同档奖励显示的单位值发生变化")
    model.update(family=FAMILY, paytable=table, pools=[list(cols) for cols in zip(*pays)], multipliers=money,
                 incoming=bonuses, bonus_units=moon_amounts, gaps=GAPS,
                 local_weights="各列独立抽样；月亮到达数量及初始值使用建模集的经验频数。")
    total = decimal(0)
    paid = decimal(0)
    previous = None
    audit = []
    for i, s in enumerate(steps):
        d = []
        stake = decimal(s["cs"]) * s["ml"] * 20
        if s["st"] == 1:
            total = paid = decimal(0)
        if s["st"] == 2:
            require(previous and previous["fs"], "奖励链缺少触发盘面")
            z = s["fs"]
            prev = previous["fs"]
            state, active, changed = moon_update(prev["ams"] or prev["ss"], z["ms"],
                                                lambda key, _: z["dtp"][key])
            amount = sum(tile[2] for tile in state.values())
            left = 3 if z["ms"] else prev["s"] - 1
            win = stake * amount if left == 0 else decimal(0)
            if (state != z["ams"] or active != z["tfp"] or changed != z["msmc"] or amount != z["am"]
                    or left != z["s"] or (1 if left == 0 else 2) != s["nst"]
                    or decimal(s["ctw"]) != amount * decimal(moon_amounts.get(str((stake / 20).normalize()), -1))
                    or s["rl"] != [state.get(str(j), [-1])[0] for j in range(28)]):
                d.append("满月生效顺序、剩余次数或奖金")
        else:
            result = score(reels(s["rl"]), [], table, s["cs"], s["ml"])
            d += [k for k in ("wp","lw","snww","rwsp") if result[k] != s.get(k)]
            base = sum(map(decimal, (result["lw"] or {}).values()), decimal(0))
            total += base
            factor = max(1, sum(s["mp"].values())) if s["st"] == 4 else 0
            win = total * factor if not base else decimal(0)
            nst = 4 if base else 2 if s["rl"].count(1) >= 4 else 1
            if s["st"] == 4:
                require(previous and previous["nst"] == 4, "连消开头缺少上一屏")
                removed = set(previous["wpl"])
                rebuilt = []
                for col, added in zip(reels(previous["rl"]), s["rns"]):
                    rebuilt.extend(added)
                    rebuilt.extend(icon for icon,pos in col if pos[0] not in removed)
                if rebuilt != s["rl"]:
                    d.append("原盘消除与下一屏补位")
            if (s["gm"] != factor or decimal(s["ctw"]) != base or nst != s["nst"]
                    or s["sc"] != s["rl"].count(1) or (s["nst"]==2 and set(s["fs"]["ss"]) !=
                    {str(k) for k, x in enumerate(s["rl"]) if x == 1})):
                d.append("末步倍乘、掉落或奖励触发")
        paid += win
        if (decimal(s["tw"]) != win or decimal(s["aw"]) != paid or decimal(s["tb"]) !=
                (stake if s["st"] == 1 else 0)):
            d.append("下注、步骤或整局派彩")
        audit.append(audit_step(i, split, s, win, d))
        previous = s
    checked_model(steps, split, audit)
    return model, audit


def generate(model, seed, coin, level):
    stake = check_bet(model, coin, level)
    rng = random.Random(seed)
    reel = [list(rng.choice(pool)) for pool in model["pools"]]
    board = sum(reel, [])
    mp = {str(j): rng.choice(model["multipliers"]) for j,x in enumerate(board) if x == 2}
    columns_removed, rns, fs = [], None, None
    chain, counts, total, paid = [], Counter(), decimal(0), decimal(0)
    stage = 1
    for _ in range(512):
        if stage != 1:
            counts[str(stage)] += 1
        bet = stake if stage == 1 else decimal(0)
        if stage == 2:
            start = fs["ams"] or fs["ss"]
            vacant = [str(i) for i in range(28) if str(i) not in start]
            rng.shuffle(vacant)
            arrivals = dict(zip(vacant, rng.choice(model["incoming"])))
            dtp = {}
            def choose(key, tiles):
                dtp[key] = rng.choices([int(k) for k in tiles if k != key], k=3)
                return dtp[key]
            tiles, active, changed = moon_update(start, arrivals, choose)
            amount = sum(x[2] for x in tiles.values())
            remaining = 3 if arrivals else fs["s"] - 1
            win = stake * amount if not remaining else decimal(0)
            fs = {"ams":tiles, "ss":fs["ss"] if not fs["ams"] else {}, "ms":arrivals, "tfp":active,
                  "msmc":changed,"dtp":dtp,"ts":3,"s":remaining,"am":amount,"aw":float(win)}
            board = [tiles.get(str(j), [-1])[0] for j in range(28)]
            nxt = 2 if remaining else 1
            quote = model["bonus_units"].get(str((stake / 20).normalize()))
            require(quote is not None, "该下注档的奖励过程金额单位缺少原版样本；整局未扣款")
            ctw = decimal(quote) * amount
            details = dict(wp=None,lw=None,rwsp=None,snww=None,gm=0,sc=0,mp=None,wdp=None,wpl=None,rns=None)
            shown = win
        else:
            if stage == 4:
                p, next_mp, new_cols, rns = 0, {}, [], []
                for i, col in enumerate(reel):
                    keep = [(x, mp.get(str(p+j))) for j,x in enumerate(col) if p+j not in columns_removed]
                    added = rng.choice(model["pools"][i])[:len(col)-len(keep)]
                    new = [(x, rng.choice(model["multipliers"]) if x == 2 else None) for x in added] + keep
                    new_cols.append([x for x,_ in new])
                    next_mp.update({str(p+j):v for j,(x,v) in enumerate(new) if x == 2})
                    rns.append(added)
                    p += len(col)
                reel, mp = new_cols, next_mp
            board = sum(reel, [])
            result = score(reels(board), [], model["paytable"], coin, level)
            ctw = sum(map(decimal, (result["lw"] or {}).values()), decimal(0))
            total += ctw
            factor = max(1, sum(mp.values())) if stage == 4 else 0
            win = decimal(0) if ctw else total * factor
            count = board.count(1)
            nxt = 4 if ctw else 2 if count >= 4 else 1
            if nxt == 2:
                initial = {str(i): [PRIZE, -1, rng.randint(1,3)] for i,x in enumerate(board) if x == 1}
                fs = {"ss":initial,"dtp":None,"s":3,"ams":{},"aw":0,"ms":{},"am":0,"msmc":{},"tfp":[],"ts":3}
            won = [p for group in (result["wp"] or {}).values() for p in group]
            columns_removed = set(won)
            shown = total if ctw else win
            details = {k:result[k] for k in ("wp","lw","snww","rwsp")}
            details.update(gm=factor,sc=count,mp=mp,wdp=[j for j,x in enumerate(board) if x==0],wpl=won,rns=rns)
        paid += win
        require(paid < stake * 10000, "达到封顶边界，整局未扣款")
        step = {**model["flags"], **details, "st":stage, "nst":nxt, "cs":coin, "ml":level, "rl":board, "orl":board,
                "tb":float(bet), "tbb":float(bet), "np":float(win-bet), "tw":float(win), "ctw":float(ctw),
                "aw":float(paid), "ssaw":float(shown), "fs":fs, "fstc":dict(counts) or None,
                "cwc":int(bool(win)), "pcwc":0, "gwt":win_tier(model,win,stake), "ge":[2 if nxt == 2 else 1,11]}
        chain.append(step)
        if nxt == 1:
            return chain
        stage = nxt
    raise ValueError("本地回合超过验证长度")

