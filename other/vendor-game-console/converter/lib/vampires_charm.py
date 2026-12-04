"""按德古拉女爵本版的十条固定线、移轴扩符和免费状态链核实回包。"""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
import re

from symbol_ways import audit_step, common_model, decimal, require
from ways_engine import require_sample

FAMILY = 'vampire-fixed-lines-expansion'
MAIN = '/58/assets/main/index.318a3.js'
PAYOUT = '/58/2abc64c2f2.ef38c.json'
RULES = '/58/70dddee8f9.f6f85.json'
SOURCES = {
    MAIN: '33e6e1bfe8d03333a01daa622cbe761545f67262684ab8e101fd8a75072717cd',
    PAYOUT: '9210769056cd6c998609a566933b8f8f30b60e2c3fab31436bbdeb5c7942550d',
    RULES: '8382183e0bef0d42252110d68568ac503effaed4e8353cd29538224cf9b2edb0',
}
GAPS = ['原厂转轴权重、选择扩展符号的概率和长期 RTP 尚未核验。']
SYMBOLS = ('h_vampire','h_coffin','h_chalice','h_cross','l_a','l_k','l_q','l_j','l_10')
FREE_COUNT = {3: 10, 4: 15, 5: 20}


def matches(identity, wording):
    clauses = ("Vampire's Charm is a 5-reel, 3-row", '10 bet lines (fixed)', 'Scatter symbol substitutes for all symbols',
               '10, 15 or 20 free spins respectively', 'before wins are paid', 'Free spins can be retriggered')
    return identity == ('vampires-charm', 'v4') and all(clause in wording for clause in clauses)


def materials(directory, manifest):
    data = {}
    for path, expected in SOURCES.items():
        items = [a for a in manifest['assets'] if a['path'] == path]
        require_sample(items, '缺少德古拉女爵本版原文件 '+path)
        require(len(items) == 1 and items[0]['source_sha256'] == expected, '德古拉女爵原文件版本变化 '+path)
        data[path] = (directory / items[0]['file']).read_bytes()
        require(sha256(data[path]).hexdigest() == expected, '德古拉女爵原文件摘要不一致 '+path)
    js = data[MAIN].decode('utf-8')
    module = js.partition("'GameConstant':[function")[2].partition('},{}]')[0]
    ids = [int(n,16) for n in re.findall(r"c\[c\[.*?\]=(0x[0-9a-f]+)\]=", module)[:10]]
    require(ids == [0,*range(2,11)], '原符号枚举发生变化')
    rates = defaultdict(dict)
    for var, count, rate in re.findall(r"(\w+)\['([2-5])'\]=(0x[0-9a-f]+);", module):
        rates[var][int(count)] = int(rate,16)
    assignments = re.findall(r'\[X\[[^\]]+\]\]=(\w+)', module)
    table = {icon: rates[var] for icon,var in zip(ids[1:], assignments)}
    rows = json.loads(data[PAYOUT])['data'][0]['segment_content'][0]['content']
    chart = {r['icon']['img_src'][0].split()[-1]:
             {int(k):int(v) for pair in r['value']['table'] for k,v in pair.items()} for r in rows if 'value' in r}
    require(len(assignments)==9 and all(chart.get(name)==table[icon] for icon,name in enumerate(SYMBOLS,2)),
            '客户端枚举与原赔付表的逐档赔率不匹配')
    line_module = js.partition("'PayLineConstant':[function")[2].partition('},{}]')[0]
    points = {k:(int(x,0),int(y,0)) for k,x,y in re.findall(
        r"var (\w+)=\{\};\w+\['x'\]=(-?0x[\da-f]+);\w+\['y'\]=(-?0x[\da-f]+);", line_module)}
    refs = dict(re.findall(r"\b(\w+)\[Qo\(0x149e\)\+'ps'\]=(\w+)", line_module))
    names = re.search(r'=\[\[(qU,qO.*?)\]\],cc',line_module)
    require(names is not None, '未找到十条线的原始折线路径')
    lines = []
    for line in names[1].split('],['):
        vertices = [points[refs[n]] for n in line.split(',')]
        cells = []
        for col,x in enumerate((-432,-216,0,216,432)):
            x1,y1,x2,y2 = next((a,b,c,d) for (a,b),(c,d) in zip(vertices,vertices[1:]) if a<=x<=c)
            y = y1 + (y2-y1)*(x-x1)/(x2-x1)
            cells.append(3*col + (0 if y>520 else 2 if y<260 else 1))
        lines.append(cells)
    require(len(set(map(tuple,lines))) == 10, '原版线图重复或不全')
    return table, lines


def line_awards(board, table, lines):
    positions = {}
    rates = {}
    for number,line in enumerate(lines,1):
        best = (0,0)
        for icon,pays in table.items():
            count = next((i for i,pos in enumerate(line) if board[pos] not in (0,icon)),5)
            best = max(best,(pays.get(count,0),count))
        rate,count = best
        if rate:
            key = str(number)
            positions[key] = line[:count]
            rates[key] = rate
    return positions,rates


def history(steps, geometry, split):
    table,lines = geometry
    audit = []
    left = 0
    for idx,s in enumerate(steps):
        board = s['rl']
        require(len(board)==15 and all(type(v) is int and (v==0 or v in table) for v in board), '德古拉女爵盘面或符号不符')
        paid = s['st']==1
        require((paid and left==0) or (s['st']==2 and left>0), '德古拉女爵缺少前一局触发或上一局未结清')
        ct = s.get('ct',0)
        icon = s['esi']
        scatters = board.count(0)
        require(scatters==s.get('sc',0) and scatters<=5, 'Scatter 数量与原盘不符')
        require(all(board[i:i+3].count(0)<=1 for i in range(0,15,3)), '同轴多枚Scatter未有同版证明')
        if paid:
            total = left = FREE_COUNT.get(scatters,0)
            symbol = icon
            free_win = cumulative = Decimal(0)
            chain = 0
            stake = s['cs'],s['ml']
            require(ct in (0,1,2) and (ct==2)==bool(left), '普通盘扩符与免费触发标志冲突')
        else:
            require(scatters<3, '德古拉女爵免费局内再次触发，须核对同局再次授予的次数及过账顺序')
            require(ct==2 and icon==symbol and (s['cs'],s['ml'])==stake, '免费期间扩展符号或投注档次变动')
            left -= 1
        require((ct==0 and icon==-1) or (ct and icon in table), '扩符标志与指定图标不匹配')
        unit = decimal(s['cs'])*s['ml']
        bet = unit*10 if paid else Decimal(0)
        require(unit>0 and decimal(s['tb'])==decimal(s['tbb'])==bet, '原回包扣注与付费或免费状态不符')
        wp,rwsp = line_awards(board,table,lines)
        lw = {k:v*unit for k,v in rwsp.items()}
        require(wp==(s.get('wp') or {}) and rwsp==(s.get('rwsp') or {}) and
                lw=={k:decimal(v) for k,v in (s.get('lw') or {}).items()},'原盘中奖线、倍率或分线派彩不符')
        reels = sum(icon in board[col:col+3] for col in range(0,15,3))
        expanding = ct==1 or not paid
        rate = table[icon].get(reels,0) if expanding else 0
        win = sum(lw.values(),Decimal(0)) + rate*10*unit
        require(decimal(s.get('esw',0))==Decimal('0.5')*rate and
                decimal(s.get('sw',0))==Decimal('0.05')*(rate if expanding else sum(rwsp.values())),
                '原回包独立的基础奖项或扩符奖项不同')
        cumulative += win
        if not paid:
            free_win += win
        chain = chain+1 if win else 0
        require(s.get('cwc',0)==chain and s.get('pcwc',0)==(int(bool(win)) if paid else 0),
                '原版连胜步数或付费中奖计数不符')
        require(s['nst']==(2 if left else 1) and s.get('fstc',{})==({} if paid else {'2':total-left}) and
                s['ge']==([2,11] if left else [3,11] if ct==1 else [1,11]), '下一步状态、免费步序或游戏事件不符')
        if ct==2:
            fs=s.get('fs') or {}
            require(set(fs).issubset({'fss','fsts','fsesi','fsaw','fsas'}) and fs.get('fsts')==total and
                    fs.get('fss',0)==left and fs.get('fsas',0)==0 and fs.get('fsesi')==symbol and
                    decimal(fs.get('fsaw',0))==free_win, '免费剩余次数、指定图标或累计派彩不符')
        else:
            require(not s.get('fs'), '未触发免费却返回免费状态')
        for key,value in (('tw',win),('ctw',win),('np',win-bet),('aw',cumulative)):
            require(decimal(s.get(key,0))==value, f'第{idx+1}步 {key} 与独立计算不一致')
        require(s['_wallet_ok'], '德古拉女爵游戏内余额变动不平')
        audit.append(audit_step(idx,split,s,win,[]))
    require_sample(left==0,'免费奖励尚未结清，请保留同一父局直到回到普通局')
    return audit


def training_gaps(steps):
    reasons=[]
    if not any(s['st']==2 and s['nst']==1 for s in steps):
        reasons.append('德古拉女爵需要完整的免费触发、扩符和结算回到普通盘。')
    if not any(s.get('ct')==1 for s in steps):
        reasons.append('德古拉女爵需要在付费盘触发随机扩符并实际结清。')
    return reasons


def build_model(steps, gi, geometry):
    gaps = training_gaps(steps)
    require_sample(not gaps,' '.join(gaps))
    table,lines = geometry
    require(gi['mxl']==10,'原初始化的固定线下注数与规则不符')
    model=common_model(gi,steps)
    model.update(implementation='vampires_charm',family=FAMILY,width=5,height=3,base_bet=10,
                 paytable=table,lines=lines,paid_expansions=[s['esi'] for s in steps if s['st']==1 and s.get('ct',0)!=2],
                 free_symbols=[s['esi'] for s in steps if s['st']==1 and s.get('ct')==2])
    for key,st in (('paid_reels',1),('free_reels',2)):
        model[key]=[[s['rl'][i:i+3] for s in steps if s['st']==st] for i in range(0,15,3)]
    return model


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None):
    from emitter import audit_native_steps
    require(matches(('vampires-charm','v4'),wording),'德古拉女爵规则版本或身份不符')
    require_sample(0<split<len(steps) and steps[split]['st']==1,'需在新付费局前划分留出样本')
    geometry=materials(directory,manifest)
    history(steps,geometry,split)
    model=build_model(steps[:split],gameinfo,geometry)
    audit=audit_native_steps(model,steps,split)
    modes=('十线原盘中奖','普通随机扩符','3 Scatter 免费10局','4 Scatter 免费15局','5 Scatter 免费20局',
           '免费扩符派彩','免费局内再次触发')
    cases={key:set() for key in modes}
    parent=0
    for s in steps:
        if s['st']==1:
            parent+=1
        seen=(s.get('wp'),s.get('ct')==1,*[s['st']==1 and s.get('sc')==count and s['nst']==2 for count in (3,4,5)],
              s['st']==2 and s.get('esw',0)>0,(s.get('fs') or {}).get('fsas',0)>0)
        for name,occurs in zip(modes,seen):
            if occurs:
                cases[name].add(parent)
    model['feature_inventory']=dict(declared=list(modes),examples={k:sorted(v) for k,v in cases.items()},
                                   rules_sha256=[SOURCES[RULES]])
    missing = [label for label in modes[3:5] if not cases[label]]
    model['gaps'] = list(GAPS)
    if missing:
        model['gaps'].append('原版说明已注明' + '、'.join(missing) + '。仍待实录触发、免费到结束及钱包回执。')
    if not cases['免费局内再次触发']:
        model['gaps'].append('需同局取得免费期再次触发前一手、追加次数、是否重选扩符以及最终结算。')
    return model,audit
