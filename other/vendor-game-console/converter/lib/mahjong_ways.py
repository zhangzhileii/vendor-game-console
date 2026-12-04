"""麻将胡了第一代 65/v2 的原局验算，使用变成 Wild 之前的盘面计奖。"""
from collections import Counter
from decimal import Decimal
from math import prod
from urllib.parse import urlsplit

from symbol_ways import audit_step
from ways_engine import CaptureGap, RuleGap


MAIN = ("/65/assets/main/index.dc21a.js", "10c4bb3ef3d8866d379844632ee4b540c8d70622ea943eb1f3e78bacd3c9d964")
RULES = ("/65/b4f556e71f.106b8.json", "026c26d92e0a1e2b9df86a287bf94776a3f0feace04bfa241c14d98c0f082014")
PAYTABLE = ("/65/b073c4f87d.ba9a6.json", "8dcead53794c2732639d0b3a1130e8e02ba9ce52e85d1572f62202e8db97ef3e")
REELS = tuple(tuple(range(c * 6 + 1, c * 6 + 5)) for c in range(5))
ENTRY = ("/65/index.html", "0508bd06a3e7beff8df50ec6f411a254debf39333d31b02452d3f1b5ac0582f1")
FAMILY = "mahjong-ways-gold-cascade"


def matches(identity, wording):
    return identity == ('mahjong-ways','v2') and "Mahjong Ways is a 5-reel, 4-row" in wording


def archived_openings(folder, rows, session, entry_id):
    from pg_settled_round import archived_paid_cascade_openings
    return archived_paid_cascade_openings(folder, rows, session, entry_id, site='tes-65', slug='mahjong-ways',
                                          entry_asset=ENTRY, main_asset=MAIN)


def require(condition, message):
    if not condition:
        raise RuleGap(message)


def calculate(prev, step, table):
    state = prev["nst"] if prev else 1
    require(step["_parent_link"] == ("root" if state == 1 else "same"), "付费起点或续步不属于同一父局")
    board = step["orl"]
    require(len(board) == 30 and all(type(s) is int and 0 <= s <= 9 for s in board), "原盘不是本版的五轴、每轴六格编码")
    cascade = state in (4, 22)
    bonus = state in (21, 22)
    if prev:
        require((step["cs"], step["ml"]) == (prev["cs"], prev["ml"]), "同一付费局中的投注档发生变化")
    if cascade:
        fillers = (step.get("rs") or {}).get("rns")
        require(isinstance(fillers, list) and len(fillers) == 5, "掉落缺逐轴补位")
        removes = set(prev["ptbr"] or ())
        for col, fresh in enumerate(fillers):
            start = col * 6
            moves = [prev["rl"][pos] for pos in range(start, start + 6) if pos not in removes]
            require(isinstance(fresh, list) and fresh + moves == board[start:start + 6], "掉落补位和上一步原盘不符")
    index = min(3, prev["mi"] + 1) if cascade else 0
    multiplier = ((2, 4, 6, 10) if bonus else (1, 2, 3, 5))[index]
    unit = Decimal(str(step["cs"])) * step["ml"]
    stake = unit * 20 if state == 1 else Decimal(0)
    payout = Decimal(0)
    wins, ways, factors, amounts = {}, {}, {}, {}
    for symbol, chart in enumerate(table, 2):
        matches = []
        for col in REELS:
            cells = [p for p in col if board[p] in (0, symbol)]
            if not cells:
                break
            matches.append(cells)
        if len(matches) >= 3:
            key = str(symbol)
            wins[key] = [cell for group in matches for cell in group]
            ways[key] = prod(map(len, matches))
            factors[key] = chart[str(len(matches))]
            value = unit * ways[key] * factors[key]
            amounts[key] = float(value)
            payout += value
    gold = step["ssb"] or {}
    require(isinstance(gold, dict) and len(gold) == len(set(gold.values())) and
            all(type(p) is int and 0 <= p < 30 for p in gold.values()), "金色位置重复或超出盘面")
    winning = {p for group in wins.values() for p in group}
    wilds = winning.intersection(gold.values())
    display = [0 if p in wilds else icon for p, icon in enumerate(board)]
    keep_gold = {key: p for key, p in gold.items() if p not in wilds}
    removed = sorted(winning - wilds)
    win = payout * multiplier
    sc = sum(board[pos] == 1 for col in REELS for pos in col)
    added = 0
    if not win and sc >= 3:
        if (bonus and sc != 3) or (not bonus and sc not in (3, 4)):
            raise RuleGap(f"已遇到 {sc} 枚 Scatter 的{'免费重触发' if bonus else '入免'}，该分支原局结算仍待适配")
        added = 12 + (sc - 3) * 2
    free = None
    if bonus:
        old = prev["fs"]
        require(old is not None and (state != 21 or old["s"] > 0), "免费次数已用完仍进入下一免费步")
        free = {"s": old["s"] - int(state == 21) + added, "ts": old["ts"] + added,
                "aw": float(Decimal(str(old["aw"])) + win), "nosa": added}
    elif added:
        free = {"s": added, "ts": added, "aw": 0, "nosa": added}
    if win:
        nxt = 22 if bonus else 4
    else:
        nxt = 21 if free and free["s"] else 1
    return dict(st=state, nst=nxt, mi=index, wm=multiplier, sc=sc, fs=free, rl=display, ss=keep_gold or None,
                wp=wins or None, snww=ways or None, rwsp=factors or None, lw=amounts or None, ptbr=removed or None,
                cs=step["cs"], ml=step["ml"], tb=float(stake), tbb=float(stake), lwa=float(payout),
                ctw=float(win), tw=float(win), aw=float(win + (Decimal(str(prev["aw"])) if prev else 0)))


def preflight(manifest, info, steps, split, output, tables, *, building=False):
    from compile_engine import round_totals
    assets = {(v["path"], v.get("source_sha256")) for v in manifest["assets"]}
    sources = {(v["path"], v.get("sha256")) for v in output["rule_sources"]}
    if MAIN not in assets:
        if any(p.startswith('/65/assets/main/index.') and p.endswith('.js') for p, _ in assets):
            raise RuleGap("麻将胡了当前主脚本与已核实版本不符，请核对当前入口和本版规则")
        raise CaptureGap("麻将胡了当前归档缺少同版入口引用的主脚本")
    for fingerprint, role, label in ((RULES, "rules", "Rules"), (PAYTABLE, "paytable", "Paytable")):
        if fingerprint not in sources:
            if any(v.get(role) and v["path"].startswith("/65/") for v in output["rule_sources"]):
                raise RuleGap(f"麻将胡了原版 {label} 版本变更，需用新版原件重新验算")
            raise CaptureGap(f"麻将胡了当前导航缺少同版 {label} 原件")
    require(info.get("mxl") == 20 and tables and all(t == tables[0] for t in tables) and len(tables[0]) == 8,
            "麻将胡了的二十倍基础投注和八种符号赔率未对应")
    output.update(matched_family="mahjong-ways-gold-cascade",
                  partial_rule="1024 路、中奖金色转 Wild、逐轴补位、免费剩余与累计派彩")
    audit, counters = [], Counter()
    prev = None
    for i, actual in enumerate(steps):
        try:
            calc = calculate(prev, actual, tables[0])
        except RuleGap as error:
            raise RuleGap(f"麻将胡了第 {i + 1} 步：{error}") from error
        wrong = [k for k, v in calc.items() if k not in actual or
                 (sorted(actual[k]) if k == "ptbr" and actual[k] else actual[k]) != v]
        if calc["fs"] and isinstance(actual.get("fs"), dict) and any(
                type(actual["fs"].get(k)) is not int for k in ("s", "ts", "nosa")) and "fs" not in wrong:
            wrong.append("fs")
        audit.append(audit_step(i, split, actual, calc["tw"], wrong))
        if wrong:
            output.update(steps=audit, verified_steps=i)
            raise RuleGap(f"麻将胡了第 {i + 1} 步与复算不符：" + "、".join(wrong))
        if calc["st"] in (4, 22):
            counters["drops"] += 1
        if calc["fs"] and calc["fs"]["nosa"]:
            counters["retrigger" if calc["st"] in (21, 22) else "trigger"] += 1
        if calc["fs"] and calc["nst"] == 1:
            counters["closed_free"] += 1
        prev = calc if calc["nst"] != 1 else None
    output.update(steps=audit, verified_steps=len(audit), captured_rounds=round_totals(audit), training_steps=split,
                  holdout_steps=len(steps)-split, free_feature_check=dict(counters))
    if prev:
        raise CaptureGap("麻将胡了末个付费局还在续转，请保存直到免费或连消结清的同局原包")
    if building:
        return
    raise RuleGap(f"麻将胡了已按本次 {len(audit)} 步复算盘面和派彩，含 {counters['closed_free']} 段完整免费局、"
                  f"{counters['retrigger']} 次再触发。正式转换还需同版新局及新金色位置的生成、特殊分支及原版试玩验收。")


def compile_family(steps, info, tables, wording, split, *, directory, manifest, line_sources):
    from emitter import audit_native_steps
    require(matches(('mahjong-ways','v2'),wording) and 'Each additional Scatter symbol will trigger 2 more free spins' in wording,
            '本版麻将胡了的盘面和追加免费次数原文不符。')
    evidence = dict(rule_sources=line_sources)
    preflight(manifest,info,steps,split,evidence,tables,building=True)
    train = steps[:split]
    if not any(s['st'] in (21,22) and s['nst']==1 for s in train):
        raise CaptureGap('需要一段从触发到免费结清的同版开发回合。')
    flags = {key:train[0][key] for key in ('pf','wid','wk','wt','imw','it')}
    require(all(all(s.get(k)==v for k,v in flags.items()) for s in train),'本版投注选项有未适配的变化。')
    model=dict(family=FAMILY,implementation='mahjong_ways',base_bet=20,flags=flags,
               paytable={str(i):v for i,v in enumerate(tables[0],2)},coins=info['cs'],levels=info['ml'],
               win_thresholds=[info['wt'][k] for k in ('mw','bw','mgw','smgw')])
    for name, state in (('paid_reels',1),('free_reels',21)):
        model[name]=[[dict(icons=s['orl'][col*6:col*6+6],
                           gold=sorted(pos%6 for pos in (s['ssb'] or {}).values() if pos//6==col))
                      for s in train if s['st']==state] for col in range(5)]
    model['refill']=[[[icon, int(i in s['rs']['rnss'][col])] for s in train if s['st'] in (4,22)
                      for i,icon in enumerate(s['rs']['rns'][col])] for col in range(5)]
    if not all(model['refill']):
        raise CaptureGap('部分轴还没有可用于独立生成的实际补位样本。')
    features={'中奖金色变 Wild':lambda s: s['rl']!=s['orl'],
              '免费触发':lambda s:s['st']<21 and bool(s.get('fs')),
              '免费中再触发':lambda s:s['st']>=21 and bool(s['fs']['nosa']),
              '五枚 Scatter 的额外次数':lambda s:s['sc']==5 and bool(s.get('fs')) and s['fs']['nosa']>0}
    examples={key:[] for key in features}
    round_id=0
    for s in steps:
        round_id+=s['st']==1
        for key,hit in features.items():
            if hit(s) and (not examples[key] or examples[key][-1]!=round_id):
                examples[key].append(round_id)
    model['feature_inventory']=dict(declared=list(features),examples=examples,rules_sha256=[RULES[1]])
    return model,audit_native_steps(model,steps,split)
