"""从本款捕获的静态原件生成十线重转机制的规则输入与指定盘面期望。"""
from decimal import Decimal
import hashlib
import json
import re

from count_prize import game_constant_module
from fixed_summoning_lines import require
from original_payout_audit import scalar_table
from pg_schema import declarations


FULL = "满屏同符号或 Wild 十倍派彩"
FULL_RULE = "When one symbol (and/or Wild symbol) occupies all of the reel positions, the win will be multiplied by x10."
RESPIN_RULE = "the first and third reel will share the same symbols, and all reels will respin until there is a win."
LAYOUT_RULE = "3-reel, 3-row (for reel 1 and 3) and 4-row (for reel 2) video slot featuring respins until win and x10 multiplier."
WIRE = {"rf": (103, "bool"), "rtf": (104, "bool"), "fs": (105, "bool"),
        "rc": (106, "int32"), "im": (107, "bool"), "itw": (108, "bool")}


def symbol_names(module):
    ends = list(re.finditer(r";\}\(\w+=\w+\['SYMBOL'\]\|\|\(\w+\['SYMBOL'\]=\{\}\)\)", module))
    require(len(ends) == 1, "缺少唯一的本款 SYMBOL 枚举")
    body = module[module.rfind("function(", 0, ends[0].start()):ends[0].start()]
    positions = re.fullmatch(r"function\((\w+)\)\{(?:var \w+=\w+;)?(.+)", body)
    require(positions, "本款 SYMBOL 枚举结构未适配")
    var = re.escape(positions[1])
    ids = {}
    for assignment in positions[2].split(","):
        item = re.fullmatch(var + r"\[" + var + r"\['([A-Z][A-Z0-9_]*)'\]=(0x[0-9a-f]+|\d+)\]='\1'", assignment)
        require(item and item[1] not in ids, "本款 SYMBOL 枚举存在无法解析或重复的成员")
        ids[item[1]] = int(item[2], 0)
    require(len(set(ids.values())) == len(ids) and 99 not in ids.values() and {"WILD", "NONE"} <= ids.keys(),
            "本款符号编号重复或与交错盘面占位冲突")
    only_wild = re.search(r"'FIRST_SPECIAL_SYMBOL':(\w+)\['WILD'\],'LAST_SPECIAL_SYMBOL':\1\['WILD'\]", module)
    require(only_wild, "本款主脚本未确认 Wild 是唯一特殊符号")
    icons = {"paytable_special_symbols": ids["WILD"]}
    for key in ids:
        if key in ("WILD", "NONE"):
            continue
        name = re.fullmatch(r"([HML])[1-9]\d*_([A-Z0-9_]+)", key)
        require(name, "本款符号角色尚未适配：" + key)
        icon = (name[1] + "_" + name[2]).lower()
        require(icon not in icons, "不同枚举对应同一赔付图标")
        icons[icon] = ids[key]
    require(len(icons) >= 3, "赔付表至少需要两种可区分的普通符号")
    return icons


def rule_materials(directory, manifest, sources):
    root = manifest["entry"]["path"].rsplit("/", 1)[0] + "/"
    assets = {a["path"]: a for a in manifest["assets"] if a["path"].startswith(root)}
    require(all(s["path"] in assets for s in sources), "规则或赔付原件不属于本次入口")
    features = []
    labels = set()
    wild_key = None
    for path, asset in assets.items():
        if not path.endswith(".json") or asset["output_bytes"] > 512000 or "/" in path[len(root):]:
            continue
        raw = (directory / asset["file"]).read_bytes()
        try:
            doc = json.loads(raw)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(doc, dict):
            continue
        for key, block in doc.items():
            if isinstance(block, dict) and key.endswith("PayoutAndRulesShared"):
                bodies = [v for k,v in block.items() if k.startswith("Body")]
                if FULL_RULE not in bodies:
                    continue
                require(len(bodies) == 4 and all(isinstance(v,str) for v in bodies), "原版另有未适配的特殊机制")
                cap = next((m for v in bodies if (m := re.fullmatch(
                    r"Stand a chance to win up to ([1-9]\d*)x of the total bet amount\.", v))), None)
                feature = next((m[1] for v in bodies if (m := re.fullmatch(
                    r"During any spin, the ([^.,]+) may be randomly triggered while the reels are spinning\.", v))), None)
                require(cap and feature and f"During the {feature}, {RESPIN_RULE}" in bodies,
                        "原版另有未适配的特殊机制或十倍条件")
                game_rules = doc.get(key.removesuffix("PayoutAndRulesShared") + "Rules", {})
                require(set(game_rules) == {"GeneralRules1", "GeneralRules2"}
                        and game_rules["GeneralRules1"].endswith(LAYOUT_RULE)
                        and "10 bet lines (fixed)" in game_rules["GeneralRules2"]["value"], "本款十线交错盘面规则有变化")
                features.append((path, int(cap[1])))
            if isinstance(block, dict) and block.get("WildDescription") == "Wild symbol substitutes for all symbols.":
                require(hashlib.sha256(raw).hexdigest() == asset["source_sha256"], "Wild 规则与原包摘要不符")
                labels.add((key + ".WildDescription", path))
        if any(s.get("scalar_symbol_values") and s["path"] == path for s in sources):
            for seg in doc.get("data", []):
                if isinstance(seg,dict) and seg.get("segment_id") == "symbol_payout":
                    texts = [label for sec in seg.get("segment_content", []) if sec.get("type") == "list"
                             for label in sec.get("content", []) if isinstance(label,str) and label.endswith(".WildDescription")]
                    require(len(texts) == 1 and wild_key in (None, texts[0]), "未能定位该赔付表引用的 Wild 说明")
                    wild_key = texts[0]
    require(len(features) == 1 and any(s.get("rules") and s["path"] == features[0][0] for s in sources),
            "缺少同版完整十倍规则正文")
    wild_docs = [path for key,path in labels if key == wild_key]
    require(len(wild_docs) == 1, "无法把该赔付表的特殊图标与本款 Wild 规则对应")
    for s in sources:
        if s["path"] == features[0][0] or s.get("scalar_symbol_values"):
            require(hashlib.sha256((directory / assets[s["path"]]["file"]).read_bytes()).hexdigest() == s["sha256"],
                    "规则或赔率原件摘要不符")
    module, script, reference = game_constant_module(directory, manifest)
    require(module and script, "缺少本款符号和结算字段的客户端主脚本")
    fields = declarations(script).get("SlotCommonResponse", {}).get("fields", {})
    require(all(fields.get(k) == {"id": i, "type": t} for k,(i,t) in WIRE.items()),
            "本款原版声明的重转、满屏标记或协议版本尚未匹配")
    icons = symbol_names(module)
    sources.extend([{**reference, "role":"symbol_and_settlement_declarations"},
                    {"path":wild_docs[0], "sha256":assets[wild_docs[0]]["source_sha256"], "role":"wild_rule"}])
    chart = scalar_table(sources, icons, icons.values())
    require(max(row["3"] for row in chart.values()) * 10 == features[0][1],
            "满屏倍率、每线赔率和本款玩法说明标出的最高倍数不一致")
    return icons["paytable_special_symbols"], chart


def specified_boards(model):
    """以规则的整屏、单个例外和 Wild 替代语义直接给出预期，不调用引擎计奖。"""
    wild = model["wild_id"]
    chart, lines = model["paytable"], model["lines"]
    regular = sorted(set(chart) - {wild})
    require(len(regular) >= 2, "无法构造两种不同符号的边界盘面")
    first = {"coin_minor": int(Decimal(str(model["coins"][0])) * 100), "level": model["levels"][0]}
    last = {"coin_minor": int(Decimal(str(model["coins"][-1])) * 100), "level": model["levels"][-1]}
    cases = []
    def add(name, symbol, bet, *, exception=None, substitute=False):
        board = [symbol] * 12
        board[3] = board[11] = 99
        if substitute:
            board[4] = wild
        winners = list(range(1, 11))
        if exception is not None:
            board[4] = exception
            winners = [i for i, path in enumerate(lines, 1) if 4 not in path]
        factor = chart[symbol]["3"]
        award = factor * bet["coin_minor"] * bet["level"] * len(winners) * (10 if exception is None else 1)
        cases.append({"name":name, "board":board, "bet":bet, "expected":{"winning_lines":winners,
                      "line_factor":factor, "payout_minor":award, "full":exception is None,
                      "stake_minor":0, "state":4, "next_state":1}})
    for symbol in [*regular, wild]:
        add(f"全屏同符号 {symbol}", symbol, first)
    add("单个 Wild 替代且保留十倍", regular[0], last, substitute=True)
    add("夹入第二种普通符号后取消十倍", regular[0], first, exception=regular[1])
    return cases
