"""静态读取原版客户端的 PG 字段声明。只解析字面量，不运行抓取脚本。"""
import ast
import hashlib
from copy import deepcopy
from functools import lru_cache
import json
import re
from pathlib import Path
from ways_engine import CaptureGap

PG_DIR = Path(__file__).resolve().parent
COMMON_SCHEMA = PG_DIR / "mahjong_ways2_schema.json"
TRANSPORT = PG_DIR / "pg_transport.py"
MODULE = re.compile(r"""'([\w$-]{1,120})':\[function\([^)]{0,100}\)\{""")
STRING = r"'(?:\\.|[^'\\])*'"
TABLE = re.compile(r"function (\w+)\(\)\{var (\w+)=(\[" + STRING + r"(?:," + STRING + r")*\]);"
                   r"\1=function\(\)\{return \2;\};return \1\(\);\}")
LOOKUP = re.compile(r"function (\w+)\(\w+,\w+\)\{var (\w+)=(\w+)\(\);"
                    r"\1=function\((\w+),\w+\)\{\4=\4-(0x[\da-f]+);var (\w+)=\2\[\4\];return \6;\}")
ALIAS = re.compile(r"\b(\w+)=(\w+)(?=[;,])")
JOIN = re.compile(r"'([a-zA-Z0-9_$]*)'((?:\+'[a-zA-Z0-9_$]*')+)")
REGISTRY = re.compile(r"(\w+)\['registryKey'\]='(\w+)'")
MESSAGE = re.compile(r"__decorate\(\[\w+\['messageName'\]\('(\w+)'\)\],(\w+)\)")
API = re.compile(r"__decorate\(\[(\w+)\['api'\]\('(\w+)',(0x[\da-f]+|\d+),'(\w+)',"
                 r"(!0x[01]),(!0x[01]),(!0x[01])(?:,'(\w+)')?\)\],(\w+)\['prototype'\]")


def _aliases(start, source):
    pairs = ALIAS.findall(source)
    result = set(start)
    for _ in range(12):
        expanded = result | {a for a, b in pairs if b in result}
        if expanded == result:
            break
        result = expanded
    return result


def declarations(source):
    modules = list(MODULE.finditer(source))
    if not modules:
        raise ValueError("主脚本中缺少可识别的客户端模块")
    lookup, table = LOOKUP.search(source), TABLE.search(source)
    words, aliases, offset = [], set(), 0
    if lookup and table and lookup[3] == table[1]:
        if len(table[3]) > 2_000_000:
            raise ValueError("客户端字符串表超过解析上限")
        words = ast.literal_eval(table[3])
        offset = int(lookup[5], 16)
        aliases = _aliases({lookup[1]}, source[:modules[0].start()])
    types = {}
    for i, module in enumerate(modules):
        end = modules[i + 1].start() if i + 1 < len(modules) else len(source)
        part = source[module.end():end]
        if "__decorate(" not in part:
            continue
        if words:
            local = _aliases(aliases, part)
            def lookup_word(match):
                pos = int(match[2], 16) - offset
                if match[1] in local and 0 <= pos < len(words):
                    return repr(words[pos])
                return match[0]
            part = re.sub(r"\b(\w+)\((0x[0-9a-f]+)\)", lookup_word, part)
            part = JOIN.sub(lambda m: "'" + m[1] + "".join(re.findall(r"'(\w*)'", m[2])) + "'", part)
        previous_end = 0
        for marker in MESSAGE.finditer(part):
            name, ctor = marker.groups()
            section = part[previous_end:marker.start()]
            previous_end = marker.end()
            # 子消息可以仅声明 messageName；同一类显式登记 registryKey 时沿用它。
            registries = list(REGISTRY.finditer(section))
            if registries:
                registry = registries[-1]
                if registry[1] != ctor:
                    continue
                name = registry[2]
                section = section[registry.end():]
            matches = list(API.finditer(section))
            if not matches or len(matches) != section.count("__decorate("):
                continue
            fields = {}
            for match in matches:
                _, key, tag, kind, repeated, collection, nullable, key_type, target = match.groups()
                if target != ctor or collection != "!0x1":
                    raise ValueError("客户端字段声明冲突或使用未适配的集合")
                spec = {"id": int(tag, 0), "type": kind}
                if nullable == "!0x0":
                    spec["type"] = kind[0].upper() + kind[1:] + "Nullable"
                if key_type:
                    spec["keyType"] = key_type
                if repeated == "!0x0":
                    spec["rule"] = "repeated"
                if key in fields and fields[key] != spec:
                    raise ValueError("同一消息字段有不同的类型或编号")
                fields[key] = spec
            if (len({f["id"] for f in fields.values()}) != len(fields) or
                    name in types and types[name]["fields"] != fields):
                raise ValueError("原版脚本对同一消息给出了冲突的字段")
            types[name] = {"fields": fields}
    for key in ("GeneralSlotTransactionModel", "SlotCommonResponse"):
        if key not in types:
            raise ValueError("主脚本缺少可完整读取的字段声明 " + key)
    return types


@lru_cache(maxsize=3)
def _script_types(data):
    # 按已核对的原始字节复用静态解析。各导航会扩展字段，不能共用可变对象。
    return declarations(data.decode("utf-8-sig"))


def load_types(directory, manifest):
    root = manifest["entry"]["path"].rsplit("/", 1)[0]
    script = re.compile(re.escape(root) + r"/assets/main/index(?:[.-][\w-]+)?\.js")
    candidates = {a["source_sha256"]: a for a in manifest["assets"] if script.fullmatch(a["path"])}
    if not candidates:
        raise CaptureGap("该次启动缺少同版游戏主脚本 assets/main/index*.js")
    if len(candidates) != 1:
        raise ValueError("缺少唯一的同版游戏主脚本 assets/main/index*.js")
    digest, asset = next(iter(candidates.items()))
    if asset["output_bytes"] > 8 * 1024 * 1024:
        raise ValueError("游戏主脚本超过静态分析上限")
    data = (directory / asset["file"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("游戏主脚本与抓取摘要不符")
    declared = deepcopy(_script_types(data))
    # 仅使用旧适配器已验证的 PG 公共交易、钱包及包装类型；游戏扩展全部取自本批客户端。
    shared = json.loads(COMMON_SCHEMA.read_bytes())
    common = shared["transaction"]["nested"]
    wallet = shared["wallet"]["nested"]
    fields = {k: s for k, s in common["__root__"]["fields"].items() if s["id"] <= 21 or s["id"] == 72}
    fields.update(wallet["__root__"]["fields"])
    for key in ("GeneralSlotTransactionModel", "SlotCommonResponse"):
        for name, spec in declared[key]["fields"].items():
            # 游戏消息可重新声明交易基类的玩法扩展（如 wp/lw）。钱包与公共字段不能重编号。
            inherited_extension = (key == "SlotCommonResponse" and
                                   name in declared["GeneralSlotTransactionModel"]["fields"] and
                                   min(fields[name]["id"], spec["id"]) >= 100)
            if name in fields and fields[name]["id"] != spec["id"] and not inherited_extension:
                raise ValueError("游戏声明重新使用了已有的字段名")
            fields[name] = spec
    if len({s["id"] for s in fields.values()}) != len(fields):
        raise ValueError("游戏声明与公共协议使用了冲突的字段编号")
    types = {k: v for k, v in {**common, **wallet}.items()
             if k in ("CommonMarkRead", "Bonus", "FreeGame")
             or re.fullmatch(r"(?:U?Int(?:32|64)|Bool|Double)(?:Nullable|List(?:Collection)?)", k)}
    types.update(declared)
    types["Spin"] = {"fields": fields}
    types["GameInfo"] = {"fields": {"bl": {"id": 1, "type": "double"}, "cc": {"id": 4, "type": "string"}}}
    system = declared.get("GeneralSlotSystemModel", {}).get("fields", {})
    if not all(system.get(k, {}).get("rule") == "repeated" for k in ("cs", "ml")):
        raise ValueError("原版缺少初始化下注档位声明")
    config = types["GameInfo"]["fields"]
    for name, spec in system.items():
        if name in config or spec["id"] in {item["id"] for item in config.values()}:
            raise ValueError("初始化公共字段与游戏声明冲突")
        config[name] = spec
    if config.get("wt") == {"id": 22, "type": "bytes"} and "WinThreshold" in declared:
        config["wt"] = {"id": 22, "type": "WinThreshold"}
    return types, {"path": asset["path"], "sha256": digest,
                   "game_fields": {k: v["id"] for k, v in declared["SlotCommonResponse"]["fields"].items()}}
