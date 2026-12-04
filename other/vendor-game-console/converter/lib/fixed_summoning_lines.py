"""从同版客户端枚举、赔率及原版着色支付线图集提取召唤 Wild 固定线规则。"""
import ast
from decimal import Decimal
from pathlib import Path
import random
import re

from ways_engine import CaptureGap, RuleGap


FAMILY = "fixed-lines-summoning-wild"
GAPS = [
    "需补抓 Summoning Wild 出现前的盘面、四向转换后的盘面及同局实际派彩。",
    "需补抓 3/4/5 个 Scatter 触发后的完整免费回合、倍数叠加、重触发和最后结算，以及购买入口报价及确认。",
    "本地各轴只从已有普通局建模，原厂权重、RTP 及封顶事件未核验。",
]


def require(test, message):
    if not test:
        raise RuleGap(message)


def matches(evidence, wording):
    return ("Summoning Wild" in wording and "bet lines (fixed)" in wording
            and {"ewf", "orl", "wp", "twbm"} <= set(evidence.get("spin_fields", [])))


def _paytable(directory, manifest, charts):
    from pg_schema import JOIN, LOOKUP, MODULE, TABLE, _aliases

    entry = manifest["entry"]["path"].rsplit("/", 1)[0]
    main = [a for a in manifest["assets"] if re.fullmatch(re.escape(entry) + r"/assets/main/index[.\w-]*\.js", a["path"])]
    require(len(main) == 1 and main[0]["output_bytes"] <= 8_000_000, "无法唯一定位描述符号与赔付的同版主脚本")
    source = (directory / main[0]["file"]).read_text(encoding="utf-8-sig")
    lookup, table = LOOKUP.search(source), TABLE.search(source)
    require(lookup and table and lookup[3] == table[1] and len(table[3]) < 2_000_000, "客户端符号字符串表未识别")
    words = ast.literal_eval(table[3])
    offset = int(lookup[5], 16)
    modules = list(MODULE.finditer(source))
    common = _aliases({lookup[1]}, source[:modules[0].start()])
    parts = {}
    for i, match in enumerate(modules):
        if match[1] not in ("SlotProperties", "GConstants"):
            continue
        text = source[match.end():modules[i+1].start() if i+1 < len(modules) else len(source)]
        aliases = _aliases(common, text)
        def word(m):
            n = int(m[2], 16) - offset
            return repr(words[n]) if m[1] in aliases and 0 <= n < len(words) else m[0]
        text = re.sub(r"(\w+)\((0x[0-9a-f]+)\)", word, text)
        parts[match[1]] = JOIN.sub(lambda m: "'" + m[1] + "".join(re.findall(r"'(\w*)'", m[2])) + "'", text)
    require(len(parts) == 2, "缺少原版的符号数字枚举或赔付表模块")
    ids = {k:int(v, 16) for k,v in re.findall(r"\w+\[\w+\['([A-Z0-9_]+)'\]=(0x[0-9a-f]+)\]='\1'", parts["SlotProperties"])}
    require(all(k in ids for k in ("WILD", "SCATTER", "REGULAR_WILD", "EX_WILD")), "缺少 Wild、Scatter 或扩展 Wild 的编号")
    constants = parts["GConstants"]
    cells = {}
    for name, count, factor in re.findall(r"(\w+)\['([3-5])'\]=(0x[0-9a-f]+);", constants):
        cells.setdefault(name, {})[count] = int(factor, 16)
    paytable = {}
    for name, variable in re.findall(r"\['SLOT_INDEX'\]\['([A-Z0-9_]+)'\]\]=(\w+)[,;)]", constants):
        if variable in cells and name in ids:
            paytable[str(ids[name])] = cells[variable]
    normal = {str(n): paytable[str(n)] for k,n in ids.items() if re.fullmatch(r"[HL][1-9]_\w+", k) and str(n) in paytable}
    wild = str(ids["WILD"])
    require(len(normal) == 10 and wild in paytable and charts
            and all(chart == [paytable[wild], *[normal[k] for k in sorted(normal, key=int)]] for chart in charts),
            "客户端符号编号与游戏内赔付表不能逐项核对")
    normal[wild] = paytable[wild]
    return {name:ids[key] for name,key in (("wild","WILD"),("regular_wild","REGULAR_WILD"),
            ("summoning_wild","EX_WILD"),("scatter","SCATTER"))}, normal


def _paylines(directory, manifest, width, height, count, *, sources=None, reel_heights=None, labels=None):
    from PIL import Image

    entry = manifest["entry"]["path"].rsplit("/", 1)[0] + "/"
    assets = [a for a in manifest["assets"] if a["path"].startswith(entry) and "/" not in a["path"][len(entry):]]
    selector_pattern = r"\.((?:iw_)?paytable_paylines?)\.(pl_?|paytable_|pay_line_|payline_)0*1\{"
    if labels is not None:
        # 以本款赔付表第一张图的两个 CSS 类名定位图集，后面仍逐张核对编号和图像坐标。
        first = re.fullmatch(r"([A-Za-z_][\w-]{0,63}) ([A-Za-z_][A-Za-z_-]{0,63})(0*1)", labels[0]) if labels and isinstance(labels[0],str) else None
        require(first is not None, "赔付表第一条线的图标类名未能识别。")
        atlas, prefix, number = map(re.escape, first.groups())
        selector_pattern = rf"\.({atlas})\.({prefix}){number}\{{"
    styles = []
    for a in assets:
        if a["path"].endswith(".css") and a["output_bytes"] < 262144:
            css = (directory / a["file"]).read_text(encoding="utf8")
            selector = re.search(selector_pattern, css)
            if selector:
                styles.append((css,a,*selector.groups()))
    if not styles and not any(a['path'].endswith('.css') for a in assets):
        raise CaptureGap("未保存赔付表样式，请打开原版赔付表并保存线图和样式文件。")
    require(len(styles) == 1, "已有样式文件，尚不能唯一识别中奖线坐标，需适配图例布局。")
    css, style, atlas_class, numbered = styles[0]
    heights = reel_heights or [height] * width
    require(len(heights) == width and all(1 <= h <= height for h in heights), "支付线每轴行数无效")
    extent = re.search(r"background-size:(\d+)px (\d+)px", css)
    require(extent, "原支付线图集的画布大小未确认")
    extent = tuple(map(int, extent.groups()))
    if labels is not None:
        require([atlas_class+" "+numbered+n for n in sorted(
            re.findall(r"\."+atlas_class+r"\."+numbered+r"(\d+)\{",css), key=int)] == labels,
            "支付线图标与同版样式选择器不一致")
    rectangles = {}
    for key, content in re.findall(r"\." + atlas_class + r"\." + numbered + r"(\d+)\{([^}]+)\}", css):
        pos = re.search(r"background-position:-(\d+)px -(\d+)px", content)
        w, h = re.search(r"(?:^|;)width:(\d+)px", content), re.search(r"(?:^|;)height:(\d+)px", content)
        require(pos and w and h and int(key) not in rectangles, "支付线图例含重复或缺失的坐标")
        rectangles[int(key)] = (*map(int,pos.groups()),int(w[1]),int(h[1]))
    require(set(rectangles) == set(range(1,count+1)), "游戏标明的固定线与支付线图例数量不一致")
    candidates = []
    matching_size = False
    for a in assets:
        if not a["path"].lower().endswith((".webp",".png",".jpg",".jpeg")):
            continue
        with Image.open(directory / a["file"]) as image:
            if image.size != extent:
                continue
            matching_size = True
            image = image.convert("RGBA")
            lines = []
            for number in sorted(rectangles):
                x,y,w,h = rectangles[number]
                require(x+w <= extent[0] and y+h <= extent[1], "支付线矩形越界")
                cells = []
                for col in range(width):
                    matches = []
                    centers = []
                    for row in range(heights[col]):
                        cx = x+(2*col+1)*w//(2*width)
                        # 十倍金牛两侧的三格相对中间四格各错开半格。
                        cy = y+(2*row+1+height-heights[col])*h//(2*height)
                        colors = [image.getpixel((cx+dx,cy+dy)) for dx in (-1,0,1) for dy in (-1,0,1)]
                        highlighted = sum(min(r,g,b)>235 if numbered=="paytable_" else r>g>b and r-b>70
                                          for r,g,b,_ in colors)
                        if highlighted >= 7:
                            matches.append(col*height+row)
                        centers.append(tuple(sum(c[i] for c in colors)//len(colors) for i in range(4)))
                    # 透明底图可直接读不透明格。纯色底图要求唯一异色格，其余格颜色一致。
                    opaque = [i for i,c in enumerate(centers) if c[3] >= 230]
                    if len(opaque)==1 and all(c[3]<=25 or i in opaque for i,c in enumerate(centers)):
                        matches = [col*height+opaque[0]]
                    elif len(matches)!=1 and len(centers)>=3 and len(set(centers))==2:
                        unique = [i for i,c in enumerate(centers) if centers.count(c)==1]
                        if unique and max(abs(a-b) for a,b in zip(*set(centers)))>=60:
                            matches = [col*height+unique[0]]
                    if len(matches) == 1:
                        cells.extend(matches)
                if len(cells) == width:
                    lines.append(cells)
            if len(set(map(tuple, lines))) == count:
                candidates.append((lines,a))
    if not matching_size:
        raise CaptureGap(f"同版目录缺少 {extent[0]} × {extent[1]} 的中奖线图集，请打开赔付表并滚动到线图后保存。")
    require(len(candidates) == 1, "已取得对应尺寸的图集，无法唯一读出每条线的位置，需适配图集排版或高亮方式。")
    lines, image_asset = candidates[0]
    if sources is not None:
        for asset, role in ((style,"payline_css"),(image_asset,"payline_atlas")):
            sources.append({"path":asset["path"],"sha256":asset["source_sha256"],"role":role})
    return lines


def calculate(model, board, coin, level):
    ids, payout = model["symbols"], model["paytable"]
    wild, regular, scatter, summon = (ids[k] for k in ("wild","regular_wild","scatter","summoning_wild"))
    require(len(board) == model["width"] * model["height"] and all(type(x) is int for x in board), "普通局盘面形状无效")
    require(summon not in board and scatter not in board, "此分支缺少完整召唤或 Scatter 状态回包")
    require(all(str(x) in payout or x == regular for x in board), "有待核实的符号")
    require(coin in model["coins"] and type(level) is int and level in model["levels"], "原版没有此下注档")
    final = [wild if x == regular else x for x in board]
    wild_positions = [i for i,x in enumerate(board) if x == regular]
    factors, positions, wins = {}, {}, {}
    unit = Decimal(str(coin)) * level
    for i, cells in enumerate(model["lines"], 1):
        best = (0, 0)
        for sym, amounts in payout.items():
            length = 0
            for cell in cells:
                if final[cell] not in (wild, int(sym)):
                    break
                length += 1
            best = max(best,(amounts.get(str(length),0),length))
        factor, length = best
        if factor:
            k = str(i)
            factors[k], positions[k], wins[k] = factor, cells[:length], float(unit*factor)
    win = unit*sum(factors.values())
    stake = unit*model["base_bet"]
    tiers = [n for n in model["win_thresholds"] if win >= stake*Decimal(str(n))]
    return {**model["flags"], "st":1,"nst":1,"cs":coin,"ml":level,"tb":float(stake),"tbb":float(stake),
            "tw":float(win),"np":float(win-stake),"ctw":float(win),"aw":float(win),"twbm":float(win),"crtw":0,
            "rl":final,"orl":board,"gm":1,"sc":0,"cwc":int(bool(win)),"pcwc":int(bool(win)),"gwt":len(tiers) or -1,
            "ewf":{str(wild):wild_positions,str(summon):[],str(regular):wild_positions},
            "lw":wins or None,"wp":positions or None,"rwsp":factors or None,"fs":None}


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None):
    from symbol_ways import audit_step

    geom = re.search(r"(\d+)-reel, (\d+)-row", wording)
    lines = re.search(r"(\d+) bet lines \(fixed\)", wording)
    require(geom and lines and int(lines[1]) == gameinfo.get("mxl"), "原版说明与 GameInfo 的盘面、固定投注线不一致")
    width, height = map(int, geom.groups())
    require((width,height,int(lines[1]))==(5,5,25), "同机制的新盘面形状需验证")
    ids, payout = _paytable(Path(directory), manifest, tables)
    flags = {k:steps[0][k] for k in ("pf","wid","wt","wk","ge") if k in steps[0]}
    require(all(all(s.get(k)==v for k,v in flags.items()) for s in steps[:split]), "普通回合标志有未解释的变化")
    model = {"schema":1,"family":FAMILY,"base_bet":int(lines[1]),"width":width,"height":height,
             "symbols":ids,"paytable":payout,"lines":_paylines(Path(directory),manifest,width,height,int(lines[1]),sources=line_sources),
             "flags":flags,"win_thresholds":[gameinfo["wt"][k] for k in ("mw","bw","mgw","smgw")],
             "coins":gameinfo["cs"],"levels":gameinfo["ml"],"gaps":GAPS,
             "pools":[[s["orl"][col*height:(col+1)*height] for s in steps[:split]] for col in range(width)],
             "local_weights":"已观察普通局逐轴独立抽取，仅覆盖普通下注与常规 Wild。"}
    audit = []
    for i,s in enumerate(steps):
        require(s["st"]==1 and s["nst"]==1, "出现尚未核实的免费局状态链")
        out = calculate(model,s["orl"],s["cs"],s["ml"])
        diffs = [k for k in sorted(set(out) | set(s)) if k!="_wallet_ok" and s.get(k)!=out.get(k)]
        audit.append(audit_step(i,split,s,out["tw"],diffs))
    return model,audit


def generate(model, seed, coin, level):
    rng = random.Random(seed)
    board = [n for pool in model["pools"] for n in rng.choice(pool)]
    return [calculate(model,board,coin,level)]
