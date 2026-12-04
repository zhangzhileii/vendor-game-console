"""用各游戏自己的规则文件与盘面核算派彩。此报告独立于新局生成及可玩验收。"""
from decimal import Decimal
from itertools import product
from math import prod

from fixed_summoning_lines import _paylines
from symbol_ways import audit_step, decimal, require, score
from ways_engine import RuleGap, columns


# 路由、版本与规则正文同时匹配；相似的主题、字段或盘面宽度都不能代替游戏身份。
GAMES = {
    ("the-queens-banquet", "v2"): ("The Queen's Banquet is a 6-reel", "独立新局补位及协议输出、免费局内再触发、封顶和整局试玩"),
    ("incan-wonders", "v2"): ("Incan Wonders is a 3-reel", "双列变换、满屏倍数锁定、封顶及独立新局生成"),
    ("fortune-snake", "v2"): ("Fortune Snake is a 3-reel", "独立初盘、重转结束条件、额外投注及新局生成"),
    ("shark-bounty", "v2"): ("Shark Bounty is a 5 by 6 symbols combination video slot", "鲨鱼标记生成、合并补位、免费加局与独立新局生成"),
    ("battleground-royale", "v2"): ("Battleground Royale is a 5-reel", "独立初盘、中心变百搭与补位生成、免费再触发和回到普通局"),
    ("win-win-fish-prawn-crab", "v2"): ("Win Win Fish Prawn Crab is a 6-reel", "其他免费触发档、纯 Wild 派彩取舍、补位符号生成和新局状态转换"),
    ("wild-fireworks", "v2"): ("Stacked Wild symbol", "堆叠 Wild 补齐、免费局黏格、消除补位及新局状态转换"),
    ("futebol-fever", "v4"): ("Futebol Fever is a 3-reel, 3-rows video slot", "单轴付费重转、满屏单独派彩与新局生成"),
    ("phoenix-rises", "v2"): ("5, 6 or 7 Free Spins symbols appearing anywhere", "其他免费触发档、免费再触发及独立新局生成"),
    ("emoji-riches", "v2"): ("5 or more symbols touching horizontally or vertically", "保留中奖格的重转、游走 Wild、免费倍数携带及独立新局生成"),
    ("supermarket-spree", "v2"): ("Supermarket Spree", "免费局两枚 Scatter 加五次的实录、其他投注档的逐符号显示及新局生成"),
    ("ways-of-the-qilin", "v2"): ("Wilds-on-the-Way", "银框升级后的随机替换符号、未取样的 Scatter 奖励编码与新局生成"),
    ("heist-stakes", "v2"): ("Unlimited Wild Symbols Feature", "补位符号的生成、免费局重触发和新局生成"),
    ("mask-carnival", "v2"): ("Mask Carnival", "移轴补位、特殊面具、免费加局与新局生成"),
    ("buffalo-win", "v2"): ("Buffalo Win", "扩列、叠符、免费局和扩列结束时的钱包结算"),
    ("gem-saviour", "v2"): ("4 or more Gems touching horizontally or vertically", "四类特殊宝石变换、英雄战斗、宝图寻宝与恢复"),
    ("opera-dynasty", "v2"): ("Red Flag Feature", "新局协议和同一步收集两色旗标后的顺序"),
    ("raider-janes-crypt-of-fortune", "v2"): ("Sticky Wild Symbols", "黏性 Wild 的剩余寿命、免费局及再触发"),
    ("fortune-ox", "v4"): ("Fortune Ox Feature", "重转至中奖、外侧同轴与十倍满屏"),
    ("ganesha-gold", "v4"): ("Ganesha Gold", "免费旋转、收集 Wild 及最后一局结算"),
    ("tornado-rampage", "v4"): ("36 connecting ways (fixed)", "移动金 Wild、重转和免费旋转"),
    ("perfect-strike", "v4"): ("Trophy Symbol", "奖杯锁格、延迟派彩和免费局倍数"),
    ("honey-trap-of-diao-chan", "v2"): ("Dong Zhuo Free Spin", "三种免费玩法及玩家选奖"),
    ("jurassic-kingdom", "v4"): ("Jurassic Kingdom", "升框、掉落、免费加局及累计倍数"),
    ("cocktail-nights", "v4"): ("Cocktail Nights", "金框变 Wild、底部倍数补位和免费重触发"),
}

OX_SYMBOLS = ("paytable_special_symbols", "h_ingots", "h_chest", "h_bag", "h_packets", "h_oranges", "h_crackers")
BOWLING_SYMBOLS = ("h1_ball", "l1_glove", "l2_bottle", "l3_towel", "l4_greenpins", "l5_brownspins", "l6_whitepin")


def missing_original_features(game, steps):
    if game == "win-win-fish-prawn-crab" and not any(x["st"] == 21 for x in steps):
        return ["本段缺完整免费局，请先核对同版归档，保留触发、中奖恢复次数、连消和回普通局。"]
    """只有原文已列明、当前同版导航仍没有的事件，才安排继续采样。"""
    if game == "futebol-fever":
        gaps = []
        if not any(s.get("rc", -1) >= 0 for s in steps):
            gaps.append("请保留同次导航的普通盘、所选轴的实际报价、确认单轴重转后的扣注及结算回包。")
        if not any(len(set(s["rl"])) == 1 for s in steps):
            gaps.append("还缺同一符号占满九格时按满屏奖表结算的盘面与钱包回执。")
        return gaps
    if game == "phoenix-rises":
        from phoenix_rises import missing_features
        return missing_features(steps)
    if game == "supermarket-spree":
        if not any(s["st"] in (21, 22) and (s.get("fs") or {}).get("as") == 5 for s in steps):
            return ["需同局定向补抓免费盘两枚 Scatter、追加 5 次、后续剩余次数到 0 和最终钱包回执。"]
        return []
    if game == "honey-trap-of-diao-chan":
        gaps = []
        singles = {s["st"] for s in steps if s["nst"] == 1 and not s.get("fs")} & {41, 42, 43}
        if len(singles) < 3:
            gaps.append(f"本次导航已见 {len(singles)}/3 种两枚 Scatter 触发的单次奖励结算。")
        choices = set()
        selected_free = False
        for step in steps:
            if step["st"] == 1:
                selected_free = step["rl"].count(1) >= 3
            free = step.get("fs") or {}
            if selected_free and step["nst"] == 1 and free.get("s") == 0:
                choices.add(free.get("ts"))
        missing = [str(count) for count in (8, 10, 12) if count not in choices]
        if missing:
            gaps.append("请保留三枚及以上 Scatter 后的选奖、奖励过程和结束回包。仍缺的初始免费次数为 " + "、".join(missing) + "。")
        return gaps
    if game == "opera-dynasty":
        gaps = []
        flags = {s.get('ft') for s in steps if s['st'] == 1}
        if not ({3,5} <= flags and any(s['st'] == 1 and s.get('ft') == 5 and s.get('oguf') for s in steps)):
            gaps.append("请保存普通局红旗移除 A/K/Q/J 和蓝旗补入 Wild 各自的触发盘面。")
        if not any(s.get("fs") and s["st"] != 1 and s["nst"] == 1 for s in steps):
            gaps.append("缺少免费玩法从触发到结束的这一次原版记录。")
        from opera_transitions import DUAL_FLAG_TARGET, observed_dual_flags
        if not observed_dual_flags(steps):
            gaps.append(DUAL_FLAG_TARGET)
        return gaps
    if game in ("ganesha-gold", "cocktail-nights"):
        if not any(s["st"] > 1 and s["nst"] == 1 and s.get("fs") for s in steps):
            return ["本次导航缺少免费玩法奖励回到普通局的结算回包。"]
    if game=="gem-saviour" and not any(s.get("m",{}).get("pz") for s in steps if s.get("m")):
        return ["本次导航已有宝石消除，还缺战斗击败怪物并派彩的同局回包。"]
    return []


def jurassic_free_progress(steps, *, packed):
    """用本款同一段免费局的相邻原包核对剩余次数、加局与结束。"""
    previous = None
    completed = added = 0
    for i, step in enumerate(steps, 1):
        free = step.get("fs")
        if not free:
            require(previous is None, f"恐龙帝国第 {i} 步免费局记录中断")
            continue
        total = free.get("ts")
        remaining = free.get("s", 0 if packed else None)
        extra = free.get("as", 0)
        require(all(type(v) is int and v >= 0 for v in (total, remaining, extra)) and remaining <= total,
                f"恐龙帝国第 {i} 步免费局次数无法核对")
        if previous is None:
            require(step["st"] not in (21, 22) and step["nst"] == 21 and remaining == total and total >= 8
                    and (total - 8) % 2 == 0, f"恐龙帝国第 {i} 步免费局触发或初始次数需核对")
        else:
            prev_total, prev_remaining, next_state = previous
            require(step["st"] == next_state and total == prev_total + extra and
                    remaining == prev_remaining + extra - int(step["st"] == 21),
                    f"恐龙帝国第 {i} 步免费局加局、掉落或剩余次数与上步不符")
            added += extra
        if step["nst"] == 1:
            require(remaining == 0, f"恐龙帝国第 {i} 步免费局结束仍有未结次数")
            completed += 1
            previous = None
        else:
            previous = total, remaining, step["nst"]
    return {"closed_features": completed, "extra_spins": added}


def symbol_table(tables, numbers):
    require(tables and all(t == tables[0] for t in tables) and len(tables[0]) == len(numbers),
            "原版符号赔率与本款盘面编号不一致")
    return dict(zip(numbers, tables[0]))


def scalar_table(sources, names, numbers):
    values = [v for item in sources for v in item.get("scalar_symbol_values", [])]
    require(values and all(v == values[0] for v in values) and set(names) == set(values[0]),
            "本款原版单值符号表缺少图标或倍率")
    return {k: {"3": values[0][name]} for k, name in zip(numbers, names)}


def fixed_lines(board, lines, table, unit, wild):
    raw, wins, positions = {}, {}, {}
    for line_id, cells in enumerate(lines, 1):
        best = (0, 0)
        for symbol, chart in table.items():
            length = 0
            for position in cells:
                if board[position] not in (symbol, wild):
                    break
                length += 1
            best = max(best, (chart.get(str(length), 0), length))
        factor, length = best
        if factor:
            key = str(line_id)
            positions[key] = cells[:length]
            raw[key] = factor
            wins[key] = float(unit * factor)
    return {"wp": positions, "lw": wins, "rwsp": raw}


def connecting_paths(heights):
    columns_xy = []
    start = 0
    for height in heights:
        columns_xy.append([(start + r, 2*r + max(heights) - height) for r in range(height)])
        start += height
    return [tuple(p for p, _ in path) for path in product(*columns_xy)
            if all(abs(a[1] - b[1]) == 1 for a, b in zip(path, path[1:]))]


TORNADO_PATHS = connecting_paths((3, 4, 5, 4, 3))


def buffalo(step, table, unit, previous):
    board = step["rl"]
    require(len(board) >= 12 and len(board) % 4 == 0 and all(type(v) is int and 0 <= v <= 12 for v in board),
            "美洲野牛盘面列数或符号不符")
    phase = step["st"]
    require(phase in (1,4,21,22), "美洲野牛出现未核实的回合阶段")
    if phase != 1:
        require(previous and previous["nst"]==phase, "扩列或免费局缺少上一阶段")
    if phase in (4,22):
        require(board[:-4]==previous["rl"], "扩列时前一盘面发生改变")
    multiplier = (1 if phase==1 or phase==21 and previous["st"] in (1,4) else
                  previous["gm"] + int(phase in (4,22)))
    positions = {}
    blocks = step.get("es") or {}
    counts = step.get("bsc") or {}
    require(blocks.keys()==counts.keys(), "叠符位置与数量未对应")
    base = Decimal(0)
    for icon, rate in table.items():
        hits = []
        for offset in range(0,len(board),4):
            col = [j for j in range(offset,offset+4) if board[j] in (icon,0)]
            if not col:
                break
            hits.extend(col)
        if not hits or hits[-1]<8:
            continue
        positions[str(icon)]=hits
        n = len(hits) + sum(counts[k]-len(cells) for k,cells in blocks.items() if set(cells).issubset(hits))
        base += n * rate["3"] * unit
    extends = 1 in board[-4:] or any(cells[-1]>=len(board)-4 for cells in positions.values())
    fields = {"wp":positions,"gm":multiplier,"ix":extends,"twbm":0 if extends else float(base)}
    return fields, Decimal(0) if extends else base*multiplier


def tornado(board, step, table, unit):
    require(len(board) == 19 and step.get("nowpr") == [3, 4, 5, 4, 3], "36 条连接的原盘面形状不符")
    before = step["mrl"]
    require(len(before) == 19 and all(type(v) is int and v >= 0 and (not v or b == 0)
            for b, v in zip(board, before)), "金 Wild 的原始倍数位置无效")
    positions, raw, wins = {}, {}, {}
    hit = set()
    for icon, chart in table.items():
        ways = set()
        for path in TORNADO_PATHS:
            length = 0
            for pos in path:
                if board[pos] != icon and (icon == 1 or board[pos] not in (0, 1)):
                    break
                length += 1
            prefix = path[:length]
            if str(length) in chart and any(board[pos] == icon for pos in prefix):
                ways.add(prefix)
        # 同一已延伸的连接只计一次；连续替代符分叉的短尾以已有同前缀的较长奖路结算。
        # 此边界来自本款原回包，仍须在新生成回合和原版玩法验收中分别验证。
        maximal = {w for w in ways if not any(len(v) > len(w) and v[:len(w)] == w for v in ways)}
        paid = [w for w in maximal if not (all(board[p] in (0, 1) for p in w[-2:]) and
                any(len(v) > len(w) and v[:len(w)-1] == w[:-1] for v in maximal))]
        if paid:
            key = str(icon)
            cells = sorted({p for w in paid for p in w})
            positions[key] = [cells]
            factors = [chart[str(len(w))] for w in paid]
            # 原包会按找到分支的先后排列倍率。复算金额使用所有路线，图例比较同一组倍率。
            raw[key] = sorted(set(factors))
            wins[key] = float(unit * sum(factors))
            hit.update(cells)
    multiplier = max(1, sum(before[p] for p in hit))
    after = [max(2, v+1) if board[p] == 0 and p in hit else v for p, v in enumerate(before)]
    return {"wp": positions, "rwsp": raw, "lw": wins, "gm": multiplier, "mraw": after}, total(wins) * multiplier


def total(wins):
    return sum((decimal(v) for v in (wins or {}).values()), Decimal(0))


def ganesha_free_progress(step, remaining, collected):
    # 用触发盘和每次实际出现的 Wild 独立维护计数，避免用回包自报的倍数去证明同一个倍数。
    board = step["rl"]
    free = step.get("fs") or {}
    if step["st"] == 1:
        require(remaining == 0, "象财神上一轮免费旋转尚未结清")
        remaining = {3:12, 4:15, 5:20}.get(board.count(1), 0)
        collected = 0
        require(free.get("ts", 0) == remaining, "Scatter 触发的免费总次数与原版规则不符")
    else:
        require(step["st"] == 2 and remaining > 0 and 1 not in board, "免费旋转缺少起点或出现了未声明的 Scatter")
        remaining -= 1
        collected += board.count(0)
        require((free.get("wf") or {}).get("wc", 0) == board.count(0), "本次收集的 Wild 数与盘面不符")
    require(free.get("s", 0) == remaining and step["nst"] == (2 if remaining else 1),
            "免费旋转剩余次数或返回普通局的状态不符")
    if free:
        meter = free.get("wf") or {}
        require(meter.get("twc", 0) == collected and meter.get("wm") == min(20, 2 + 2 * (collected // 3)),
                "免费玩法剩余步数或累计 Wild 倍数与盘面不符")
    return remaining, collected


def ways_payout(game, step, table, collected):
    if game == "ganesha-gold":
        board, height = step["rl"], 3
    else:
        board, height = step["orl"], 6 if game == "jurassic-kingdom" else 5
    width = 5 if game == "ganesha-gold" else 6
    require(len(board) == width * height, "原版路数盘面尺寸不符")
    reels = [[(symbol, cells) for symbol, _, cells in reel] for reel in columns(board, step.get("esb") or {}, height)]
    calculated = score(reels, [], {str(k): v for k, v in table.items()}, step["cs"], step["ml"])
    fields = {k: calculated[k] for k in ("wp", "rwsp", "lw", "snww")}
    base = total(fields["lw"])
    if game == "ganesha-gold":
        free = step["st"] == 2
        multiplier = min(20, 2 + 2 * (collected // 3)) if free else 1
        fields["ltw"] = float(base)
    else:
        fields.update(bwp=calculated["bwp"], nowpr=[len(col) for col in reels], now=prod(len(col) for col in reels))
        if game == "jurassic-kingdom":
            index = step.get("mi", 0)
            require(step["ma"] == [1, 2, 3, 4, 5] and index in range(5), "恐龙帝国的掉落乘数档位改变")
            multiplier = 1 + index + (step.get("fs") or {}).get("im", 0)
            fields["lwa"] = float(base)
        else:
            row = step["mrl"]
            require(len(row) == 4 and all(type(v) is int and v > 0 for v in row), "底部四个倍数的结构改变")
            wild_columns = {pos // height - 1 for cells in (calculated["wp"] or {}).values() for pos in cells if board[pos] == 0}
            require(all(0 <= n < 4 for n in wild_columns), "参与派彩的 Wild 超出倍数轴")
            multiplier = max(1, sum(row[n] for n in wild_columns)) if base else 0
            fields.update(gm=multiplier, mwp=sorted(wild_columns), twbm=float(base))
    return fields, base * multiplier


def mask_payout(step, table, previous_multiplier):
    board = step["rl"]
    require(len(board) == 20, "假面嘉年华的五列四行盘面尺寸改变")
    reels = [[(board[i], [i]) for i in range(start, start + 4)] for start in range(0, 20, 4)]
    require(not all(any(icon == 0 for icon, _ in col) for col in reels[:3]), "需单独核对连续三列纯 Wild 的派彩")
    result = score(reels, [], table, step["cs"], step["ml"])
    state = step["st"]
    if state == 1:
        multiplier = 1
    elif state == 4:
        multiplier = previous_multiplier + 1
    elif state == 21:
        multiplier = previous_multiplier
    elif state == 22:
        multiplier = previous_multiplier + 2
    else:
        raise RuleGap("假面嘉年华出现尚未核实的移轴状态")
    fields = {k: result[k] for k in ("wp", "rwsp", "lw")}
    fields["gm"] = multiplier
    if result["snww"] or "snw" in step:
        fields["snw"] = result["snww"]
    next_multiplier = 2 if state in (1, 4) and step["nst"] == 21 else multiplier
    return fields, total(fields["lw"]) * multiplier, next_multiplier


def matches_payout_field(step, key, expected, packed):
    if key not in step:
        if not packed:
            return False
        if key in ("wp", "bwp", "twp", "lw", "rwsp", "snww", "mwp"):
            return expected is None or expected == {} or expected == []
        # 本版二进制协议省略默认标量。总派彩 tw 由公共结算协议单独校验。
        return key in ("gm", "ltw", "lwa", "twbm", "ctw", "ssaw") and expected == 0
    actual = step[key]
    if type(expected) is bool:
        return actual is expected
    if isinstance(expected, (int, float, Decimal)):
        return type(actual) in (int, float, Decimal) and actual == expected
    return actual == expected or actual is None and expected in ({}, [])


def qilin_frame_result(step, winning_positions):
    cells_by_block = step.get("esb") or {}
    before = step.get("ebb") or {}
    require(before.keys()==cells_by_block.keys(), "麒麟送宝组合符号与边框编号不符")
    won = {j for positions in (winning_positions or {}).values() for j in positions}
    board = step["orl"][:]
    remaining = {}
    for key,cells in cells_by_block.items():
        frame = before[key]
        kind = (frame.get("bt"),frame.get("ls"))
        require(kind in ((2,1),(1,2),(1,1)) and cells and
                frame.get("fp")==cells[0] and frame.get("lp")==cells[-1],
                "麒麟送宝边框类型或原始位置未适配")
        if won.isdisjoint(cells):
            remaining[key] = frame
        elif kind==(1,2):
            remaining[key] = dict(frame,ls=1)
        elif kind==(1,1):
            for j in cells:
                board[j] = 0
    require(step["rl"]==board and (step.get("eb") or {})==remaining,
            "中奖后的边框升级、百搭或保留盘面与原包不符")


def qilin_cascade(previous, winning_positions, step):
    won = {j for cells in (winning_positions or {}).values() for j in cells}
    blocks = previous.get("esb") or {}
    frames = previous.get("ebb") or {}
    changed = {k for k,cells in blocks.items() if frames[k]["bt"]==1 and not won.isdisjoint(cells)}
    cascade = step.get("rs") or {}
    replacements = cascade.get("esst") or {}
    require(changed==replacements.keys(), "麒麟送宝掉落变换与上一步中奖银框和金框不符")
    board = previous["orl"][:]
    removed = won.copy()
    for k in changed:
        cells = blocks[k]
        old, new = replacements[k].get("os"), replacements[k].get("ns")
        require(type(new) is int and (new==0 if frames[k]["ls"]==1 else 2<=new<=12)
                and all(board[j]==old for j in cells), "麒麟送宝边框替换前后的符号不符")
        removed.difference_update(cells)
        for j in cells:
            board[j] = new
    require(removed==set(previous.get("ptbr") or []), "麒麟送宝应消除的位置与原包不符")
    incoming = cascade.get("rns")
    require(isinstance(incoming,list) and len(incoming)==6, "麒麟送宝缺少六列掉落补位")
    for col,new in enumerate(incoming):
        start = col*6
        kept = [board[j] for j in range(start,start+6) if j not in removed]
        require(isinstance(new,list) and all(type(v) is int for v in new)
                and new+kept==step["orl"][start:start+6], "麒麟送宝掉落补位无法还原下一盘")


def fireworks_payout(step, table):
    board = step["rl"]
    require(len(board)==20 and all(type(x) is int and 0<=x<=10 for x in board), "火树赢花盘面规格不符")
    # 每列最上方是备用格。仅下方三格参与 243 路计奖。
    reels = [range(i+1,i+4) for i in range(0,20,4)]
    require(not any(board[i]==0 for reel in reels[:2] for i in reel), "前两轴出现规则外 Wild")
    unit = decimal(step["cs"])*decimal(step["ml"])
    positions, ways, rates, base, doubled = {}, {}, {}, {}, {}
    total_win = Decimal(0)
    for symbol in sorted({board[i] for i in reels[0]}-{1}):
        groups = []
        for reel in reels:
            hits = [i for i in reel if board[i] in (symbol,0)]
            if not hits:
                break
            groups.append(hits)
        if len(groups)<3:
            continue
        key = str(symbol)
        positions[key] = [i for group in groups for i in group]
        ways[key] = prod(map(len,groups))
        rates[key] = table[symbol][str(len(groups))]
        amount = unit*ways[key]*decimal(rates[key])
        base[key] = float(amount)
        if any(board[i]==0 for i in positions[key]):
            amount *= 2
            doubled[key] = float(amount)
        total_win += amount
    return dict(wp=positions or None, snww=ways or None, rwsp=rates or None, lw=base or None,
                lwm=doubled if positions else None,
                sc=0 if positions else sum(board[i]==1 for reel in reels for i in reel),
                ctw=float(total_win),tw=float(total_win)), total_win


def verify(game, steps, tables, split, directory, manifest, sources, *, packed=False, gameinfo=None):
    if game == "the-queens-banquet":
        from banquet_audit import audit, read_tiers, ARCHIVE_TIERS
        require(manifest["entry"]["path"] == "/120/index.html" and not packed, "韩宫御宴入口或协议不符")
        return audit(steps,split,tables,tiers=ARCHIVE_TIERS if gameinfo is None else read_tiers(gameinfo))
    if game == "incan-wonders":
        from incan_wonders_audit import audit, materials
        return audit(steps, split, *materials(directory, manifest, sources))
    if game == "fortune-snake":
        from fortune_snake_audit import audit
        require(manifest["entry"]["path"] == "/1879752/index.html", "金蛇招财入口版本需核对")
        # 旧归档可多次保存同一份线图。只合并同路径同摘要的文件，版本冲突仍拒绝。
        assets = {(a["path"], a["source_sha256"]): a for a in manifest["assets"]}
        lines = _paylines(directory, dict(manifest, assets=list(assets.values())), 3, 4, 10,
                          sources=sources, reel_heights=[3, 4, 3])
        names = ("s_wild", "h1_ingot", "h2_gold", "h3_angbao", "h4_mic", "h5_coins", "h6_firecracker")
        table = scalar_table(sources, names, [0, *range(2, 8)])
        require(all(decimal(row["3"]) > 0 for row in table.values()), "金蛇招财原表倍率无效")
        return audit(steps, split, lines, table)
    if game == "shark-bounty":
        from shark_bounty_audit import audit
        return audit(steps, split, symbol_table(tables, range(2, 10)))
    if game == "battleground-royale":
        from battleground_royale import audit
        return audit(steps, split, symbol_table(tables, ["0", *map(str, range(2, 13))]))
    if game == "win-win-fish-prawn-crab":
        from fish_prawn_audit import audit
        return audit(steps, split, symbol_table(tables, [0, *range(2, 12)]), sources)
    if game == "wild-fireworks":
        table = symbol_table(tables,range(2,11))
        require(all(set(row)=={"3","4","5"} and all(decimal(n)>0 for n in row.values())
                    for row in table.values()),"火树赢花原版三至五连赔率不完整")
        checked = []
        for i, step in enumerate(steps):
            fields, amount = fireworks_payout(step,table)
            # 部分版本用数字零省略翻倍明细。总派彩始终按实际参与中奖的位置核对。
            if type(step.get('lwm')) is int and step['lwm']==0 and fields['wp']:
                fields['lwm']=0
            different = [k for k,v in fields.items() if step.get(k)!=v]
            checked.append(audit_step(i,split,step,amount,different))
        return checked
    lines = None
    qilin_multiplier, qilin_increment = 1, None
    qilin_wins = None
    if game == "emoji-riches":
        from emoji_cluster_audit import verify_clusters
        return verify_clusters(steps, split, directory, manifest)
    if game == "phoenix-rises":
        from phoenix_rises import audit
        return audit(steps, split, manifest, sources, symbol_table(tables, range(2, 10)))
    if game == "futebol-fever":
        table = symbol_table(tables, range(2, 8))
        require(all(set(row) == {"3"} and row["3"] > 0 for row in table.values()), "热血足球原版三连赔付表缺项")
    elif game == "supermarket-spree":
        from supermarket_spree import Settlement, assert_sources
        assert_sources(manifest, sources)
        supermarket = Settlement()
        table = symbol_table(tables, range(2,12))
    elif game == "heist-stakes":
        table = {str(k): v for k,v in symbol_table(tables, range(2,11)).items()}
        heist_multiplier = 1
        heist_wild = False
        heist_removed = set()
        heist_columns = ((0,3),(3,7),(7,12),(12,16),(16,19))
    elif game == "gem-saviour":
        table = scalar_table(sources, tuple(f"gem_{i+1}" for i in range(8)), range(8))
    elif game == "buffalo-win":
        table = scalar_table(sources, ("h_cougar","h_wolf","h_horse","h_eagle","l_a","l_k","l_q","l_j","l_10","l_9"),range(3,13))
    elif game == "raider-janes-crypt-of-fortune":
        table = symbol_table(tables, range(2, 14))
    elif game == "fortune-ox":
        table = scalar_table(sources, OX_SYMBOLS, (0, 2, 3, 4, 5, 6, 7))
        lines = _paylines(directory, manifest, 3, 4, 10, sources=sources, reel_heights=(3, 4, 3))
    elif game == "perfect-strike":
        table = scalar_table(sources, BOWLING_SYMBOLS, range(3, 10))
        lines = _paylines(directory, manifest, 3, 3, 5, sources=sources)
    elif game == "honey-trap-of-diao-chan":
        table = symbol_table(tables, (0, *range(2, 11)))
        lines = _paylines(directory, manifest, 5, 3, 30, sources=sources)
    elif game == "mask-carnival":
        # 原表共十项。普通符号 2 至 10 对应后九项，另用原盘面核对每个中奖符号。
        full = symbol_table(tables, range(1, 11))
        table = {str(icon): full[icon] for icon in range(2, 11)}
        mask_multiplier = 1
    elif game == "tornado-rampage":
        table = symbol_table(tables, (1, *range(3, 13)))
    else:
        table = symbol_table(tables, range(2, 10 if game == "ganesha-gold" else 13))
    checked = []
    if game == 'opera-dynasty':
        from pg_adventure_payout import OperaFreeSpins, opera
        opera_free = OperaFreeSpins()
    pending = None
    jane_multiplier, previous_state = 1, None
    ganesha_remaining, ganesha_wilds = 0, 0
    for i, step in enumerate(steps):
        board = step["rl"]
        unit = decimal(step["cs"]) * step["ml"]
        if game == "futebol-fever":
            require(len(board) == 9 and board == step.get("orl") and all(type(n) is int and n in table for n in board),
                    "热血足球三列原始盘面或符号与本款规则不符")
            reel = step.get("rc")
            require(step["st"] == step["nst"] == 1 and type(reel) is int, "热血足球回合阶段或重转轴无效")
            stake = 10 * unit
            if reel != -1:
                require(0 <= reel <= 2 and i > 0 and step.get("_linked_quote") and step.get("_wallet_ok"),
                        "需要同次入场且余额连续的上一盘报价，以及本局扣注结算")
                prior = steps[i-1]
                quotes = prior.get("ba")
                require(isinstance(quotes, list) and len(quotes) == 3 and prior["nst"] == 1
                        and (step["cs"], step["ml"]) == (prior["cs"], prior["ml"]),
                        "单轴重转缺少同档投注的三轴报价")
                require(all(board[pos] == prior["rl"][pos] for pos in range(9) if pos // 3 != reel),
                        "单轴重转时其余两轴的盘面发生变化")
                stake = decimal(quotes[reel])
                require(stake > 0 and decimal(step["tbb"]) == stake, "单轴重转的实际扣注与选中轴报价不符")
            require(decimal(step["tb"]) == stake, "热血足球实际投注与本局应扣金额不符")
            require(len(set(board)) > 1, "请按本款独立满屏奖表核对本局，普通 27 路赔付不适用")
            multiplier = step.get("gm")
            require(type(multiplier) is int and multiplier in (1, 2, 3, 5, 10), "热血足球派彩倍率超出原规则")
            wp, lw, rwsp = {}, {}, {}
            base = Decimal(0)
            for icon, row in table.items():
                ways = prod(board[i:i+3].count(icon) for i in (0, 3, 6))
                if ways:
                    key, factor = str(icon), row["3"]
                    wp[key] = [p for p, value in enumerate(board) if value == icon]
                    base_win = ways * factor * unit
                    lw[key], rwsp[key] = float(base_win), factor
                    base += base_win
            amount = base * multiplier
            fields = dict(wp=wp, lw=lw, rwsp=rwsp, twbm=float(base), ctw=float(amount),
                          aw=float(amount), np=float(amount - stake))
        elif game == "supermarket-spree":
            fields, amount = supermarket.settle(step, table)
        elif game == "ways-of-the-qilin":
            require(len(step["orl"])==36 and all(type(v) is int and 0<=v<=12 for v in step["orl"]),
                    "麒麟送宝原始盘面或符号超出已核实范围")
            reels = [[(icon,cells) for icon,_,cells in reel] for reel in columns(step["orl"],step.get("esb") or {},6)]
            out = score(reels,[],{str(k):v for k,v in table.items()},step["cs"],step["ml"])
            fields = {k:out[k] for k in ("wp","bwp","rwsp","snww","lw")}
            qilin_frame_result(step, out["wp"])
            phase = step["st"]
            require(phase in (1,4,21,22), "麒麟送宝出现未知回合阶段")
            if phase == 1:
                qilin_multiplier, qilin_increment = 1, None
            else:
                same_parent = step.get("_same_parent", "psid" in step and steps[i-1].get("psid")==step.get("psid"))
                require(i and steps[i-1]["nst"]==phase and same_parent,
                        "麒麟送宝需要同局的奖励或掉落起点")
            if phase in (4,22):
                qilin_cascade(steps[i-1], qilin_wins, step)
            qilin_wins = out["wp"]
            amount = total(fields["lw"]) * qilin_multiplier
            free = step.get("fs")
            if phase in (1,4) and step["nst"]==21:
                reveals = step.get("ssi")
                scatters = {str(j) for j,v in enumerate(board) if v==1}
                require(isinstance(free,dict) and len(scatters)>=4 and isinstance(reveals,dict)
                        and set(reveals)==scatters, "免费局触发盘面的 Scatter 与揭示位置不符")
                # 原包仅证实 0 对应倍率增量、1 对应一次额外旋转。
                require(all(type(v) is int and v in (0,1) for v in reveals.values()),
                        "需取得该 Scatter 奖励编码的揭示画面和原包")
                qilin_increment = 1 + sum(v==0 for v in reveals.values())
                awarded = 5 + sum(reveals.values())
                require(free.get("s")==awarded and free.get("ts")==awarded and free.get("as")==0,
                        "Scatter 揭示后的初始免费次数不符")
            if phase in (21,22):
                prior = steps[i-1].get("fs")
                require(isinstance(prior,dict) and isinstance(free,dict), "免费局缺少前一步的次数记录")
                extra = board.count(1) if step["nst"] in (1,21) else 0
                remaining = prior["s"] - int(phase==21) + extra
                require(free.get("as")==extra and free.get("s")==remaining and free.get("ts")==prior["ts"]+extra,
                        "免费次数与前一步、Scatter 加局无法衔接，请核对同局中间回包")
            if phase in (21,22) or qilin_increment is not None:
                require(isinstance(free,dict) and qilin_increment is not None and free.get("mi")==qilin_increment
                        and free.get("m")==qilin_multiplier, "免费局倍率与触发及掉落记录不符")
                if phase in (21,22) and amount:
                    qilin_multiplier += qilin_increment
                require(free.get("nm")==qilin_multiplier, "免费局下一步倍率与计奖不符")
        elif game == "heist-stakes":
            require(len(board)==19 and all(type(v) is int and 0<=v<=10 for v in board),
                    "霹雳神偷盘面或符号有变")
            require(step["st"] in (1,4,21,22), "霹雳神偷出现未知回合状态")
            if step["st"] == 1:
                heist_multiplier = 1
            else:
                require(i and steps[i-1]["nst"]==step["st"], "需取得掉落或免费局的起点")
            original = step.get("orl")
            require(isinstance(original,list) and len(original)==19 and
                    all(type(v) is int and 0<=v<=10 for v in original), "霹雳神偷缺少可核对的变换前盘面")
            if step["st"] in (1,21):
                heist_wild = False
            heist_wild = heist_wild or 0 in original[7:12]
            transformed = original[:7] + ([0]*5 if heist_wild else original[7:12]) + original[12:]
            require(board==transformed and step.get("iwf") is heist_wild, "第三轴百搭触发、掉落延续或还原与原盘面不符")
            if step["st"] in (4,22):
                drops = step.get("rns")
                require(isinstance(drops,list) and len(drops)==5 and heist_removed,
                        "霹雳神偷掉落缺少五列补位或上一轮中奖位置")
                for col,(start,end) in enumerate(heist_columns):
                    kept = [steps[i-1]["rl"][j] for j in range(start,end) if j not in heist_removed]
                    incoming = drops[col]
                    require(isinstance(incoming,list) and len(incoming)+len(kept)==end-start and
                            all(type(v) is int for v in incoming), "霹雳神偷补入数量与消除格数不符")
                    if heist_wild and col==2:
                        kept = [0]*len(kept)
                    require(incoming+kept==board[start:end], "霹雳神偷补入符号或保留符号的顺序与盘面不符")
            reels = [[(board[j], [j]) for j in range(start,end)]
                     for start,end in heist_columns]
            outcome = score(reels, [], table, step["cs"], step["ml"])
            heist_removed = {j for cells in (outcome["wp"] or {}).values() for j in cells}
            fields = {k:outcome[k] for k in ("wp","snww","rwsp","lw")}
            base = total(fields["lw"])
            amount = base * heist_multiplier
            if step["st"] in (21,22):
                require((step.get("fs") or {}).get("gml")==heist_multiplier, "免费局累计倍率与中奖掉落次数不符")
                if base:
                    heist_multiplier += 1
        elif game == "gem-saviour":
            from pg_adventure_payout import gems
            fields, amount = gems(step, table)
        elif game == "buffalo-win":
            fields, amount = buffalo(step,table,unit,steps[i-1] if i else None)
        elif game == "opera-dynasty":
            fields, base = opera(step, {str(k):v for k,v in table.items()})
            if step['st'] in (4,22):
                from opera_transitions import verify_fall
                verify_fall(steps[i-1] if i else None,step)
            amount = opera_free.settle(step, base)
        elif game == "raider-janes-crypt-of-fortune":
            from pg_adventure_payout import jane
            if step["st"] == 1 or step["st"] == 21 and previous_state not in (21, 22):
                jane_multiplier = 1
            jane_multiplier += len(step.get("nswp") or [])
            fields, amount = jane(step, {str(k):v for k,v in table.items()}, jane_multiplier)
            previous_state = step["st"]
        elif lines is not None:
            fields = fixed_lines(board, lines, table, unit, 0 if game != "perfect-strike" else None)
            amount = total(fields["lw"])
            if game == "fortune-ox":
                require(len(board) == 12 and board[3] == board[11] == 99 and board.count(99) == 2,
                        "十倍金牛的盘面空位发生变化")
                if len(set(board) - {0, 99}) <= 1:
                    amount *= 10
            elif game == "honey-trap-of-diao-chan":
                require(step["st"] in (1, 41, 42, 43), "需要核对玩家选择免费玩法后的完整过程")
                if step["st"] == 41 and 0 in board:
                    fields["lw"] = {k: float(decimal(v)*4) for k, v in fields["lw"].items()}
                    amount *= 4
            else:
                trophies = board.count(2)
                if step["st"] in (4, 22):
                    require(pending is not None, "需要同一付费局的奖杯重转起点")
                    if step["nst"] not in (4, 22):
                        amount += unit * 5 * {3:0, 4:1, 5:2, 6:5, 7:15, 8:50, 9:200}[trophies]
                else:
                    pending = Decimal(0)
                fields["ctw"] = float(amount)
                pending += amount
                fields["ssaw"] = float(pending)
                amount = pending * step["gm"] if step["nst"] not in (4, 22) else Decimal(0)
                if step["nst"] not in (4, 22):
                    pending = None
        elif game == "mask-carnival":
            fields, amount, mask_multiplier = mask_payout(step, table, mask_multiplier)
        elif game == "tornado-rampage":
            fields, amount = tornado(board, step, table, unit)
        else:
            if game == "ganesha-gold":
                ganesha_remaining, ganesha_wilds = ganesha_free_progress(step, ganesha_remaining, ganesha_wilds)
            fields, amount = ways_payout(game, step, table, ganesha_wilds)
        fields["tw"] = float(amount)
        different = []
        for key, expected in fields.items():
            if game == "tornado-rampage" and key == "rwsp" and step.get(key):
                same = {k: sorted(v) for k, v in step[key].items()} == expected
            else:
                same = matches_payout_field(step, key, expected, packed)
            if not same:
                different.append(key)
        checked.append(audit_step(i, split, step, amount, different))
    return checked
