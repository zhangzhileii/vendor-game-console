"""只解释原表明确给出的数值与位置。图标不推断盘面编号，线号不作为赔率。"""
import re

from ways_engine import RuleGap


def _require(ok, reason):
    if not ok:
        raise RuleGap(reason)


def payout_ranges(keys):
    ranges = []
    covered = set()
    for key in keys:
        match = re.fullmatch(r"([1-9][0-9]?)(?:[ \t]*[~-][ \t]*([1-9][0-9]?)|(\+))?", str(key).strip(" \t"))
        _require(match, "列式赔付表包含未识别的数量区间")
        start = int(match[1])
        end = 99 if match[3] else int(match[2] or start)
        span = range(start, end + 1)
        _require(start <= end and covered.isdisjoint(span), "列式赔付表的计数区间冲突")
        ranges.append(span)
        covered.update(span)
    return ranges


def column_paytable(section):
    """将原赔付表的格数区间展开为计奖使用的个数，拒绝重叠或残缺的区间。"""
    keys = section.get("core", {}).get("key", [])
    _require(isinstance(keys, list) and keys, "列式赔付表缺少计数表头")
    ranges = payout_ranges(keys)
    result = []
    for symbol in section["content"]:
        values = symbol.get("value")
        _require(isinstance(values, list) and len(values) == len(keys), "符号赔付列与计数表头数量不同")
        pay = {}
        for span, value in zip(ranges, values):
            _require(re.fullmatch(r"[1-9][0-9]{0,6}", str(value)), "无法核实列式赔付表的倍率")
            pay.update({str(count): int(value) for count in span})
        result.append(pay)
    return result


def icon_name(row):
    icon = row.get("icon") if isinstance(row, dict) else None
    images = icon.get("img_src") if isinstance(icon, dict) else None
    if isinstance(images, list) and len(images) == 1 and isinstance(images[0], str):
        return images[0]
    return ""


def symbol_layout(section, *, original_root=None):
    """整段识别。说明保留行号与原文键，不能补成倍率零或推断特殊玩法。"""
    kind, rows = section.get("type"), section.get("content")
    if kind not in ("inline_table", "topdown_table") or not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        return None
    seen, prices, notes, features = set(), [], [], []
    for index, row in enumerate(rows, 1):
        icon = icon_name(row)
        if not icon or icon in seen:
            return None
        seen.add(icon)
        entry = dict(row=index, icon=icon)
        if "value" not in row:
            desc = row.get("desc")
            if (original_root == "/2058347/" and icon == "paytable_locale s_scatter"
                    and isinstance(desc,dict) and desc.get("string") == "ReelRoyaleShowdownPaytable.ScatterSymbol"):
                notes.append(dict(entry,label=desc["string"]))
                continue
            if not (isinstance(desc, dict) and isinstance(desc.get("string"), str) and desc["string"].strip()
                    and re.fullmatch(r"paytable_(?:feature(?:_localize|_symbols)?|special_symbols?|wild_symbol|symbols?(?:_localize)?)(?: [a-z0-9_]+)?", icon)):
                return None
            notes.append(dict(entry, label=desc["string"]))
            continue
        feature = kind == "inline_table" and icon == "paytable_feature_localize s_scatter"
        if not feature and not re.fullmatch(r"paytable_symbols?(?:_localize)? [a-z0-9_]+", icon):
            return None
        value = row["value"]
        if kind == "topdown_table":
            if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,6}", value):
                return None
            prices.append(dict(entry, scalar=int(value)))
        else:
            pairs = value.get("table") if isinstance(value, dict) and set(value) == {"table"} else None
            if not isinstance(pairs, list) or not pairs or any(not isinstance(p, dict) or not p for p in pairs):
                return None
            if section.get("id")=="symbol_payout" and any(len(p)!=1 for p in pairs):
                return None
            items = [(k, v) for p in pairs for k, v in p.items()]
            keys, values = zip(*items)
            amounts = column_paytable({"core": {"key": list(keys)}, "content": [{"value": list(values)}]})[0]
            (features if feature else prices).append(dict(entry, counts=amounts))
    if not prices:
        return None
    return dict(kind="scalar" if kind == "topdown_table" else "counts", prices=prices, descriptions=notes, features=features)


def line_labels(section):
    """检查原图名、展示编号和顺序。实际每条线仍须由同版 CSS 与图集独立读出。"""
    if section.get("type") != "topdown_table" or section.get("id") not in ("winning_bet_lines_img", "payline_table"):
        return None
    rows = section.get("content")
    if not isinstance(rows, list) or not rows:
        return None
    labels, prefix = [], None
    for number, row in enumerate(rows, 1):
        icon = icon_name(row)
        match = re.fullmatch(r"(paytable_paylines? pl_?)([0-9]{1,4})", icon)
        if not match or not re.fullmatch(r"[0-9]{1,4}", str(row.get("value"))):
            return None
        if int(match[2]) != number or int(row["value"]) != number or prefix not in (None, match[1]):
            return None
        prefix = match[1]
        labels.append(icon)
    return labels


def column_layouts(segment):
    """为同段的多张列式表保留原始列名、顺序和图标。相同 ID 不充当唯一键。"""
    layouts, seen = [], set()
    for position, part in enumerate(segment.get("segment_content",[]),1):
        if not isinstance(part,dict) or part.get("type")!="column_table":
            continue
        if not re.fullmatch(r"symbol_payout_table(?:_[0-9]+)?",str(part.get("id"))):
            continue
        rows = part.get("content")
        _require(isinstance(rows,list) and rows, "列式赔付表缺少符号行")
        prices = []
        for index, (row, counts) in enumerate(zip(rows,column_paytable(part)),1):
            icon = row.get("img_src")
            if icon is not None:
                _require(isinstance(icon,str) and bool(icon.strip()) and icon not in seen, "同段列式赔付表有重复或无效图标")
                seen.add(icon)
            prices.append(dict(row=index,icon=icon,counts=counts))
        layouts.append(dict(segment=segment.get("segment_id"),section=part["id"],position=position,
                            kind="columns",headers=part["core"]["key"],prices=prices))
    return layouts
