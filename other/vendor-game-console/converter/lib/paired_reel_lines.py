"""用原版支付线图、双轴特殊符号和同局的选择结果验算固定线游戏。"""
import random
from decimal import Decimal

from fixed_summoning_lines import _paylines, require
from symbol_ways import audit_step
from ways_engine import require_sample

FAMILY = "fixed-lines-paired-reel-bonus"
GAPS = ["奖励选择、舞狮路径和卷轴按本地模型抽取。原厂概率、RTP 和未观察到的路径分布未验证。"]


def matches(evidence, wording):
    return ({"bf", "lf", "ldf", "rwsp", "wp"} <= set(evidence.get("spin_fields", ()))
            and all(s in wording for s in ("Ball Feature", "Lion Dance Feature", "reels 2 and 4",
                                           "either 2 or 5 times", "either 5 or 10 times")))


def calculate(model, board, coin, level, selection=0, path=None):
    h = model["height"]
    require(len(board) == 5*h, "双轴奖励盘面尺寸不符")
    lion, ball, wild = (model[key] for key in ("lion", "ball", "wild"))
    special = [i for i,n in enumerate(board) if n in (lion,ball)]
    require(all(i//h in (1,3) for i in special) and len({i//h for i in special}) == len(special),
            "双轴奖励符号超出已验证的位置")
    stake = Decimal(str(coin))*level*model["base_bet"]
    unit = Decimal(str(coin))*level
    final = board[:]
    dance = None
    if len(special)==2 and board[special[0]]!=board[special[1]]:
        start, end = sorted(special, key=lambda i: board[i]!=lion)
        require(path and path[0]==start and path[-1]==end and all(type(i) is int and h<=i<4*h for i in path),
                "舞狮路径与两个原始符号不匹配")
        for i in path:
            final[i]=wild
        dance={"lp":start,"bp":end,"lph":path}
    wins, positions, factors = {}, {}, {}
    for n,line in enumerate(model["lines"],1):
        symbol = str(final[line[0]])
        count = 0
        for i in line:
            if final[i] not in (int(symbol),wild):
                break
            count += 1
        factor = model["paytable"].get(symbol,{}).get(str(count),0)
        if factor:
            k=str(n)
            wins[k],positions[k],factors[k]=float(unit*factor),line[:count],factor
    line_win = unit*sum(factors.values())
    total = line_win
    bonuses={"bf":None,"lf":None,"ldf":dance}
    if len(special)==2 and not dance:
        prefix="l" if board[special[0]]==lion else "b"
        options=model["prizes"][prefix]
        require(selection in (0,1), "奖励选择索引无效")
        prize=stake*options[selection]
        bonuses[prefix+"f"]={prefix+"p":special,prefix+"s":selection,"fml":options[selection],
                               "lwa":float(line_win),prefix+"sp":float(prize),
                               prefix+"pz":{str(i):float(stake*m) for i,m in enumerate(options)}}
        total+=prize
    tiers=sum(total>=stake*Decimal(str(k)) for k in model["win_thresholds"])
    return {**model["flags"], **bonuses, "orl":board if dance else None,"rl":final,"wp":positions or None,
            "rwsp":factors or None,"lw":wins or None,"st":1,"nst":1,"ml":level,"cs":coin,"tb":float(stake),
            "tbb":float(stake),"aw":float(total),"tw":float(total),"ctw":float(total),"ssaw":float(total),
            "np":float(total-stake),"gwt":tiers or -1,"ge":[3 if len(special)==2 else 1,11],
            "cwc":int(bool(total)),"pcwc":int(bool(total))}


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None):
    train=steps[:split]
    require(gameinfo.get("mxl")==9 and all(len(s["rl"])==15 for s in steps) and tables
            and all(t==tables[0] for t in tables), "缺少相符的九条支付线、15 格盘面或赔付表")
    ids={}
    for name,prefix in (("lion","l"),("ball","b")):
        symbols={s["rl"][i] for s in train if s.get(prefix+"f") for i in s[prefix+"f"][prefix+"p"]}
        require_sample(symbols,"缺少双轴同种符号及选奖结果来确定符号编号")
        require(len(symbols)==1,"双轴同种符号选奖对应多个符号编号")
        ids[name]=symbols.pop()
    replacements={s["rl"][i] for s in train if s.get("ldf") for i in s["ldf"]["lph"]}
    require_sample(replacements,"缺少异种符号触发到 Wild 替换的同局证据")
    require(len(replacements)==1 and len(set(ids.values())|replacements)==3,"Wild 与两个特殊符号的编号不能唯一对应")
    ids["wild"]=replacements.pop()
    normal=sorted({v for s in train for v in s["rl"]}-set(ids.values()))
    require(len(normal)==len(tables[0]),"普通符号数量与赔付表不符")
    flags={k:train[0][k] for k in ("wk","wt","pf","wid","it","imw","ocr","mr","bns","fs","fstc") if k in train[0]}
    model={"schema":1,"family":FAMILY,**ids,"base_bet":9,"width":5,"height":3,"flags":flags,
           "lines":_paylines(directory,manifest,5,3,9,sources=line_sources),"paytable":dict(zip(map(str,normal),tables[0])),
           "coins":gameinfo["cs"],"levels":gameinfo["ml"],"prizes":{"b":[2,5],"l":[5,10]},
           "win_thresholds":[gameinfo["wt"][k] for k in ("mw","bw","mgw","smgw")],
           "pools":[[(s.get("orl") or s["rl"])[3*c:3*c+3] for s in train] for c in range(5)]}
    audit=[]
    for i,s in enumerate(steps):
        out=calculate(model,s.get("orl") or s["rl"],s["cs"],s["ml"],
                      (s.get("lf") or {}).get("ls",(s.get("bf") or {}).get("bs",0)),(s.get("ldf") or {}).get("lph"))
        diff=[k for k in sorted(set(out)|set(s)) if k!="_wallet_ok" and out.get(k)!=s.get(k)]
        audit.append(audit_step(i,split,s,out["tw"],diff))
    return model,audit


def generate(model, seed, coin, level):
    rng=random.Random(seed)
    board=[v for pool in model["pools"] for v in rng.choice(pool)]
    path=None
    if model["lion"] in board and model["ball"] in board:
        start,end=board.index(model["lion"]),board.index(model["ball"])
        path=[start,6+rng.randrange(3),end]
    return [calculate(model,board,coin,level,rng.randrange(2),path)]
