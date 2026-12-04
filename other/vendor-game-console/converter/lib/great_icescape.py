"""冰雪大冲关同版五轴计奖、破冰重转与奖励取色计数。"""
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
import re

from symbol_ways import audit_step, common_model, decimal, paytable, require, score
from ways_engine import require_sample

FAMILY = 'icescape-blocker-bonus-respins'
MAIN = '/53/assets/main/index.6dc00.js'
RULES = '/53/615afdf5ea.a6896.json'
PAYOUT = '/53/688c5a8e0e.381d0.json'
SOURCES = {MAIN:'3dbd7399a7a599f369f145a907ea4e9fbdd03800e9334524e440d0d5e05f9572',
           RULES:'c8d3e01e388f9fa4cea276b80b21c170c31da1df62bbfe7a810d8d05dd72e47e',
           PAYOUT:'bff6d0d11e0401c907d3c1b973007878dac2ee658c83a9626abb28f97e7fa435'}
BLOCKS = (0,1,3,4,5,9,15,19,20,21,23,24)


def matches(identity, wording):
    clauses = ('The Great Icescape is a 5-reel, 5-row','25 base bet for 45 ways (up to','3125',
               '12 blockers','10 winning symbols with blue background','10 winning symbols with purple background',
               'no winning combination and no extra lives left')
    return identity==('the-great-icescape','v4') and all(clause in wording for clause in clauses)


def materials(directory, manifest, tables):
    lookup={a['path']:a for a in manifest['assets']}
    for path,expected in SOURCES.items():
        row=lookup.get(path)
        require_sample(row,'冰雪大冲关需取得同版原文件 '+path)
        require(row['source_sha256']==expected and sha256((directory/row['file']).read_bytes()).hexdigest()==expected,
                '冰雪大冲关原文件版本发生变化 '+path)
    js=(directory/lookup[MAIN]['file']).read_text(encoding='utf8')
    constants=js.partition("'ESKConstants':[function")[2].partition('},{}]')[0]
    rows=defaultdict(dict)
    for var,count,rate in re.findall(r"(\w+)\['([345])'\]=(0x[0-9a-f]+)",constants):
        rows[var][count]=int(rate,16)
    keys=dict(re.findall(r"V\['(\d+)'\]=(\w+)",constants))
    chart=paytable(tables,range(2,12))
    require({key:rows[var] for key,var in keys.items()}==chart, '冰雪大冲关原脚本符号倍率与赔付表不一致')
    return chart


def winning(board, blocks, table, coin, level):
    reels=[[(board[j],[j]) for j in range(start,start+5) if j not in blocks] for start in range(0,25,5)]
    result=score(reels,[],table,coin,level)
    return {key:result[key] or {} for key in ('wp','snww','rwsp','lw')}


def color_account(prior, added, spent=0):
    gain,remainder=divmod(prior.get('p',0)+added,10)
    values={'v':prior.get('v',0)+gain-spent,'p':remainder,'csc':added}
    return {key:value for key,value in values.items() if value}


def history(steps, table, split):
    previous=None
    blocks=set()
    life=multi=None
    total=bonus_win=Decimal(0)
    chain=0
    counters=Counter()
    audit=[]
    for i,s in enumerate(steps):
        phase,board=s['st'],s['rl']
        paid=phase==1
        bonus=phase in (2,21)
        require(phase in (1,4,2,21) and len(board)==25 and all(type(v) is int and 2<=v<=11 for v in board),
                '冰雪大冲关盘面或回合阶段变更')
        if paid:
            require(previous is None or previous['nst']==1, '冰雪大冲关原父局未闭合')
            blocks=set(BLOCKS)
            counters.clear()
            life=multi=None
            chain=0
            total=bonus_win=Decimal(0)
        else:
            require(previous is not None and previous['nst']==phase and s.get('_same_parent') is True and
                    (s['cs'],s['ml'])==(previous['cs'],previous['ml']),'冰雪大冲关需同父局、同投注档连续重转')
            counters[str(phase)]+=1
        fields=winning(board,blocks,table,s['cs'],s['ml'])
        for key,values in fields.items():
            require(values==(s.get(key) or {}),f'冰雪大冲关第{i+1}步 {key} 与去冰后可见的中奖路数不同')
        base=sum((decimal(w) for w in fields['lw'].values()),Decimal(0))
        winners=sorted(j for cells in fields['wp'].values() for j in cells)
        action=s.get('wpa') or {}
        if not bonus:
            icing=s.get('b') or {}
            removed=icing.get('up',[])
            require(icing.get('bp',[])==sorted(blocks) and type(removed) is list and len(set(removed))==len(removed)
                    and set(removed)<=blocks and len(removed)==min(len(blocks),len(winners)),
                    '冰雪大冲关固定冰位、当步破冰数量或位置不一致')
            keys=winners[:len(removed)]
            assigned={str(j):ice for j,ice in zip(keys,removed)}
            require((action.get('wptubp') or {})==assigned,'计奖位置与所击碎的冰位未一一对应')
            blocks.difference_update(removed)
            after=sorted(blocks) if removed else []
            require((icing.get('nbp') or [])==after,'下一步剩余冰位与本步消除不一致')
            leftovers=winners[len(removed):]
        else:
            require(not s.get('b') and not blocks and not action.get('wptubp') and life is not None and multi is not None,
                    '奖励重转仍有冰块或缺清冰前序')
            leftovers=winners
        purple=[j for j in leftovers if board[j]%2==0]
        blue=[j for j in leftovers if board[j]%2==1]
        require((action.get('wptbl') or [])==purple and (action.get('wptbm') or [])==blue,
                '冰雪大冲关蓝色倍率与紫色生命收集未逐格对应')
        m=multi.get('v',0) if bonus else 1
        win=base*m
        total+=win
        bonus_win+=win if bonus else Decimal(0)
        bet=decimal(s['cs'])*s['ml']*25 if paid else Decimal(0)
        require(total < decimal(s['cs'])*s['ml']*25*50000,
                '冰雪大冲关达五万倍封顶，须核对截断派彩、奖励回收与最终同局回执')
        expected_fs={}
        if not blocks:
            if not bonus:
                life={'v':1}
                multi={'v':2}
            life=color_account(life,len(purple),int(bonus and not win))
            multi=color_account(multi,len(blue))
            expected_fs={'m':multi,'l':life}
            if bonus_win:expected_fs['aw']=float(bonus_win)
            if bonus and base:expected_fs['twbm']=float(base)
            next_phase=(21 if win else (2 if life.get('v',0)>=0 else 1)) if bonus else 2
        else:
            next_phase=4 if win else 1
        require((s.get('fs') or {})==expected_fs,'冰雪大冲关倍率、生命、颜色累计或奖励累计不同')
        require(s['nst']==next_phase and s['ge']==([2,11] if expected_fs else [1,11]),
                '冰雪大冲关破冰、免生命重转或奖励退出跳转不符')
        chain=chain+1 if win else 0
        expect={'aw':total,'tw':win,'ctw':win,'tb':bet,'tbb':bet,'np':win-bet,
                'cwc':chain,'pcwc':int(bool(win) and phase in (1,21))}
        for key,value in expect.items():
            require(decimal(s.get(key,0))==value,f'冰雪大冲关第{i+1}步 {key} 与原局过账不符')
        require((s.get('fstc') or {})==dict(counters) and s['_wallet_ok'],'冰雪大冲关重转计数或游戏内余额对账失败')
        audit.append(audit_step(i,split,s,win,[]))
        previous=s
    require_sample(previous is not None and previous['nst']==1,'冰雪大冲关重转尚未结清')
    return audit


def training_gaps(steps):
    gaps=[]
    if not any(s['st'] in (2,21) and s['nst']==1 for s in steps):
        gaps.append('冰雪大冲关需清完十二块冰，保存奖励重转直到最后一条生命耗尽。')
    if not any((s.get('fs') or {}).get('m',{}).get('v',0)>2 for s in steps):
        gaps.append('冰雪大冲关需保存蓝色奖格累计满十后的升倍与下一局派彩。')
    if not any((s.get('fs') or {}).get('l',{}).get('csc') and
               s['fs']['l']['csc']>s['fs']['l'].get('p',0) for s in steps):
        gaps.append('冰雪大冲关需保存紫色奖格累计满十、增加生命的原回包。')
    return gaps


def build_model(steps, info, table):
    gaps=training_gaps(steps)
    require_sample(not gaps,' '.join(gaps))
    require(info['mxl']==25 and info['maxwm']==50000,'冰雪大冲关原始最大倍率或基础投注变更')
    require(not info.get('wt') and all(s.get('gwt')==-1 for s in steps),
            '本款新增了原站大奖分级，请核对新版 GameInfo 和对应分档首个回包')
    flags={k:steps[0][k] for k in ('ocr','mr','it','imw','wid','pf','wk','wt') if k in steps[0]}
    require(all(all(s.get(k)==v for k,v in flags.items()) for s in steps),'冰雪大冲关出现未识别初始标记')
    model=dict(implementation='great_icescape',family=FAMILY,schema=1,base_bet=25,width=5,height=5,
               paytable=table,initial_blocks=list(BLOCKS),default_gwt=-1,flags=flags,
               coins=info['cs'],levels=info['ml'],win_thresholds=[],max_win=info['maxwm'])
    for name,phases in (('paid_reels',(1,)),('respin_reels',(4,)),('bonus_reels',(2,21))):
        model[name]=[[s['rl'][i:i+5] for s in steps if s['st'] in phases] for i in range(0,25,5)]
    return model


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None, development=(), history_rows=()):
    from emitter import audit_native_steps
    require(matches(('the-great-icescape','v4'),wording),'冰雪大冲关原规则版本或游戏身份不一致')
    require_sample(0<split<len(steps) and steps[split]['st']==1,'冰雪大冲关需独立完整付费局留出')
    geom=materials(directory,manifest,tables)
    history(steps,geom,split)
    if development:
        require(bool(history_rows),'同版开发局缺少原始复算段')
        history(history_rows,geom,len(history_rows))
    model=build_model(list(development)+steps[:split],gameinfo,geom)
    checked=audit_native_steps(model,steps,split)
    modes=['普通盘破冰重转','清冰进入奖励','蓝色收集升倍','紫色收集增加生命','消费生命续转','生命耗尽奖励结清','五万倍封顶']
    cases={name:set() for name in modes}
    parent=0
    for s in steps:
        if s['st']==1:parent+=1
        fs=s.get('fs') or {}
        def increase(key):
            c=fs.get(key) or {}
            return c.get('csc',0)>c.get('p',0)
        hit=[s['nst']==4,s['st'] in (1,4) and s['nst']==2,increase('m'),increase('l'),
             s['st'] in (2,21) and not s['tw'] and s['nst']==2,
             s['st'] in (2,21) and s['nst']==1,False]
        for name,yes in zip(modes,hit):
            if yes:cases[name].add(parent)
    model['feature_inventory']=dict(declared=modes,examples={name:sorted(ids) for name,ids in cases.items()},
                                    rules_sha256=[SOURCES[RULES]])
    model['gaps']=['未实录五万倍触顶时的末步截断派奖及原站钱包回执；触及该范围需同款原证。',
                   '原厂卷轴权重、逐步破冰抽取概率、长期 RTP 及未见的服务端大奖分级仍待核对。']
    return model,checked
