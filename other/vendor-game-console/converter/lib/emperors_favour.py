"""皇上吉祥 v2 的五轴三行、三十条固定线及大符号免费玩法。"""
import ast
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
import re

from symbol_ways import audit_step, decimal, require
from ways_engine import require_sample


FAMILY = 'emperor-fixed-lines-large-symbols'
GAPS = ['原厂转轴权重、真实玩法触发率和长期 RTP 尚未核实。']
EXPECTED_FLAGS = {'pf': 1, 'wid': 0, 'wt': 'C', 'wk': '0_C', 'mr': None, 'ocr': None, 'imw': False, 'it': False}
BIG_PAID = {1, 5, 8, 11}
BIG_FREE = {2, 6, 9, 12}
FREE_AWARDS = {3: 10, 4: 15, 5: 20}

MAIN = '/44/assets/main/index.b54dc.js'
RULES = '/44/02727c1a46.de3ec.json'
LANG = '/44/6208eb40d3.7c6a0.json'
PAYOUT = '/44/d2a8ca5a08.e5a71.json'
SOURCE = {
    MAIN:'057f236f9099a3e79a2f50cb2a283996c07b6f8163b6a69f2ff554fd809689ca',
    RULES:'bc02afa0c1db8a5c055b416b2454c943e2180fc2f5210a3f600ae6bc3751b09f',
    LANG:'b10d6a52d788ac7b2d1cb270fb1dad89552daea31d3494410fc0c01ef76b2f1d',
    PAYOUT:'1b364bd172630b86481d4943a50cafe9d5f099993d78328d89eec8e1c93cc8fe',
}


def game_model(sources):
    wording = json.loads(sources[LANG])
    require('30 bet lines (fixed)' in wording['EmperorsFavourRules']['Rule2']['value'] and
          '3x3' in wording['EmperorsFavourFreeSpinFeature']['Explain2'] and
          json.loads(sources[RULES])['config']['gameType']=='line', '原版玩法说明变化')
    source = sources[MAIN].decode()
    # 仅解析原文本中的数组和字面量，不执行游戏脚本。
    dictionary = ast.literal_eval(re.search(r'function Z\(\)\{var Gz=(\[.*?\]);',source)[1])
    module = source.partition("'GameConstant':[function")[2].partition('},{}]')[0]
    module = re.sub(r'(?:M5|M6|M7)\((0x[\da-f]+)\)',
                    lambda m: repr(dictionary[int(m[1],16)-0x68]), module)
    module = re.sub(r"'[^']*'(?:\+'[^']*')+",lambda m:"'"+''.join(re.findall("'([^']*)'",m[0]))+"'",module)
    # 导出名在初始的导出列表中也出现，从实际枚举赋值语句读。
    enum_part = module[module.index("V[V['WILD_1x1']"):module.index("}(p=B['SLOT_SYMBOLS']")]
    enums = {k:int(n,16) for k,n in re.findall(r"V\[V\['(\w+)'\]=(0x[0-9a-f]+)\]='\1'",enum_part)}
    require(set(enums.values())==set(range(19)), '本版19个符号枚举不全')
    group = {v:k.split('_1x1')[0].split('_2x2')[0].split('_3x3')[0] for k,v in enums.items()}
    aliases = {'WILD':'wild','RED_QUEEN':'redlady','GREEN_LADY':'greenlady','PINK_LADY':'pinklady',
               'FAN_PAI_ZI':'book','BOX':'box','ACE':'spring','KING':'summer','QUEEN':'autumn','JACK':'winter'}
    section = json.loads(sources[PAYOUT])['data'][0]['segment_content'][0]['content']
    chart = {x['icon']['img_src'][0].split()[-1]:{int(k):int(v) for pair in x['value']['table'] for k,v in pair.items()}
             for x in section if 'value' in x}
    values = defaultdict(dict)
    for var,n,amount in re.findall(r"(\w+)\['([345])'\]=(0x[0-9a-f]+);",module):
        values[var][int(n)] = int(amount,16)
    table = {}
    for enum,var in re.findall(r"O(?:=\{\}\))?\[p\['(\w+)'\]\]=(\w+)",module):
        if var not in values:
            continue
        name = group[enums[enum]]
        require(chart.get(aliases[name])==values[var], '原赔付表与原脚本赔率不一致')
        table[name]=values[var]
    require(len(table)==10, '赔付档次不全')
    geometry = re.findall(r"\[\[cc\['v2'\]\(.*?\]\]",module)
    require(len(geometry)==1, '线图数组不唯一')
    points = [(int(x,0),int(y,0)) for x,y in re.findall(r"cc\['v2'\]\((-?0x[\da-f]+),(-?0x[\da-f]+)\)",geometry[0])]
    require(len(points)==210, '三十条原线图应各有五轴和两端点')
    lines=[]
    for start in range(0,len(points),7):
        line=points[start:start+7]
        require([x for x,_ in line]==[-490,-408,-204,0,204,408,490],'支付线横坐标变化')
        indices=[]
        for col,(_,y) in enumerate(line[1:6]):
            bands=[i for i,(lo,hi) in enumerate(((561,759),(275,517),(11,231))) if lo<=y<=hi]
            require(len(bands)==1, '支付线纵坐标没有落在原版对应行')
            indices.append(3*col+bands[0])
        lines.append(indices)
    require(len(set(map(tuple,lines)))==30, '支付线重复')
    return group,table,lines


def blocks(step):
    board=step['rl']
    if step['st']==3:
        require(step['sr']=={'3':[list(range(3,12))]} and len(set(board[3:12]))==1 and 3 not in board
                and board[7] in BIG_FREE.union(range(13, 19))
                and not (BIG_PAID | BIG_FREE).intersection(board[:3] + board[-3:]),
              '免费局中间三个卷轴的3×3图标或Scatter约束不符')
    else:
        require(isinstance(step.get('sr'), dict) and set(step['sr']) == {'2'}
                and isinstance(step['sr']['2'], list) and not BIG_FREE.intersection(board),
                '普通局大符号结构不符')
        seen=set()
        for cells in (step['sr'] or {}).get('2',[]):
            require(isinstance(cells,list) and len(cells) in (2,4) and all(type(p) is int and 0<=p<15 for p in cells),
                  '2×2分组含非法格位')
            columns=sorted({p//3 for p in cells});rows=sorted({p%3 for p in cells})
            require(len(columns)==2 and columns[1]==columns[0]+1 and (rows in ([0],[2],[0,1],[1,2]))
                  and sorted(cells)==[3*c+r for c in columns for r in rows] and not seen.intersection(cells),
                  '2×2分组几何或重叠错误')
            require(len({board[p] for p in cells})==1 and board[cells[0]] in (1,5,8,11), '2×2实体与盘面符号不同')
            seen.update(cells)
        require(seen=={p for p,symbol in enumerate(board) if symbol in (1,5,8,11)},'2×2格位缺失')


def matches(identity, wording):
    phrases = ("Emperor's Favour is a 5-reel, 3-row", '30 bet lines (fixed)',
               '10, 15 or 20 free spins respectively', 'guaranteed 3x3 symbol',
               'Scatter symbol does not appear during Free Spins Feature')
    return identity == ('emperors-favour', 'v2') and all(text in wording for text in phrases)


def versioned_sources(directory, manifest):
    sources = {}
    for path, expected in SOURCE.items():
        matches = [a for a in manifest['assets'] if a['path'] == path]
        require_sample(matches, '皇上吉祥缺少本版原文件 ' + path)
        require(len(matches) == 1 and matches[0]['source_sha256'] == expected,
                '皇上吉祥原脚本或规则的版本已变化，请重新核对 ' + path)
        data = (directory / matches[0]['file']).read_bytes()
        require(sha256(data).hexdigest() == expected, '皇上吉祥的本地原文件摘要有差异 ' + path)
        sources[path] = data
    return sources


def settle(step, groups, table, lines):
    board = step['rl']
    require(isinstance(board, list) and len(board) == 15 and
            all(type(icon) is int and icon in groups for icon in board), '皇上吉祥盘面尺寸或符号不同')
    require(board == step.get('orl') and all(step.get(k) == v for k, v in EXPECTED_FLAGS.items()),
            '皇上吉祥原盘、转换或协议标志尚未适配')
    blocks(step)
    unit = decimal(step['cs']) * step['ml']
    require(unit > 0, '皇上吉祥的币值和级别必须为正')
    positions, multipliers, awards = {}, {}, {}
    for number, line in enumerate(lines, 1):
        symbols = [groups[board[pos]] for pos in line]
        best = (0, 0)
        for symbol, rates in table.items():
            n = next((i for i, s in enumerate(symbols) if s not in (symbol, 'WILD')), 5)
            if n >= 3:
                best = max(best, (rates[n], n))
        rate, length = best
        if rate:
            key = str(number)
            positions[key] = line[:length]
            multipliers[key] = rate
            awards[key] = unit * rate
    require((step.get('wp') or {}) == positions and (step.get('rwsp') or {}) == multipliers,
            '皇上吉祥中奖线格位或赔率与原版不同')
    require({k: decimal(v) for k, v in (step.get('lw') or {}).items()} == awards,
            '皇上吉祥各线奖金与原盘不同')
    return sum(awards.values(), Decimal(0))


def audit_history(steps, sources_model, split):
    groups, table, lines = sources_model
    results = []
    remaining = 0
    trigger = 0
    for index, step in enumerate(steps):
        won = settle(step, groups, table, lines)
        board = step['rl']
        scatters = [pos for pos, icon in enumerate(board) if icon == 3]
        require(step['sc'] == len(scatters) and len(scatters) <= 5, '皇上吉祥 Scatter 计数与盘面不符')
        paid = step['st'] == 1
        require((paid and remaining == 0) or (step['st'] == 3 and remaining > 0),
                '皇上吉祥缺少付费触发或上一段免费回合尚未结清')
        if paid:
            trigger = len(scatters)
            total_free = FREE_AWARDS.get(trigger, 0)
            remaining = total_free
            free_win = Decimal(0)
            paid_win = won
            stake = (step['cs'], step['ml'])
        else:
            require((step['cs'], step['ml']) == stake, '皇上吉祥免费局投注档位与触发局不同')
            remaining -= 1
            free_win += won
        count = total_free - remaining
        amount = decimal(step['cs']) * step['ml'] * 30 if paid else Decimal(0)
        require(decimal(step['tb']) == decimal(step['tbb']) == amount, '皇上吉祥本步扣注与状态不符')
        require(step['sp'] == (scatters if paid else None) and
                step['fstc'] == (None if paid else {'3': count}) and step['fs'] is None,
                '皇上吉祥 Scatter 位置或免费步计数不同')
        require(step['nst'] == (3 if remaining else 1) and step['ge'] == ([2, 11] if remaining else [1, 11]),
                '皇上吉祥局末状态或游戏事件与剩余免费次数不同')
        bonus = step['bns']
        if total_free:
            require(isinstance(bonus, dict) and set(bonus) == {'sc', 'ts', 's', 'aw'} and
                    bonus['sc'] == trigger and bonus['ts'] == total_free and bonus['s'] == count and
                    decimal(bonus['aw']) == free_win, '皇上吉祥免费次数或累计奖金不符')
        else:
            require(bonus is None, '皇上吉祥未触发免费却返回了奖励记录')
        for k, expected in (('tw', won), ('ctw', won), ('ssaw', won), ('np', won - amount),
                            ('aw', paid_win + free_win)):
            require(decimal(step[k]) == expected, f'皇上吉祥第 {index + 1} 步 {k} 与复算结果不符')
        require(step['_wallet_ok'], f'皇上吉祥第 {index + 1} 步钱包账不平')
        results.append(audit_step(index, split, step, won, []))
    require_sample(remaining == 0, '皇上吉祥有未结清免费局，请继续保留当前窗')
    return results


def training_gaps(steps):
    if not any(s['st'] == 3 and s['nst'] == 1 for s in steps):
        return ['皇上吉祥需同窗取得 Scatter 触发、3×3 免费局到回到付费盘的完整记录，并保留独立留出局。']
    return []


def build_model(training, gameinfo, geometry):
    groups, table, lines = geometry
    require_sample(training and training[0]['st'] == 1 and training[-1]['nst'] == 1,
                   '皇上吉祥开发段缺少完整起止回合')
    for gap in training_gaps(training):
        require_sample(False, gap)
    require(gameinfo['mxl'] == 30, '皇上吉祥初始化基础注数应为三十')
    paid = [s for s in training if s['st'] == 1]
    free = [s['rl'] for s in training if s['st'] == 3]
    # 本地逐轴采样。在铺大图标之前，各轴只从本款无大图标的列取样。
    reels = []
    for pos in range(0, 15, 3):
        choices = [s['rl'][pos:pos+3] for s in paid if not BIG_PAID.intersection(s['rl'][pos:pos+3])]
        require_sample(choices, f'皇上吉祥第 {pos//3+1} 轴缺少普通单格的开发样本')
        reels.append(choices)
    layouts = [[{'cells': cells, 'icon': s['rl'][cells[0]]} for cells in s['sr']['2']] for s in paid]
    require_sample(any(layouts), '皇上吉祥开发段没有 2×2 原版图标')
    return dict(schema=1, family=FAMILY, implementation='emperors_favour', width=5, height=3, base_bet=30,
                flags=dict(EXPECTED_FLAGS), coins=gameinfo['cs'], levels=gameinfo['ml'],
                win_thresholds=[gameinfo['wt'][k] for k in ('mw', 'bw', 'mgw', 'smgw')],
                symbol_groups=[groups[k] for k in range(19)], paytable=table, lines=lines,
                paid_reels=reels, paid_blocks=layouts, free_left=[r[:3] for r in free],
                free_center=[r[7] for r in free], free_right=[r[-3:] for r in free])


def inventory(steps, sources):
    labels = ['固定线中奖', 'Wild 替代中奖', '付费盘 2×2 符号', '免费盘 3×3 符号',
              '3 Scatter 触发 10 次', '4 Scatter 触发 15 次', '5 Scatter 触发 20 次']
    examples = {key: set() for key in labels}
    number = 0
    for s in steps:
        if s['st'] == 1:
            number += 1
            if s['sr']['2']:
                examples[labels[2]].add(number)
            if s['nst'] == 3:
                examples[f"{s['sc']} Scatter 触发 {FREE_AWARDS[s['sc']]} 次"].add(number)
        else:
            examples[labels[3]].add(number)
        if s['wp']:
            examples[labels[0]].add(number)
            if any(any(s['rl'][p] in (0, 1, 2) for p in line) and any(s['rl'][p] not in (0, 1, 2) for p in line)
                   for line in s['wp'].values()):
                examples[labels[1]].add(number)
    return dict(declared=labels, examples={k: sorted(v) for k, v in examples.items()},
                rules_sha256=sorted({r['sha256'] for r in sources or [] if r.get('rules') and r.get('sha256')}))


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None):
    from emitter import audit_native_steps

    require(matches(('emperors-favour', 'v2'), wording), '皇上吉祥同版原规则未对应')
    require_sample(0 < split < len(steps) and steps[split]['st'] == 1, '皇上吉祥留出段须从独立付费局开始')
    geometry = game_model(versioned_sources(directory, manifest))
    audit_history(steps, geometry, split)
    model = build_model(steps[:split], gameinfo, geometry)
    audit = audit_native_steps(model, steps, split)
    model['feature_inventory'] = inventory(steps, line_sources)
    return model, audit


