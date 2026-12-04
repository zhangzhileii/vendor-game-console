"""金玉满堂同版 6×4 盘面的 4,096 路、Scatter 与免费黏格核验。"""
from decimal import Decimal
from hashlib import sha256
import ast
import re

from symbol_ways import audit_step, common_model, decimal, paytable, require, score
from ways_engine import require_sample

FAMILY = 'jewels-4096-ways-sticky-wilds'
MAIN = '/88/assets/main/index.b97df.js'
PAYOUT = '/88/c6c47eb601.10116.json'
RULES = '/88/cbff7a4b9e.c909b.json'
SOURCES = {
    MAIN: '720aa915229e20ff3fb2cb1f146656449ef4d93a390c15a2319c4b2ef5e6247d',
    RULES: '6d190605514ce6f884845254673cf1e0306362cebda6544e8f136feb4d89c9b2',
    PAYOUT: '3192702136fcef3833e7594325d6c17befa9b868cb572d5f1d53168b70ff835c',
}
# 同版、同一投注档的两次独立触发。sp 是单列记录的触发值；实际所选符号由 fs.bs 指定。
OBSERVED_CODES = {4:20, 5:25, 7:35, 8:40, 9:45, 10:50, 12:60, 15:75, 18:90}
OBSERVED_TRIGGER_VALUES = {(3,6):2, (4,8):8}
OBSERVED_BET = (.01, 10)


def matches(identity, wording):
    return identity == ('jewels-of-prosperity', 'v2') and all(clause in wording for clause in (
        '6-reel, 4-row', '4096', '20 base bet', 'with 7 free spins', 'transform into sticky Wild symbols',
        '1 free spin is awarded for each +1 Free Spin symbol', 'on reel 1 and 6'))


def materials(directory, manifest, tables):
    lookup = {a['path']: a for a in manifest['assets']}
    for path, digest in SOURCES.items():
        item = lookup.get(path)
        require_sample(item, '缺少金玉满堂同版原件 '+path)
        require(item['source_sha256'] == digest and sha256((directory/item['file']).read_bytes()).hexdigest() == digest,
                '金玉满堂原件版本变化 '+path)
    chart = paytable(tables, range(1,12))
    js = (directory/lookup[MAIN]['file']).read_text(encoding='utf8')
    constants = js.partition("'GameConstant':[function")[2].partition('},{}]')[0]
    match = re.search(r'=(\[\[void 0x0,void 0x0,void 0x0,void 0x0,void 0x0\],\[0x7d0.*?\]\])', constants)
    require(match is not None, '未读到本款原脚本的逐符号赔率表')
    rates = ast.literal_eval(match[1].replace('void 0x0','None'))
    original = {str(icon): {str(6-i):rate for i,rate in enumerate(values) if rate is not None}
                for icon,values in enumerate(rates) if icon}
    require(chart == original, '金玉满堂原赔付页面与脚本逐符号赔率不一致')
    return chart


def ways(board, table, coin, level, paid):
    reels = [[(board[i], [i]) for i in range(col, col+4)] for col in range(0,24,4)]
    result = score(reels, [], {k:v for k,v in table.items() if k!='1'}, coin, level)
    result = {k: result[k] or {} for k in ('wp','snww','rwsp','lw')}
    scatter = [i for i,icon in enumerate(board) if icon==1]
    if paid and len(scatter)>=3:
        require(str(len(scatter)) in table['1'], '金玉满堂 Scatter 数超过本款赔付表')
        rate = table['1'][str(len(scatter))]
        result['wp']['1'] = scatter
        result['rwsp']['1'] = rate
        result['lw']['1'] = float(decimal(coin)*level*rate)
    return result, scatter


def history(steps, table, split):
    left = total = bonus = combo = free_no = 0
    cumulative = free_win = Decimal(0)
    sticky, wire = set(), []
    audit = []
    stake = None
    for i,s in enumerate(steps):
        board = s['rl']
        paid = s['st'] == 1
        require(s['st'] in (1,2) and len(board)==24 and all(type(n) is int and 0<=n<=11 for n in board),
                '未知的金玉满堂状态或盘面')
        require(paid == (left == 0) and all(board[j]!=0 for j in (*range(4),*range(20,24))),
                '金玉满堂付费局侵入免费状态，或外轴出现 Wild')
        unit = decimal(s['cs'])*s['ml']
        if paid:
            cumulative = free_win = Decimal(0)
            sticky,wire = set(),[]
            combo = free_no = total = 0
            stake = s['cs'],s['ml']
            require(s.get('orl') is None, '普通盘不应含有免费转换前盘面')
        else:
            require(s.get('_same_parent') is True and (s['cs'],s['ml'])==stake,
                    '免费局父局或投注档在中途改变')
        fields,scatter = ways(board,table,s['cs'],s['ml'],paid)
        for key,values in fields.items():
            require(values == (s.get(key) or {}), f'金玉满堂第 {i+1} 步的 {key} 与原规则计奖不符')
        win = sum((decimal(v) for v in fields['lw'].values()),Decimal(0))
        bet = unit*20 if paid else Decimal(0)
        cumulative += win
        if not paid:
            free_win += win
        combo = combo+1 if win else 0
        fs = s.get('fs')
        trigger = paid and len(scatter)>=3
        trigger_value = 0
        if trigger:
            require(isinstance(fs,dict) and type(fs.get('bs')) is int and 2<=fs['bs']<=11,
                    '免费触发时未得到可用的普通符号')
            bonus=fs['bs']
            observed=(len(scatter),bonus)
            require_sample(stake==OBSERVED_BET and observed in OBSERVED_TRIGGER_VALUES,
                           '需核对当前投注档、Scatter 数和所选符号对应的 sp 原包')
            trigger_value=OBSERVED_TRIGGER_VALUES[observed]
            left=total=7
        require(type(s.get('sp')) in (int,float) and s['sp']==trigger_value,
                '金玉满堂 sp 与同档同场景的原包触发值不符')
        new,extra = [],0
        if not paid:
            original = s.get('orl')
            require(isinstance(original,list) and len(original)==24 and all(type(v) is int and 0<=v<=11 for v in original),
                    '免费盘缺少转换前的 24 格')
            require({j for j,v in enumerate(original) if v==0}==sticky and all(j<4 or j>=20 for j in scatter),
                    '原盘旧 Wild 没有按格保留，或 +1 符号进入中轴')
            new = [j for j in range(4,20) if original[j]==bonus]
            require(board == [0 if j in new else v for j,v in enumerate(original)], '珠宝变 Wild 后的盘面不一致')
            if new:
                # 原版脚本动画读取 csw、bs。sw 为另一组原包数值，只核对已有同档、同格的证据。
                require(stake==OBSERVED_BET and all(j in OBSERVED_CODES for j in new),
                        '需保存本投注档及新黏格在 csw、sw 的原始编码')
                wire.extend(OBSERVED_CODES[j] for j in new)
            sticky.update(new)
            extra=len(scatter)
            total+=extra
            left+=extra-1
            free_no+=1
        if trigger or not paid:
            expected = dict(bs=bonus,s=left,ts=total,aw=float(free_win),csw=new,sw=wire,**{'as':extra})
            require(fs==expected, '金玉满堂已选符号、黏格清单、追加次数或免费派奖与上一步不符')
        else:
            require(fs is None, '未触发免费却出现奖励状态')
        expected = dict(st=1 if paid else 2, nst=2 if left else 1, sc=len(scatter), ge=[2 if left else 1,11],
                        tbb=float(bet),tb=float(bet),np=float(win-bet),tw=float(win),ctw=float(win),
                        ssaw=float(win),aw=float(cumulative),pcwc=int(paid and bool(win)),cwc=combo,
                        fstc=None if paid else {'2':free_no})
        for key,value in expected.items():
            require(s.get(key)==value,f'金玉满堂第 {i+1} 步 {key} 的结算值不一致')
        require(s['_wallet_ok'], '原局投注、派奖与原包内余额不同')
        audit.append(audit_step(i,split,s,win,[]))
    require_sample(left==0,'需继续同一局直至免费结束，当前免费次数尚未用完')
    return audit


def training_gaps(steps):
    if not any(s['st']==2 and s['nst']==1 for s in steps):
        return ['需在开发段保存完整免费，包含选符、加局、黏性 Wild、结束及之后的独立付费留出。']
    return []


def build_model(steps, gameinfo, table):
    require_sample(not training_gaps(steps),' '.join(training_gaps(steps)))
    require(gameinfo['mxl']==20, '本款 GameInfo 基础投注与原版规则不一致')
    model=common_model(gameinfo,steps)
    model.update(family=FAMILY,implementation='jewels_of_prosperity',width=6,height=4,paytable=table,
                 special_symbols=list(range(2,12)),
                 witnessed_special_symbols=sorted({s['fs']['bs'] for s in steps if s['st']==1 and s['nst']==2}),
                 sticky_codes={str(k):v for k,v in OBSERVED_CODES.items()},
                 trigger_values={f'{count}/{icon}':v for (count,icon),v in OBSERVED_TRIGGER_VALUES.items()},
                 sticky_bet={'coin_minor':1,'level':10})
    for s in steps:
        if s['st']!=2:continue
        free=s['fs']
        if free['csw']:
            for pos, code in zip(free['csw'],free['sw'][-len(free['csw']):]):
                require(code==OBSERVED_CODES.get(pos) and (s['cs'],s['ml'])==OBSERVED_BET, '本版黏格编码样本冲突')
    for name,phase,board_field in (('paid_reels',1,'rl'),('free_reels',2,'orl')):
        reels = [[s[board_field][j:j+4] for s in steps if s['st']==phase and
                  (phase==1 or 0 not in s[board_field][j:j+4])] for j in range(0,24,4)]
        require_sample(all(reels),'本款开发样本的某个免费轴被黏性 Wild 遮挡，缺完整原符号')
        model[name]=reels
    return model


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None):
    from emitter import audit_native_steps
    require(matches(('jewels-of-prosperity','v2'),wording),'金玉满堂版本与原规则不一致')
    table=materials(directory,manifest,tables)
    history(steps,table,split)
    require_sample(0<split<len(steps) and steps[split]['st']==1,'须划出独立的完整付费留出局')
    model=build_model(steps[:split],gameinfo,table)
    audit=audit_native_steps(model,steps,split)
    modes=['付费4096路中奖','3 Scatter 触发','4 Scatter 触发','5 Scatter 触发','6 Scatter 触发',
           '外轴+1追加免费','指定符号转黏性Wild','两种以上指定免费符号']
    examples={key:[] for key in modes}
    parent=0
    for s in steps:
        if s['st']==1: parent+=1
        fs=s.get('fs') or {}
        flags=[s['st']==1 and bool(s.get('snww')), *[s['st']==1 and s['sc']==n for n in range(3,7)],
               fs.get('as'),fs.get('csw'),False]
        for name,hit in zip(modes,flags):
            if hit and parent not in examples[name]:examples[name].append(parent)
    if len({s['fs']['bs'] for s in steps if s['st']==1 and s['nst']==2})>=2:
        examples[modes[-1]]=sorted({item for name in modes[1:5] for item in examples[name]})
    model['feature_inventory']=dict(declared=modes,examples=examples,rules_sha256=[SOURCES[RULES]])
    model['gaps']=['只核验开发档和已采到的黏格编码，其他投注档、未见格位、未见 Scatter 数和选符组合的 sp、原厂符号权重和长期 RTP 尚待实证。']
    return model,audit
