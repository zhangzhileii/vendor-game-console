"""PG v4 的有界类型解码。预览复用同一份传输与消息定义。"""
import importlib.util
import json
import math
from pathlib import Path
import re
import struct
from urllib.parse import parse_qsl

_transport_path = Path(__file__).with_name("pg_transport.py")
_spec = importlib.util.spec_from_file_location("pg_transport", _transport_path)
transport = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(transport)

VARINT = {"bool", "int32", "uint32", "int64", "uint64"}
WIRE = {**dict.fromkeys(VARINT, 0), "double": 1, "string": 2, "bytes": 2}


class DecodedSpin(dict):
    """保留原版声明的字段名，供样本导出时验证数值树。"""


class Codec:
    def __init__(self, gid, types, transport="packed"):
        if transport not in ("packed", "form-protobuf"):
            raise ValueError("未识别的回合传输类型")
        self.transport = transport
        self.gid = str(gid)
        self.salt = sum(map(int, str(gid)))
        self.types = types
        self.by_id = {t: {s["id"]: (k, s) for k, s in obj["fields"].items()} for t, obj in types.items()}
        self.names = frozenset(k for t, obj in types.items() if t not in ("Spin", "GameInfo", "Bonus", "FreeGame")
                               for k in obj["fields"])

    def value(self, kind, wire, raw, depth):
        if wire != WIRE.get(kind, 2):
            raise ValueError("字段的 wire type 与原版声明不符")
        if kind in VARINT:
            if kind == "bool":
                if raw not in (0, 1):
                    raise ValueError("布尔值越界")
                return bool(raw)
            if kind.endswith("32") and raw > 0xffffffff and not (kind == "int32" and raw >= (1 << 64) - (1 << 31)):
                raise ValueError("32 位整数字段越界")
            bits = 32 if kind.endswith("32") else 64
            raw &= (1 << bits) - 1
            return raw - (1 << bits) if kind.startswith("int") and raw >= 1 << (bits - 1) else raw
        if kind == "double":
            value = struct.unpack("<d", raw)[0]
            if not math.isfinite(value):
                raise ValueError("浮点字段不是有限数")
            return value
        if kind == "string":
            return raw.decode("utf8")
        if kind == "bytes":
            return bytes(raw)
        child = self.message(raw, kind, depth + 1)
        if "__value" in self.types[kind]["fields"]:
            spec = self.types[kind]["fields"]["__value"]
            return child.get("__value", [] if spec.get("rule") == "repeated" else 0)
        return child

    def message(self, raw, name, depth=0):
        if depth > 12 or name not in self.by_id:
            raise ValueError("缺少可解析的嵌套消息声明 " + name)
        result = {}
        for number, wire, data in transport.fields(raw):
            if number not in self.by_id[name]:
                raise ValueError(f"原版声明未覆盖 {name} 字段 {number}")
            key, spec = self.by_id[name][number]
            kind = spec["type"]
            if "keyType" in spec:
                if wire != 2:
                    raise ValueError("映射字段的 wire type 无效")
                entry = list(transport.fields(data))
                if len(entry) != len({n for n, _, _ in entry}) or not all(n in (1, 2) for n, _, _ in entry):
                    raise ValueError("映射条目结构无效")
                entry = {n: (w, v) for n, w, v in entry}
                idx = str(self.value(spec["keyType"], *entry.get(1, (0, 0)), depth))
                if idx in result.setdefault(key, {}):
                    raise ValueError("映射条目重复")
                default_wire = WIRE.get(kind, 2)
                fallback = {0: 0, 1: bytes(8), 2: b""}[default_wire]
                result[key][idx] = self.value(kind, *entry.get(2, (default_wire, fallback)), depth)
            elif spec.get("rule") == "repeated":
                values = result.setdefault(key, [])
                if wire == 2 and (kind in VARINT or kind == "double"):
                    pos = 0
                    while pos < len(data):
                        if kind == "double":
                            if pos + 8 > len(data):
                                raise ValueError("连续 double 长度无效")
                            v, pos = data[pos:pos + 8], pos + 8
                        else:
                            v, pos = transport.read_varint(data, pos)
                        values.append(self.value(kind, WIRE[kind], v, depth))
                else:
                    values.append(self.value(kind, wire, data, depth))
                if len(values) > 1024:
                    raise ValueError("数组超过解析上限")
            else:
                if key in result:
                    raise ValueError("单值字段重复 " + key)
                result[key] = self.value(kind, wire, data, depth)
        return result

    def response(self, body, game_info=False):
        return self._response(body, game_info, controls_only=False)

    def control_state(self, body, game_info=False):
        """只返回驱动原版界面所需的公共字段。玩法转换仍须完整解码所有回包。"""
        data=self._response(body, game_info, controls_only=True)
        si=data["ls"]["si"] if game_info else data["si"]
        if not game_info and (abs(si["blb"]-si["tb"]-si["blab"])>0.00001 or abs(si["blab"]+si["tw"]-si["bl"])>0.00001):
            raise ValueError("回合金额与钱包余额不一致")
        state={k:si[k] for k in ("sid","psid","st","nst","tb")}
        if game_info:
            return {"ls":{"si":state},"cc":data.get("cc"),"bl":data.get("bl")}
        # 奖励结束时可能再发一个零金额步骤，驱动需要保存最后一笔实际派彩的局号与余额。
        state.update(tw=si["tw"], bl=si["bl"])
        return {"si":state}

    def _response(self, body, game_info, *, controls_only):
        payload = body if self.transport == "form-protobuf" else transport.unpack(body, salt=self.salt)[0]
        info = None
        spin = bytearray()
        sid = None
        for tag, wire, data in transport.fields(payload):
            if tag==1 and wire==2 and re.fullmatch(rb'[0-9]{1,24}',data):
                sid=data.decode('ascii')
            if tag == 999 and wire == 2:
                error = list(transport.fields(data))
                if (not game_info and [(n,w) for n,w,_ in error]==[(1,2),(2,2),(4,0)] and
                        error[0][2]==b'1034' and error[1][2]==b'Invalid request' and error[2][2]==3):
                    from offline_samples import GameResponseError
                    raise GameResponseError("原站拒绝本次 Spin（1034）",reply={
                        "dt":{"si":{"sid":sid}} if sid else {},"err":{"cd":"1034","msg":"Invalid request"}})
                if ([(n,w) for n,w,_ in error] == [(1,2),(2,2),(4,0)] and
                        error[0][2] == b"1200" and error[1][2] == b"Internal server error"):
                    from offline_samples import GameResponseError
                    raise GameResponseError("原站返回内部服务错误")
            if tag == 900:
                if not game_info or info is not None or wire != 2:
                    raise ValueError("GameInfo 附加消息与接口不符")
                info = self.message(data, "GameInfo")
            elif not (controls_only and 100<=tag<900 and tag not in self.by_id["Spin"]):
                if controls_only and not game_info and wire == 2 and self.by_id["Spin"].get(tag) == (
                        "fs", {"id": tag, "type": "CandySuperwinFreeSpin"}):
                    # 录制只用公共回合、金额与状态。保留免费局已声明字段的类型和重复校验。
                    declared = self.by_id["CandySuperwinFreeSpin"]
                    data = b"".join(transport.field(n, w, v) for n, w, v in transport.fields(data)
                                    if (n, w) != (6, 2) or n in declared)
                spin.extend(transport.field(tag, wire, data))
        si = DecodedSpin(self.message(spin, "Spin"))
        si.numeric_fields = self.names
        if self.gid == "107" and self.by_id["Spin"].get(117) == ("cascade_index", {"id":117,"type":"uint32"}):
            index = si.get("cascade_index")
            state = si.get("st")
            if state in (4,22):
                count = (si.get("fstc") or {}).get(str(state))
                if (type(index) is not int or index < 1 or type(count) is not int or index > count
                        or state == 4 and index != count
                        or si.get("cwc",0) not in (0,index+1)):
                    raise ValueError("美猴王连消序号与状态计数不符")
            elif index is not None:
                raise ValueError("美猴王非连消步骤出现连消序号")
            si.numeric_fields = self.names | {"cascade_index"}
        if not (all(re.fullmatch(r"[0-9]{1,24}", si.get(k, "")) for k in ("sid", "psid"))
                and isinstance(si.get("rl"), list) and 0 < len(si["rl"]) <= 512
                and all(type(x) is int for x in si["rl"])
                and all(0 < si.get(k, 0) for k in ("st", "nst", "cs", "ml"))
                and any(k in si for k in ("blb", "blab", "bl"))):
            raise ValueError("局号、盘面、状态或钱包缺少必要字段")
        for k in ("tb", "tbb", "tw", "np", "aw", "blb", "blab", "bl"):
            si.setdefault(k, 0)
        if min(si["tb"], si["tw"]) < 0:
            raise ValueError("扣注或派彩为负")
        if "rwsp" in si:
            si["rwsp"] = json.loads(si["rwsp"]) if si["rwsp"] else None
            if si["rwsp"] is not None and not isinstance(si["rwsp"], dict):
                raise ValueError("rwsp 的内嵌 JSON 结构尚未适配")
        if si.get("pmt") == b"":
            si["pmt"] = None
        elif si.get("pmt") == b"{}":
            si["pmt"] = {}
        for key, value in si.items():
            if isinstance(value, bytes):
                raise ValueError("字段尚有未解释的二进制内容 " + key)
        if game_info:
            if not info or not all(info.get(k) and all(v > 0 for v in info[k]) for k in ("ml", "cs")):
                raise ValueError("GameInfo 缺少有效的币值或下注级别")
            return {**info, "ls": {"si": si}}
        return {"si": si}

    def encode(self, values, name):
        def scalar(tag, kind, value):
            if kind in VARINT:
                return transport.field(tag, 0, int(value))
            if kind == "double":
                return transport.double_field(tag, value)
            if kind == "string":
                return transport.text_field(tag, value)
            if kind != "bytes":
                if "__value" in self.types[kind]["fields"]:
                    value = {"__value": value}
                value = self.encode(value, kind)
            return transport.field(tag, 2, value)
        out = bytearray()
        for key, spec in self.types[name]["fields"].items():
            value = values.get(key)
            if value is None:
                continue
            tag, kind = spec["id"], spec["type"]
            if key == "rwsp" and isinstance(value, dict):
                value = json.dumps(value, separators=(",", ":"))
            if key == "pmt" and value == {}:
                value = b"{}"
            if "keyType" in spec:
                for idx, item in value.items():
                    entry = scalar(1, spec["keyType"], idx if spec["keyType"] == "string" else int(idx)) + scalar(2, kind, item)
                    out.extend(transport.field(tag, 2, entry))
            elif spec.get("rule") == "repeated":
                for v in value:
                    out.extend(scalar(tag, kind, v))
            else:
                out.extend(scalar(tag, kind, value))
        return bytes(out)

    def request(self, body, game_info, *, shaolin_selection=False):
        if not isinstance(body, bytes):
            raise ValueError("本地接口需要二进制请求")
        if shaolin_selection and (self.gid != "67" or self.transport != "packed" or game_info):
            raise ValueError("选人协议与游戏或传输方式不符")
        if self.transport == "form-protobuf":
            if len(body) > 8192:
                raise ValueError("表单超出大小限制")
            pairs = parse_qsl(body.decode("utf8"), strict_parsing=True, max_num_fields=16)
            form = dict(pairs)
            allowed = {"atk", "btt", "pf", "wk"} | (set() if game_info else {"cs", "ml", "id", "fb", "ab"})
            if len(form) != len(pairs) or set(form) - allowed:
                raise ValueError("本地表单包含未知参数或重复值")
            return form, None
        raw, seed = transport.unpack(body, salt=self.salt)
        entries = list(transport.fields(raw))
        if len({n for n, _, _ in entries}) != len(entries):
            raise ValueError("请求字段重复")
        if game_info:
            # 启动请求还有一个可选的不透明字段 4。本机不读取或保存它的内容。
            for n, w, v in entries:
                if n not in (1, 2, 3, 4, 12) or n == 4 and (w != 2 or len(v) > 4096):
                    raise ValueError("初始化请求的字段尚未适配")
            raw = b"".join(transport.field(n, w, v) for n, w, v in entries if n != 4)
        if shaolin_selection:
            selected = [(w, v) for n,w,v in entries if n == 41]
            if len(selected) != 1 or selected[0][0] != 0 or not 2 <= selected[0][1] <= 6:
                raise ValueError("选项超出本款原版范围或缺失")
            raw = b"".join(transport.field(n,w,v) for n,w,v in entries if n != 41)
            return {**transport.decode_request(raw), "ps": selected[0][1]}, seed
        return transport.decode_request(raw), seed

    def reply(self, data, game_info, seed):
        si = data["ls"]["si"] if game_info else data["si"]
        raw = self.encode(si, "Spin")
        if game_info:
            raw += transport.field(900, 2, self.encode(data, "GameInfo"))
        return raw if self.transport == "form-protobuf" else transport.pack(raw, seed, self.salt)
