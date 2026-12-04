"""独立生成带顶部横轴的组合格路数、边框升级、猫倍数与可重触发免费旋转。"""
from collections import Counter
from math import prod
import random

from symbol_ways import audit_step, check_bet, checked_model, common_model, decimal, paytable, require, score, win_tier
from ways_engine import columns, RuleGap, require_sample

FAMILY = "top-reel-framed-ways"
GAPS = ["购买免费旋转的价格及交易、超出样本的封顶展示未逐局验收。"]


def matches(evidence, wording):
    return ("trl" in evidence.get("spin_fields", ()) and "lcc" in evidence.get("spin_fields", ())
            and "Cat Symbol Multiplier" in wording and "silver frame" in wording)


def layout(board, groups):
    require(len(board) == 30, "顶部横轴的主盘面尺寸不符")
    return [[(x, cells) for x, _, cells in col] for col in columns(board, groups, 5)]


def cat_positions(s):
    board, top = s["rl"], s["trl"]
    if s["st"] in (1,21):
        return [j for j,x in enumerate(board) if x == 2], [j for j,x in enumerate(top) if x == 2]
    rs = s["rs"]
    cells = [col*5 + j for col, seq in enumerate(rs["rns"]) for j,x in enumerate(seq) if x == 2]
    for key, change in rs["esst"].items():
        if change["ns"] == 2:
            cells.extend(s["esb"][key])
    upper = [4-len(rs["trns"])+j for j,x in enumerate(rs["trns"]) if x == 2]
    return cells, upper


def calc(s, table, previous_cats):
    reels = layout(s["rl"], s["esb"])
    upper = s["trl"]
    fields = score(reels, upper, table, s["cs"], s["ml"])
    cells, top = cat_positions(s)
    cats = previous_cats + sum(pos[0] in cells for col in reels for _,pos in col) + len(top)
    factor = max(1,2*cats) if s["st"] in (1,4) else 2+2*cats
    unit_win = sum(map(decimal, (fields["lw"] or {}).values()), decimal(0))
    amount = unit_win * factor
    scatters = sum(x == 1 for col in reels for x,_ in col) + upper.count(1)
    extra = 10 + 2*(scatters-4) if not amount and scatters >= 4 else 0
    ways = [len(col) + int(0 < i < 5) for i,col in enumerate(reels)]
    hit = {p for seq in (fields["wp"] or {}).values() for p in seq}
    kept = {k:p for k,p in s["esb"].items() if p[0] not in hit or s["ebb"][k]["bt"] == 1}
    frames = {k:dict(s["ebb"][k]) for k in kept}
    protect = set()
    for k,p in kept.items():
        if p[0] in hit:
            protect.update(p)
            frames[k]["ls"] = 1
    destroyed = sorted(hit - protect)
    top_hit = sorted({p for seq in (fields["twp"] or {}).values() for p in seq})
    fields.update(es=kept, eb=frames, lcc=cats,lcm=factor,lcrp=sorted(cells) or None,lctp=sorted(top) or None,
                  nowpr=ways, now=prod(ways), ptbr=destroyed or None, tptbr=top_hit or None)
    return fields, amount, unit_win, extra


def new_status(stage, amount, free_left):
    if stage in (1,4):
        return 4 if amount else 21 if free_left else 1
    return 22 if amount else 21 if free_left else 1


def check_cascade(previous, current):
    """把前屏保留的格、已验证的升框转换及本次补位重新拼成两条轴。"""
    rs = current["rs"]
    gone = set(previous["ptbr"] or [])
    won = {p for group in (previous["wp"] or {}).values() for p in group}
    expected_changes = {k for k,pos in previous["es"].items()
                        if pos[0] in won and previous["ebb"][k]["bt"] == 1}
    if expected_changes != set(rs["esst"]):
        return False
    prior = columns(previous["rl"], previous["esb"], 5)
    rebuilt = []
    for i,col in enumerate(prior):
        rebuilt.extend(rs["rns"][i])
        for icon,key,pos in col:
            if pos[0] in gone:
                continue
            if key in expected_changes:
                change = rs["esst"][key]
                allowed = range(2,13) if previous["ebb"][key]["ls"]==2 else (0,)
                if change["os"] != icon or change["ns"] not in allowed:
                    return False
                icon = change["ns"]
            rebuilt.extend([icon] * len(pos))
    upper = [x for j,x in enumerate(previous["trl"]) if j not in (previous["tptbr"] or [])]
    return rebuilt == current["rl"] and upper + rs["trns"] == current["trl"]


def compile_family(steps, gameinfo, tables, wording, split):
    require(all(x in wording for x in ("6-reel, 5-row", "additional reel on top", "20 base bet",
                                       "10 free spins", "2 more free spins","multiplier is x2","gold frame")),
            "未识别顶部横轴、猫倍数、升框或免费局规则")
    train = steps[:split]
    model = common_model(gameinfo, train)
    table = paytable(tables,range(2,13))
    pools = [[] for _ in range(6)]
    free_pools = [[] for _ in range(6)]
    tops, free_tops, refills, top_refill, upgrades = [], [], [[] for _ in range(6)], [], []
    for s in train:
        if s["st"] in (1,21):
            for i,col in enumerate(columns(s["rl"],s["esb"],5)):
                blocks = []
                for icon,key,cells in col:
                    fr = s["ebb"].get(key,{})
                    blocks.append([icon,len(cells),fr.get("bt",0),fr.get("ls",0)])
                (pools if s["st"]==1 else free_pools)[i].append(blocks)
            (tops if s["st"]==1 else free_tops).append(s["trl"])
        else:
            rs = s["rs"]
            for i,values in enumerate(rs["rns"]):
                refills[i].extend(values)
            top_refill.extend(rs["trns"])
            upgrades.extend(v["ns"] for v in rs["esst"].values() if v["ns"] > 1)
    require_sample(all(pools) and tops and all(refills) and top_refill and upgrades, "缺少组合格初盘、升框或掉落样本")
    # 样本中首次自然免费旋转可能仅在留出段；同一玩法文字明确免费局沿用基础轴和赌注。
    model.update(family=FAMILY,paytable=table, pools=pools, free_pools=free_pools if all(free_pools) else pools,
                 tops=tops, free_tops=free_tops or tops,refills=refills,top_refill=top_refill,upgrades=upgrades,
                 gaps=GAPS,local_weights="按各主轴独立抽取原版格形和符号。顶部横轴、补位和升框使用本地经验分布。")
    audit = []
    cats = free_left = total_free = 0
    total = spin_win = free_aw = decimal(0)
    previous = None
    for i,s in enumerate(steps):
        d = []
        if s["st"] == 1:
            total = free_aw = decimal(0)
            cats = total_free = free_left = 0
        if s["st"] in (1,21):
            spin_win = decimal(0)
        elif previous is None or previous["nst"] != s["st"] or not check_cascade(previous, s):
            d.append("主轴与横轴的消除、升框与补位")
        if s["st"] == 21:
            free_left -= 1
            if previous and previous["st"] in (1,4):
                cats = 0
        fields,amount,unit_win,extra = calc(s, table, cats)
        for k,v in fields.items():
            if k in ("lcrp","lctp","tptbr","ptbr"):
                same = sorted(v or []) == sorted(s.get(k) or [])
            else:
                same = v == s.get(k)
            if not same:
                d.append(k)
        cats = fields["lcc"]
        free_left += extra
        total_free += extra
        nxt = new_status(s["st"],amount,free_left)
        total += amount
        spin_win += amount
        if s["st"] in (21,22):
            free_aw += amount
        if extra or s["st"] in (21,22):
            fs = {"s":free_left,"ts":total_free,"nosa":extra,"aw":float(free_aw),"lwa":float(unit_win)}
            if fs != s["fs"]:
                d.append("免费次数、重触发或累计派彩")
        bet = decimal(s["cs"])*s["ml"]*20 if s["st"]==1 else decimal(0)
        if (nxt != s["nst"] or bet != decimal(s["tb"]) or amount != decimal(s["tw"]) or
            total != decimal(s["aw"]) or spin_win != decimal(s["ssaw"])):
            d.append("下一步状态、下注或派彩")
        audit.append(audit_step(i,split,s,amount,d))
        previous = s
    checked_model(steps,split,audit)
    return model,audit


def flatten(reels):
    board, groups, frames = [], {}, {}
    for col in reels:
        for icon,size,kind,level,key in col:
            first = len(board)
            board.extend([icon]*size)
            if key:
                groups[key] = list(range(first,first+size))
                frames[key] = {"fp":first,"lp":first+size-1,"bt":kind,"ls":level}
    return board,groups,frames


def initial(model, rng, free):
    reels = []
    idx = 0
    for pool in model["free_pools" if free else "pools"]:
        col = []
        for spec in rng.choice(pool):
            key = None
            if spec[1] > 1:
                idx += 1
                key = str(idx)
            col.append([*spec,key])
        reels.append(col)
    return reels,rng.choice(model["free_tops" if free else "tops"])[:]


def drop(model,rng,reels,top,s):
    removed = set(s["ptbr"] or [])
    winners = {p for seq in (s["wp"] or {}).values() for p in seq}
    start = 0
    changed = {}
    drops = []
    for i, col in enumerate(reels):
        kept = []
        for tile in col:
            icon,size,kind,level,key = tile
            if start not in removed:
                if start in winners and kind == 1:
                    new = rng.choice(model["upgrades"]) if level == 2 else 0
                    changed[key] = {"os":icon,"ns":new}
                    tile = [new,size,1 if level==2 else 2,1,key]
                kept.append(tile)
            start += size
        missing = 5 - sum(x[1] for x in kept)
        additions = rng.choices(model["refills"][i], k=missing)
        reels[i] = [[x,1,0,0,None] for x in additions] + kept
        drops.append(additions)
    new_symbols = rng.choices(model["top_refill"], k=len(s["tptbr"] or []))
    upper = [x for j,x in enumerate(top) if j not in (s["tptbr"] or [])] + new_symbols
    _,groups,_ = flatten(reels)
    moves = {k:{"op":pos,"np":groups[k]} for k,pos in s["es"].items() if pos!=groups[k]}
    return upper, {"esst":changed,"espt":moves,"trns":new_symbols,"rns":drops,"bweb":{}}


def generate(model,seed,coin,level):
    stake = check_bet(model,coin,level)
    rng = random.Random(seed)
    chain, counts, stage = [], Counter(), 1
    free_left = total_free = cats = consecutive = 0
    cumulative = free_aw = decimal(0)
    for _ in range(512):
        if stage != 1:
            counts[str(stage)] += 1
        if stage in (1,21):
            spin_win = decimal(0)
            consecutive = 0
            reels,top = initial(model,rng,stage==21)
            rs = None
        else:
            top,rs = drop(model,rng,reels,top,chain[-1])
        if stage == 21:
            free_left -= 1
            if chain[-1]["st"] in (1,4):
                cats = 0
        board,groups,frames = flatten(reels)
        bet = stake if stage==1 else decimal(0)
        step = {**model["flags"],"st":stage,"rl":board,"orl":board,"trl":top,"torl":None,"esb":groups,"ebb":frames,
                "cs":coin,"ml":level,"tb":float(bet),"tbb":float(bet),"rs":rs,"fstc":dict(counts) or None}
        fields,amount,unit_win,extra = calc(step,model["paytable"],cats)
        cats = fields["lcc"]
        total_free += extra
        free_left += extra
        nxt = new_status(stage,amount,free_left)
        cumulative += amount
        spin_win += amount
        free = stage in (21,22)
        free_aw += amount if free else 0
        fs = {"s":free_left,"ts":total_free,"nosa":extra,"aw":float(free_aw),"lwa":float(unit_win)} if extra or free else None
        consecutive = consecutive+1 if amount else 0
        feature = [2 if stage==21 else 1,11]
        if amount and (fields["lcrp"] or fields["lctp"]):
            feature.insert(0,3)
        step.update(fields, nst=nxt, tw=float(amount),ctw=float(amount),aw=float(cumulative),ssaw=float(spin_win),
                    np=float(amount-bet),cwc=consecutive,pcwc=int(bool(amount) and stage in (1,21)),
                    fs=fs,gwt=win_tier(model,amount,stake),ge=feature)
        chain.append(step)
        if nxt == 1:
            return chain
        stage = nxt
    raise RuleGap("生成的连消或免费回合超过受支持的长度，整局未扣款")

