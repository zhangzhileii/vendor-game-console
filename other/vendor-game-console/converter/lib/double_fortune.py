"""双囍临门原版双盘、双符号与 30 条固定支付线。"""
import hashlib
import re

from fixed_summoning_lines import require
from ways_engine import require_sample

FAMILY = "double-fortune-twin-lines"
GAPS = ["本地按本款建模段分列抽样。原厂符号概率及十万倍封顶回包仍待核对。"]
SYMBOLS = (0, 3, 5, 7, 9, 11, 13, 15, 17)
ICONS = ("paytable_wild s_wild", "paytable_symbol h_bracelet", "paytable_symbol h_angpow",
         "paytable_symbol h_heel", "paytable_symbol h_biscuit", "paytable_symbol l_a",
         "paytable_symbol l_k", "paytable_symbol l_q", "paytable_symbol l_j")
SCRIPT = "82443b6dd30d5412234750cf6447084e5ba5306c1d1a040f022c5b98f1b77d43"


def matches(identity, wording):
    return identity == ("double-fortune", "v4") and all(text in wording for text in (
        "30 bet lines (fixed)", "count as two symbols", "with 8 free spins",
        "two sets of 5 x 3 reels", "multiplied by x8", "1 free spin is awarded for each Scatter"))


def training_gaps(training):
    conditions = (
        (any(s["st"] == 2 and s["nst"] == 1 for s in training), "双盘免费局结清"),
        (any((s.get("fs") or {}).get("fsm") == 8 for s in training), "双盘同时中奖并乘八"),
        (any((s.get("fs") or {}).get("as", 0) > 0 for s in training), "免费局按 Scatter 追加次数"),
    )
    return ["请取得双囍临门" + label + "及其原始结算回包。" for found, label in conditions if not found]


def original_lines(directory, manifest, sources):
    # 路线来自同版 PayLineController.LINE_POINT_MAP，每条线两端是画线端点，中间五点是卷轴。
    from ast import literal_eval
    from pg_schema import JOIN, LOOKUP, MODULE, TABLE, _aliases

    assets = [a for a in manifest["assets"] if re.fullmatch(r"/48/assets/main/index[.\w-]*\.js", a["path"])]
    require(len(assets) == 1 and assets[0]["source_sha256"] == SCRIPT, "本次支付线主脚本版本待核对")
    raw = (directory / assets[0]["file"]).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == SCRIPT, "双囍支付线脚本内容与归档不一致")
    script = raw.decode("utf-8-sig")
    lookup, table = LOOKUP.search(script), TABLE.search(script)
    require(lookup and table and lookup[3] == table[1], "双囍主脚本的字符串表未识别")
    words, offset = literal_eval(table[3]), int(lookup[5], 16)
    modules = list(MODULE.finditer(script))
    aliases = _aliases({lookup[1]}, script[:modules[0].start()])
    i = next(i for i, m in enumerate(modules) if m[1] == "PayLineController")
    part = script[modules[i].end():modules[i+1].start()]
    local = _aliases(aliases, part)

    def lookup_word(match):
        pos = int(match[2], 16) - offset
        return repr(words[pos]) if match[1] in local and 0 <= pos < len(words) else match[0]

    part = re.sub(r"\b(\w+)\((0x[0-9a-f]+)\)", lookup_word, part)
    part = JOIN.sub(lambda m: "'" + m[1] + "".join(re.findall(r"'(\w*)'", m[2])) + "'", part)
    route = re.search(r"\['LINE_POINT_MAP'\]=\[\[(.*?)\]\]", part)
    require(route, "同版客户端缺少支付线原始坐标")
    points = [(int(x, 0), int(y, 0)) for x, y in re.findall(
        r"cc\['v2'\]\((-?0x[\da-f]+),(-?0x[\da-f]+)\)", route[1])]
    require(len(points) == 210, "30 条原版支付线的路线点数不完整")
    lines = []
    for start in range(0, len(points), 7):
        positions = []
        for col, (_, y) in enumerate(points[start+1:start+6]):
            row = 2 if 8 <= y <= 175 else 1 if 208 <= y <= 392 else 0 if 425 <= y <= 575 else None
            require(row is not None, "支付线坐标超出原版三个符号行")
            positions.append(col*3 + row)
        lines.append(positions)
    require(len(set(map(tuple, lines))) == 30, "双囍原版固定线重复")
    sources.append({"path": assets[0]["path"], "sha256": SCRIPT, "role": "double_fortune_client_lines"})
    return lines


def build_model(training, info, tables, directory, manifest, sources):
    missing = training_gaps(training)
    require_sample(not missing, " ".join(missing))
    require(info.get("mxl") == 30 and info.get("maxwm") == 100000, "双囍原版基础投注或封顶值不符")
    charts = [section.get("symbols") for source in sources for section in source.get("raw_symbol_sections", [])
              if source.get("paytable") and section.get("id") == "payout_symbol"]
    require(charts and all(chart == list(ICONS) for chart in charts) and tables and
            all(chart == tables[0] for chart in tables) and len(tables[0]) == len(SYMBOLS) and
            all(set(row) == set(map(str, range(3, 11))) for row in tables[0]), "同版符号赔率与原图标顺序不符")
    charts = dict(zip(map(str, SYMBOLS), tables[0]))
    paid = [s for s in training if s["st"] == 1]
    free = [s for s in training if s["st"] == 2]
    preview = {tuple(s["fs"]["rl"]) for s in paid if s["nst"] == 2}
    require(len(preview) == 1, "入场触发免费玩法时的第二盘预览不唯一")
    boards = [[s["rl"] for s in paid], [s["rl"] for s in free], [s["fs"]["rl"] for s in free]]
    reel_sets = [[[board[c*3:c*3+3] for board in mode] for c in range(5)] for mode in boards]
    return {"schema":1, "family":FAMILY, "implementation":"double_fortune", "width":5, "height":3,
            "max_win":100000, "base_bet":30, "coins":info["cs"], "levels":info["ml"],
            "win_thresholds":[info["wt"][k] for k in ("mw","bw","mgw","smgw")],
            "flags":{k:paid[0][k] for k in ("pf","wt","wk")}, "preview":list(preview.pop()),
            "reel_sets":reel_sets, "lines":original_lines(directory, manifest, sources), "paytable":charts}


def compile_family(steps, gameinfo, tables, wording, split, directory, manifest, line_sources):
    from emitter import audit_native_steps
    model = build_model(steps[:split], gameinfo, tables, directory, manifest, line_sources)
    return model, audit_native_steps(model, steps, split)
