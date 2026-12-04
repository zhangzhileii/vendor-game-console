"""把当前游戏的 PG 二进制响应交给样本、规则和验收流程。"""
from collections import Counter
import json
import re

from offline_samples import HISTORY, GameResponseError, SampleReplay, _envelope, _numbers, _origin, _spin
from pg_schema import load_types
from pg_player_selection import SELECTION, SPIN as SHAOLIN_SPIN, check_round_action
from ways_engine import CaptureGap

BINARY_MIME = "application/octet-stream"
CORE = ("psid", "st", "nst", "rl", "cs", "ml", "tb", "tw", "blb", "blab", "bl")


def _mime(row):
    return row["mime"].split(";")[0].lower().strip()


def _business_error(row):
    if _mime(row) != "application/json" or not row["has_body"] or (row.get("size") or 0) > 2 * 1024 * 1024:
        return False
    try:
        data = json.loads(row["read"]())
        return (isinstance(data, dict) and isinstance(data.get("err"), dict) and
                data["err"].get("cd") is not None)
    except (ValueError, OSError, RecursionError):
        return False


def _history(rows, origin, gid, game_fields):
    found, conflicts = {}, set()
    for row in rows:
        try:
            if row["method"] != "POST" or _origin(row["url"]) != (origin, HISTORY):
                continue
            for bet in _envelope(row)["bh"]:
                if str(bet["gid"]) != str(gid):
                    continue
                for detail in bet["bd"]:
                    gd, sid = detail["gd"], detail["tid"]
                    if not isinstance(gd, dict) or gd.get("sid") != sid:
                        continue
                    view = {k: gd[k] for k in (*CORE, *game_fields) if k in gd}
                    if sid in found and found[sid] != view:
                        conflicts.add(sid)
                    found[sid] = view
        except (KeyError, TypeError, OSError, ValueError, RecursionError):
            continue
    return found, conflicts


def _same(a, b):
    if type(a) in (int, float) and type(b) in (int, float):
        return abs(a - b) <= .000001
    return type(a) is type(b) and a == b


def _explicit_match(wire, history):
    if isinstance(wire, dict):
        return isinstance(history, dict) and all(k in history and _explicit_match(v, history[k]) for k, v in wire.items())
    if isinstance(wire, list):
        return isinstance(history, list) and len(wire) == len(history) and all(_explicit_match(a, b) for a, b in zip(wire, history))
    return _same(wire, history)


def _ganesha_positions(gid, types, source):
    # 此版脚本引用位置变化但没有登记子消息。按同局前一步 es 与当前 esb 核对推导结果。
    if str(gid) != "75" or source["sha256"] != "6cf2de575bc946e6e96095d7347c89633174aab52aca1067f377285e41926f68":
        return
    ref = types.get("GaneshaFortuneRespin", {}).get("fields", {}).get("espt")
    fields = {"op": {"id": 1, "type": "int32", "rule": "repeated"},
              "np": {"id": 2, "type": "int32", "rule": "repeated"}}
    if ref != {"id": 2, "type": "PositionTransformation", "keyType": "int32"}:
        raise ValueError("福运象财神位置变化引用与已核对版本不符")
    if types.setdefault("PositionTransformation", {"fields": fields}) != {"fields": fields}:
        raise ValueError("福运象财神位置变化声明冲突")
    source["observed_fields"] = {"PositionTransformation.op": 1, "PositionTransformation.np": 2}


def capture_codec(directory, manifest, gid, version, forms):
    """录制器和转换器使用同一客户端字段声明、请求传输和钱包类型。"""
    from pg_codec import Codec
    if version != "v4":
        raise ValueError("尚无对应版本的 PG 二进制传输适配器 " + version)
    if len(forms) != 1:
        raise ValueError("同一版本抓取包含不一致的请求传输类型")
    types, source = load_types(directory, manifest)
    _ganesha_positions(gid, types, source)
    # 仅这版美猴王的同款原包证实 117 随每段连消从 1 递增。
    # 单列推导字段，不混入原脚本声明，也不据此推断新增局的开奖方式。
    if (str(gid) == "107" and source["sha256"] ==
            "1103504abc358254adbdb76d565f84a64e8c0713c5fb8d867734a24d9282ab89"):
        fields = types["Spin"]["fields"]
        if "cascade_index" in fields or any(v["id"] == 117 for v in fields.values()):
            raise ValueError("美猴王连消字段与声明冲突")
        fields["cascade_index"] = {"id":117, "type":"uint32"}
        source["observed_fields"] = {"cascade_index":117}
    protocol = {"transport":"form-protobuf" if True in forms else "packed"}
    config = types["GameInfo"]["fields"]
    if all(s["id"] != 24 for s in config.values()):
        config["fb"] = {"id":24, "keyType":"string", "type":"CapturedWagerOptions"}
        types["CapturedWagerOptions"] = {"fields":{
            "option1":{"id":1,"type":"uint32"}, "option2":{"id":2,"type":"uint32"}, "option3":{"id":3,"type":"double"}}}
    return Codec(gid, types, **protocol), source, types, protocol


def read_binary(rows, records, org, gid, version, directory, manifest):
    """records 由已验证的入口、来源、游戏标识及完整版本路由选出。"""
    if not any(_mime(row) == BINARY_MIME for row in records):
        return None, None
    counts = {key: Counter() for key in ("GameInfo", "Spin")}
    issues, steps = Counter(), []
    evidence = {"format": "PG " + version, "responses": counts, "gaps": issues, "steps": steps}
    codec, game_fields = None, {}
    protocol = {}
    try:
        forms = {row.get("form_request", False) for row in records if row.get("has_body") and _mime(row) == BINARY_MIME}
        if not forms:
            raise CaptureGap("没有可读取的二进制 GameInfo 或 Spin 原始正文")
        codec, source, types, protocol = capture_codec(directory,manifest,gid,version,forms)
        evidence.update(client_schema=source,**protocol)
        game_fields = source["game_fields"]
    except CaptureGap as exc:
        evidence["failure_kind"] = "needs_capture"
        issues[str(exc)] += 1
    except FileNotFoundError:
        evidence["failure_kind"] = "failed"
        issues["已登记的主脚本文件或本机 PG 公共协议文件不可读取"] += 1
    except (ValueError, OSError, SyntaxError, RecursionError) as exc:
        evidence["failure_kind"] = "failed" if isinstance(exc,OSError) else "needs_adapter"
        issues[str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError)
               else "无法静态读取同版主脚本的字段声明"] += 1
    history, conflicts = _history(rows, org, gid, game_fields)
    checked, different, field_checks = set(), set(), {}
    for row in records:
        path = _origin(row["url"])[1]
        is_info = path.endswith("/GameInfo/Get")
        category = "GameInfo" if is_info else "PlayerSelection" if path == SELECTION else "Spin"
        stats = counts.setdefault(category,Counter())
        if row["status"] != 200:
            stats["http_error"] += 1
            continue
        if _business_error(row):
            row["_game_error"] = True
            stats["json_business_error"] += 1
            continue
        if _mime(row) != BINARY_MIME:
            stats["other_format"] += 1
            continue
        stats["binary"] += 1
        if not row["has_body"]:
            stats["missing_body"] += 1
            continue
        if not codec:
            stats["unreadable"] += 1
            continue
        try:
            if (row.get("size") or 0) > 16384:
                raise ValueError("二进制正文超过 PG 解包上限")
            dt = codec.response(row["read"](), is_info)
            if not is_info:
                check_round_action(path,dt["si"])
        except GameResponseError:
            row["_game_error"] = True
            stats["binary_business_error"] += 1
            continue
        except (ValueError, TypeError, OSError, RecursionError) as exc:
            # 原始正文、业务文本和局号都不进入错误报告。
            label = str(exc)
            safe = re.fullmatch(r"[\u4e00-\u9fff A-Za-z0-9_、，。]{1,100}", label)
            issues[label if safe else "正文或字段不符合已验证的编码"] += 1
            stats["unreadable"] += 1
            continue
        row["_pg_dt"] = dt
        stats["decoded"] += 1
        if is_info:
            continue
        si = dt["si"]
        sid = si["sid"]
        wallet = (_same(si["blb"] - si["tb"], si["blab"]) and _same(si["blab"] + si["tw"], si["bl"]))
        stats["wallet_matches" if wallet else "wallet_mismatch"] += 1
        step = {"step": len(steps) + 1, "state": si["st"], "next": si["nst"], "board": si["rl"],
                "stake": si["tb"], "win": si["tw"], "wallet_matches": wallet}
        extra = {}
        for key in game_fields:
            if key in si:
                try:
                    extra[key] = _numbers(si[key], keys=codec.names)
                except ValueError:
                    continue
        step["game_fields"] = extra
        if sid in history:
            checked.add(sid)
            diffs = [k for k in CORE if not _same(si.get(k), history[sid].get(k))]
            if sid in conflicts:
                diffs.append("历史记录冲突")
            if diffs:
                different.add(sid)
            step["history_differences"] = diffs
            for key in extra:
                status = ("missing_in_history" if key not in history[sid] else
                          "consistent" if _explicit_match(extra[key], history[sid][key]) else "different")
                by_sid = field_checks.setdefault(key, {})
                if sid in by_sid and by_sid[sid] != status or sid in conflicts:
                    status = "different"
                by_sid[sid] = status
        steps.append(step)
    evidence["history"] = {"fields": list(CORE), "unique_history_steps": len(history), "matched_steps": len(checked),
                           "consistent_steps": len(checked - different), "different_steps": len(different)}
    evidence["history"]["explicit_game_fields"] = {key: dict(Counter(by_sid.values())) for key, by_sid in field_checks.items()}
    if not codec or any(stats["other_format"] or (not stats["decoded"] and name != "PlayerSelection") for name,stats in counts.items()):
        return None, evidence
    return {"gid": gid, "types": types, **protocol}, evidence


def verify_replay(bundle):
    """新建本地会话，逐步核对原版格式的返回、重试和重新进入。"""
    result = {"passed": False, "rounds": 0, "steps": 0, "retry_checks": 0, "resume_checks": 0}
    if not bundle["game_info"] or len(bundle["spin_paths"]) != 1 or not bundle["rounds"]:
        return result
    from pg_codec import transport
    init_path, spin_path = next(iter(bundle["game_info"])), bundle["spin_paths"][0]
    base = transport.text_field(1, "local-demo-session") + transport.field(2, 0, 2) + transport.field(3, 0, 1)
    try:
        for bet, chains in bundle["rounds"].items():
            session = SampleReplay(bundle)
            codec = session.binary
            def request(path, raw, seed):
                plain = codec.transport == "form-protobuf"
                if plain:
                    from urllib.parse import urlencode
                    request_body = urlencode(transport.decode_request(base if path == init_path else raw)).encode("ascii")
                else:
                    request_body = transport.pack(raw, seed, codec.salt)
                status, body = session.response("POST", path, request_body)
                if status != 200 or not isinstance(body, bytes) or not plain and body[codec.salt % (len(body) - 1)] != seed:
                    raise ValueError
                return codec.response(body, path == init_path)
            init = base + transport.field(4, 2, b"local")
            info = request(init_path, init, 71)
            original = bundle["game_info"][init_path]
            if (any(info[k] != original[k] for k in ("cs", "ml", "mxl") if k in original)
                    or info["ls"]["si"]["rl"] != original["ls"]["si"]["rl"]):
                raise ValueError
            last = info["ls"]["si"]["sid"]
            coin, level = bet.split("/")
            wager = transport.text_field(12, "0_C") + transport.double_field(21, float(coin)) + transport.field(22, 0, int(level))
            for chain in chains:
                for expected in chain:
                    raw = base + transport.text_field(5, last) + wager
                    seed = result["steps"] % 256
                    path = spin_path
                    if spin_path == SHAOLIN_SPIN and expected["st"] == 31:
                        path = SELECTION
                        raw += transport.field(41,0,expected["ss"])
                    actual = request(path, raw, seed)["si"]
                    if _spin(actual) != expected:
                        raise ValueError
                    if last == "0" or path == SELECTION:
                        if request(path, raw, seed ^ 255)["si"] != actual:
                            raise ValueError
                        result["retry_checks"] += 1
                    last = actual["sid"]
                    result["steps"] += 1
                result["rounds"] += 1
            if request(init_path, init, 17)["ls"]["si"] != actual:
                raise ValueError
            result["resume_checks"] += 1
        result["passed"] = True
    except (ValueError, TypeError, KeyError, OverflowError, ArithmeticError):
        result["error"] = "本地请求回读与已选中的完整样本有差异"
    return result
