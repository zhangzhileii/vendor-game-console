"""用霹雳神偷 v2 自己的规则、赔付表和盘面验算 720 路及中央整轴 Wild。"""
import ast
from decimal import Decimal
from hashlib import sha256
import json
from math import prod
import re

from symbol_ways import decimal, require, audit_step
from ways_engine import require_sample

FAMILY = 'heist-expanding-wild-ways'
GAPS = ['实际转轴权重和长期 RTP 未核实；免费局内再次触发的完整原始状态链仍待实证。']
COLUMNS = ((0, 3), (3, 7), (7, 12), (12, 16), (16, 19))
FLAGS = dict(wt='C', wk='0_C', pf=1, wid=0, it=False, imw=False, ocr=None, mr=None)
SCRIPT = '/105/assets/main/index.71e0b.js'
PAYOUT = '/105/d4346afff7.0873b.json'
SOURCES = {
    SCRIPT: 'b7644604c7ac5f940653f0e1d8579c3ab56450d265b47be84d253747905cb6fd',
    PAYOUT: '5c5f803c65457bb748c9d2b79848d22e127388c435176232c4a39399ca711554',
}


def matches(identity, wording):
    phrases = ('Heist Stakes is a 5-reel', '20 base bet for 720 ways (fixed)',
               'Wild symbol appears on reels 2, 3 and 4 only', 'all symbols on reel 3',
               'Each additional Scatter symbol will trigger 2 more free spins', 'Free spins can be retriggered')
    return identity == ('heist-stakes', 'v2') and all(text in wording for text in phrases)


def original_table(directory, manifest):
    data = {}
    for path, digest in SOURCES.items():
        items = [a for a in manifest['assets'] if a['path'] == path]
        require_sample(items, '缺少霹雳神偷本版原文件 ' + path)
        require(len(items) == 1 and items[0]['source_sha256'] == digest, '霹雳神偷原版文件版本已变化 ' + path)
        data[path] = (directory / items[0]['file']).read_bytes()
        require(sha256(data[path]).hexdigest() == digest, '霹雳神偷原文件摘要不符 ' + path)
    script = data[SCRIPT].decode('utf8')
    # 只解析本次已核对的静态字面量，从 GameConstant 读出符号 ID 与赔付值。
    dictionary = ast.literal_eval(re.search(r'function e\(\)\{var d97=(\[.*?\]);', script)[1])
    module = script.partition("'GameConstant':[function")[2].partition('},{}]')[0]
    module = re.sub(r'J[a-zA-Z]\((0x[0-9a-f]+)\)', lambda m: repr(dictionary[int(m[1], 16)-0x16d]), module)
    module = re.sub(r"'[^']*'(?:\+'[^']*')+", lambda m: "'" + ''.join(re.findall("'([^']*)'", m[0])) + "'", module)
    names = ('WILD', 'SCATTER', 'HIGH_1', 'HIGH_2', 'HIGH_3', 'HIGH_4', 'HIGH_5',
             'LOW_1_ACE', 'LOW_2_KING', 'LOW_3_QUEEN', 'LOW_4_JACK')
    enums = module.partition("}(l['SYMBOL']")[0]
    ids = {k: int(v, 16) for k, v in re.findall(r"a\[a\['(\w+)'\]=(0x[0-9a-f]+)\]='\1'", enums)}
    require(ids == {name: idx for idx, name in enumerate(names)}, '霹雳神偷脚本符号映射无法核对')
    rates = ast.literal_eval(re.search(r"l\['PAYOUT_VALUES'\]=(\[\[.*?\]\])", module)[1])
    icons = ('h_safebox', 'h_pouch', 'h_handbag', 'h_cash', 'h_coin', 'l_a', 'l_k', 'l_q', 'l_j')
    section = json.loads(data[PAYOUT])['data'][0]['segment_content'][0]
    chart = {row['icon']['img_src'][0].split()[-1]: {int(k): int(v) for pair in row['value']['table'] for k,v in pair.items()}
             for row in section['content'] if row.get('value')}
    require(len(rates) == 9 and set(chart) == set(icons), '霹雳神偷原版赔付表不完整')
    result = {i: dict(zip((5,4,3), rate)) for i, rate in enumerate(rates,2)}
    require(all(result[i] == chart[icon] for i, icon in enumerate(icons,2)), '主脚本与原版赔付表档位不同')
    return result


def history(steps, table, split):
    prev = None
    rows = []
    for idx, s in enumerate(steps):
        st = s['st']
        require(st in (1,4,21,22) and (prev is None and st == 1 or prev and st == prev['nst']), '霹雳神偷回合衔接错误')
        require(all(k in s and s[k] == v for k, v in FLAGS.items()), '霹雳神偷协议模式变化')
        original = s['orl']
        require(len(original) == 19 and all(type(n) is int and 0 <= n <= 10 for n in original), '盘面超出 720 路尺寸或符号范围')
        require(0 not in original[:3] and 0 not in original[-3:], 'Wild 只能出现在第 2–4 轴')
        drop = st in (4, 22)
        free = st in (21, 22)
        central = 0 in original[7:12] or (drop and prev['iwf'])
        board = original[:7] + [0]*5 + original[12:] if central else original
        require(s['iwf'] is central and board == s['rl'], '中央整轴 Wild 变化与状态不符')
        if drop:
            previous_hits = {p for ps in prev['wp'].values() for p in ps}
            require(isinstance(s['rns'], list) and len(s['rns']) == 5, '掉落应记录五轴的补位')
            for col, (a,b) in enumerate(COLUMNS):
                kept = [prev['rl'][p] for p in range(a,b) if p not in previous_hits]
                fill = b - a - len(kept)
                require(original[a+fill:b] == kept and board[a:a+fill] == s['rns'][col],
                        f'第 {idx+1} 步第 {col+1} 轴的未中奖格或补入格不同')
        else:
            require(s['rns'] is None, '独立起转不应有掉落补位')
        require(s['sc'] == board.count(1) and s['osc'] == (prev['sc'] if drop else 0), 'Scatter 当前或掉落前数量不同')
        if st == 1:
            stake = (s['cs'], s['ml'])
            total_free = left = 0
            multiplier = 1
            cumulative = feature_win = Decimal(0)
        require(stake == (s['cs'], s['ml']), '同局中途改变投注档位')
        unit = decimal(s['cs']) * s['ml']
        bet = unit*20 if st == 1 else Decimal(0)
        require(unit > 0 and decimal(s['tb']) == decimal(s['tbb']) == bet, '扣注与原版状态不符')
        wp, ways, rates, awards = {}, {}, {}, {}
        for symbol, chart in table.items():
            columns = []
            for a,b in COLUMNS:
                hits = [p for p in range(a,b) if board[p] in (symbol, 0)]
                if not hits:
                    break
                columns.append(hits)
            n = len(columns)
            if n >= 3:
                key = str(symbol)
                wp[key] = [p for col in columns for p in col]
                ways[key] = prod(map(len, columns))
                rates[key] = chart[n]
                awards[key] = unit * rates[key] * ways[key]
        require((s['wp'] or {}) == wp and (s['rwsp'] or {}) == rates and (s['snww'] or {}) == ways,
                '原版中奖位置、连轴赔率或路数不同')
        require({k: decimal(v) for k, v in (s['lw'] or {}).items()} == awards,
                '原版各符号金额与逐路复算不同')
        union = {i for cells in wp.values() for i in cells}
        cleared = s['wpl'] or []
        require(len(cleared) == len(union) and set(cleared) == union, '本次赢格和消除位置不同')
        if st == 21:
            left -= 1
        elif st == 22:
            multiplier += 1
        require(left >= 0, '免费次数尚未授予或已用完')
        raw_win = sum(awards.values(), Decimal(0))
        win = raw_win * multiplier
        spin_win = (spin_win if drop else Decimal(0)) + win
        cumulative += win
        if free:
            feature_win += win
        count = s['sc']
        if free and count >= 3:
            require(False, '霹雳神偷出现免费局内再触发，需用此局已归档步骤核对追加次数与倍率')
        if not win and count >= 3:
            total_free = left = 10 + (count-3)*2
        next_state = (22 if free else 4) if win else 21 if left else 1
        require(s['nst'] == next_state, '原版掉落、免费或付费的下一状态不同')
        bonus = s['fs']
        if free or left:
            require(isinstance(bonus, dict) and set(bonus) == {'as','s','ts','gml','aw'} and
                    bonus['as'] == 0 and bonus['s'] == left and bonus['ts'] == total_free and
                    bonus['gml'] == multiplier and decimal(bonus['aw']) == feature_win, '免费次数、倍率或累计不符')
        else:
            require(bonus is None, '未触发免费却含奖励记录')
        for key, expected in (('otw', raw_win), ('ctw', win), ('tw', win), ('aw', cumulative),
                              ('ssaw', spin_win), ('np', win-bet)):
            require(decimal(s[key]) == expected, f'第 {idx+1} 步 {key} 未对上')
        require(s['_wallet_ok'], '霹雳神偷原包内的余额不平')
        rows.append(audit_step(idx, split, s, win, []))
        prev = s
    require_sample(prev and prev['nst'] == 1, '需等待同局连消和免费奖励回到付费盘面')
    return rows


def training_gaps(training):
    gaps = []
    if not any(s['st'] in (21, 22) and s['nst'] == 1 for s in training):
        gaps.append('霹雳神偷需完整记录 Scatter 触发、免费旋转和最终结算。')
    if not any(s['st'] in (4,22) and s['iwf'] for s in training):
        gaps.append('霹雳神偷需保留中央 Wild 变整轴后的下一次掉落。')
    if not any(s['st'] == 22 for s in training):
        gaps.append('霹雳神偷需保留免费中奖、消除补位与其后的递增倍率。')
    return gaps


def build_model(training, gi, table):
    gaps = training_gaps(training)
    require_sample(not gaps, ' '.join(gaps))
    require(gi['mxl'] == 20, '霹雳神偷基础下注与初始化不符')
    model = dict(schema=1, family=FAMILY, implementation='heist_stakes', width=5, heights=[3,4,5,4,3], base_bet=20,
                 flags=dict(FLAGS), coins=gi['cs'], levels=gi['ml'], paytable=table,
                 win_thresholds=[gi['wt'][key] for key in ('mw','bw','mgw','smgw')])
    for key, st in (('paid_reels',1), ('free_reels',21)):
        model[key] = [[s['orl'][a:b] for s in training if s['st'] == st] for a,b in COLUMNS]
    # 中轴变 Wild 后，rns 仅表示替换后的图标。补位池必须从原盘面的同一组位置读取。
    model['refill'] = [[n for s in training if s['st'] in (4,22) for n in s['orl'][a:a+len(s['rns'][col])]]
                       for col, (a,b) in enumerate(COLUMNS)]
    require_sample(all(model['refill']), '霹雳神偷开发段还缺部分卷轴的真实掉落补位符号')
    return model


def inventory(steps, sources):
    labels = ('720 路中奖','中央整轴 Wild','中央 Wild 无限补位','普通局连消',
              '3 Scatter 触发 10 次','4 Scatter 触发 12 次','5 Scatter 触发 14 次','免费消除增加倍率','免费局内再触发')
    cases = {key:set() for key in labels}
    number = 0
    for s in steps:
        paid = s['st'] in (1,4)
        if s['st'] == 1:
            number += 1
        seen = (s['wp'], s['iwf'], s['iwf'] and s['st'] in (4,22), s['st'] == 4,
                paid and s['nst'] == 21 and s['sc'] == 3, paid and s['nst'] == 21 and s['sc'] == 4,
                paid and s['nst'] == 21 and s['sc'] == 5,
                s['st'] == 22 and s['fs']['gml'] > 1, (s['fs'] or {}).get('as',0) > 0)
        for label, occurs in zip(labels, seen):
            if occurs:
                cases[label].add(number)
    return dict(declared=list(labels), examples={k:sorted(v) for k,v in cases.items()},
                rules_sha256=sorted({v['sha256'] for v in sources or [] if v.get('rules') and v.get('sha256')}))


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None):
    from emitter import audit_native_steps
    require(matches(('heist-stakes','v2'), wording), '霹雳神偷本版规则文字未对应')
    require_sample(0 < split < len(steps) and steps[split]['st'] == 1, '霹雳神偷须在独立付费局前划分验证')
    table = original_table(directory, manifest)
    history(steps, table, split)
    model = build_model(steps[:split], gameinfo, table)
    audit = audit_native_steps(model, steps, split)
    model['feature_inventory'] = inventory(steps, line_sources)
    return model, audit
