"""从游戏协议的明确数据结构生成离线样本，按本地会话独立播放。"""
from pg_player_selection import CHOICES, QUEEN_PICK, QUEEN_SPIN, SELECTION, SPIN as SHAOLIN_SPIN, capture_path, check_free_transition, check_round_action, round_path
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import json
import hashlib
import math
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

GAME = re.compile(r"/game-api/([a-z0-9][a-z0-9-]{0,54})/(v[0-9]{1,2})/(GameInfo/Get|Spin|spin)$")
PROXY = "/web-api/game-proxy/"
WALLETS = {PROXY + "v2/GameWallet/Get", PROXY + "ServerManager/RefreshWallet"}
HISTORY = PROXY + "v2/BetHistory/Get"
SUMMARY = PROXY + "v2/BetSummary/Get"
OPERATOR_SESSION = "/web-api/auth/session/v2/verifyOperatorPlayerSession"
RESUME_SESSION = "/web-api/auth/session/v2/verifySession"
VERIFY = {RESUME_SESSION, OPERATOR_SESSION}
PUBLIC = {"v2/GameName/Get", "v2/GameUI/Get", "v2/GameRule/Get",
          "v2/Resources/GetByResourcesTypeIds", "v2/Resources/GetByReferenceIdsResourceTypeIds",
          "Social/SocialInitConfig/Get", "Tournament/Init", "Tournament/InitLite", "Tournament/TournamentExistance"}
MAX_JSON = 2 * 1024 * 1024
MONEY = {"bl", "blab", "blb"}
ROUND_IDS = {"sid", "psid"}
# 可解释的盘面、奖项和后续状态字段。不能确认含义的新字段留给后续协议适配。
SPIN_KEYS = set(("np tw lwm gwt baf pcwc lw fstc fs nst snww sc imw wid rwsp wp ge ml ocr ssaw st mr ctw orl it "
                 "tb cwc cs tbb aw pf rns rl wbn hashr pmt ab fb wfg").split())
SPIN_KEYS.update("nowpr crtw eb es twbm bwp rs rsc mwbs now ptbr ebb gm esb".split())
SPIN_KEYS.update("lm rm plm prm mp nmp wpl lwpk rwpk wdp lcc lcm lcrp lctp torl tptbr trl twp".split())
TREE_KEYS = set("ewc iwp wa aw s ts as wtp lw wp rl rns bt lp ls fp esst bweb eb espt es op np os ns".split())
TREE_KEYS.update("am ams dtp ms msmc ss tfp lwa nosa trns".split())
# 这些同版回包中的盘面、赢钱位置与奖励字段仅允许数字、布尔和受限集合。
# 接受其传输结构不代表已经识别计奖规则；后续引擎仍须独立留出验算。
SPIN_KEYS.update(("swl swlb twb otw btwl ttrl btrl fwc btorl ttwl ttorl ttwp btwp gsp wsc swp cptw "
                  "pswp nwp swlp cp inw sw pswlp gml gmlb rlh crd mf mi omf omrl mrtw wip mwip mrl "
                  "awip rtw mwp mwpl mlw msnww mrns icc inttmh ihttmrl pgm ttmrl ich nsp sp efsic "
                  "lwam tlwa cf rn lf bf ldf ssb wm ss lwa tgml stw").split())
TREE_KEYS.update(("p ttrns nes btrns ngsp tcp scp wpr tc tp ctp tt acp orl wi pcgt ir gt cwp gp or "
                  "lpz lsp bp fml bs bpz bsp lph sspt bsb rnss").split())
BASE_BALANCE = 10000


def _num(v):
    return type(v) in (float, int) and - 1e12 <= v <= 1e12 and math.isfinite(v)


def _numbers(v, depth=0, keys=()):
    if depth > 8:
        raise ValueError
    if v is None or type(v) is bool or _num(v):
        return v
    if isinstance(v, list) and len(v) <= 512:
        return [_numbers(x, depth + 1, keys) for x in v]
    if isinstance(v, dict) and len(v) <= 128 and all(
            k in keys or re.fullmatch(r"\d{1,4}", k) for k in v):
        return {k: _numbers(x, depth + 1, keys) for k, x in v.items()}
    raise ValueError


class GameResponseError(ValueError):
    """原站明确拒绝了此次业务请求，响应中没有可用于计奖的回合。"""

    def __init__(self,message,*,reply=None):
        super().__init__(message)
        self.reply=reply


def _envelope(row):
    if "_pg_dt" in row:
        return row["_pg_dt"]
    if (row["status"] != 200 or not row["has_body"] or
            row["mime"].lower().split(";")[0].strip() != "application/json" or
            row.get("size") is not None and row["size"] > MAX_JSON):
        raise ValueError
    raw = row["read"]()
    if len(raw) > MAX_JSON:
        raise ValueError
    doc = json.loads(raw)
    if (isinstance(doc, dict) and doc.get("success") is False and doc.get("result", True) is None
            and type(doc.get("code")) is int and 400 <= doc["code"] <= 599):
        raise GameResponseError("原站拒绝本次请求", reply=doc)
    # 部分余额或会话错误会附带上一盘 si，显式错误回包不能计作新的成功投注。
    if (isinstance(doc, dict) and "dt" in doc and
            isinstance(doc.get("err"), dict) and doc["err"].get("cd") is not None):
        raise GameResponseError("原站返回游戏业务错误", reply=doc)
    if not isinstance(doc, dict) or doc.get("err", True) is not None or "dt" not in doc:
        raise ValueError
    return doc["dt"]


def _conquest_free(value):
    # 只识别宝藏征途 v2 实际出现的免费局结构。保留生命值变化的正负号。
    if not isinstance(value, dict) or set(value) != set("s aw lwa w war wa nosa m nm ts".split()):
        raise ValueError
    for key in ("w", "war"):
        hp = value[key]
        if hp is None:
            continue
        if (not isinstance(hp, dict) or set(hp) != {"mhp", "hp", "hpc"}
                or any(type(n) is not int for n in hp.values())
                or hp["mhp"] <= 0 or hp["hp"] > hp["mhp"]
                or hp["hp"] < 0 and (key != "w" or value["war"] is None or hp["hpc"] >= 0)):
            raise ValueError
    if any(not _num(value[k]) for k in ("aw", "lwa", "wa")) or any(
            type(value[k]) is not int or value[k] < 0 for k in ("s", "ts", "nosa", "m", "nm")):
        raise ValueError
    if value["s"] > value["ts"]:
        raise ValueError
    return value


def _spin(si, *, opening=False, game=None):
    if not isinstance(si, dict) or not all(_num(si.get(k)) for k in
            ("st", "nst", "cs", "ml", "tb", "tw", "blb", "bl", "blab")):
        raise ValueError
    if not isinstance(si.get("rl"), list) or not si["rl"] or si["cs"] <= 0 or si["ml"] <= 0:
        raise ValueError
    if min(si["tb"], si["tw"]) < 0:
        raise ValueError
    if not opening and (abs(si["blb"] - si["tb"] - si["blab"]) > .00001 or
                        abs(si["blab"] + si["tw"] - si["bl"]) > .00001):
        raise ValueError
    result = {}
    declared = getattr(si, "numeric_fields", frozenset())
    from pg_json_fields import V2_FIELDS, read_extension
    custom_json = (game and game[1] == 'v2' and game[0] in V2_FIELDS) or game in (('gem-saviour','v2'), ('raider-janes-crypt-of-fortune','v2'), ('opera-dynasty','v2'),
                           ('honey-trap-of-diao-chan','v2'), ('totem-wonders','v2'), ('mermaid-riches','v2'),
                           ('buffalo-win','v2'))
    for key, val in si.items():
        if key in MONEY or key in ROUND_IDS:
            continue
        if custom_json:
            extension = read_extension(game, key, val, si)
            if extension is not None:
                name, result_value = extension
                result[name] = result_value
                continue
        if declared and key in ("wbn", "wfg", "ocr") and val is not None:
            raise ValueError("回合包含待适配的钱包扩展字段 " + key)
        if key in {"wk", "wt"}:
            if val not in {"C", "0_C", "R", "S"}:
                raise ValueError
            result[key] = val
        elif key in SPIN_KEYS or key in declared:
            if key == "hashr" and val is not None:
                if declared and isinstance(val, str) and len(val) <= 4096:
                    # 原站局面校验串随原局生成，不能复用到本地新局。
                    continue
                raise ValueError
            try:
                if game == ("gem-saviour-conquest", "v2") and key == "fs" and val is not None:
                    result[key] = _conquest_free(val)
                elif key == "rs" and isinstance(val,dict) and "cf" in val and (si["st"],si["nst"]) in ((1,43),(43,1)):
                    result[key] = _state43_result(val,si["st"]==1)
                else:
                    result[key] = _numbers(val, keys=TREE_KEYS | declared)
            except ValueError as exc:
                raise ValueError(f"回合包含未识别的字段结构 {key}") from exc
        elif val is None and re.fullmatch(r"[a-z]{1,10}", key):
            result[key] = None
        else:
            field = key if re.fullmatch(r"[a-zA-Z_]{1,30}", key) else "（未知名称）"
            raise ValueError(f"回合包含未识别的字段 {field}")
    return result


def _state43_result(result, starting):
    # 原版两步的传输结构。仅保留已见的盘面、位置、阶段，不赋予其中奖含义。
    if set(result)!={"bt","cf","ir"} or type(result["bt"]) is not int or result["bt"]!=3 or result["ir"] is not starting:
        raise ValueError
    cfg=result["cf"]
    if not isinstance(cfg,dict) or set(cfg)!={"dz","lb","dc"} or cfg["dz"] is not None or cfg["dc"] is not None:
        raise ValueError
    lb=cfg["lb"]
    if not isinstance(lb,dict) or set(lb)!={"or","lbp","lbp2"} or lb["lbp2"] is not None:
        raise ValueError
    board, positions=lb["or"],lb["lbp"]
    if starting:
        if board is not None or positions is not None:
            raise ValueError
    elif (not isinstance(board,list) or len(board)!=15 or any(type(v) is not int or not 0<=v<=255 for v in board)
          or not isinstance(positions,list) or not 0<len(positions)<=15 or
          any(type(v) is not int or not 0<=v<15 for v in positions) or len(set(positions))!=len(positions)):
        raise ValueError
    return _numbers(result,keys={"bt","cf","ir","dz","lb","dc","or","lbp","lbp2"})


def _decimal(value):
    v = Decimal(str(value))
    if not v.is_finite() or v <= 0 or v > 1000000 or v.as_tuple().exponent < -8:
        raise ValueError
    return format(v.normalize(), 'f')


def _bet(cs, ml):
    return _decimal(cs) + "/" + _decimal(ml)


def _gameinfo(dt, game=None):
    if not isinstance(dt, dict) or not isinstance(dt.get("ls"), dict):
        raise ValueError
    info = {}
    if getattr(dt["ls"].get("si"), "numeric_fields", None):
        unknown = set(dt) - {"cs", "ml", "mxl", "inwe", "iuwe", "gcs", "maxwm", "fb", "wt", "bl", "cc", "ls"}
        if unknown:
            raise ValueError("启动配置字段尚未识别 " + ", ".join(sorted(unknown)))
    for key in ("cs", "ml", "mxl", "inwe", "iuwe", "gcs", "maxwm", "fb", "wt"):
        if key in dt:
            try:
                names = {"bw", "mw", "mgw", "smgw", "bf", "t", "bms", "is", "bm", "option1", "option2", "option3"}
                if key == 'gcs' and isinstance(dt[key],dict) and 'ab' in dt[key] and game and game[1]=='v2':
                    ante = dt[key]['ab']
                    if (not isinstance(ante,dict) or set(ante)!={'t','bms','is','bm'} or ante['is'] is not True or
                            not _num(ante['t']) or ante['t']!=0 or type(ante['bm']) is not int or ante['bm']!=0 or
                            not isinstance(ante['bms'],list) or not 0<len(ante['bms'])<=16 or
                            any(not _num(v) or not 1<=v<=1000 for v in ante['bms']) or
                            ante['bms']!=sorted(set(ante['bms']))):
                        raise ValueError
                    # 只恢复原版声明的额外投注档位，实际启用和计奖仍按本款回合核验。
                    names.add('ab')
                info[key] = _numbers(dt[key], keys=names)
            except ValueError as exc:
                raise ValueError("启动配置字段尚未识别 " + key) from exc
    if not all(isinstance(info.get(k), list) and info[k] and all(_num(n) and n > 0 for n in info[k]) for k in ("cs", "ml")):
        raise ValueError
    if re.fullmatch(r"[A-Z]{3}|R\$", str(dt.get("cc", ""))):
        info["cc"] = dt["cc"]
    si = _spin(dt["ls"].get("si"), opening=True, game=game)
    info["ls"] = {"si": si}
    return info


def _session(dt, gid, slug, currency):
    if type(gid) is not int or not isinstance(dt, dict) or not isinstance(dt.get("gm"), list):
        raise ValueError
    game = next((g for g in dt["gm"] if isinstance(g, dict) and g.get("gid") == gid), None)
    if game is None or str(dt.get("geu", "")).strip("/") != "game-api/" + slug:
        raise ValueError
    gm = {"gid": gid, "st": game.get("st", 1), "amsg": "", "msdt": 0, "medt": 0}
    if gm["st"] != 1:
        raise ValueError
    if "rtp" in game:
        gm["rtp"] = _numbers(game["rtp"], keys={"df", "min", "max", "Default"})
    flags = lambda obj: {k: v for k, v in obj.items() if re.fullmatch(r"[a-z]{1,6}", k) and type(v) is int and v in (0, 1)} if isinstance(obj, dict) else {}
    local = {"gm": [gm], "cc":currency, "cs":"", "st":1, "pid":"100001", "pcd":"100001", "nkn":"Local",
             "tk":"local-demo-session", "ioph":"local-demo", "sdn":"api", "ec":[], "eatk":"",
             "bau":"web-api/game-proxy/", "geu":"game-api/" + slug + "/", "lau":"/game-api/lobby/",
             "occ":{"tcm": "", "tlb": "", "trb": "", "tsc": 0, "ttp": 0, "rurl": ""}, "oj": {"jid": 1},
             "uiogc":flags(dt.get("uiogc")), "jc":flags(dt.get("jc"))}
    if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){0,3}", str(dt.get("gcv", ""))):
        local["gcv"] = dt["gcv"]
    return local


def _public(path, dt, gid):
    if path == "v2/GameName/Get" and isinstance(dt, dict):
        name = dt.get(str(gid))
        if isinstance(name, str) and len(name) <= 100 and re.fullmatch(r"[\w .'’™®!：:()&-]+", name):
            return {str(gid): name}
        raise ValueError
    if path == "v2/GameUI/Get" and isinstance(dt, list):
        return [{"gid": gid, "glu": f"{gid}/index.html", "ut": "2000-01-01T00:00:00"}
                for obj in dt if isinstance(obj, dict) and obj.get("gid") == gid and obj.get("glu") == f"{gid}/index.html"][:1]
    if path == "v2/GameRule/Get" and isinstance(dt, dict):
        rule = {k: _numbers(dt[k], keys={"Default", "min", "max", "igare", "itare", "tart", "gart"}) for k in ("ows", "rtp", "jws") if k in dt}
        # 规则里只接受有界的协议枚举与 RTP 数字，不透传未知字符串。
        variants = []
        for row in dt.get("grtpi", []):
            gt = row.get("gt")
            if not isinstance(gt, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,12}", gt):
                raise ValueError
            ranges = []
            for item in row["grtps"]:
                if item.get("t") not in {"min", "max"} or not _num(item.get("rtp")):
                    raise ValueError
                ranges.append({"t": item["t"], "rtp": item["rtp"], "tphr": _numbers(item.get("tphr"))})
            variants.append({"gt": gt, "grtps": ranges})
        if "grtpi" in dt:
            rule["grtpi"] = variants
        return rule
    if dt is None or dt == []:
        return dt
    if path == "Tournament/Init" and isinstance(dt, dict) and dt.get("r") == []:
        return {k: _numbers(dt[k]) for k in ("r", "tp", "tc") if k in dt}
    if path == "Social/SocialInitConfig/Get" and isinstance(dt, dict) and all(v is None for v in dt.values()):
        keys = {"configurationSetting", "levelBackground", "achievements", "levelActionPermissions", "gameSpecificThresholdId",
              "onlinePlayerCount", "gameChatEmoticonTemplateDatas", "countries", "playerFavouriteGamesDatas", "onlinePlayerCounts", "playerProfileInfo"}
        if set(dt) <= keys:
            return dict.fromkeys(dt)
    raise ValueError


def _origin(url):
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        raise ValueError
    return u.scheme + "://" + u.netloc.lower(), u.path


def _read_rounds(records, counts, *, separate_wallet=False, game=None):
    rounds = {}
    seen = {}
    chain = []
    parent = None
    last_reference = None
    previous = None
    queen_steps = []
    for row in records:
        if row.get("_game_error"):
            continue
        try:
            source = _envelope(row)["si"]
            try:
                if game in (('shaolin-soccer','v4'),('queen-of-bounty','v2')):
                    check_round_action(_origin(row['url'])[1],source)
                step = _spin(source, opening=separate_wallet, game=game)
                if separate_wallet and (abs(source["blb"]-source["tb"]-source["blab"]) > .00001 or
                                        abs(source["blab"]+source["tw"]-source["bl"]) > .00001):
                    counts["Spin 扣注或结算余额不符"] += 1
            except (ValueError, TypeError, KeyError):
                # 余额单独列出。新协议字段不能靠重复旋转获得支持。
                if isinstance(source,dict) and all(_num(source.get(k)) for k in ("blb","tb","blab","tw","bl")) and (
                        abs(source["blb"]-source["tb"]-source["blab"]) > .00001 or
                        abs(source["blab"]+source["tw"]-source["bl"]) > .00001):
                    counts["Spin 扣注或结算余额不符"] += 1
                else:
                    counts["Spin 字段结构未适配"] += 1
                raise
            sid, psid = source["sid"], source["psid"]
            if type(sid) not in (str, int) or type(psid) not in (str, int) or not sid:
                raise ValueError
            reference = source.get('rid') if '_rid_source' in step else None
            if sid in seen:
                if seen[sid] == (psid, step, reference):
                    continue
                counts["同一原始旋转编号存在冲突响应"] += 1
                return {}
            seen[sid] = (psid, step, reference)
            if game == ("shaolin-soccer","v4"):
                check_free_transition(previous,source)
                previous = source
            if step["st"] == 1:
                if chain:
                    counts["未完整记录的局链"] += 1
                chain = []
                parent = sid
            elif (not chain or chain[-1]["nst"] != step["st"] or
                  chain[0]["cs"] != step["cs"] or chain[0]["ml"] != step["ml"]):
                raise ValueError
            if psid != parent:
                raise ValueError
            if step.get('_rid_source') == 'previous' and (not chain or reference != last_reference):
                raise ValueError('回合引用缺少对应的前一步')
            last_reference = reference
            if game==('shark-bounty','v2'):
                from shark_free import check_transition
                check_transition(previous if chain else None, source)
                previous = source
            if game==('queen-of-bounty','v2'):
                if not chain:
                    queen_steps=[]
                queen_steps.append(source)
                if step['nst']==1 and any(x['st']==3 for x in queen_steps):
                    from pg_settled_round import queen_closed_choice,queen_waiting_choice
                    cut=next(i for i,x in enumerate(queen_steps) if x['st']==3)
                    if (not queen_waiting_choice(queen_steps[:cut]) or not queen_closed_choice(queen_steps)
                            or any(abs(a['bl']-b['blb'])>.00001 for a,b in zip(queen_steps,queen_steps[1:]))):
                        raise ValueError('选择、免费局次数、余额或累计派彩不连续')
            chain.append(step)
            if step["nst"] == 1:
                rounds.setdefault(_bet(step["cs"], step["ml"]), []).append(chain)
                chain = []
                parent = None
        except GameResponseError:
            counts["原站返回业务错误，未计入有效回合"] += 1
            continue
        except (OSError, ValueError, TypeError, KeyError, InvalidOperation, RecursionError):
            counts["无法匹配的旋转或连续局步骤"] += 1
            chain = []
            parent = None
    if chain:
        counts["未完整记录的局链"] += 1
    return rounds


def _related(value, expected):
    if _num(value) and _num(expected):
        return abs(value - expected) < .00001
    return type(value) == type(expected) and value == expected


def _total(steps, key):
    return float(sum((Decimal(str(step[key])) for step in steps), Decimal(0)))


def _empty_summary_shape(data, gid):
    if not isinstance(data, dict) or set(data) != {"bs", "lut"}:
        return None
    summary = data["bs"]
    if (not isinstance(summary, dict) or set(summary) != {"gid", "bc", "btba", "btwla", "lbid"}
            or type(summary["gid"]) is not int or summary["gid"] != gid
            or any(not _num(summary[key]) or summary[key] != 0 for key in ("bc", "btba", "btwla"))):
        return None
    last_id, updated = summary["lbid"], data["lut"]
    if not ((type(last_id) is str and last_id in ("", "0")) or (type(last_id) is int and last_id == 0)):
        return None
    if updated is not None and not (type(updated) is int and 10**12 <= updated <= 253402300799999):
        return None
    return last_id, "null" if updated is None else "epoch_ms"


def _history_profile(rows, origin, spin_path, gid, cc):
    """原来的账单只在内存中交叉核对。产物仅保存可复现的结构和金额关系。"""
    seen = {}
    steps = []
    history_checked = set()
    summary_checks = 0
    empty_history_checks = empty_summary_checks = 0
    empty_shapes = set()
    complete_history = True
    complete_summary = True
    aggregate_formulas = {"net", "net_plus_first_win"}
    payout_formulas = {"total", "first"}
    for row in rows:
        path = ""
        try:
            host, path = _origin(row["url"])
            if host != origin or row["method"] != "POST" or path not in (spin_path, SUMMARY, HISTORY):
                continue
            data = _envelope(row)
            if path == spin_path:
                si = data["si"]
                if si["sid"] in seen:
                    continue
                seen[si["sid"]] = si
                steps.append(si)
                continue
            if path == SUMMARY:
                summary = data["bs"]
                shape = _empty_summary_shape(data, gid)
                if shape is not None:
                    empty_shapes.add(shape)
                    empty_summary_checks += 1
                    continue
                expected = {"gid": gid, "bc": len(steps), "btba": _total(steps, "tb"), "btwla": _total(steps, "tw"),
                            "lbid": steps[-1]["sid"] if steps else ""}
                if not all(_related(summary.get(k), v) for k, v in expected.items()):
                    complete_summary = False
                if steps and type(data.get("lut")) is int:
                    summary_checks += 1
                continue
            if data == {"bh": []}:
                empty_history_checks += 1
            for item in data["bh"]:
                details = item["bd"]
                sequence = [seen[detail["tid"]] for detail in details]
                if not sequence or not sequence[0]["st"] == sequence[-1]["nst"] == 1:
                    raise ValueError
                # 仅在可从原旋转字段重建整份历史展示记录时支持这一结构。
                if set(item) != {"cc", "bt", "bd", "gid", "gtwa", "mgcc", "gtba", "fscc", "tid", "gtwla", "ge"}:
                    raise ValueError
                expected = {"cc": cc, "gid": str(gid), "tid": sequence[0]["sid"], "bt":details[0]["bt"],
                            "mgcc":0, "fscc":0, "ge":sequence[0]["ge"], "gtba":_total(sequence, "tb")}
                if not all(_related(item.get(k), v) for k, v in expected.items()):
                    raise ValueError
                net = _total(sequence, "tw") - _total(sequence, "tb")
                if not _related(item["gtwla"], net):
                    aggregate_formulas.discard("net")
                if not _related(item["gtwla"], net + sequence[0]["tw"]):
                    aggregate_formulas.discard("net_plus_first_win")
                if not _related(item["gtwa"], _total(sequence, "tw")):
                    payout_formulas.discard("total")
                if not _related(item["gtwa"], sequence[0]["tw"]):
                    payout_formulas.discard("first")
                for detail, si in zip(details, sequence):
                    if set(detail) != {"bt", "tid", "bl", "tba", "twla", "gd"}:
                        raise ValueError
                    if (si["psid"] != item["tid"] or not _related(detail["bl"], si["bl"]) or
                            not _related(detail["tba"], si["tb"]) or not _related(detail["twla"], si["tw"] - si["tb"])):
                        raise ValueError
                    expected_detail = _history_detail(si)
                    if expected_detail != detail["gd"]:
                        raise ValueError
                history_checked.add(item["tid"])
        except (ValueError, TypeError, KeyError, OSError, InvalidOperation, RecursionError):
            if path == SUMMARY:
                complete_summary = False
            elif path == HISTORY:
                complete_history = False
            else:
                complete_summary = complete_history = False
    profile = {"gid": gid, "cc": cc, "summary_checks": summary_checks if complete_summary else 0}
    if len(empty_shapes) == 1:
        last_id, updated = next(iter(empty_shapes))
        profile["empty_summary_shape"] = {"lbid":last_id, "lut":updated}
    elif len(empty_shapes) > 1:
        empty_summary_checks = 0
        profile["empty_summary_conflict"] = True
    if empty_history_checks or empty_summary_checks:
        profile.update(empty_history_checks=empty_history_checks, empty_summary_checks=empty_summary_checks)
    if complete_history and history_checked and aggregate_formulas and payout_formulas:
        profile.update(history_checks=len(history_checked),
                       net_formula="net" if "net" in aggregate_formulas else "net_plus_first_win",
                       payout_formula="total" if "total" in payout_formulas else "first")
    return profile


def _history_detail(si):
    fields = {key: None for key in ("wfg", "wbn", "fb", "pmt", "hashr", "ab")}
    return {**fields, **si, "pf": 4, "wlb": si["bl"], "gm":1, "crtw":0}


def _request_form(data):
    if isinstance(data, dict):
        return data
    value = data.decode() if isinstance(data, bytes) else data or ""
    if len(value) > 32768:
        raise ValueError
    if value.lstrip().startswith("{"):
        form = json.loads(value)
        if not isinstance(form, dict):
            raise ValueError
        return form
    return {k: v[0] for k, v in parse_qs(value, max_num_fields=48).items() if len(v) == 1}


def _wallet(currency, balance):
    return {"cc": currency, "tb": balance, "cb": balance, "pb": 0, "tbb": 0, "tfgb": 0, "rfgc": 0,
            "inbe": False, "infge": False, "iebe": False, "iefge": False, "p": None, "ocr": None,
            "bwc": 0, "fgwc": 0, "ch": {"k": "0_C", "cid": 0, "cb": balance}}


def game_info_failure(summary):
    reason="、".join(summary.get("gaps",{})) or "未能识别同版初始盘面和下注配置"
    return summary.get("info_failure_kind") or "needs_capture", "GameInfo 未通过核对：" + reason + "。"


def _settled_moon_entry(si):
    if si["nst"] != 1 or si["tb"] != 0 or si.get("tbb") != 0:
        return False
    free = si.get("fs")
    return ((si["st"] == 4 and not free) or (si["st"] in (21, 22) and isinstance(free, dict)
            and free.get("s") == 0 and free.get("ts", 0) > 0))


def _settled_fortune_gods_entry(si):
    reward = si.get("rs")
    return (si["st"] == 4 and si["nst"] == 1 and si["tb"] == 0 and si.get("tbb") == 0
            and not si.get("fs") and isinstance(reward, dict) and reward.get("ir") is False)


def _settled_qilin_entry(si):
    reward = si.get("fs")
    return (si["st"] == 21 and si["nst"] == 1 and si["tb"] == 0 and si.get("tbb") == 0
            and isinstance(reward, dict) and reward.get("s") == 0 and reward.get("as") == 0
            and reward.get("ts", 0) > 0)


def jurassic_free_counts(si):
    """读取恐龙帝国原版 packed 免费局。该版本的零计数可在消息里省略。"""
    free = si.get("fs")
    if (not isinstance(free, dict) or si["st"] not in (21, 22) or si["nst"] not in (1, 21, 22)
            or si["tb"] != 0 or si.get("tbb") != 0):
        return None
    total, remaining, extra = free.get("ts"), free.get("s", 0), free.get("as", 0)
    if (any(type(v) is not int for v in (total, remaining, extra)) or total < 8
            or not 0 <= remaining <= total or not 0 <= extra <= total):
        return None
    if (si["nst"] == 1 and (remaining or extra)) or (si["nst"] == 21 and remaining == 0):
        return None
    return total, remaining, extra


def mask_free_counts(si):
    """假面嘉年华 v2 的免费次数包含本步加局。移轴续步不扣减免费次数。"""
    free = si.get("fs")
    if (not isinstance(free,dict) or si["st"] not in (21,22) or si["nst"] not in (1,21,22)
            or si["tb"]!=0 or si.get("tbb")!=0 or len(si["rl"])!=20
            or not all(re.fullmatch(r"[1-9]\d{0,31}",str(si.get(k,""))) for k in ("sid","psid"))
            or si["sid"]==si["psid"] or si["blb"]!=si["blab"] or abs(si["blab"]+si["tw"]-si["bl"])>.00001):
        return None
    total, remaining, extra = free.get("ts"), free.get("s"), free.get("nosa")
    if (any(type(v) is not int for v in (total,remaining,extra)) or total<10 or not 0<=remaining<=total
            or extra not in (0,1) or (extra and si["st"]!=21)
            or (si["nst"]==1 and (remaining or extra)) or (si["nst"]==21 and not remaining)):
        return None
    return total,remaining,extra


def live_info_stamp(row, envelope):
    # 行号与原件共同绑定；解码后的完整内容也须一致，以免跨导航复用解码缓存。
    raw = row['read']()
    body = hashlib.sha256(raw).hexdigest()
    if row['sha'] != body:
        raise ValueError('暖入场 GameInfo 原始正文摘要不符')
    data = json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf8')
    return (row['id'], body, hashlib.sha256(data).hexdigest())


def build_samples(rows, entry_path=None, entry_origin=None, *, captured_assets=None, separate_wallet=False, live_verified_openings=()):
    """由原版入口核对接口身份，按本批客户端的协议导出限定类型的样本。"""
    bundle = {"schema": 1, "origins": [], "origin_routes":{}, "game_info": {}, "spin_paths": [], "fixed":{}, "rounds": {}}
    counts = Counter()
    rows = list(rows)
    # 这个模块仅在转换时使用；导出的本地运行器直接读取已经核对的配置。
    from public_game_config import collect_public_configs
    public_configs, config_gaps = collect_public_configs(rows, entry_path, entry_origin)
    counts.update(config_gaps)
    if public_configs:
        origin, _ = _origin(entry_origin)
        bundle["public_get"] = public_configs
        bundle["origin_routes"][origin] = ["GET " + path for path in sorted(public_configs)]
        bundle["origins"] = [origin]
    api = defaultdict(list)
    for row in rows:
        if row.get("method") != "POST":
            continue
        try:
            org, path = _origin(row["url"])
        except ValueError:
            continue
        game = GAME.fullmatch(capture_path(path))
        if game or path in VERIFY or path in WALLETS or path.startswith(PROXY) and path[len(PROXY):] in PUBLIC:
            api[(org, capture_path(path))].append(row)
        elif path in (PROXY + "v2/BetSummary/Get", PROXY + "v2/BetHistory/Get"):
            counts["历史菜单需对接本地流水 " + path] += 1
        elif row.get("mime", "").lower().split(";")[0] in ("application/octet-stream", "application/json"):
            counts["未登记动态接口响应"] += 1
    info_candidates = [(org, path, GAME.fullmatch(path)) for org, path in api if GAME.fullmatch(path) and path.endswith("/GameInfo/Get")]
    binary_evidence = None
    info_failure = "needs_capture"
    resumed_free = False
    def report():
        complete_steps = sum(len(chain) for chains in bundle["rounds"].values() for chain in chains)
        selections = (sum(step["st"] == 31 for chains in bundle["rounds"].values() for chain in chains for step in chain)
                      if bundle.get("bootstrap_game") == "shaolin-soccer" else 0)
        if bundle["game_info"]:
            mode = "local_sample_replay"
        elif public_configs:
            mode = "public_config_replay"
        else:
            mode = "unmapped_network"
        return {**({"binary_protocol": binary_evidence} if binary_evidence else {}),
                **({"resumed_free_game":slug} if resumed_free else {}),
                "info_failure_kind": None if bundle["game_info"] else info_failure,
                "mode": mode, "public_get_routes": sorted(public_configs),
                "complete_rounds":sum(len(items) for items in bundle["rounds"].values()),
                "spin_responses":complete_steps-selections,"round_steps":complete_steps,
                **({"reward_selections":selections} if selections else {}),
                "observed_spin_responses":sum(sum(_origin(row["url"])[1] not in CHOICES for row in values) for (_, path), values in api.items() if GAME.fullmatch(path) and path.lower().endswith("/spin")),
                "supported_bets":sorted(bundle["rounds"]),
                "history_rounds_checked":bundle.get("history", {}).get("history_checks", 0),
                "summary_checks":bundle.get("history", {}).get("summary_checks", 0), "gaps": dict(counts)}
    if len(info_candidates) != 1:
        if api:
            counts["无法唯一确定初始化接口"] += 1
        return bundle, report()
    org, path, match = info_candidates[0]
    slug, version = match.group(1, 2)
    found_gid = re.fullmatch(r"/(\d{1,9})/index\.html", urlsplit(str(entry_path or "")).path)
    gid = int(found_gid[1]) if found_gid else None
    # 静态资源地址与玩法解析独立。仅从已核对游戏身份的响应提取本地启动所需的公开路由。
    for (where, candidate), records in api.items():
        if where == org and candidate in VERIFY:
            for row in records:
                try:
                    data = _envelope(row)
                    _session(data, gid, slug, "")
                except (ValueError, KeyError, TypeError, OSError):
                    continue
                bundle["bootstrap_origin"] = org
                bundle["bootstrap_game"] = slug
                bundle["bootstrap_version"] = version
                break
    if captured_assets and bundle.get("bootstrap_game") == slug:
        from pg_capture import read_binary
        records = [row for (where, candidate), group in api.items() if where == org and GAME.fullmatch(candidate)
                   and GAME.fullmatch(candidate).group(1, 2) == (slug, version) for row in group]
        protocol, binary_evidence = read_binary(rows, records, org, gid, version, *captured_assets)
        if binary_evidence:
            if not protocol:
                counts["二进制玩法接口尚不能完整对接，详见二进制协议验收"] += 1
                return bundle, report()
            bundle["pg_binary"] = protocol
    try:
        openings = []
        observed_openings = []
        jurassic_packed = (gid == 110 and (slug, version) == ("jurassic-kingdom", "v4")
                           and bundle.get("bootstrap_game") == slug)
        mask_json = (gid==118 and (slug,version)==("mask-carnival","v2") and bundle.get("bootstrap_game")==slug)
        reward_parents = set()
        mask_states = []
        for row in api[org,path]:
            if row["status"] != 200 or not row.get("has_body") or row.get("_game_error"):
                continue
            try:
                envelope = _envelope(row)
            except GameResponseError:
                continue
            info_failure = "needs_adapter"
            openings.append(_gameinfo(envelope, (slug, version)))
            if live_verified_openings:
                observed_openings.append(live_info_stamp(row, envelope))
            if mask_json:
                mask_json=(row.get("mime","").partition(";")[0].lower()=="application/json")
                raw_step=envelope["ls"]["si"]
                mask_states.append(raw_step)
            if jurassic_packed:
                jurassic_packed = (row.get("mime", "").partition(";")[0].lower() == "application/octet-stream"
                                   and not row.get("form_request") and bool(getattr(envelope["ls"]["si"], "numeric_fields", None)))
                if jurassic_packed:
                    raw_step = envelope["ls"]["si"]
                    reward_parents.add((raw_step["psid"], raw_step["cs"], raw_step["ml"]))
        info_failure = "needs_capture"
        # 同一玩家重开时，服务会返回上次盘面；下注菜单和玩法配置才需要跨启动一致。
        info = next((v for v in openings if v["ls"]["si"]["st"] == v["ls"]["si"]["nst"] == 1
                     and v["ls"]["si"]["tb"] == 0), None)
        if info is None:
            info = next((v for v in openings if v["ls"]["si"]["st"] == v["ls"]["si"]["nst"] == 1), None)
        if info is None and (slug, version) == ('destiny-of-sun--moon', 'v2'):
            # 本款重进会恢复已结算的最后盘面，免费局的结束回包仍保留 fs 和累计奖励。
            info = next((v for v in openings if _settled_moon_entry(v["ls"]["si"])), None)
        if info is None and (slug, version) == ('fortune-gods', 'v2'):
            # 本款结清后保留重转末盘。仍在重转的 1→4、4→4 不能充当新局起点。
            info = next((v for v in openings if _settled_fortune_gods_entry(v["ls"]["si"])), None)
        if info is None and (slug, version) == ('ways-of-the-qilin', 'v2'):
            # 免费局已经结清时，重新入场仍会返回倍数和累计奖金。余次、加局数与下一状态必须一致。
            info = next((v for v in openings if _settled_qilin_entry(v["ls"]["si"])), None)
        if openings and any({k:v for k,v in item.items() if k != "ls"} !=
                            {k:v for k,v in openings[0].items() if k != "ls"} for item in openings[1:]):
            raise ValueError("启动配置不一致，多次入场的下注菜单或规则不同")
        if (info is None and live_verified_openings and len(openings)==len(api[org,path])
                and tuple(observed_openings)==live_verified_openings
                and all(item['ls']['si']['nst']==1 and item['ls']['si']['st']!=1
                        and item['ls']['si']['tb']==0 for item in openings)):
            # 只在实时预检中，录制器可证明当前原件与同窗已结整局末盘一致。
            # 常规转换无此实参，仍要求自行证明启动盘面。
            info = openings[-1]
        if info is None and jurassic_packed:
            free_steps = [item["ls"]["si"] for item in openings]
            info = next((v for v in openings if v["ls"]["si"]["nst"] == 1 and jurassic_free_counts(v["ls"]["si"])), None)
            if info is None and len(reward_parents) == 1 and all(s["nst"] != 1 and jurassic_free_counts(s) for s in free_steps):
                resumed_free = True
                counts["入场时上一局免费奖励仍未结清"] += 1
                return bundle, report()
        if (info is None and mask_json and mask_states and all(s==mask_states[0] for s in mask_states)
                and mask_free_counts(mask_states[0])):
            # GameInfo 返回本款上笔原盘。只接受结清末盘或跟踪仍在进行的同一免费局。
            if mask_states[-1]["nst"]==1:
                info=openings[-1]
            else:
                resumed_free=True
                counts["入场时上一局免费奖励仍未结清"]+=1
                return bundle,report()
        if not info:
            raise ValueError("缺少已结束的初始盘面，或多次启动的下注菜单或规则配置不同")
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        label = str(exc) if isinstance(exc, ValueError) and str(exc).startswith(("回合包含", "缺少已结束", "启动配置")) else ""
        counts["初始化数据结构或版本尚未适配" + ("：" + label if label else "")] += 1
        return bundle, report()
    # 数字游戏页与文本 API 路径不能按“同一批录制”推定为同一游戏。
    # 核对游戏自己的验证响应，确保它同时给出了这个外部编号和这个接口前缀。
    confirmation = False
    for (auth_origin, auth_path), auth_rows in api.items():
        if auth_origin != org or auth_path not in VERIFY:
            continue
        for row in auth_rows:
            try:
                auth_data = _envelope(row)
                _session(auth_data, gid, slug, info.get("cc", ""))
                if re.fullmatch(r"[A-Z]{3}", str(auth_data.get("cc", ""))):
                    bundle["wallet_currency"] = auth_data["cc"]
                confirmation = True
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                continue
    if not confirmation:
        counts["缺少关联原版入口与该游戏接口的会话配置"] += 1
        return bundle, report()
    bundle["game_info"][path] = info
    def allow(origin, path):
        routes = bundle["origin_routes"].setdefault(origin, [])
        if "POST " + path not in routes:
            routes.append("POST " + path)
    allow(org, path)
    for (origin, path), records in api.items():
        if origin != org:
            continue
        gm = GAME.fullmatch(path)
        if gm:
            if gm.group(1, 2) != (slug, version) or not path.lower().endswith("/spin"):
                continue
            rounds = _read_rounds(records, counts, separate_wallet=separate_wallet, game=(slug, version))
            if bundle["rounds"] and bundle["rounds"] != rounds:
                counts["同一游戏存在多条互不兼容的旋转入口"] += 1
                continue
            bundle["rounds"] = rounds
            if bundle["rounds"]:
                bundle["spin_paths"].append(path)
                allow(origin, path)
                if path==QUEEN_SPIN and any(_origin(r['url'])[1]==QUEEN_PICK for r in records):
                    allow(origin,QUEEN_PICK)
            continue
        try:
            if path in WALLETS:
                if path.endswith("/RefreshWallet"):
                    values = [_envelope(r) for r in records if r["status"] == 200 and r["has_body"]]
                    if values and all(v is True for v in values):
                        bundle["fixed"][path] = True
                        allow(origin, path)
                        continue
                currency = bundle.get("wallet_currency", info.get("cc"))
                responses = [r for r in records if r["status"] == 200 and r["has_body"]]
                if not responses:
                    raise ValueError
                for row in responses:
                    wallet = _envelope(row)
                    balance = wallet.get("tb")
                    if not currency or not _num(balance) or wallet != _wallet(currency, balance):
                        raise ValueError
                bundle.setdefault("wallet_paths", {})[path] = currency
                allow(origin, path)
                continue
            if path in VERIFY:
                # 一个抓取窗口可以导航回大厅再打开其他游戏。只采用已核对游戏身份的大厅配置。
                values = []
                for row in records:
                    if row["status"] != 200 or not row["has_body"]:
                        continue
                    try:
                        data = _envelope(row)
                    except ValueError:
                        # 同一接口也会返回过期会话等业务错误；它不能构成有效的启动配置。
                        continue
                    if isinstance(data, dict) and str(data.get("geu", "")).strip("/") == "game-api/" + slug:
                        values.append(_session(data, gid, slug, bundle.get("wallet_currency", info.get("cc", ""))))
                if not values:
                    raise ValueError
            else:
                values = [_public(path[len(PROXY):], _envelope(r), gid) for r in records]
            if not all(v == values[0] for v in values):
                raise ValueError
            # 多个来源出现同名但内容不同的接口不能共用响应。
            if path in bundle["fixed"] and bundle["fixed"][path] != values[0]:
                raise ValueError
            bundle["fixed"][path] = values[0]
            allow(origin, path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            counts["待适配的辅助接口 " + path] += 1
    if len(bundle["spin_paths"]) == 1:
        if OPERATOR_SESSION in bundle["fixed"] and RESUME_SESSION not in bundle["fixed"]:
            # 刷新时仅接受该窗口已签发的本地会话且游戏编号必须相符。
            bundle["resume_session_gid"] = gid
            allow(org, RESUME_SESSION)
        if "pg_binary" in bundle:
            # 使用本批实际返回过的普通局盘面，并优先选择完整样本最多的下注档。
            choices = [v for v in openings if v["ls"]["si"]["st"] == v["ls"]["si"]["nst"] == 1]
            def available(v):
                step = v["ls"]["si"]
                return len(bundle["rounds"].get(_bet(step["cs"], step["ml"]), [])), step["tb"] == 0
            if choices:
                info = max(choices, key=available)
                bundle["game_info"][info_candidates[0][1]] = info
        starting = info["ls"]["si"]
        choices = bundle["rounds"]
        if (choices and _bet(starting["cs"], starting["ml"]) not in choices and
                all(not starting.get(k) for k in ("tw", "tb", "aw"))):
            # 未开始的原始盘面可以选用本批有完整回合的下注档，保留原游戏的全部档位。
            selected = choices[max(choices, key=lambda k: len(choices[k]))][0][0]
            if selected["cs"] in info["cs"] and selected["ml"] in info["ml"]:
                starting.update(cs=selected["cs"], ml=selected["ml"])
                bundle["initial_bet_source"] = "来自本批完整回合的下注档"
        profile = _history_profile(rows, org, bundle["spin_paths"][0], gid, info.get("cc", ""))
        if any(profile.get(key) for key in ("summary_checks", "history_checks", "empty_history_checks", "empty_summary_checks")):
            bundle["history"] = profile
            for endpoint, evidence in ((SUMMARY, "summary_checks"), (HISTORY, "history_checks")):
                if profile.get(evidence) or profile.get("empty_" + evidence):
                    allow(org, endpoint)
                if profile.get(evidence):
                    counts.pop("历史菜单需对接本地流水 " + endpoint, None)
    bundle["origins"] = sorted(bundle["origin_routes"])
    return bundle, report()


class SampleReplay:
    """一个本地浏览器会话的状态。样本顺序、余额和重试只影响这个实例。"""

    def __init__(self, bundle):
        self.bundle = bundle
        self.balance = Decimal(BASE_BALANCE)
        self.offset = Counter()
        self.pending = []
        self.last = None
        self.number = 0
        self.parent = "0"
        self.previous = None
        self.selected_bet = None
        self.lock = threading.Lock()
        self.ledger = []
        self.wallet_created_ms = int(time.time()) * 1000
        self.compute = None
        self.receipts = {}
        self.session_issued = False
        self.binary = None
        if "pg_binary" in bundle:
            from pg_codec import Codec
            self.binary = Codec(**bundle["pg_binary"])

    def response(self, method, path, data=None):
        with self.lock:
            pathname = urlsplit(path).path
            if self.binary and method.upper() == "POST" and (
                    pathname in self.bundle["game_info"] or round_path(pathname) in self.bundle["spin_paths"]):
                try:
                    form, seed = self.binary.request(data, pathname in self.bundle["game_info"], shaolin_selection=pathname == SELECTION)
                    if form.get("atk") != "local-demo-session" or form.get("wk") not in (None, "0_C"):
                        raise ValueError
                    if any(form.get(key) for key in ("fb", "ab")):
                        raise ValueError
                except (ValueError, TypeError, UnicodeError):
                    return 409, {"dt": None, "err": {"cd": "LOCAL_REQUEST", "msg": "本地请求或下注类型不受支持。"}}
                status, result = self._respond(method, path, form)
                if status == 200:
                    return status, self.binary.reply(result["dt"], pathname in self.bundle["game_info"], seed)
                return status, result
            return self._respond(method, path, data)


    def _history(self, path, data):
        profile = self.bundle.get("history", {})
        key = "summary_checks" if path == SUMMARY else "history_checks"
        if not (profile.get(key) or profile.get("empty_" + key)):
            return None
        try:
            form = _request_form(data)
            if str(form.get("gid", profile["gid"])) != str(profile["gid"]):
                raise ValueError
            start = int(form.get("dtf", 0))
            end = int(form.get("dtt", 2**53 - 1))
            page = int(form.get("bn", 1))
            size = int(form.get("rc", 15))
            if start > end or not 1 <= page <= 2**31 or not 1 <= size <= 100:
                raise ValueError
        except (TypeError, ValueError, UnicodeError):
            return 400, {"dt": None, "err": {"cd": "LOCAL_HISTORY_RANGE", "msg": "历史筛选条件无效。"}}
        groups = [g for g in reversed(self.ledger) if g and start <= g[0][0] <= end]
        if not groups:
            if path == SUMMARY and profile.get("empty_summary_conflict"):
                return 409, {"dt":None, "err":{"cd":"LOCAL_HISTORY_EVIDENCE", "msg":"同版空历史汇总形态冲突。"}}
            shape = profile.get("empty_summary_shape", {"lbid":"", "lut":"null"})
            updated = max((ts for group in self.ledger for ts, _ in group), default=self.wallet_created_ms)
            empty = ({"bh":[]} if path == HISTORY else {"bs":{"gid":profile["gid"], "bc":0, "btba":0, "btwa":0, "btwla":0,
                      "lbid":shape["lbid"]}, "lut":updated if shape["lut"] == "epoch_ms" else None})
            return 200, {"dt":empty,"err":None}
        if not profile.get(key):
            return 409, {"dt": None, "err": {"cd":"LOCAL_HISTORY_EVIDENCE", "msg":"缺少同版非空历史及单局详情的抓取样本。"}}
        if path == SUMMARY:
            steps = [si for group in groups for _, si in group]
            last_time, latest = groups[0][0]
            bet, win = _total(steps, "tb"), _total(steps, "tw")
            dt = {"bs": {"gid": profile["gid"], "bc":len(groups), "btba":bet, "btwa":win,
                        "btwla":float(Decimal(str(win))-Decimal(str(bet))),
                        "lbid":str(latest["sid"])}, "lut":last_time}
        else:
            items = []
            for group in groups[(page - 1) * size:page * size]:
                steps = [si for _, si in group]
                first = steps[0]
                total_bet = _total(steps, "tb")
                total_win = _total(steps, "tw")
                net = Decimal(str(total_win)) - Decimal(str(total_bet))
                win = total_win
                details = [{"bt": ts, "tid": str(si["sid"]), "bl":si["bl"], "tba":si["tb"],
                            "twla":float(Decimal(str(si["tw"])) - Decimal(str(si["tb"]))),
                            "gd":_history_detail(si)} for ts, si in group]
                items.append({"cc": profile["cc"], "gid":str(profile["gid"]), "tid":str(first["sid"]),
                              "status":"completed" if steps[-1]["nst"] == 1 else "active",
                              "bt":group[0][0], "bd":details, "fscc":0, "mgcc":0, "ge":first.get("ge", []),
                              "gtwa":win, "gtba":total_bet, "gtwla":float(net)})
            dt = {"bh": items}
        return 200, {"dt": dt, "err": None}

    def _respond(self, method, path, data):
        url = urlsplit(path)
        if method.upper() == "GET":
            if url.query or url.fragment or url.path not in self.bundle.get("public_get", {}):
                return None
            return 200, deepcopy(self.bundle["public_get"][url.path])
        if method.upper() != "POST":
            return None
        path = url.path
        envelope = lambda v:(200, {"dt": v, "err": None})
        if path in self.bundle.get("wallet_paths", {}):
            return envelope(_wallet(self.bundle["wallet_paths"][path], float(self.balance)))
        if path == RESUME_SESSION and self.bundle.get("resume_session_gid") is not None:
            issued = self.bundle["fixed"][OPERATOR_SESSION]
            try:
                form = _request_form(data)
                valid = (self.session_issued and form.get("tk") == issued["tk"]
                         and str(form.get("gi")) == str(self.bundle["resume_session_gid"]))
            except (ValueError, TypeError, UnicodeError):
                valid = False
            if not valid:
                return 401, {"dt": None, "err": {"cd": "LOCAL_SESSION", "msg": "本机试玩会话需要重新进入。"}}
            return envelope(deepcopy(issued))
        if path in (HISTORY, SUMMARY):
            return self._history(path, data)
        if path in self.bundle["fixed"]:
            if path == OPERATOR_SESSION:
                self.session_issued = True
            return envelope(deepcopy(self.bundle["fixed"][path]))
        if path in self.bundle["game_info"]:
            info = deepcopy(self.bundle["game_info"][path])
            info["bl"] = float(self.balance)
            si = info["ls"]["si"]
            if self.last:
                info["ls"]["si"] = deepcopy(self.last)
            else:
                after_bet = self.balance - Decimal(str(si["tw"]))
                si.update(bl=info["bl"], blb=float(after_bet + Decimal(str(si["tb"]))),
                          blab=float(after_bet), sid="0", psid="0")
                if si.pop('_rid_source', None) is not None:
                    si['rid'] = 0
            return envelope(info)
        if capture_path(path) not in self.bundle["spin_paths"]:
            return None
        def fail(detail):
            return 409, {"dt": None, "err": {"cd": "LOCAL_SAMPLE_UNAVAILABLE", "msg": detail}}
        try:
            form = _request_form(data)
            bet = _bet(form["cs"], form["ml"])
            requested = str(form["id"])
            if not re.fullmatch(r"[0-9]{1,24}", requested):
                raise ValueError
        except (ValueError, KeyError, TypeError, InvalidOperation, UnicodeError):
            return fail("本地样本需要有效的上一响应编号和下注组合。")
        queen=path in (QUEEN_PICK,QUEEN_SPIN)
        choice=form.get('pft') if path==QUEEN_PICK else form.get('ps')
        key=(requested,bet,path,choice)
        if queen:
            if self.previous==key and self.last:
                return envelope({"si":deepcopy(self.last)})
            awaiting=bool(self.pending and self.pending[0]['st']==3)
            if (path==QUEEN_PICK)!=awaiting:
                return fail("请按原局顺序选择奖励或旋转。")
            if awaiting:
                ft=self.pending[0]['fs']['ft']
                if type(choice) not in (str,int) or str(choice)!=str(ft):
                    return fail("该档位与本局已记录的奖励选择不符，原局保持不变。")
        if self.compute:
            if (form.get("wk") not in (None, "0_C") or
                    any(form.get(key) not in (None,"",0,"0",False,"false") for key in ("fb","ab","buy","ante","featureBuy"))):
                return fail("此特殊下注的结算规则尚未验证，本局未扣款。")
            if (requested, bet) in self.receipts:
                return envelope({"si":deepcopy(self.receipts[requested, bet])})
        if self.previous == key and self.last:
            return envelope({"si": deepcopy(self.last)})
        if requested != (self.last["sid"] if self.last else "0"):
            return fail("请求与本地当前回合不一致。")
        if round_path(path) == SHAOLIN_SPIN:
            choosing = path == SELECTION
            awaiting = bool(self.pending and self.pending[0]["st"] == 31)
            if choosing != awaiting or (choosing and form.get("ps") != self.pending[0].get("ss")):
                return fail("本局选人步骤、所选球员与原样本不相符。")
        if self.pending:
            if bet != self.selected_bet:
                return fail("连续回合的下注组合与样本不符。")
        elif self.compute:
            from ways_engine import RuleGap
            try:
                level = Decimal(str(form["ml"]))
                if level != int(level):
                    raise ValueError
                chain = self.compute.generate(float(Decimal(str(form["cs"]))), int(level))
                if not chain or self.balance < Decimal(str(chain[0]["tb"])):
                    return fail("本地测试余额不足。")
            except RuleGap as exc:
                return fail(str(exc))
            except (OSError, ValueError, ArithmeticError):
                return fail("本机计算服务暂不可用或下注无效，本局未扣款。")
            self.pending = chain
            self.selected_bet = bet
        else:
            options = self.bundle["rounds"].get(bet, [])
            if self.offset[bet] >= len(options):
                return fail("此下注组合没有更多已验证的完整样本。")
            if self.balance < Decimal(str(options[self.offset[bet]][0]["tb"])):
                return fail("本地测试余额不足。")
            self.pending = list(options[self.offset[bet]])
            self.offset[bet] += 1
            self.selected_bet = bet
        step = deepcopy(self.pending.pop(0))
        self.number += 1
        if step["st"] == 1:
            self.parent = str(self.number)
        before = self.balance
        after_bet = before - Decimal(str(step["tb"]))
        self.balance = after_bet + Decimal(str(step["tw"]))
        step.update(sid=str(self.number), psid=self.parent, blb=float(before), blab=float(after_bet), bl=float(self.balance))
        reference = step.pop('_rid_source', None)
        if reference is not None:
            step['rid'] = (self.number if reference == 'current' else int(self.parent) if reference == 'parent'
                           else self.last['rid'] if reference == 'previous' else 0)
        self.last = step
        self.previous = key
        if self.compute:
            self.receipts[requested, bet] = step
        if step["st"] == 1:
            self.ledger.append([])
        self.ledger[-1].append((time.time_ns() // 1_000_000, step))
        return envelope({"si": deepcopy(step)})
