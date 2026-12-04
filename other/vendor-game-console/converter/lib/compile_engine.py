"""从同版公开赔付表和 PG 回合字段识别规则。留出的末段回合仅用于验算。"""
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
import re

from offline_samples import GAME, GameResponseError, _envelope, _origin, _spin
from ways_engine import CaptureGap, RuleGap, columns, multiplier, require_sample, score
from rule_families import select
from paytable_layouts import column_paytable, column_layouts, payout_ranges, symbol_layout, line_labels
from capture_round_audit import fixed_line_coverage
from pg_player_selection import CHOICES, capture_path, check_free_transition, check_round_action


class UnmatchedGroupedWays(RuleGap):
    """已取得原始盘面，现有组合符号连消模型不适用于该盘面。"""


def _require(condition, message):
    if not condition:
        raise RuleGap(message)


def protocol_evidence(rows, bundle):
    """独立盘点可读结构，便于区分缺少抓取与已有样本尚未适配。"""
    states, lengths, fields = Counter(), Counter(), set()
    selections = 0
    info_count = spins = opaque = errors = free_steps = awarded_again = 0
    for row in rows:
        if row["method"] != "POST" or row["status"] != 200:
            continue
        try:
            org,path = _origin(row["url"])
        except ValueError:
            continue
        match = GAME.fullmatch(capture_path(path))
        if not match or org != bundle.get("bootstrap_origin") or match[1] != bundle.get("bootstrap_game"):
            continue
        if bundle.get("bootstrap_version") and match[2] != bundle["bootstrap_version"]:
            continue
        if match[3] == "GameInfo/Get":
            info_count += 1
            continue
        if path in CHOICES:
            selections += 1
        else:
            spins += 1
        if row.get("_game_error"):
            errors += 1
            continue
        try:
            si = _envelope(row)["si"]
            check_round_action(path,si)
            if not isinstance(si,dict):
                raise ValueError
            if type(si.get("st")) is int and type(si.get("nst")) is int:
                states[f"{si['st']}→{si['nst']}"] += 1
            if isinstance(si.get("rl"),list):
                lengths[len(si["rl"])] += 1
            if isinstance(si.get("fs"),dict) and si["fs"]:
                free_steps += 1
                if isinstance(si["fs"].get("as"),int) and si["fs"]["as"]>0:
                    awarded_again += 1
            elif match.group(1, 2) == ("emperors-favour", "v2") and si.get("st") == 3 and isinstance(si.get("bns"), dict):
                free_steps += 1
            fields.update(k for k in si if re.fullmatch(r"[a-zA-Z]{1,20}",k))
        except GameResponseError:
            errors += 1
        except (ValueError, KeyError, TypeError, OSError):
            opaque += 1
    return {"game_info_responses":info_count,"spin_responses":spins,**({"reward_selection_responses":selections} if selections else {}),"unreadable_spin_envelopes":opaque,
            "json_business_errors":errors,"states":dict(states),"board_sizes":dict(lengths),"spin_fields":sorted(fields),
            "free_state_bodies":free_steps,"positive_fs_as_steps":awarded_again}


def scalar_symbol_values(section, game_root=None):
    """部分纵向展示表只列每种符号的单值，不包含任何连线长度。"""
    tier = game_root == '/33/' and section.get('id') in ('symbol_payout_table_high_payout','symbol_payout_table_low_payout')
    if not (tier or re.fullmatch(r"symbol_payout_table(?:_[1-9]\d*)?",str(section.get("id","")))) or section.get("type")!="topdown_table":
        return {}
    rows=section.get("content")
    if not isinstance(rows,list) or not 1<=len(rows)<=128:
        return {}
    values={}
    for row in rows:
        icon=row.get("icon") if isinstance(row,dict) else None
        image=icon.get("img_src") if isinstance(icon,dict) else None
        if not isinstance(image,list) or len(image)!=1 or not isinstance(image[0],str):
            return {}
        if re.fullmatch(r"paytable_special_symbols [a-z0-9_]+",image[0]) and isinstance(row.get("desc"),dict) and "value" not in row:
            continue
        # 十倍金牛的特殊图标只有一个独立样式名。保留原名，不推导它的盘面编号或触发条件。
        variants={
            '/1850016/': r'iw_paytable_symbols ([hml]_[a-z0-9_]+)',
            '/1879752/': r'paytable_special_symbol (s_wild)',
            '/68/': r'paytable_symbol (h_[a-z0-9_]+_1x1)|(s_wild_1x1)',
            '/33/': r'paytable_symbol ([a-z0-9_]+)',
        }
        if game_root=='/70/' and image==['paytable_scatter'] and isinstance(row.get('desc'),dict) and row['desc'].get('string')=='CandyBurstTitle.ScatterSymbolTitle' and 'value' not in row:
            continue
        symbol=re.fullmatch(r"paytable_symbols ([a-z0-9_]+)|(paytable_special_symbols)|paytable_gems (gem_[1-8])",image[0])
        if not symbol and game_root in variants:
            symbol=re.fullmatch(variants[game_root],image[0])
        name=next((v for v in symbol.groups() if v), None) if symbol else None
        if not name or name in values or not isinstance(row.get("value"),str) or not re.fullmatch(r"[1-9][0-9]{0,6}",row["value"]):
            return {}
        values[name]=int(row["value"])
    return values


def symbol_paytable_gap(sources):
    if any(source.get("raw_symbol_sections") for source in sources):
        return "已取得本款原版符号赔付表文件，表内格式或计奖规则仍待适配。"
    return "同次启动缺少可核对的原版结构化符号赔付表，请打开赔付表并等待加载。"


# 同一版本的帮助页会把一张符号表拆成数段；只按已核验的本款结构整体读取。
_SPLIT_TABLES = {
    '/1666445/': ('symbol_payout', ('symbol_table_high','symbol_table_low'), (4,4), 'paytable_symbols'),
    '/2090174/': ('symbol_payout', ('symbol_table_high','symbol_table_low'), (5,5), 'paytable_symbols'),
    '/1997301/': ('symbol_payout', ('symbol_table_high','symbol_table_low'), (3,3), 'paytable_symbols'),
    '/57/': ('symbol_payout', ('payout_table_up','payout_table_up'), (4,4), 'symbol_packed'),
    '/48/': ('payout_symbol', ('payout_table_01','payout_table_02'), (5,4), 'paytable_symbol'),
    '/1929177/': ('symbol_payout', ('payout_table_08','payout_table_02'), (1,3), 'kgr_paytable_symbol'),
    '/2075272/': ('payout1', ('symbol_payout_table_row2','symbol_payout_table_row2'), (4,5), 'paytable_symbol'),
}


def split_symbol_table(root, segment):
    if root=="/1747549/" and segment.get("segment_id")=="symbol_payout":
        from wings_of_iguazu import symbol_table
        payouts=symbol_table(segment)
        return [],payouts,{},dict(id="symbol_payout",type="topdown_table",symbols=list(payouts))
    spec = _SPLIT_TABLES.get(root)
    if not spec or segment.get('segment_id') != spec[0]:
        return None
    _, section_ids, row_counts, prefix = spec
    sections = segment.get('segment_content')
    _require(isinstance(sections,list), '拆分符号表缺少内容段')
    columns = []
    special_pays = {}
    for section in sections:
        if root=='/1929177/' and section.get('id')=='payout_table_01' and section.get('type')=='grid_div':
            columns.extend(s for s in section['content'] if s.get('type')=='column_table')
        elif section.get('type')=='column_table':
            columns.append(section)
        elif root=='/2075272/' and section.get('id')=='symbol_payout_table_row1':
            rows=section.get('content')
            _require(isinstance(rows,list) and len(rows)==1 and rows[0].get('icon',{}).get('img_src')==['paytable_symbol_lang'],
                     '丧尸大作战独立奖励符号图标未识别')
            pairs=rows[0].get('value',{}).get('table')
            _require(isinstance(pairs,list) and all(isinstance(pair,dict) and len(pair)==1 for pair in pairs),
                     '独立奖励符号倍率表未识别')
            keys=[next(iter(pair)) for pair in pairs]
            special_pays['paytable_symbol_lang']=column_paytable({'core':{'key':keys},
                'content':[{'value':[pair[key] for key,pair in zip(keys,pairs)]}]})[0]
    _require(tuple(s.get('id') for s in columns)==section_ids, '原版拆分符号表数量或顺序发生变化')
    if root=='/2075272/':
        _require(bool(special_pays),'原版缺少独立奖励符号倍率表')
    ids, values, scalar = [], [], {}
    header = columns[0].get('core',{}).get('key')
    for section,count in zip(columns,row_counts):
        rows=section.get('content')
        _require(isinstance(rows,list) and len(rows)==count and section.get('core',{}).get('key')==header,
                 '拆分符号表的行数或赔付表头不一致')
        for row in rows:
            icon=row.get('img_src') if isinstance(row,dict) else None
            _require(isinstance(icon,str) and (re.fullmatch(prefix+r' [a-z0-9_]+',icon)
                or root=='/48/' and icon=='paytable_wild s_wild') and icon not in ids, '拆分符号表的图标缺失或重复')
            ids.append(icon)
            if root=='/1997301/':
                pay=row.get('value')
                _require(header==[''] and isinstance(pay,list) and len(pay)==1 and type(pay[0]) is int and pay[0]>0,
                         'Mayan Destiny 单值赔付表格式发生变化')
                scalar[icon]=pay[0]
        if root!='/1997301/':
            values.extend(column_paytable(section))
    return values, scalar, special_pays, dict(id=spec[0],type='column_table',symbols=ids)


def read_rules(directory, manifest):
    root = manifest["entry"]["path"].rsplit("/", 1)[0] + "/"
    tables, descriptions, references = [], [], []
    for asset in manifest["assets"]:
        if not (asset["path"].startswith(root) and asset["path"].endswith(".json") and asset["output_bytes"] < 512000):
            continue
        try:
            doc = json.loads((directory / asset["file"]).read_bytes())
        except (ValueError, UnicodeError):
            continue
        if not isinstance(doc, dict):
            continue
        table = []
        scalar = []
        scalar_sections = []
        raw_sections = []
        layouts = []
        feature_pays = {}
        segments = doc.get("data")
        for seg in segments if isinstance(segments, list) else []:
            if not isinstance(seg, dict):
                continue
            split = split_symbol_table(root, seg)
            if split:
                rows, single_values, special, source = split
                table.extend(rows)
                if single_values:
                    scalar.append(single_values)
                feature_pays.update(special)
                raw_sections.append(source)
                continue
            if root=='/33/' and seg.get('segment_id')=='symbol_payout':
                tiers=[s for s in seg.get('segment_content',[]) if isinstance(s,dict) and s.get('id') in ('symbol_payout_table_high_payout','symbol_payout_table_low_payout')]
                if [s['id'] for s in tiers]==['symbol_payout_table_high_payout','symbol_payout_table_low_payout']:
                    high,low=(scalar_symbol_values(s,root) for s in tiers)
                    if high and low and high.keys().isdisjoint(low):
                        scalar.append({**high,**low})
            # 保龄球之王将普通符号表拆成同一段里的连续编号表。奖杯、线图另有 ID，不能并入。
            parts=[s for s in seg.get("segment_content",[]) if isinstance(s,dict) and s.get("type")=="topdown_table" and
                   re.fullmatch(r"symbol_payout_table_\d+",str(s.get("id","")))]
            if parts and seg.get("segment_id")=="symbol_payout":
                merged={}
                sections=[]
                for index,part in enumerate(parts,1):
                    values=scalar_symbol_values(part)
                    if part["id"]!=f"symbol_payout_table_{index}" or not values or not merged.keys().isdisjoint(values):
                        break
                    merged.update(values)
                    sections.append({"id":part["id"],"symbols":list(values)})
                else:
                    if len(sections)>1:
                        scalar.append(merged)
                        scalar_sections.append(sections)
            columns = {v["position"]: v for v in column_layouts(seg)}
            for position, section in enumerate(seg.get("segment_content", []), 1):
                if not isinstance(section, dict):
                    continue
                section_id = section.get("id")
                location = dict(segment=seg.get("segment_id"), section=section_id, position=position)
                if labels := line_labels(section):
                    layouts.append(dict(location, kind="line_labels", labels=labels))
                numbered_column = (seg.get("segment_id") == "payout_symbol" and re.fullmatch(r"payout_table_[0-9]{2}", str(section_id))
                    or seg.get("segment_id") == "symbol_payout" and
                    (root == "/1601012/" and section_id in ("payout_table_01","payout_table_02")
                     or root == "/1648578/" and section_id in ("symbol_payout_table_normal_symbol_1","symbol_payout_table_normal_symbol_2")))
                if numbered_column and section.get("type") == "column_table":
                    rows = section.get("content")
                    if rows and isinstance(rows,list) and all(isinstance(row,dict) and
                            (re.fullmatch(r"paytable_symbols [hl]_[a-z0-9_]+",str(row.get("img_src"))) or
                             root=="/1648578/" and row.get("img_src") in ("paytable_symbols sym_l1","paytable_symbols sym_l2")) for row in rows):
                        raw_sections.append({"id":section_id,"type":"column_table"})
                        table.extend(column_paytable(section))
                    continue
                is_symbol_section = (seg.get("segment_id")=="symbol_payout" and isinstance(section_id,str) and
                                     re.fullmatch(r"symbol_payout(?:_table(?:_[1-9]\d*)?)?",section_id) and
                                     isinstance(section.get("content"),list) and bool(section["content"]))
                if is_symbol_section:
                    raw_sections.append({"id":section_id,"type":section.get("type")})
                if root=="/1778752/" and is_symbol_section and section.get("type")=="inline_table":
                    normal,full={},{}
                    for row in section['content']:
                        icon=row.get('icon') if isinstance(row,dict) else None
                        img=icon.get('img_src') if isinstance(icon,dict) else None
                        desc=row.get('desc') if isinstance(row,dict) else None
                        if not (isinstance(img,list) and len(img)==1 and isinstance(img[0],str)
                                and isinstance(desc,list) and len(desc)==2 and all(isinstance(v,dict) for v in desc)):
                            break
                        key=re.fullmatch(r"paytable_symbols (h[1-6]_[a-z]+)(_full)?",img[0])
                        label,value=(v.get('string') for v in desc)
                        if not key or label!=('FFPayout.FullDesc' if key[2] else '3') or not isinstance(value,str) or not re.fullmatch(r'[1-9][0-9]{0,6}',value):
                            break
                        lookup=full if key[2] else normal
                        if key[1] in lookup:
                            break
                        lookup[key[1]]=int(value)
                    else:
                        if len(normal)==6 and normal.keys()==full.keys():
                            table.extend({'3':v} for v in normal.values())
                            feature_pays['full_screen']=full
                    continue
                if section.get("type") == "column_table" and section.get("id") in (
                        "payout_table_high", "payout_table_medium", "payout_table_low"):
                    from count_prize import tier_keys
                    # 校验展示素材中的档位、序号与表行对应关系，保留到规则识别。
                    group = tier_keys(section)
                    if group:
                        descriptions.append("PAYTABLE_KEYS=" + ",".join(group))
                        table.extend(column_paytable(section))
                    continue
                if position in columns:
                    layouts.append(columns[position])
                    table.extend(p["counts"] for p in columns[position]["prices"])
                    continue
                inline_alias = is_symbol_section and section_id=="symbol_payout" and section.get("type")=="inline_table"
                if root=="/1786529/" and inline_alias:
                    # 里约嘉年华在 desc.string 显示单值，无连轴数表头。单独保留各图标的原值。
                    values={}
                    for row in section["content"]:
                        icon=row.get("icon") if isinstance(row,dict) else None
                        imgs=icon.get("img_src") if isinstance(icon,dict) else None
                        desc=row.get("desc") if isinstance(row,dict) else None
                        value=desc.get("string") if isinstance(desc,dict) else None
                        if not (isinstance(imgs,list) and len(imgs)==1 and isinstance(imgs[0],str)
                                and re.fullmatch(r"paytable_feature_symbol|paytable_symbols h_[a-z]+",imgs[0])
                                and imgs[0] not in values and isinstance(value,str) and re.fullmatch(r"[1-9][0-9]{0,6}",value)):
                            break
                        values[imgs[0]]=int(value)
                    else:
                        scalar.append(values)
                    continue
                diner_table = root=="/1935269/" and is_symbol_section and section_id=="symbol_payout_table_1" and section.get("type")=="inline_table"
                if section_id != "symbol_payout_table" and not inline_alias and not diner_table:
                    continue
                layout = symbol_layout(section, original_root=root) if is_symbol_section else None
                if layout:
                    layouts.append(dict(location, **layout))
                if entries := scalar_symbol_values(section, root):
                    scalar.append(entries)
                    continue
                if layout:
                    if layout["kind"] == "counts":
                        table.extend(p["counts"] for p in layout["prices"])
                    else:
                        # 保留完整图标，不将单值猜成某一连轴数。
                        scalar.append({p["icon"]: p["scalar"] for p in layout["prices"]})
                    continue
                if inline_alias:
                    # 别名表必须整段匹配，禁止把未识别的特殊行丢掉后继续生成。
                    continue
                section_rows=[]
                for symbol in section.get("content", []):
                    value = symbol.get("value") if isinstance(symbol, dict) else None
                    entries = value.get("table") if isinstance(value, dict) else None
                    if entries:
                        pay = {}
                        for pair in entries:
                            _require(isinstance(pair,dict) and pair,"赔付表的数量与倍率行尚未识别")
                            for length, factor in pair.items():
                                span=payout_ranges([length])[0]
                                _require(all(str(n) not in pay for n in span) and re.fullmatch(r"[1-9][0-9]{0,6}", str(factor)),
                                         "赔付表的连轴数或单位倍率尚未识别")
                                pay.update({str(n):int(factor) for n in span})
                        section_rows.append(pay)
                else:
                    table.extend(section_rows)
        rules = any(isinstance(v, dict) and re.search(r"(?:Rules?|Features?|PayoutAndRulesShared)$", k)
                    for k, v in doc.items())
        if table:
            tables.append(table)
        if rules:
            descriptions.append(json.dumps(doc, ensure_ascii=False))
        if table or scalar or rules or raw_sections:
            reference={"path":asset["path"],"sha256":asset["source_sha256"],"rules":rules,"paytable":bool(table or scalar)}
            if layouts:
                reference["layouts"] = layouts
            if feature_pays:
                reference["feature_payouts"]=feature_pays
            if raw_sections:
                reference["raw_symbol_sections"]=raw_sections
            if scalar:
                reference["scalar_symbol_values"]=scalar
            if scalar_sections:
                reference["scalar_symbol_sections"]=scalar_sections
            references.append(reference)
    if any(text.startswith("PAYTABLE_KEYS=") for text in descriptions):
        from count_prize import client_symbol_enum
        identity, source = client_symbol_enum(directory, manifest)
        if identity:
            descriptions.append("SYMBOL_ENUM=" + json.dumps(identity, sort_keys=True, separators=(",", ":")))
            references.append(source)
    return tables, " ".join(descriptions), references


def captured_steps(rows, bundle):
    paths = [(org, path[5:]) for org, routes in bundle["origin_routes"].items() for path in routes
             if path.startswith("POST ") and path[5:] in bundle["spin_paths"]]
    _require(len(paths) == 1, "需唯一关联本游戏的 GameInfo 和 Spin；请核对初始化、已解码的下注及响应")
    seen, result = {}, []
    previous_parent = previous_step = None
    previous_quote = None
    for row in rows:
        if row["method"] != "POST" or row["status"] != 200 or row.get("_game_error"):
            continue
        origin,path = _origin(row["url"])
        if (origin,capture_path(path)) != paths[0]:
            continue
        try:
            dt = _envelope(row)
        except GameResponseError:
            continue
        si = dt["si"]
        check_round_action(path,si)
        sid = si["sid"]
        if sid in seen:
            _require(seen[sid] == si, "同一局号的响应出现冲突，不能作为规则证据")
            continue
        seen[sid] = si
        if paths[0][1] == "/game-api/shaolin-soccer/v4/Spin":
            check_free_transition(previous_step,si)
            previous_step = si
        # 去掉原身份、期初余额及局号；金额一致性独立保留为核对项。
        if paths[0][1] == "/game-api/bikini-paradise/v4/Spin" and si["st"] == 1:
            _require(si["sid"] == si["psid"], "比基尼天堂付费起点与父局号不一致")
        if paths[0][1] == "/game-api/emperors-favour/v2/Spin" and si["st"] == 1:
            _require(si["sid"] == si["psid"], "皇上吉祥付费起点与父局号不一致")
        if paths[0][1] == "/game-api/phoenix-rises/v2/Spin":
            _require(all(isinstance(si.get(k), str) and si[k].strip() for k in ("sid", "psid"))
                     and (si["st"] != 1 or si["sid"] == si["psid"]), "凤凰传奇步骤号或付费起点与父局号不符")
        step = _spin(si, opening=True, game=GAME.fullmatch(paths[0][1]).group(1, 2))
        if paths[0][1] == "/game-api/mahjong-ways/v2/Spin":
            # 只保留付费起点和续步的关联结果，验算报告不携带厂商局号。
            _require(all(isinstance(si.get(k), str) and si[k].strip() for k in ("sid", "psid")),
                     "麻将胡了缺少可关联的步骤号或父局号")
            step["_parent_link"] = ("root" if sid == si["psid"] else
                                    "same" if previous_parent == si["psid"] else "unlinked")
            previous_parent = si["psid"]
        if paths[0][1] in ("/game-api/ways-of-the-qilin/v2/Spin", "/game-api/supermarket-spree/v2/Spin", "/game-api/jewels-of-prosperity/v2/Spin",
                           "/game-api/phoenix-rises/v2/Spin",
                           "/game-api/emperors-favour/v2/Spin",
                           "/game-api/the-great-icescape/v4/Spin","/game-api/bikini-paradise/v4/Spin"):
            step["_same_parent"] = bool(result) and si["psid"] == previous_parent
            previous_parent = si["psid"]
        if paths[0][1].lower() == "/game-api/futebol-fever/v4/spin":
            navigation = row.get("_fp_navigation")
            # 只在同一次入场、余额连续且原始回合 ID 不同的时候沿用上一盘报价。
            row_id = row.get("_fp_row_id")
            step["_linked_quote"] = bool(navigation and type(row_id) is int
                                         and previous_quote == (navigation, row_id - 1, si["blb"]))
            previous_quote = (navigation, row_id, si["bl"])
        step["_wallet_ok"] = (abs(si["blb"] - si["tb"] - si["blab"]) < .00001 and
                              abs(si["blab"] + si["tw"] - si["bl"]) < .00001)
        result.append(step)
    return result


def build_model(train, gameinfo, tables, wording):
    fields = ("orl", "rl", "esb", "ebb", "nowpr", "gm", "rsc")
    missing = [k for k in fields if any(k not in s for s in train)]
    if missing:
        raise UnmatchedGroupedWays("未识别为组合符号连续掉落玩法。需从原版赔付表及中奖回包确认计奖方向、连线或消除规则。当前缺少 " + ", ".join(missing))
    _require(tables and all(t == tables[0] for t in tables), "缺少同版可解析的原版符号赔付表，或同批赔付表冲突")
    geometry = re.search(r"(\d+)-reel,?\s+(\d+)-row", wording, re.I)
    trigger = re.search(r"(\d+) Scatter symbols? (?:appearing anywhere )?will trigger", wording, re.I)
    factor = re.search(r"with (\d+) base bet", wording, re.I)
    bonus = re.search(r"win multiplier is x(\d+) and is increased by (\d+) after every win", wording, re.I)
    limit = re.search(r"maximum win amount is %?\{?(\d+)\}?x", wording, re.I)
    _require(geometry and trigger and factor and bonus and limit, "缺少可核对的盘面尺寸、基础下注、免费触发、递增倍数或最高派彩文字规则")
    width,height = map(int, geometry.groups())
    _require(3 <= width <= 10 and 2 <= height <= 12 and int(bonus[1]) == int(bonus[2]), "盘面尺寸或倍数增长形式不受支持")
    _require(all(len(s["orl"]) == len(s["rl"]) == width * height for s in train), "规则盘面尺寸与 Spin 不符")
    opening = [s for s in train if s["st"] == 1 and s["rsc"] == 0]
    active = [s for s in train if s["mwbs"]]
    require_sample(opening and active, "缺少付费开局或中央组合符号激活后的连续掉落实例")
    activation = min(s["rsc"] for s in active)
    pinned = [i for i in range(width*height) if all(s["orl"][i] == opening[0]["orl"][i] for s in opening)
              and all(s["orl"][i] == active[0]["orl"][i] for s in active) and opening[0]["orl"][i] != active[0]["orl"][i]]
    _require(pinned and len({opening[0]["orl"][i] for i in pinned}) == len({active[0]["orl"][i] for i in pinned}) == 1,
             "无法从同一位置的激活前后盘面唯一确定固定符号与 Wild")
    locked, wild = opening[0]["orl"][pinned[0]], active[0]["orl"][pinned[0]]
    symbols = sorted({v for s in train for v in s["orl"]} - {locked,wild})
    layouts = [[] for _ in range(width)]
    pools = [defaultdict(list) for _ in range(width)]
    refill = [[] for _ in range(width)]
    counted = [Counter(icon for col in columns(s["orl"],s["esb"],height) for icon,_,_ in col) for s in train]
    scatters = [icon for icon in symbols if all(c[icon] == s["sc"] for s,c in zip(train,counted)) and any(c[icon] for c in counted)]
    _require(len(scatters) == 1, "Scatter 符号与计数未能唯一匹配")
    symbols.remove(scatters[0])
    _require(len(symbols) == len(tables[0]), "原版赔付表与可见普通符号数量不符")
    for s in opening:
        for col, reel in enumerate(columns(s["orl"],s["esb"],height)):
            shape = []
            for symbol, key, cells in reel:
                kind = s["ebb"][key]["bt"] if key else 0
                _require(kind in (0,2,3), "组合符号边框类型未适配")
                pair = [len(cells),kind]
                shape.append(pair)
                if cells[0] not in pinned:
                    pools[col][f"{len(cells)}/{kind}"].append(symbol)
                    if len(cells)==1 or not any(p // height == col for p in pinned):
                        refill[col].append(pair)
            layouts[col].append(shape)
    require_sample(all(any(size == 1 for size,_ in choices) for choices in refill), "某列缺少能填充最后一个空位的尺寸样本")
    stages = {s["nst"] for s in train if s["nst"] != 1}
    _require(len(stages)==1 and all(s["st"] in stages | {1} for s in train), "出现尚未适配的免费或其他回合状态")
    static = {k:opening[0][k] for k in ("wt","wk","pf","wid","it","imw","ge","crtw","fs","ocr") if k in opening[0]}
    _require(all(all(s.get(k)==v for k,v in static.items()) for s in train), "基础回合标志随未知玩法发生变化")
    wt = gameinfo.get("wt") or {}
    thresholds = [wt[k] for k in ("mw","bw","mgw","smgw") if k in wt]
    _require(thresholds and thresholds == sorted(thresholds), "GameInfo 缺少可核对的大奖显示阈值")
    return {"schema":1, "family":"grouped-ways-cascade", "height":height, "width":width, "wild":wild, "locked":locked,
            "scatter":scatters[0], "pinned":pinned, "free_trigger":int(trigger[1]), "maximum_win":int(limit[1]),
            "paytable":dict(zip(map(str,symbols), tables[0])), "base_bet":int(factor[1]), "activation":activation,
            "increment":int(bonus[2]), "cascade_state":next(iter(stages)), "coins":gameinfo["cs"], "levels":gameinfo["ml"],
            "constant_fields":static, "layouts":layouts, "refill":refill, "symbol_pools":pools, "win_thresholds":thresholds}


def compare(model, steps, split):
    audit = []
    running = Decimal(0)
    for i,s in enumerate(steps):
        scored = score(model,s["orl"],s["esb"],s["cs"],s["ml"])
        factor = multiplier(model,s["rsc"])
        amount = sum((Decimal(str(v)) for v in (scored["lw"] or {}).values()), Decimal(0)) * factor
        errors = [key for key,val in scored.items() if val != s.get(key)]
        if s["gm"] != factor or abs(float(amount)-s["tw"]) > .000001:
            errors.append("倍数或派彩")
        stake = float(Decimal(str(s["cs"])) * s["ml"] * model["base_bet"]) if s["st"]==1 else 0
        if abs(stake-s["tb"]) > .000001 or s["nst"] != (model["cascade_state"] if amount else 1):
            errors.append("下注或下一步状态")
        if s["st"]==1:
            running = Decimal(0)
        running += amount
        if abs(float(running)-s["aw"])>.000001:
            errors.append("整局累计派彩")
        layout = columns(s["orl"],s["esb"],model["height"])
        visible = [sum(icon!=model["locked"] for icon,_,_ in reel) for reel in layout]
        if visible != s["nowpr"] or sum(icon==model["scatter"] for reel in layout for icon,_,_ in reel)!=s["sc"]:
            errors.append("可见路数或 Scatter 计数")
        paid = {cell for cells in (scored["wp"] or {}).values() for cell in cells}
        transformed,removed = s["orl"][:],set()
        for reel in layout:
            for symbol,key,cells in reel:
                if cells[0] not in paid or cells[0] in model["pinned"]:
                    continue
                if key and s["ebb"][key]["bt"]==3 and symbol!=model["wild"]:
                    for cell in cells:
                        transformed[cell] = model["wild"]
                else:
                    removed.update(cells)
        if transformed!=s["rl"] or removed!=set(s.get("ptbr") or []):
            errors.append("消除位置或金框转 Wild")
        audit.append({"step":i+1, "set":"holdout" if i>=split else "development", "state":s["st"], "next":s["nst"],
                      "board_sha256":hashlib.sha256(json.dumps(s["orl"],separators=(",",":")).encode()).hexdigest(),
                      "stake":s["tb"], "captured_win":s["tw"], "calculated_win":float(amount),
                      "capture_wallet_matches":s["_wallet_ok"], "differences":errors})
    return audit


def round_totals(audit):
    results = []
    for row in audit:
        if row["state"] == 1 or not results:
            results.append({"number":len(results)+1, "set":row["set"], "first_step":row["step"], "steps":0,
                            "stake":0, "captured_win":0, "calculated_win":0,"differences":[]})
        group = results[-1]
        group["steps"] += 1
        group["complete"] = row["next"]==1
        for key in ("stake","captured_win","calculated_win"):
            group[key] = float(Decimal(str(group[key]))+Decimal(str(row[key])))
        group["differences"].extend(row["differences"])
    return results


def require_anubis_multiplier(audit, output):
    # 当前版本有已复现的上一倍率差异。切换导航不能消除这个反例。
    samples = []
    for row in audit:
        fields = sorted(row['differences'])
        if not fields:
            continue
        if fields != ['pgm']:
            raise RuleGap(f"阿努比斯第 {row['step']} 步仍有差异（{'、'.join(fields)}），请核对逐局报告。")
        samples.append(row['step'])
    output.update(failure_code='anubis_previous_multiplier', pgm_counterexamples=samples,
                  partial_rule='保留上一倍率逐步差异，核对普通无奖局前后的倍率变化')
    raise CaptureGap(f"阿努比斯上一倍率 pgm 的来源仍待验证。本次有 {len(samples)} 步差异。需对照相邻两局的倍率列、激活位置与上一倍率，保留原包，暂不通过转换。")


def required_branch_gaps(handler, training):
    """只使用已匹配规则族明文要求的建模样本，普通局和留出局不能互相冒充。"""
    name = getattr(handler,"__name__","")
    requirements = []
    if name == "paired_reel_lines":
        requirements = [("双狮选奖","lf"),("双球选奖","bf"),("异种符号触发舞狮及 Wild 替换","ldf")]
    elif name == "symbol_moon":
        requirements = [("倍数符号结算","mp"),("月亮奖励步骤","fs")]
    elif name == "count_prize":
        requirements = [("单格奖品倍数结算","cm")]
    gaps = ["建模样本缺少"+label+"，请保存该玩法从触发到结算的回包。"
            for label,key in requirements if not any(s.get(key) for s in training)]
    if name == "held_wild_lines":
        expansions = [event for s in training for event in (s.get("rs") or {}).get("wi",[])
                      if isinstance(event,dict) and type(event.get("gp")) is int]
        for axis, cells in (("横向",lambda i:[3+i%3,6+i%3,9+i%3]),
                            ("纵向",lambda i:list(range(i//3*3,i//3*3+3)))):
            if not any(e.get("wp")==cells(e["gp"]) for e in expansions):
                gaps.append("建模样本缺少财神"+axis+"扩展的前后盘面。")
    if name == "symbol_moon" and not any(s["st"]==2 for s in training):
        gaps.append("建模样本缺少进入月亮奖励后的盘面。")
    if name == "symbol_top" and not any(v.get("ns",0)>1 for s in training
            for v in ((s.get("rs") or {}).get("esst") or {}).values() if isinstance(v,dict)):
        gaps.append("建模样本缺少组合格掉落和升框回包。")
    if name == "reel_ways" and not any(s.get("fs") for s in training):
        gaps.append("该双向路数玩法需要免费旋转和免费掉落的完整状态链。")
    if name == "fortune_ox":
        from fortune_ox import has_closed_respin
        if not has_closed_respin(training):
            gaps.append("需取得金牛特色从同轴触发、重转至中奖的完整回合。")
    if name == "ganesha_gold" and not any(s["st"] == 2 and s["nst"] == 1 for s in training):
        gaps.append("请在象财神完整免费奖励结束后继续普通局，取得独立的有奖和零奖留出段。")
    if name == "cocktail_nights" and not any(s["st"] in (21,22) and s["nst"] == 1 for s in training):
        gaps.append("请在底部倍数免费玩法结算后继续采集，保留独立的有奖和零奖回合。")
    if name == "jurassic_kingdom" and not any(s["st"] in (21,22) and s["nst"]==1 for s in training):
        gaps.append("请在恐龙帝国完整免费局结算后继续普通局，保留独立的有奖和零奖留出段。")
    if name in ("zombie_blasters","dreams_macau","lucky_clover","leprechaun_riches","wild_fireworks", "jungle_delight", "emperors_favour", "heist_stakes", "vampires_charm", "bikini_paradise", "double_fortune", "shaolin_soccer", "wings_of_iguazu", "jewels_of_prosperity", "great_icescape"):
        gaps.extend(handler.training_gaps(training))
    if name == "mask_carnival":
        if not any(s["st"] == 4 for s in training):
            gaps.append("建模样本缺少假面嘉年华普通局中奖后的移轴补位。")
        if not any(s["st"] == 22 for s in training):
            gaps.append("建模样本缺少假面嘉年华免费局中奖后的移轴补位。")
        if not any((s.get("fs") or {}).get("nosa", 0) > 0 for s in training):
            gaps.append("建模样本缺少假面嘉年华追加免费次数的回包。")
        if not any(s["st"] in (21, 22) and s["nst"] == 1 for s in training):
            gaps.append("请采集假面嘉年华的免费局直至结清，再保留独立的中奖和零奖回合。")
    if name == "tornado_rampage":
        if not any(s["st"]==4 and s["nst"]==1 for s in training):
            gaps.append("请保存金 Wild 移动重转直至结清的完整回合。")
        if not any(s["st"]==2 and s["nst"]==1 for s in training):
            gaps.append("请保存直击龙卷风的完整免费奖励，然后再保留独立的有奖和零奖局。")
    if name == 'perfect_strike':
        refills={v for s in training if s['st'] in (4,22) for col in (s.get('rns') or []) for v in col}
        if not {2,10}.issubset(refills):
            gaps.append('保龄球之王需在奖杯锁格重转时分别录到补入奖杯和普通补位，再保留独立有奖、零奖局。')
    if name == "perfect_strike" and (not any(s["st"]==4 and s["nst"]==1 for s in training) or
                                      not any(s["st"]==21 and s["nst"]==1 for s in training)):
        gaps.append("请取得保龄球之王的奖杯重转结清和一轮完整免费旋转，再保存独立的有奖和零奖局。")
    if name == "raider_jane" and (not {1,4,21,22}.issubset(s["st"] for s in training) or
                                not any(s["st"]>=21 and s["nst"]==1 for s in training)):
        return ["需要同一导航的黏性 Wild 连消、完整免费奖励，以及奖励后的独立有奖和零奖留出局。"]
    if name == "buffalo_reels" and (not {1,4,21,22}.issubset(s["st"] for s in training) or
                                    not any(s["st"] in (21,22) and s["nst"]==1 for s in training)):
        gaps.append("请保存美洲野牛的普通扩列、完整免费奖励及免费扩列，奖励结清后继续取得独立有奖与零奖样本。")
    return gaps


def training_boundary(steps, starts, handler):
    """按完整局预先划分建模与留出段，规则复算开始后不再调整。"""
    if len(starts)<2:
        return len(steps)
    last_win = max((i for i,s in enumerate(steps) if s["tw"]>0),default=-1)
    last_zero = max((i for i,s in enumerate(steps) if s["tw"]==0),default=-1)
    available = [start for start in starts[1:] if start<=min(last_win,last_zero)]
    if not available:
        return starts[1]
    split = min(starts[len(starts)*4//5],available[-1])
    missing = required_branch_gaps(handler,steps[:split])
    if not missing or split==available[-1]:
        return split
    # 若最后仍保有独立的有奖与零奖，可将较晚出现的必要玩法样本用于建模。
    best = len(required_branch_gaps(handler,steps[:available[-1]]))
    if best==len(missing):
        return split
    low, high = available.index(split), len(available)-1
    while low<high:
        mid = (low+high)//2
        if len(required_branch_gaps(handler,steps[:available[mid]]))<=best:
            high = mid
        else:
            low = mid+1
    return available[low]


def report_branch_gaps(handler, steps, split, additional_training, output):
    """按原建模条件拦截。整次导航的二次检查只用于说明缺口所在，不参与训练。"""
    missing = required_branch_gaps(handler, additional_training + steps[:split])
    if not missing:
        return []

    evidence = {
        "navigation_training_steps": split,
        "additional_training_steps": len(additional_training),
        "holdout_steps": len(steps) - split,
        "missing_in_training": missing,
    }
    output["branch_sample_evidence"] = evidence
    if split == len(steps) and not additional_training:
        evidence["missing_in_navigation"] = missing
        evidence["observed_with_holdout"] = []
        return missing
    try:
        full_gaps = set(required_branch_gaps(handler, additional_training + steps))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        # 留出段的未适配结构不影响已经确认的建模缺口。
        evidence["navigation_check"] = "unavailable"
        return missing
    seen = [gap for gap in missing if gap not in full_gaps]
    evidence["observed_with_holdout"] = seen
    evidence["missing_in_navigation"] = [gap for gap in missing if gap in full_gaps]
    return [
        f"开发段缺少独立样本。计入本次导航的留出段后已满足该项检查条件「{gap.rstrip('。')}」。"
        if gap in seen else gap
        for gap in missing
    ]


def compile_rules(rows, directory, manifest, bundle, *, native=False, rule_materials=None, source_rounds=None, independent=None, review_gaps=None, earlier_hallow=None, line_groups=None, line_fixtures=None, wallet_reader=None):
    output = {"status":"unsupported", "gaps":[], "rule_sources":[]}
    def require_samples(gaps):
        output['preflight_gaps'] = list(dict.fromkeys([*output.get('preflight_gaps',[]), *gaps]))
        if review_gaps:
            review_gaps(gaps)
        else:
            raise CaptureGap(' '.join(gaps))
    try:
        output["protocol_evidence"] = protocol_evidence(rows,bundle)
        tables, wording, sources = rule_materials if rule_materials is not None else read_rules(directory,manifest)
        output["rule_sources"] = list(sources)
        scalars=[v for source in sources for v in source.get("scalar_symbol_values",[])]
        output["paytable_symbols"] = len(tables[0]) if tables else len(scalars[0]) if scalars and all(v==scalars[0] for v in scalars) else 0
        if re.search(r"(?:trigger.{0,60}free spins?|free spins?.{0,50}(?:awarded|triggered))",wording,re.I):
            output["free_spins_in_rules"] = True
        steps = captured_steps(rows,bundle)
        starts = [i for i,s in enumerate(steps) if s["st"]==1]
        output["paid_starts"] = len(starts)
        gameinfo = next(iter(bundle["game_info"].values()))
        identity = GAME.fullmatch(bundle["spin_paths"][0]).group(1, 2)
        if identity==('bikini-paradise','v4'):
            import bikini_paradise
            present={row['path'] for row in manifest['assets']}
            required={bikini_paradise.RULES:'Rules 规则正文',bikini_paradise.PAYOUT:'Paytable 符号赔付表',
                      bikini_paradise.CSS:'Paytable 中奖线样式',bikini_paradise.LINES:'Paytable 的25线图集'}
            missing=[label+' '+path for path,label in required.items() if path not in present]
            if missing:
                require_samples(['当前选定的比基尼天堂入场缺少 '+name+'。' for name in missing])
        if identity==('the-great-icescape','v4') and ('12 blockers' not in wording or not tables):
            gaps=[]
            if '12 blockers' not in wording:
                gaps.append("冰雪大冲关缺少说明十二格破冰重转的原版 Rules。")
            if not tables:
                gaps.append("冰雪大冲关缺少含各符号三、四、五轴赔率的原版 Paytable。")
            require_samples(gaps)
        if identity==('jewels-of-prosperity','v2') and ('sticky Wild symbols' not in wording or not tables):
            gaps=[]
            if 'sticky Wild symbols' not in wording:
                gaps.append("当前金玉满堂原始入场缺少说明免费黏格的 Rules 正文。")
            if not tables:
                gaps.append("当前金玉满堂原始入场缺少显示全部符号赔率的 Paytable。")
            require_samples(gaps)
        if identity==('opera-dynasty','v2') and ('Red Flag Feature' not in wording or not tables):
            gaps=[]
            if 'Red Flag Feature' not in wording:
                gaps.append("本次新国粹入场缺少可核实红蓝旗玩法的原版规则正文，请打开 Rules。")
            if not tables:
                gaps.append("本次新国粹入场缺少各普通符号倍率的原版赔付表，请打开 Paytable 并保留加载完成的原件。")
            require_samples(gaps)
        handler = select(output["protocol_evidence"], wording)
        # 点石成金的二进制普通局可以省略免费局及金框中奖字段。
        # 用同版规则和盘面识别计算器，后续仍逐项核对建模、留出集和钱包。
        if not handler and identity == ("midas-fortune", "v4"):
            import symbol_touch
            if symbol_touch.matches_midas(output["protocol_evidence"], wording):
                handler = symbol_touch
        if native and not handler:
            from engine_registry import select_native
            handler = select_native(identity, wording, output["protocol_evidence"])
        if any(layout.get("features") for ref in sources for layout in ref.get("layouts", [])):
            raise RuleGap("已分别读取普通符号和 Scatter 的倍率。需核对散布计奖、触发和特殊状态，禁止套用普通线奖。")
        if native and not handler:
            from fixed_grid import geometry, mechanism, compile_base
            from original_payout_audit import GAMES as existing_audits
            shape=geometry(wording)
            output['mechanism']=mechanism(wording,output["protocol_evidence"].get('spin_fields',[]))
            if (shape and identity[1]=='v2' and identity not in existing_audits and identity[0] not in ('circus-delight','ninja-vs-samurai','mahjong-ways','treasures-of-aztec')
                    and not any(k in output["protocol_evidence"].get('spin_fields',[]) for k in ('snww','esb','nowpr'))):
                groups=line_groups or [dict(number=1,primary=True,rows=rows,window=None)]
                return compile_base(directory,manifest,bundle,(tables,wording,sources),groups,output,
                                    line_fixtures if line_fixtures is not None else [],wallet_reader)
        if handler:
            output["matched_family"] = getattr(handler,"FAMILY",handler.__name__)
        split = training_boundary(steps,starts,handler if native else None)
        output["training_rounds"] = sum(start<split for start in starts)
        output["holdout_rounds"] = len(starts)-output["training_rounds"]
        output["holdout_paid_steps"] = sum(s["tw"]>0 for s in steps[split:])
        output["holdout_zero_steps"] = sum(s["tw"]==0 for s in steps[split:])
        gaps = []
        if len(starts)<8:
            gaps.append(f"同次启动只识别到 {len(starts)} 个付费回合起点，至少需要 8 个。")
        if not (output["holdout_paid_steps"] and output["holdout_zero_steps"]):
            gaps.append("同次启动的留出段须同时包含有派彩和零派彩的原版步骤。")
        if source_rounds:
            counts = source_rounds["counts"]
            if len(starts)>=8 and source_rounds["closed_rounds"]<8:
                gaps.append(f"目前只有 {source_rounds['closed_rounds']} 个闭合回合，至少需要 8 个完整付费局。")
            if counts.get("conflicting_duplicate") or counts.get("invalid_round_stake") or counts.get("out_of_sequence"):
                gaps.append("局号、扣注或续步顺序有冲突，请核对原始回包并记录同一局的完整过程。")
            if any(not r["closed"] for r in source_rounds["rounds"]):
                gaps.append(f"该次启动有 {source_rounds['closed_rounds']} 个闭合回合，仍有回合缺少起始或续步结算。")
            bad = [s["input_row"] for r in source_rounds["rounds"] for s in r["steps"] if not s["wallet_matches"]]
            if bad:
                output["wallet_mismatch_input_rows"] = bad
        if native:
            additional = independent["steps"] if independent and getattr(handler,"__name__","")=="shaolin_soccer" else []
            prior_model=None
            if (not gaps and earlier_hallow and getattr(handler,'__name__','') in
                    ('leprechaun_riches','dreams_macau','lucky_clover','wild_fireworks','great_icescape') and required_branch_gaps(handler,steps[:split])):
                try:
                    prior_model=earlier_hallow(sources)
                except (RuleGap,OSError,ValueError,KeyError,TypeError) as exc:
                    output['development_gap']=str(exc) if isinstance(exc,RuleGap) else type(exc).__name__
                if prior_model:
                    additional=prior_model['steps']
                    output['independent_development']=prior_model['source']
            gaps.extend(report_branch_gaps(handler, steps, split, additional, output))
            if gaps and output.get('development_gap'):
                gaps.append('前窗开发样本暂不可用（'+output['development_gap']+'）')
        if gaps:
            if handler and handler.__name__=="wild_fireworks":
                from original_payout_audit import verify
                checked=verify('wild-fireworks',steps,tables,split,directory,manifest,output['rule_sources'])
                output.update(steps=checked,verified_steps=sum(not r['differences'] for r in checked),
                              partial_rule='已按本款中奖位置与 Wild 翻倍规则复算，仍需独立验证堆叠和免费局')
                _require(all(not r['differences'] for r in checked),'火树赢花原盘派彩仍有差异')
            if handler and handler.__name__=="jewels_of_prosperity" and not (source_rounds or {}).get("counts"):
                geometry=handler.materials(directory,manifest,tables)
                checked=handler.history(steps,geometry,split)
                output.update(steps=checked, captured_rounds=round_totals(checked), verified_steps=len(checked),
                              partial_rule="已核对本款 4096 路、Scatter 独立派彩、黏格和逐次免费结算")
            line_layouts = {"paired_reel_lines":(5,3,9),"held_wild_lines":(5,3,15),"fixed_summoning_lines":(5,5,25)}
            layout = line_layouts.get(getattr(handler,"__name__",""))
            if native and layout and gameinfo.get("mxl")==layout[2]:
                from fixed_summoning_lines import _paylines
                try:
                    output["fixed_rule_paths"] = len(_paylines(directory,manifest,*layout,sources=output["rule_sources"]))
                except RuleGap as exc:
                    gaps.append(f"原版固定线图尚未核对：{exc}。请检查线图样式、图集和规则标示的条数。")
            require_samples(gaps)
        if not handler and identity==("ninja-vs-samurai","v2") and manifest["entry"]["path"]=="/59/index.html":
            from ninja_vs_samurai import preflight
            preflight(directory,manifest,gameinfo,steps,split,output)
        if not handler and identity == ("mahjong-ways", "v2") and manifest["entry"]["path"] == "/65/index.html":
            from mahjong_ways import preflight as mahjong_preflight
            mahjong_preflight(manifest, gameinfo, steps, split, output, tables)
        if not handler and identity == ("treasures-of-aztec", "v2") and manifest["entry"]["path"] == "/87/index.html":
            from capture_round_audit import captured_rounds
            from treasures_of_aztec import preflight as aztec_preflight
            aztec_preflight(steps, split, output, tables, source_rounds or captured_rounds(rows, bundle))
        if not handler and identity == ("circus-delight", "v2") and manifest["entry"]["path"] == "/80/index.html":
            from capture_round_audit import captured_rounds
            from circus_delight import preflight as circus_preflight
            circus_preflight(directory, manifest, steps, split, output, tables, source_rounds or captured_rounds(rows, bundle))
        from original_payout_audit import GAMES as audited_games, verify as verify_game_payout, missing_original_features
        if not handler and identity in audited_games and audited_games[identity][0] in wording:
            game = identity[0]
            checked = verify_game_payout(game, steps, tables, split, directory, manifest, output["rule_sources"],
                                         packed=bool(bundle.get("pg_binary")), gameinfo=gameinfo or {})
            mismatch = next((row for row in checked if row["differences"]), None)
            output.update(matched_family=game, partial_rule="按本款原版盘面独立复算中奖位置、倍率和派彩",
                          steps=checked, captured_rounds=round_totals(checked), training_steps=split,
                          holdout_steps=len(steps)-split, verified_steps=sum(not row["differences"] for row in checked))
            if mismatch and game == "shark-bounty":
                from shark_bounty_audit import missing_symbol_comparison
                if missing_symbol_comparison(steps, checked):
                    output["failure_code"] = "shark_symbol_amount_sample"
                    raise CaptureGap("鲨鱼猎手总派彩 5.50 与原表一致，但 2 号符号九格的 sw 原值为 1，复算为 5。"
                                     "保留差异，补同档投注下九格命中的另一完整母局及回执，核对逐符号金额后再转换。")
            if mismatch:
                raise RuleGap(f"本款第 {mismatch['step']} 步仍有差异（{'、'.join(mismatch['differences'])}），请核对该局原始盘面。")
            if game == "fortune-snake":
                from fortune_snake_audit import transition_report
                output["snake_transitions"] = transition_report(checked)
                output["partial_rule"] = "按实录结束步核对派彩，重转预测差异单列在 snake_transitions"
            if game == "jurassic-kingdom":
                from original_payout_audit import jurassic_free_progress
                output["free_spin_audit"] = jurassic_free_progress(steps, packed=bool(bundle.get("pg_binary")))
            if game=="opera-dynasty":
                output["partial_rule"]="已从原盘核对主轴与顶轴掉落、银金框变化、旗标新增与免费局派彩"
                falls=[s for s in steps if s["st"] in (4,22)]
                changes=[v for s in falls for v in s["rs"]["esst"].values()]
                output["opera_verified"]={"cascades":len(falls), "silver_to_gold":sum(v["ns"]!=0 for v in changes),
                                         "gold_to_wild":sum(v["ns"]==0 for v in changes),
                                         "free_steps":sum(s["st"] in (21,22) for s in steps),
                                         "blue_flag_entries":sum(bool(s.get("oguf")) for s in steps)}
            missing = missing_original_features(game, steps)
            if missing:
                output["preflight_gaps"] = missing
                raise CaptureGap(" ".join(missing))
            detail = ""
            if game == "the-queens-banquet":
                output["partial_rule"]="已按抽取值重建同步列、底轴、变框和连消。普通连消结束按最终 Scatter 数量计算免费次数，逐步按本次 GameInfo 核对奖级。免费局内再触发和独立新局试玩待验。"
            if game in ("wild-fireworks", "win-win-fish-prawn-crab", "shark-bounty", "fortune-snake", "incan-wonders", "the-queens-banquet", "emoji-riches") and checked and not output.get("preflight_gaps"):
                output["failure_code"] = "verified_payout_missing_generator"
                # 步数已在 verified_steps 和逐步报告中保存。保留稳定的缺口描述，
                # 避免同版同窗每增加一局就生成一条内容相同的待修消息。
                raise RuleGap(f"已记录步骤的盘面与派彩复算一致。新局生成和原版试玩仍须验证{audited_games[identity][1]}。")
            if game == "jurassic-kingdom":
                free = output["free_spin_audit"]
                detail = f"本次已核对 {free['closed_features']} 段完整免费局、{free['extra_spins']} 次加局。"
            raise RuleGap(f"本次 {len(checked)} 个步骤的盘面与派彩已复算一致。{detail}新局生成和原版试玩仍须验证{audited_games[identity][1]}。")
        from reel_multiplier_audit import matches as is_reel_multiplier, verify as verify_multiplier, settled_payout_verified
        if not handler and is_reel_multiplier(output["protocol_evidence"].get("spin_fields", []), wording):
            checked = verify_multiplier(steps, tables, split)
            output.update(steps=checked, captured_rounds=round_totals(checked), training_steps=split,
                          holdout_steps=len(steps)-split, verified_steps=sum(not s["differences"] for s in checked),
                          partial_rule="四个独立列倍数、顶部横轴、组合格中奖路数、每一步及整局派彩")
            mismatch = next((s for s in checked if s["differences"]), None)
            if mismatch:
                raise RuleGap(f"列倍数玩法第 {mismatch['step']} 步复算不符（{'、'.join(mismatch['differences'])}），请核对原局。")
            if not output.get("preflight_gaps") and settled_payout_verified(checked, split):
                output["failure_code"] = "verified_payout_missing_generator"
            raise RuleGap("列倍数及路数已单独回算。新盘面生成仍需验算银框升级、金框转 Wild、掉落补位和免费重触发的状态转换。")
        if handler:
            materials = {"directory": directory, "manifest": manifest, "line_sources":output["rule_sources"]} if handler.__name__ in ("mahjong_ways","zombie_blasters","hallow_win","fixed_summoning_lines", "paired_reel_lines", "held_wild_lines", "fortune_ox", "buffalo_reels", "perfect_strike", "jungle_delight", "emperors_favour", "heist_stakes", "vampires_charm", "bikini_paradise", "double_fortune", "shaolin_soccer", "wings_of_iguazu", "jewels_of_prosperity", "great_icescape") else {}
            if handler.__name__=="shaolin_soccer" and independent:
                materials["independent"]=independent["steps"]
            try:
                if native and prior_model:
                    from emitter import audit_native_steps
                    # 只用前窗和本窗建模段。全部历史再核对，本窗留出和计数保持原边界。
                    if handler.__name__=='great_icescape':
                        # 旧局只用于建模。新窗独立复算，特殊玩法示例也只登记新窗实际出现的局。
                        model,audit=handler.compile_family(steps,gameinfo,tables,wording,split,**materials,
                            development=additional,history_rows=prior_model['all_steps'])
                    else:
                        model=handler.build(additional+steps[:split],gameinfo,tables,len(additional)+split)
                    model['implementation']=handler.__name__
                    # 历史只作复算，不将旧局标成留出样本。仍以本窗原边界切分。
                    history=prior_model['all_steps']
                    old=audit_native_steps(model,history+steps,len(history)+split)[:len(history)]
                    _require(len(old)==len(history) and all(not a['differences'] for a in old),
                             '前窗开发样本全量复算有差异')
                    output['development_verified_steps']=len(old)
                    if handler.__name__!='great_icescape':
                        audit=audit_native_steps(model,steps,split)
                else:
                    try:
                        model, audit = handler.compile_family(steps, gameinfo, tables, wording, split, **materials)
                    except CaptureGap as gap:
                        if (identity!=('midas-fortune','v4') or handler.__name__!='symbol_touch' or
                                not earlier_hallow or not str(gap).startswith(('缺少符号样本','建模段还缺金框转 Wild 前后的原盘和结果盘'))):
                            raise
                        previous=earlier_hallow(sources)
                        extra=previous['steps']
                        model,train_audit=handler.compile_family(extra+steps,gameinfo,tables,wording,len(extra)+split)
                        history=previous['all_steps']
                        old=handler.check(model,history,len(history))
                        _require(len(old)==len(history) and not any(a['differences'] for a in old+train_audit),
                                 '点石成金同版开发原局或本窗独立验算有差异')
                        output.update(independent_development=previous['source'],development_verified_steps=len(old))
                        audit=handler.check(model,steps,split)
            except CaptureGap as missing:
                if handler.__name__!='hallow_win' or not earlier_hallow or '小幽灵替换中奖' not in str(missing):
                    raise
                try:
                    previous=earlier_hallow(sources)
                except (RuleGap, OSError, ValueError, KeyError, TypeError) as exc:
                    why=str(exc) if isinstance(exc,RuleGap) else type(exc).__name__
                    raise CaptureGap(f'{missing}。前窗暂不可用（{why}）') from exc
                output['independent_development']=previous['source']
                model,audit=handler.compile_family(steps,gameinfo,tables,wording,split,
                                                  independent=previous['steps'],original=previous['all_steps'],**materials)
            model["implementation"] = handler.__name__
            gaps = list(model.get("gaps", getattr(handler, "GAPS", ())))
            weights = model.get("local_weights", "使用开发样本按本地模型抽取符号，厂商概率未知")
        else:
            if native and not {'esb','ebb','nowpr','gm','rsc'}.issubset(output['protocol_evidence'].get('spin_fields',[])):
                if not any(ref.get('paytable') for ref in sources):
                    if any(ref.get('raw_symbol_sections') for ref in sources):
                        raise RuleGap(symbol_paytable_gap(sources))
                    raise CaptureGap('尚缺可核实的赔付表，请在原版打开并保存完整正文和配图。')
                output['observed_step_count']=len(steps)
                if identity==('doomsday-rampage','v2') and manifest['entry']['path']=='/1827457/index.html':
                    from doomsday_audit import verify as verify_doomsday
                    verify_doomsday(output,steps,split,tables,sources)
                if identity==('gladiators-glory','v2') and manifest['entry']['path']=='/1572362/index.html':
                    from gladiator_audit import audit as audit_gladiator
                    _require(tables and all(t==tables[0] for t in tables),'角斗士荣耀缺少唯一可核对的本版赔付表')
                    output['gladiator_observed_audit']={
                        'training':audit_gladiator(steps[:split],tables[0]),
                        'holdout':audit_gladiator(steps[split:],tables[0]),
                        'scope':'使用原局起盘、补位符号和揭示倍率复算，未验证独立生成。'}
                    # 仅在两段原局全部通过后允许工作台核对结清并继续采样。正式转换仍缺生成器。
                    parts=output['gladiator_observed_audit']
                    verified=sum(parts[k]['steps'] for k in ('training','holdout'))
                    _require(verified==len(steps),'角斗士荣耀原盘复算未覆盖全部步骤')
                    output.update(verified_steps=verified,training_steps=split,holdout_steps=len(steps)-split)
                    from gladiator_generate import probe as probe_gladiator
                    output['gladiator_generation_probe']=probe_gladiator(steps[:split],steps[split:],tables[0])
                    if output.get('holdout_paid_steps') and output.get('holdout_zero_steps') and not output.get('preflight_gaps'):
                        output['failure_code']='verified_payout_missing_generator'
                    raise RuleGap('角斗士荣耀已复算原局并检查本地新局生成。仍缺额外散布、免费再触发和封顶结算验证，完整引擎及原版试玩未通过。')
                raise UnmatchedGroupedWays(f"已读取规则资料和回包。{output['mechanism']}，需要适配本款的计奖及后续状态。")
            model = build_model(steps[:split],gameinfo,tables,wording)
            audit = compare(model,steps,split)
            weights = "按建模样本的列、符号块尺寸与边框分别抽样，非厂商权重"
            gaps = ["免费旋转、购买免费旋转及封顶状态缺少已验证的完整协议链；触发时在整局扣款前报告。"]
        output.update(steps=audit, captured_rounds=round_totals(audit), training_steps=split, holdout_steps=len(audit)-split,
                      verified_steps=sum(not a["differences"] for a in audit),
                      wallet_discrepancies=[a["step"] for a in audit if not a["capture_wallet_matches"]])
        if getattr(handler,'__name__','')=='anubis_wrath':
            require_anubis_multiplier(audit, output)
        if getattr(handler,'__name__','')=='zombie_blasters':
            other=next((a for a in audit if set(a['differences'])-{'gwt'}),None)
            if other:
                raise RuleGap(f"丧尸大作战第 {other['step']} 步还有奖级以外的差异（{'、'.join(other['differences'])}），请核对逐局报告。")
            # 即使这次导航恰好没有反例，也保留同版已证实的分档冲突。
            output['partial_rule']='按本款转盘、消除、补位及累计倍率逐步复算，展示奖级仍需复核'
            output['failure_code']='zombie_free_win_tier'
            raise CaptureGap('丧尸大作战免费局奖级 gwt 尚未核实。需对照无新增倍率、转盘加倍及累计加倍结算的原始奖级。保留逐步差异，继续取样，暂不通过转换。')
        differences = [a for a in audit if a["differences"]]
        if differences and review_gaps:
            first = differences[0]
            review_gaps([f"逐局计奖、下注或状态有 {len(differences)} 处差异，首见第 {first['step']} 步（{'、'.join(first['differences'])}），见逐局报告。"],'needs_adapter')
        else:
            _require(not differences, "逐局计奖、下注或状态核对有差异，详见逐局验收报告")
        lines = fixed_line_coverage(model,steps)
        if lines is not None:
            output["fixed_payline_coverage"] = lines
        model["game"] = GAME.fullmatch(bundle["spin_paths"][0])[1]
        if model.get("feature_inventory"):
            output["feature_inventory"]=model["feature_inventory"]
        if model.get("rule_derivation"):
            output["rule_derivation"] = model["rule_derivation"]
        status = "partial" if differences or output.get("preflight_gaps") else "verified"
        output.update(status=status, family=model["family"], local_weights=weights, gaps=gaps)
        return model, output
    except (ValueError, KeyError, TypeError, IndexError, OSError, OverflowError, ArithmeticError) as exc:
        if isinstance(exc, UnmatchedGroupedWays):
            output["failure_code"] = "unmatched_grouped_ways"
        output["failure_kind"] = "needs_capture" if isinstance(exc,CaptureGap) else "failed" if isinstance(exc,OSError) else "needs_adapter"
        output["gaps"].append(str(exc) if isinstance(exc,RuleGap) else "规则结构尚未适配（" + type(exc).__name__ + "）")
        evidence = output.get("protocol_evidence",{})
        if evidence.get("states"):
            output["gaps"].append("先用本批 GameInfo 的初始盘面、Spin 的盘面及派彩逐步核对字段与状态 " +
                                  "、".join(evidence["states"]) + "。尚无完整证据的分支需补抓从触发到回到普通局的过程。")
        if not output.get("paytable_symbols"):
            output["gaps"].append(symbol_paytable_gap(output["rule_sources"]))
        if output.get("free_spins_in_rules") and evidence.get("states") and not evidence.get("free_state_bodies"):
            output["gaps"].append("原版说明包含免费旋转，本批已读取的旋转中还没有已识别的免费局状态。需要保存触发、奖励旋转、回到付费盘面及对应结算。")
        return None,output
