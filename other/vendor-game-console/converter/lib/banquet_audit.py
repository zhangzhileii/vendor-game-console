"""韩宫御宴 v2 实盘验算。按前盘重建掉落。独立列的随机输入仍取原件，同步列从首列生成。"""
from math import prod

from symbol_ways import audit_step, decimal, paytable, require, score, win_tier
from ways_engine import columns


def layout(step):
    original, bottom, same = step["orl"], step["trl"], step["csr"]
    require(isinstance(original,list) and len(original)==30 and isinstance(bottom,list)
            and len(bottom)==4 and all(type(s) is int and 0<=s<=12 for s in original+bottom),
            "韩宫御宴主盘或底轴符号不符")
    require(synced_columns(same), "韩宫御宴同步列未核对")
    board=original.copy()
    for col in same[1:]:
        board[col*5:col*5+5]=original[same[0]*5:same[0]*5+5]
    groups=step.get("esb") or {}
    frames=step.get("ebb") or {}
    require(isinstance(groups,dict) and isinstance(frames,dict) and groups.keys()==frames.keys(),
            "韩宫御宴组合格与框编号不同")
    for key,cells in groups.items():
        frame=frames[key]
        require(isinstance(cells,list) and 2<=len(cells)<=4 and all(type(j) is int and 5<=j<25 for j in cells)
                and isinstance(frame,dict) and (frame.get("fp"),frame.get("lp"))==(cells[0],cells[-1])
                and (frame.get("bt"),frame.get("ls")) in ((1,1),(1,2),(2,1)),
                "韩宫御宴组合格边界或框类型未核对")
    reels=[[(icon,cells) for icon,_,cells in col] for col in columns(board,groups,5)]
    return board,reels,bottom,frames


def geometry(frames):
    result = {(f["fp"], f["lp"]): (f["bt"], f["ls"]) for f in frames.values()}
    require(len(result) == len(frames), "韩宫御宴重复组合格")
    return result


def synced_columns(same):
    return (isinstance(same,list) and len(same) in (2,3,4)
            and all(type(c) is int and 1<=c<=4 for c in same)
            and same == list(range(same[0],same[0]+len(same))))


def draw_reels(same, fills, new_frames):
    """每个独立列只抽一次。首盘和消除补位共用，底轴始终独立。"""
    require(synced_columns(same), "韩宫御宴同步列未核对")
    copies = set(same[1:])
    require(set(fills) == set(range(6))-copies, "韩宫御宴独立补入列不符")
    incoming = [list(fills[same[0] if c in copies else c]) for c in range(6)]
    require(all(len(col)<=5 and all(type(x) is int and 0<=x<=12 for x in col)
                for col in incoming) and 0 not in incoming[0]+incoming[5],
            "韩宫御宴补入符号或 Wild 列不符")
    expected, occupied = {}, set()
    for (a,b),kind in new_frames.items():
        col = a//5
        require(1 <= col <= 4 and col not in copies and a//5 == b//5 and 2 <= b-a+1 <= 4
                and b%5 < len(incoming[col]) and kind in ((1,2),(2,1))
                and len(set(incoming[col][a%5:b%5+1])) == 1
                and (kind != (1,2) or incoming[col][a%5] >= 2)
                and not occupied.intersection(range(a,b+1)),
                "韩宫御宴新组合格与补入符号不符")
        occupied.update(range(a,b+1))
        for c in same if col == same[0] else [col]:
            expected[c*5+a%5,c*5+b%5] = kind
    return incoming, expected


def advance(previous, same, fills, lower_fill, new_frames, silver):
    """仅用前盘和本次抽取值推进。同步列共享一次抽取，框位置用绝对格号，移动记录保留旧编号。"""
    board, frames, wins, lower, lower_wins = previous
    board = list(board)
    incoming, added = draw_reels(same, fills, new_frames)
    copies = set(same[1:])
    remove, changed, keep, used = set(wins), {}, {}, set()
    for key, frame in frames.items():
        start, end = frame["fp"], frame["lp"]
        cells = set(range(start, end+1))
        kind = (frame["bt"], frame["ls"])
        if cells & wins:
            require(cells <= wins, "韩宫御宴组合格只命中一部分")
            if kind == (2, 1):
                continue
            value = 0
            if kind == (1, 2):
                source = same[0]*5+start%5 if start//5 in copies else start
                value = silver.get(source)
                require(type(value) is int and 2 <= value <= 12, "韩宫御宴银框抽取不符")
                used.add(source)
            changed[key] = dict(os=board[start], ns=value)
            kind = (2, 1) if value == 0 else (1, 1)
            board[start:end+1] = [value]*len(cells)
            remove -= cells
        keep[key] = (start, end, kind)
    require(set(silver) == used, "韩宫御宴多余银框抽取")
    require(all(type(x) is int and 0 <= x <= 12 for x in lower_fill),
            "韩宫御宴补入符号不符")
    result, moved = [], {}
    for col, fill in enumerate(incoming):
        positions = [j for j in range(col*5, col*5+5) if j not in remove]
        require(len(positions)+len(fill) == 5, "韩宫御宴补入数量与本列消除数不符")
        result.extend(fill)
        for j in positions:
            moved[j] = len(result)
            result.append(board[j])
    remain = [s for j,s in enumerate(lower) if j not in lower_wins]
    require(len(remain)+len(lower_fill) == 4, "韩宫御宴底轴补入数量不符")
    expected, shifts, synced = {}, {}, {}
    for key,(start,end,kind) in keep.items():
        a,b = moved[start],moved[end]
        expected[a,b] = kind
        if a != start:
            shifts[key] = dict(op=list(range(start,end+1)), np=list(range(a,b+1)))
        if key in changed and start//5 in copies:
            synced[key] = dict(fp=a,lp=b,bt=kind[0],ls=kind[1])
    expected.update(added)
    return dict(board=result, bottom=remain+lower_fill, removed=remove, frames=expected,
                fills=incoming, changes=changed, moves=shifts, synced=synced)


def _rebuild(previous, current):
    """从独立列提取抽取值，重建其余列、变框、移动和底轴，再与原包逐项比较。"""
    rs, same = current.get("rs"), current["csr"]
    require(isinstance(rs,dict) and isinstance(rs.get("esst"),dict)
            and isinstance(rs.get("rns"),list) and len(rs["rns"]) == 6
            and all(isinstance(col,list) for col in rs["rns"]) and isinstance(rs.get("trns"),list),
            "韩宫御宴缺少有效的补入符号")
    fills = {c:v for c,v in enumerate(rs["rns"]) if c not in same[1:]}
    actual = geometry(current.get("ebb") or {})
    new_frames = {(a,b):kind for (a,b),kind in actual.items()
                  if a//5 in fills and a%5 < len(fills[a//5])}
    silver = {}
    for key,f in previous[1].items():
        start = f["fp"]
        if start in previous[2] and f["bt"] == 1 and f["ls"] == 2 and start//5 in fills:
            item = rs["esst"].get(key)
            require(isinstance(item,dict), "韩宫御宴缺银框变换")
            silver[start] = item.get("ns")
    built = advance(previous,same,fills,rs["trns"],new_frames,silver)
    require(built["fills"] == rs["rns"], "韩宫御宴同步列补入不同")
    require(built["changes"] == rs["esst"] and all(type(v[k]) is int for v in rs["esst"].values()
            for k in ("os","ns")), "韩宫御宴变框前后符号不符")
    require(built["moves"] == rs.get("espt"), "韩宫御宴旧组合格移动记录不符")
    require(built["synced"] == (rs.get("esteb") or {}), "韩宫御宴同步变框编号或位置不符")
    require(built["frames"] == actual, "韩宫御宴组合格的位置或框类型不符")
    return built


def cascade(previous, current):
    built = _rebuild(previous,current)
    return built["board"], built["bottom"], built["removed"]


def _cells(frames):
    return {key:list(range(f["fp"],f["lp"]+1)) for key,f in frames.items()}


def _number(blocks):
    return {str(n):dict(fp=a,lp=b,bt=k,ls=l)
            for n,((a,b),(k,l)) in enumerate(sorted(blocks.items()),1)}


def _after(frames, win):
    result = {}
    for key,f in frames.items():
        if f["fp"] not in win:
            result[key] = f.copy()
        elif f["bt"] == 1:
            result[key] = dict(f,bt=2 if f["ls"]==1 else 1,ls=1)
    return result


def _assign(same, blocks, retained, initial):
    """独立列补框以旧盘存活的最大编号为起点。复制列清除旧编号后重新顺排。"""
    copies = set(same[1:])
    frames = {k:v for k,v in retained.items() if v["fp"]//5 not in copies}
    fresh = [None]*6
    known = geometry(frames)
    require(all(blocks.get(pos)==kind for pos,kind in known.items()), "韩宫御宴保留框移位不符")
    for copying in (False,True):
        highest = max(map(int,frames if copying else retained),default=0)
        for (a,b),(k,l) in sorted(blocks.items()):
            col = a//5
            if (col in copies)!=copying or (a,b) in known:
                continue
            require(copying or not initial, "韩宫御宴独立列多出组合格")
            highest += 1
            frames[str(highest)] = dict(fp=a,lp=b,bt=k,ls=l)
            if fresh[col] is None:
                fresh[col] = []
            fresh[col].append(highest)
    return frames,fresh


def _initial(same, raw, original):
    require(synced_columns(same) and isinstance(raw,list) and len(raw)==30
            and all(type(x) is int and 0<=x<=12 for x in raw), "韩宫御宴原始列不符")
    before = _number(original)
    columns(raw,_cells(before),5)
    require(all(5<=a<=b<25 and 2<=b-a+1<=4 and kind in ((1,2),(2,1))
                and (kind!=(1,2) or raw[a]>=2) for (a,b),kind in original.items()),
            "韩宫御宴同步前框类型不符")
    fills = {c:raw[5*c:5*c+5] for c in range(6) if c not in same[1:]}
    drawn,blocks = draw_reels(same,fills,{pos:v for pos,v in original.items() if pos[0]//5 in fills})
    frames,_ = _assign(same,blocks,before,True)
    return sum(drawn,[]),dict(ebbor=before,esbor=_cells(before),ebb=frames,esb=_cells(frames),rs=None)


def _fall(previous,same,built,chain):
    retained = _after(previous[1],previous[2])
    for key,move in built["moves"].items():
        retained[key].update(fp=move["np"][0],lp=move["np"][-1])
    frames,fresh = _assign(same,built["frames"],retained,False)
    lower_count = len(previous[4])
    rs = dict(esst=built["changes"],espt=built["moves"],esteb=built["synced"] or None,
              rc=chain,isr=bool(built["fills"][same[0]]),bweb={},rnebk=fresh,
              rns=built["fills"],trns=built["bottom"][-lower_count:] if lower_count else [])
    return dict(ebbor=frames,esbor=_cells(frames),ebb=frames,esb=_cells(frames),rs=rs)


def _table(tables):
    table = paytable(tables,range(2,13))
    require(all(set(row)==set("3456") and all(decimal(v)>0 for v in row.values())
                for row in table.values()), "韩宫御宴原表须含三至六列倍率")
    return table


def _removals(previous):
    _, frames, wins, _, lower = previous
    retained = {j for f in frames.values() if f["bt"] == 1
                for j in range(f["fp"],f["lp"]+1)}
    return wins-retained, lower


# 离线原局回归采用本款已核对配置。正式转换显式传入本次 GameInfo。
ARCHIVE_TIERS = (5,20,35,50)


def read_tiers(info):
    wt = info.get("wt") if isinstance(info,dict) else None
    keys = ("mw","bw","mgw","smgw")
    require(isinstance(wt,dict) and set(wt)==set(keys),"韩宫御宴缺同版 GameInfo 奖级表")
    tiers = tuple(wt[k] for k in keys)
    require(all(type(x) in (int,float) and decimal(x).is_finite() and x>0 for x in tiers)
            and all(a<b for a,b in zip(tiers,tiers[1:])),"韩宫御宴奖级表须为递增正数")
    return tiers


class Round:
    """从独立盘面计算状态、派彩和下一步需要的抽取数量，不读取下一步回包。"""
    def __init__(self, table, coin, level, tiers=ARCHIVE_TIERS):
        self.tiers = tiers
        require(decimal(coin)>0 and type(level) is int and level>0,"韩宫御宴投注档不符")
        self.table = table
        self.stake = (coin,level)
        self.state = self.multiplier = 1
        self.total = self.free_total = self.remaining = self.awarded = 0
        self.counts = {}
        self.previous = None

    def settle(self, board, reels, bottom, frames, same):
        state = self.state
        require(not self.previous or state != 1, "韩宫御宴本局已结束")
        if state in (1,21):
            self.same = list(same)
            self.subtotal = self.chain = 0
        require(same == self.same,"韩宫御宴掉落期间同步列改变")
        if state == 21:
            self.remaining -= 1
        if state != 1:
            key = str(state)
            self.counts[key] = self.counts.get(key,0)+1
        expected = score(reels,bottom,self.table,*self.stake)
        win = {p for cells in (expected["wp"] or {}).values() for p in cells}
        lower = {p for cells in (expected["twp"] or {}).values() for p in cells}
        self.previous = (board.copy(),frames,win,bottom,lower)
        removed,_ = _removals(self.previous)
        rendered = board.copy()
        for frame in frames.values():
            if (frame["bt"],frame["ls"]) == (1,1) and frame["fp"] in win:
                for j in range(frame["fp"],frame["lp"]+1):
                    rendered[j] = 0
        scatter = sum(s==1 for col in reels for s,_ in col)+bottom.count(1)
        counts = [len(col)+int(0<c<5) for c,col in enumerate(reels)]
        base_win = sum((decimal(v) for v in (expected["lw"] or {}).values()),decimal(0))
        amount = base_win*self.multiplier
        stake = decimal(self.stake[0])*self.stake[1]*20
        debit = stake if state==1 else decimal(0)
        self.total += amount
        self.subtotal += amount
        self.chain = self.chain+1 if amount else 0
        free = state in (21,22)
        if free:
            self.free_total += amount
        if scatter >= 4:
            require(not free,"韩宫御宴还需核对免费局内再触发")
            # 第1278步四枚 Scatter 与普通中奖同时出现。先结算连消，停下后才进入免费局。
            if not amount:
                self.remaining = self.awarded = 10+2*(scatter-4)
        bonus = ({"as":0,"s":self.remaining,"ts":self.awarded,"m":self.multiplier,"aw":float(self.free_total)}
                 if free or self.remaining else None)
        self.state = (22 if free else 4) if amount else (21 if self.remaining else 1)
        expected.update(rl=rendered,sc=scatter,nowpr=counts,now=prod(counts),fs=bonus,
                        nst=self.state,fstc=dict(self.counts) or None,
                        gwt=win_tier({"win_thresholds":self.tiers},amount,stake),
                        tb=float(debit),tbb=float(debit),np=float(amount-debit),
                        # 本款免费局单列乘倍前的中奖额。普通局该字段为零。
                        lwa=float(base_win) if free else 0,
                        tw=float(amount),ctw=float(amount),aw=float(self.total),ssaw=float(self.subtotal),
                        pr=sorted(removed) or None,tptbr=sorted(lower) or None,cwc=self.chain)
        post = _after(frames,win)
        expected.update(eb=post,es=_cells(post),ge=[2 if self.state==21 else 1,11],
                        pcwc=int(bool(amount and state!=4)))
        if free and amount:
            self.multiplier += 1
        return expected,amount

    def request(self):
        if self.state in (1,21):
            return dict(state=self.state,initial=True)
        removed,lower = _removals(self.previous)
        independent = set(range(6))-set(self.same[1:])
        silver = sorted(f["fp"] for f in self.previous[1].values()
                        if f["bt"]==1 and f["ls"]==2 and f["fp"] in self.previous[2]
                        and f["fp"]//5 in independent)
        return dict(state=self.state,initial=False,same=self.same.copy(),
                    sizes={c:sum(j//5==c for j in removed) for c in sorted(independent)},
                    bottom=len(lower),silver=silver)


def generate_round(tables,coin,level,draw,limit=512,*,tiers=ARCHIVE_TIERS):
    """离线规则验证。抽取器只提供符号与框，不提供输赢。内部编号不用于原站或钱包。"""
    game = Round(_table(tables),coin,level,tiers)
    steps = []
    for _ in range(limit):
        request = game.request()
        data = draw(request)
        if request["initial"]:
            same = data["same"]
            cols,blocks = draw_reels(same,data["fills"],data["frames"])
            require(all(len(col)==5 for col in cols), "韩宫御宴初盘未填满")
            raw = sum(cols,[])
            # 若提供同步前的被覆盖列，保留其原始图标与编号。仅作规则试算时也可直接使用同步后的列。
            if "original_copies" in data:
                copies = data["original_copies"]
                require(set(copies)==set(same[1:]),"韩宫御宴同步前列缺失")
                blocks = dict(data["frames"])
                for c,(symbols,groups) in copies.items():
                    require(len(symbols)==5 and all(a//5==c for a,b in groups),"韩宫御宴同步前列范围不符")
                    raw[5*c:5*c+5] = symbols
                    blocks.update(groups)
            _,projection = _initial(same,raw,blocks)
            bottom = data["bottom"]
        else:
            same = game.same
            built = advance(game.previous,same,data["fills"],data["bottom"],data["frames"],data["silver"])
            raw,bottom = built["board"],built["bottom"]
            projection = _fall(game.previous,same,built,game.chain)
        step = dict(st=game.state,csr=list(same),orl=raw,trl=list(bottom),**projection)
        expected,_ = game.settle(*layout(step),same)
        steps.append(dict(step,cs=coin,ml=level,**expected))
        if game.state == 1:
            return steps
    require(False,"韩宫御宴生成到安全上限仍未结清，整局不通过")


def audit(steps,split,tables,*,tiers=ARCHIVE_TIERS):
    table = _table(tables)
    result = []
    game = None
    for index,step in enumerate(steps):
        if game is None or game.state == 1:
            game = Round(table,step["cs"],step["ml"],tiers)
        state = game.state
        require(step["st"]==state and not step.get("imw"), "韩宫御宴续局断开或触及未验证封顶")
        require(game.stake==(step["cs"],step["ml"]), "韩宫御宴同局投注改变")
        board,reels,bottom,frames = layout(step)
        if state in (1,21):
            same = step["csr"]
            rebuilt,projection = _initial(same,step["orl"],geometry(step.get("ebbor") or {}))
            require(rebuilt==board,"韩宫御宴初盘同步列不同")
        else:
            require(step["csr"]==game.same,"韩宫御宴掉落期间同步列改变")
            built = _rebuild(game.previous,step)
            require(built["board"]==step["orl"] and built["bottom"]==bottom, "韩宫御宴掉落后主盘或底轴与上步不符")
            projection = _fall(game.previous,game.same,built,game.chain)
        multiplier = game.multiplier
        expected,amount = game.settle(board,reels,bottom,frames,step["csr"])
        expected.update(projection)
        different = []
        for key,value in expected.items():
            actual = step.get(key)
            if key in ("pr","tptbr"):
                # 消除列表按中奖符号分组，顺序不影响格号。重复、越界和末步残留都应拒绝。
                if actual is not None:
                    if not isinstance(actual,list) or not all(type(j) is int for j in actual):
                        different.append(key)
                        continue
                    actual = sorted(actual)
                if actual != value:
                    different.append(key)
            elif key == "gwt" and type(actual) is not int:
                different.append(key)
            elif key in ("tbb","np","lwa") and type(actual) not in (int,float):
                different.append(key)
            elif key == "cwc" and key not in step:
                continue
            elif key not in step or actual != value:
                different.append(key)
        result.append(dict(audit_step(index,split,step,amount,different),multiplier=multiplier))
    require(game is None or game.state==1,"韩宫御宴仍缺同局结束步骤")
    return result

class ColumnDraw:
    """韩宫御宴离线新局抽取。只接收同款已核对的抽取片段，不接收目标盘面或派奖。

    同阶段同列优先使用完整片段。缺尺寸时只拼接该位置实际出现过的完整符号或框。
    这是用于验算状态变化的样本分布，不能据此推断原站概率。
    """
    # 仅离线生成可选择把同列完整符号移到新行。记录移动次数，不能当作该位置的原站样本。
    def __init__(self, bank, rng, *, allow_shift=False):
        self.allow_shift = allow_shift
        self.shifted = 0
        from collections import defaultdict
        self.rng = rng
        self.sync, self.silver = defaultdict(list), defaultdict(list)
        self.parts, self.whole = defaultdict(list), defaultdict(list)
        self.composed = 0
        for state, data in bank:
            require(state in (1,4,21,22), "韩宫御宴样本阶段不符")
            initial = state in (1,21)
            same = data.get("same")
            if initial:
                require(synced_columns(same), "韩宫御宴缺首盘同步列")
                self.sync[state].append(tuple(same))
            for col, values in data["fills"].items():
                groups = {k:v for k,v in data["frames"].items() if k[0]//5==col}
                self._add(state,col,values,groups)
            for col,(values,groups) in data.get("original_copies",{}).items():
                require(initial and col in same[1:], "韩宫御宴同步前列来源不符")
                self._add(state,col,values,groups)
            self._add(state,6,data["bottom"],{})
            self.silver[state].extend(data.get("silver",{}).values())

    def _add(self,state,col,values,groups):
        require(0<=col<=6 and len(values)<=(4 if col==6 else 5)
                and all(type(v) is int and 0<=v<=12 for v in values), "韩宫御宴抽取片段越界")
        self.whole[state,col,len(values)].append((tuple(values),dict(groups)))
        index = 0
        remaining = dict(groups)
        while index<len(values):
            start = col*5+index
            pos = next((p for p in remaining if p[0]==start),None)
            end = pos[1]+1-col*5 if pos else index+1
            group = {pos:remaining.pop(pos)} if pos else {}
            require(index<end<=len(values) and (not pos or
                    (1<=col<=4 and 2<=end-index<=4 and len(set(values[index:end]))==1
                     and group[pos] in ((1,2),(2,1)))), "韩宫御宴组合格片段不完整")
            self.parts[state,col,index].append((tuple(values[index:end]),group))
            index=end
        require(not remaining,"韩宫御宴片段含重叠或越界框")

    def _pick(self,items,reason):
        require(bool(items),reason)
        return self.rng.choice(items)

    def _column(self,state,col,size):
        require(state in (1,4,21,22) and 0<=col<=6 and 0<=size<=(4 if col==6 else 5),
                "韩宫御宴补位请求越界")
        if not size:
            return [],{}
        whole = self.whole.get((state,col,size))
        if whole:
            values,groups=self.rng.choice(whole)
            return list(values),dict(groups)
        # 从末端标记能恰好填满的位置，不拆框，也不按最终输赢重新抽取。
        # 优先选整条路径都无需移动的组合。只在当前阶段同列无法按原位填满时，
        # 才允许离线试验移动完整符号，且先最小化移动数量，不按输赢筛选。
        routes={size:[]}
        cost={size:0}
        positions=range(4 if col==6 else 5)
        for i in range(size-1,-1,-1):
            for source in (positions if self.allow_shift and state in (4,22) else (i,)):
                for symbols,frames in self.parts.get((state,col,source),()):
                    end=i+len(symbols)
                    if end not in cost:
                        continue
                    moves=cost[end]+int(source!=i)
                    if i not in cost or moves<cost[i]:
                        cost[i]=moves
                        routes[i]=[]
                    if moves==cost[i]:
                        routes[i].append((symbols,frames,i-source))
        require(0 in routes,f"韩宫御宴缺阶段{state}列{col}长度{size}的完整补位片段（6为底轴）")
        self.composed+=1
        self.shifted+=cost[0]
        values,groups=[],{}
        while len(values)<size:
            symbols,frames,delta=self.rng.choice(routes[len(values)])
            values.extend(symbols)
            groups.update({(a+delta,b+delta):kind for (a,b),kind in frames.items()})
        return values,groups

    def __call__(self,request):
        state=request["state"]
        fills,frames={},{}
        data=dict(fills=fills,frames=frames)
        if request["initial"]:
            same=list(self._pick(self.sync[state],"韩宫御宴缺本阶段同步列样本"))
            sizes={c:5 for c in range(6) if c not in same[1:]}
            data.update(same=same,original_copies={c:self._column(state,c,5) for c in same[1:]})
            bottom=4
        else:
            sizes,bottom=request["sizes"],request["bottom"]
            data["silver"]={p:self._pick(self.silver[state],"韩宫御宴缺本阶段银框变化样本")
                            for p in request["silver"]}
        for c,size in sizes.items():
            fills[c],groups=self._column(state,c,size)
            frames.update(groups)
        data["bottom"]=self._column(state,6,bottom)[0]
        return data

def draw_inputs(step, previous=None):
    """从已核对的本款原局拆出抽取值，去掉派彩、输赢和下一步结果。"""
    same=step["csr"]
    require(synced_columns(same),"韩宫御宴同步列不符")
    independent=set(range(6))-set(same[1:])
    if step["st"] in (1,21):
        raw=geometry(step["ebbor"])
        def column(c):
            return step["orl"][5*c:5*c+5],{k:v for k,v in raw.items() if k[0]//5==c}
        return dict(same=list(same),fills={c:column(c)[0] for c in independent},
                    bottom=list(step["trl"]),frames={k:v for k,v in raw.items() if k[0]//5 in independent},
                    original_copies={c:column(c) for c in same[1:]})
    require(previous is not None and previous["nst"]==step["st"] and previous["csr"]==same,
            "韩宫御宴补位缺少对应上一步")
    rs=step["rs"]
    fills={c:list(rs["rns"][c]) for c in independent}
    blocks={(a,b):kind for (a,b),kind in geometry(step["ebb"]).items()
            if a//5 in independent and a%5<len(fills[a//5])}
    silver={}
    for key,change in rs["esst"].items():
        pos=previous["ebb"][key]["fp"]
        if pos//5 in independent and change["ns"]:
            silver[pos]=change["ns"]
    return dict(fills=fills,bottom=list(rs["trns"]),frames=blocks,silver=silver)
