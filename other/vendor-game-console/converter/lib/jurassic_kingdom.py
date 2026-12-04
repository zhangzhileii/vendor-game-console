"""按恐龙帝国自身的规则和建模段提取新局抽样素材，留出段只用于核算。"""
from original_payout_audit import jurassic_free_progress, symbol_table
from symbol_ways import require
from ways_engine import columns, require_sample


FAMILY = "jurassic-grouped-ways"
GAPS = ["各列按本款开发段抽样。缺少某个补入尺寸时采用同模式同列已观察的入场块；厂商权重、RTP、购买奖励与封顶结算尚未核实。"]


def matches(identity, wording):
    clues = ("Jurassic Kingdom", "6-reel, 6-row", "20 base bet", "Wilds-on-the-Way",
             "gold-framed symbol", "multiplier to x5", "with 8 free spins",
             "2 more free spins", "at the end of every free spin", "+1 symbol")
    return identity == ("jurassic-kingdom", "v4") and all(clue in wording for clue in clues)


def _shapes(step):
    board = step["orl"]
    groups, borders = step.get("esb") or {}, step.get("ebb") or {}
    require(len(board)==36 and groups.keys()==borders.keys(), "恐龙帝国组合格与边框编号不符")
    reels = []
    for col in columns(board, groups, 6):
        shapes = []
        for symbol, key, cells in col:
            require(type(symbol) is int and 0<=symbol<=12, "恐龙帝国的符号编号超出已核实范围")
            kind, life = 0, 0
            if key is not None:
                border = borders[key]
                kind, life = border.get("bt"), border.get("ls")
                require(2<=len(cells)<=4 and (kind,life) in ((1,1),(1,2),(2,1))
                        and border.get("fp",0)==cells[0] and border.get("lp")==cells[-1],
                        "恐龙帝国组合格的边框类型或坐标不符")
            shapes.append([symbol,len(cells),kind,life])
        reels.append(shapes)
    return reels


def build_model(steps, info, tables):
    require(info["mxl"]==20, "恐龙帝国基础注数与原版规则不符")
    openings = [[[] for _ in range(6)] for _ in range(2)]
    refills = [[[] for _ in range(6)] for _ in range(2)]
    silver_symbols = []
    previous = None
    for step in steps:
        phase = step["st"]
        require(phase in (1,4,21,22), "恐龙帝国出现未知的回合阶段")
        mode = int(phase in (21,22))
        reels = _shapes(step)
        if phase in (1,21):
            for pool,reel in zip(openings[mode],reels):
                pool.append(reel)
        else:
            require(previous and previous["nst"]==phase, "恐龙帝国掉落缺少本轮前一步")
            result = step.get("rs") or {}
            incoming, new_groups = result.get("rns"), result.get("rnebk")
            require(isinstance(incoming, list) and isinstance(new_groups, list)
                    and len(incoming)==len(new_groups)==6, "恐龙帝国缺少六列补位记录")
            for col,(reel,symbols,keys) in enumerate(zip(reels,incoming,new_groups)):
                n = len(symbols)
                start = 6*col
                require(n<=6 and step["orl"][start:start+n]==symbols, "补入符号与恐龙帝国原始盘面不符")
                seen = {k for k,cells in (step.get("esb") or {}).items() if start<=cells[0]<start+n}
                require(seen==set(map(str,keys)), "补入组合块与新块编号不符")
                for shape in reel:
                    if not n:
                        break
                    require(shape[1]<=n, "恐龙帝国补位区域截断了原有组合块")
                    refills[mode][col].append(shape)
                    n -= shape[1]
            for k,change in (result.get("esst") or {}).items():
                old = (previous.get("ebb") or {}).get(k)
                require(old and old["bt"]==1 and old["ls"] in (1,2), "边框替换缺少前一步对应的金框或银框")
                new = change.get("ns",0)
                if old["ls"]==2:
                    require(type(new) is int and 2<=new<=12, "银框升级后的普通符号无效")
                    silver_symbols.append(new)
                else:
                    require(new==0, "中奖金框未转换成百搭符号")
        previous = step

    for mode in range(2):
        for opening,refill in zip(openings[mode],refills[mode]):
            require_sample(opening, "请保留同一次启动下普通局和免费局的入场盘面")
            sizes = {shape[1] for shape in refill}
            refill.extend(shape for reel in opening for shape in reel if shape[1] not in sizes)
            require_sample(any(shape[1]==1 for shape in refill), "需要本款该模式、该列的单格符号以填满补位")
    require_sample(silver_symbols, "请保存银框中奖并在下一步转为普通符号的原包")
    return dict(schema=1,family=FAMILY,implementation="jurassic_kingdom",width=6,height=6,
                base_bet=20,coins=info["cs"],levels=info["ml"],paytable=symbol_table(tables,range(2,13)),
                flags={k:steps[0][k] for k in ("pf","wt","wk")},
                win_thresholds=[info["wt"][k] for k in ("mw","bw","mgw","smgw")],
                reels=openings,refills=refills,silver_symbols=silver_symbols)


def compile_family(steps, gameinfo, tables, wording, split):
    from emitter import audit_native_steps
    require_sample(0 < split < len(steps) and steps[split]["st"] == 1,
                   "恐龙帝国需要按完整付费局划分开发段和独立留出段")
    require_sample(jurassic_free_progress(steps[:split],packed=True)["closed_features"]>0,
                   "训练段需有完整结束的免费局，奖励结束后保留独立有奖和零奖局")
    model = build_model(steps[:split],gameinfo,tables)
    return model, audit_native_steps(model,steps,split)
