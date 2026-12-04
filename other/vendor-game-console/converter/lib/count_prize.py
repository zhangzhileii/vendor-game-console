"""按全盘同符号个数计奖，连续消除激活位置并产生奖品。"""
from collections import Counter
from decimal import Decimal
import json
import random
import re

from symbol_ways import audit_step, checked_model, require
from ways_engine import require_sample


FAMILY = "anywhere-count-activated-prizes"
GAPS = ["需补抓至少三个 Scatter 触发的免费旋转、续局和终局；涉及此分支时在整局扣款前报告。",
        "需补抓激活位置合并成 2×2 或更大方块、非已见奖励倍率、购买免费旋转及封顶的完整回包。"]


def tier_keys(section):
    prefix, tier = {"payout_table_high": ("h","HIGH"), "payout_table_medium": ("m","MED"),
                    "payout_table_low": ("l","LOW")}[section["id"]]
    result = []
    for item in section.get("content", []):
        icon = item.get("img_src") if isinstance(item, dict) else None
        match = re.search(r"(?:^|\s)" + prefix + r"([1-9][0-9]?)_[a-z0-9_]+$", icon or "")
        if not match:
            return []
        result.append(tier + "_" + match[1])
    return result


def game_constant_module(directory, manifest):
    """只展开本款原始主脚本 GameConstant 中的字符串字面量。"""
    import ast
    import hashlib
    from pg_schema import TABLE, LOOKUP, MODULE, _aliases
    root = manifest["entry"]["path"].rsplit("/", 1)[0]
    candidates = [a for a in manifest["assets"] if re.fullmatch(re.escape(root) +
                  r"/assets/main/index(?:[.-][\w-]+)?\.js", a["path"]) and a["output_bytes"] <= 8*1024*1024]
    if len(candidates) != 1:
        return "", "", {}
    asset = candidates[0]
    raw = (directory / asset["file"]).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == asset["source_sha256"], "游戏符号主脚本摘要不一致")
    script = raw.decode("utf-8-sig")
    modules = list(MODULE.finditer(script))
    matches = [i for i,m in enumerate(modules) if m[1] == "GameConstant"]
    if len(matches) != 1:
        return "", "", {}
    i = matches[0]
    part = script[modules[i].end():modules[i+1].start() if i+1 < len(modules) else len(script)]
    table, lookup = TABLE.search(script), LOOKUP.search(script)
    if table and lookup and table[1] == lookup[3] and len(table[3]) <= 2_000_000:
        words, offset = ast.literal_eval(table[3]), int(lookup[5], 16)
        aliases = _aliases(_aliases({lookup[1]}, script[:modules[0].start()]), part)
        def resolve(m):
            pos = int(m[2],16) - offset
            return repr(words[pos]) if m[1] in aliases and 0 <= pos < len(words) else m[0]
        part = re.sub(r"\b(\w+)\((0x[0-9a-f]+)\)", resolve, part)
        part = re.sub(r"'([A-Za-z0-9_]+)'((?:\+'[A-Za-z0-9_]+')+)",
                      lambda m: "'" + m[1] + "".join(re.findall(r"\+'(\w+)'",m[2])) + "'", part)
    return part, script, {"path":asset["path"], "sha256":asset["source_sha256"]}


def client_symbol_enum(directory, manifest):
    """只从游戏自身的 GameConstant 静态模块读取符号枚举。"""
    part, _, reference = game_constant_module(directory, manifest)
    ids = {}
    for label, number in re.findall(r"\['(SCATTER|(?:HIGH|MED|LOW)_\d+)'\]=(0x[\da-f]+|\d+)\]='\1'", part):
        value = int(number, 0)
        require(ids.setdefault(label,value) == value, "同一符号名称出现不同编号")
    require(len(ids)==len(set(ids.values())), "游戏符号枚举编号重叠")
    return ids, reference


def matches(evidence, wording):
    return ({"cp","pcp","cm","cip","wbcp","wpl","mp"} <= set(evidence["spin_fields"]) and
            "matching symbols appearing anywhere" in wording and "Prize Symbols Feature" in wording)


def _step(model, previous, board, incoming, coin, level, choose):
    unit = Decimal(str(coin))*level
    stake = unit*model["base_bet"]
    scatter = board.count(model["scatter"])
    require(scatter < model["free_trigger"], GAPS[0])
    wp = {}
    factor = 0
    for symbol, count in Counter(board).items():
        if symbol == model["scatter"]:
            continue
        row = model["paytable"][str(symbol)]
        if str(count) in row:
            wp[str(symbol)] = [i for i,x in enumerate(board) if x == symbol]
            factor += row[str(count)]
    won = sorted(i for v in wp.values() for i in v)
    prior = set((previous or {}).get("mp") or [])
    fully = {v[0] for v in ((previous or {}).get("cp") or {}).values()} | (prior & set(won))
    for col in range(model["width"]-1):
        for row in range(model["height"]-1):
            i = col*model["height"]+row
            require(not {i,i+1,i+model["height"],i+model["height"]+1} <= fully, GAPS[1])
    cp = {str(j):[i] for j,i in enumerate(sorted(fully, reverse=True))}
    mp = sorted(prior | set(won))
    prize = {}
    if cp and not won:
        for key in cp:
            prize[key] = Decimal(str(choose(key)))
            require(prize[key] in [Decimal(str(x)) for x in model["single_prizes"]], "奖品倍率尚未通过开发集验证")
    cash = {k:v*stake for k,v in prize.items()}
    symbol_win = unit*factor
    extra = sum(cash.values(), Decimal(0))
    paid = symbol_win + extra
    total = Decimal(str((previous or {}).get("aw",0))) + paid
    debit = 0 if previous else stake
    require(total < stake*model["max_win"], "封顶状态尚缺完整回包")
    result = dict(model["flags"], st=4 if previous else 1,nst=4 if won else 1,
                  cs=coin,ml=level,rl=board,orl=board,sc=scatter,ssaw=float(total),cip=float(extra),
                  wbcp=float(total-extra),aw=float(total),tb=float(debit),tbb=float(stake),tw=float(paid),
                  np=float(paid-debit),ge=model["events"]["prize" if prize else "ordinary"])
    if won:
        result.update(wp=wp,wpl=won)
    if mp: result["mp"] = mp
    if cp: result["cp"] = cp
    if prize: result.update(pcp=cp, cv={k:float(v) for k,v in cash.items()},cm={k:float(v) for k,v in prize.items()})
    if incoming is not None: result["rns"] = incoming
    return result


def _gravity(model, prior, added):
    height = model["height"]
    removed = set(prior["wpl"])
    board = []
    require(len(added)==model["width"], "新增符号列数不符")
    for col,group in enumerate(added):
        keep = [prior["rl"][i] for i in range(col*height,(col+1)*height) if i not in removed]
        require(len(group)+len(keep)==height,"新增符号数与上一屏消除数量不符")
        board.extend([*group,*keep])
    return board


def compile_family(steps, gameinfo, tables, wording, split):
    require(tables and all(t == tables[0] for t in tables), "需要同版九个普通符号的完整赔付表")
    keys = [k for values in re.findall(r"PAYTABLE_KEYS=([A-Z_0-9,]+)", wording) for k in values.split(",")]
    symbol_map = re.search(r"SYMBOL_ENUM=(\{[^{}]+\})", wording)
    require(symbol_map and len(keys)==len(tables[0])==len(set(keys)), "赔付表素材名称与游戏脚本符号枚举未一一对应")
    ids = json.loads(symbol_map[1])
    require("SCATTER" in ids and all(k in ids for k in keys), "脚本缺少赔付表对应的符号编号")
    constraints = [r"5 by 6 symbols",r"8 or more matching symbols",r"20 base bet",r"3 Scatter symbols",
                   r"partially activated",r"second time, it will be fully activated",
                   r"single Prize symbol will award %\{0\.25\}x to 1x",r"%\{5000\}x"]
    require(all(re.search(term,wording,re.I) for term in constraints), "缺少同版尺寸、下注、激活、触发或封顶规则")
    train = steps[:split]
    groups = [s["rl"] for s in train if s["st"]==1]
    prize = sorted({v for s in train for v in (s.get("cm") or {}).values()})
    require_sample(prize,"缺少单格奖品倍数的结算证据")
    require(all(0.25<=v<=1 for v in prize),"单格奖品倍数超出当前支持范围")
    flags = {k:train[0][k] for k in ("pf","wt","wk","wid")}
    events = {}
    for s in train:
        name = "prize" if s.get("cm") else "ordinary"
        require(events.setdefault(name, s["ge"]) == s["ge"], "同类结算的事件标志不一致")
    height,width = 5,6
    require(all(len(b)==height*width for b in groups), "盘面尺寸与规则不符")
    model = dict(schema=1, family=FAMILY, base_bet=20, coins=gameinfo["cs"], levels=gameinfo["ml"],
                 flags=flags,events=events,width=width,height=height,free_trigger=3,max_win=5000,
                 scatter=ids["SCATTER"], paytable={str(ids[k]):row for k,row in zip(keys,tables[0])},
                 pools=[[b[i*height:(i+1)*height] for b in groups] for i in range(width)],
                 single_prizes=prize,gaps=GAPS,
                 local_weights="按开发集的同列窗口独立抽取盘面；单格奖品采用已核对的倍率。")
    audit = []
    prev = None
    for i,s in enumerate(steps):
        if s["st"]==1: prev = None
        incoming=s.get("rns")
        board=_gravity(model,prev,incoming) if prev else s["rl"]
        got=_step(model,prev,board,incoming,s["cs"],s["ml"],lambda key:s["cm"][key])
        diff=[k for k in s.keys() | got.keys() if k != "_wallet_ok" and got.get(k) != s.get(k)]
        audit.append(audit_step(i,split,s,got["tw"],sorted(diff)))
        prev=got
    checked_model(steps,split,audit)
    return model,audit


def generate(model, seed, coin, level):
    rng=random.Random(seed)
    previous=None
    chain=[]
    for _ in range(128):
        reels=[rng.choice(pool) for pool in model["pools"]]
        added=None
        if previous:
            h=model["height"]
            removed=Counter(i//h for i in previous["wpl"])
            added=[col[:removed[i]] for i,col in enumerate(reels)]
            board=_gravity(model,previous,added)
        else:
            board=[x for col in reels for x in col]
        previous=_step(model,previous,board,added,coin,level,lambda _:rng.choice(model["single_prizes"]))
        chain.append(previous)
        if previous["nst"]==1: return chain
    require(False,"连消步数超限")
